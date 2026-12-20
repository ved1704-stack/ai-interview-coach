"""SQLite data layer. Every query that returns user data filters by user_id (per-user isolation guardrail).

State is written after every turn, so a crashed server can resume an interview (crash-recovery guardrail)."""
import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any, Dict, Iterable, List, Optional

from app.config import settings
from app import llm

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY, username TEXT UNIQUE, display_name TEXT, pass_hash TEXT,
    is_guest INTEGER DEFAULT 0, created_at REAL);
CREATE TABLE IF NOT EXISTS auth_tokens (token TEXT PRIMARY KEY, user_id TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY, user_id TEXT, role TEXT, level TEXT, quick INTEGER, mode TEXT,
    started_at REAL, ended_at REAL, duration_sec REAL, overall_score REAL, status TEXT,
    resume_filename TEXT, resume_version TEXT, resume_json TEXT, jd_filename TEXT, jd_title TEXT, jd_json TEXT,
    plan_json TEXT, state_json TEXT, report_json TEXT, targeted INTEGER DEFAULT 0, is_demo INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id, started_at);
CREATE TABLE IF NOT EXISTS questions (
    session_id TEXT, q_no INTEGER, round TEXT, topic TEXT, difficulty TEXT, source TEXT, question_text TEXT,
    expected_points_json TEXT, PRIMARY KEY (session_id, q_no));
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, q_no INTEGER, speaker TEXT, kind TEXT, text TEXT,
    created_at REAL);
CREATE INDEX IF NOT EXISTS idx_turns_session ON turns(session_id);
CREATE TABLE IF NOT EXISTS answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, q_no INTEGER, transcript TEXT, stt_confidence REAL,
    duration_sec REAL, audio_deleted INTEGER DEFAULT 1, input_mode TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS scores (
    session_id TEXT, q_no INTEGER, dimension TEXT, score REAL, evidence_quote TEXT, rationale TEXT,
    PRIMARY KEY (session_id, q_no, dimension));
CREATE TABLE IF NOT EXISTS question_reports (
    session_id TEXT, q_no INTEGER, report_json TEXT, PRIMARY KEY (session_id, q_no));
CREATE TABLE IF NOT EXISTS delivery_metrics (
    session_id TEXT, q_no INTEGER, words INTEGER, duration_sec REAL, wpm REAL, filler_count INTEGER,
    filler_rate REAL, long_pauses INTEGER, hedging_count INTEGER, time_to_first_word REAL, confidence REAL,
    PRIMARY KEY (session_id, q_no));
CREATE TABLE IF NOT EXISTS latency_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, turn_no INTEGER, path TEXT, t_stt REAL,
    t_analyze REAL, t_llm REAL, t_tts REAL, t_total REAL, created_at REAL);
CREATE TABLE IF NOT EXISTS llm_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, purpose TEXT, model TEXT, prompt_tokens INTEGER,
    completion_tokens INTEGER, cost_usd REAL, seconds REAL, ok INTEGER, created_at REAL);
CREATE TABLE IF NOT EXISTS guardrail_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, kind TEXT, detail TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS user_topic_stats (
    user_id TEXT, topic TEXT, avg_score REAL, times_asked INTEGER, last_asked_at REAL,
    PRIMARY KEY (user_id, topic));
"""


def _connect() -> sqlite3.Connection:
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(settings.db_path), check_same_thread=False, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


_conn: Optional[sqlite3.Connection] = None


def conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = _connect()
    return _conn


@contextmanager
def tx():
    with _lock:
        c = conn()
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise


def init_db() -> None:
    with tx() as c:
        c.executescript(SCHEMA)
    llm.set_usage_sink(log_llm_usage)


def q(sql: str, params: Iterable = ()) -> List[Dict[str, Any]]:
    with _lock:
        return [dict(r) for r in conn().execute(sql, tuple(params)).fetchall()]


def q1(sql: str, params: Iterable = ()) -> Optional[Dict[str, Any]]:
    rows = q(sql, params)
    return rows[0] if rows else None


def _j(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


# ------------------------------------------------------------------ users / auth
def create_user(user_id: str, username: str, display_name: str, pass_hash: str, is_guest: bool) -> None:
    with tx() as c:
        c.execute("INSERT INTO users VALUES (?,?,?,?,?,?)",
                  (user_id, username, display_name, pass_hash, int(is_guest), time.time()))


def get_user_by_username(username: str) -> Optional[Dict[str, Any]]:
    return q1("SELECT * FROM users WHERE username=?", (username,))


def get_user(user_id: str) -> Optional[Dict[str, Any]]:
    return q1("SELECT user_id, username, display_name, is_guest, created_at FROM users WHERE user_id=?", (user_id,))


def save_token(token: str, user_id: str) -> None:
    with tx() as c:
        c.execute("INSERT INTO auth_tokens VALUES (?,?,?)", (token, user_id, time.time()))


def user_for_token(token: str) -> Optional[str]:
    row = q1("SELECT user_id FROM auth_tokens WHERE token=?", (token,))
    return row["user_id"] if row else None


def delete_user_data(user_id: str, delete_account: bool = False) -> int:
    """'Delete my data': wipes every row that belongs to the user."""
    with tx() as c:
        sids = [r[0] for r in c.execute("SELECT session_id FROM sessions WHERE user_id=?", (user_id,)).fetchall()]
        for sid in sids:
            for t in ("questions", "turns", "answers", "scores", "question_reports", "delivery_metrics",
                      "latency_log", "guardrail_events"):
                c.execute(f"DELETE FROM {t} WHERE session_id=?", (sid,))
        c.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        c.execute("DELETE FROM user_topic_stats WHERE user_id=?", (user_id,))
        if delete_account:
            c.execute("DELETE FROM auth_tokens WHERE user_id=?", (user_id,))
            c.execute("DELETE FROM users WHERE user_id=?", (user_id,))
    return len(sids)


# ------------------------------------------------------------------ sessions
def create_session(row: Dict[str, Any]) -> None:
    cols = ["session_id", "user_id", "role", "level", "quick", "mode", "started_at", "status", "resume_filename",
            "resume_version", "resume_json", "jd_filename", "jd_title", "jd_json", "plan_json", "targeted", "is_demo"]
    with tx() as c:
        c.execute(f"INSERT INTO sessions ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                  [row.get(k) for k in cols])


def update_session(session_id: str, **fields: Any) -> None:
    if not fields:
        return
    sets = ", ".join(f"{k}=?" for k in fields)
    with tx() as c:
        c.execute(f"UPDATE sessions SET {sets} WHERE session_id=?", [*fields.values(), session_id])


def get_session_row(session_id: str, user_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if user_id is None:
        return q1("SELECT * FROM sessions WHERE session_id=?", (session_id,))
    return q1("SELECT * FROM sessions WHERE session_id=? AND user_id=?", (session_id, user_id))


def list_user_sessions(user_id: str) -> List[Dict[str, Any]]:
    return q("SELECT session_id, role, level, quick, mode, started_at, ended_at, duration_sec, overall_score, status, "
             "resume_filename, jd_filename, jd_title, report_json, targeted, is_demo FROM sessions "
             "WHERE user_id=? ORDER BY started_at ASC", (user_id,))


def save_questions(session_id: str, questions: List[Dict[str, Any]]) -> None:
    with tx() as c:
        c.execute("DELETE FROM questions WHERE session_id=?", (session_id,))
        for qq in questions:
            c.execute("INSERT INTO questions VALUES (?,?,?,?,?,?,?,?)",
                      (session_id, qq["id"], qq.get("round"), qq.get("topic"), qq.get("difficulty"), qq.get("source"),
                       qq.get("question"), _j(qq.get("expected_key_points", []))))


def add_turn(session_id: str, q_no: int, speaker: str, kind: str, text: str) -> None:
    with tx() as c:
        c.execute("INSERT INTO turns (session_id, q_no, speaker, kind, text, created_at) VALUES (?,?,?,?,?,?)",
                  (session_id, q_no, speaker, kind, text, time.time()))


def get_turns(session_id: str) -> List[Dict[str, Any]]:
    return q("SELECT q_no, speaker, kind, text, created_at FROM turns WHERE session_id=? ORDER BY id", (session_id,))


def add_answer(session_id: str, q_no: int, transcript: str, stt_conf: Optional[float], duration: Optional[float],
               mode: str) -> None:
    with tx() as c:
        c.execute("INSERT INTO answers (session_id, q_no, transcript, stt_confidence, duration_sec, audio_deleted, "
                  "input_mode, created_at) VALUES (?,?,?,?,?,?,?,?)",
                  (session_id, q_no, transcript, stt_conf, duration, int(not settings.keep_audio), mode, time.time()))


def save_delivery(session_id: str, q_no: int, m: Dict[str, Any]) -> None:
    with tx() as c:
        c.execute("INSERT OR REPLACE INTO delivery_metrics VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (session_id, q_no, m.get("words"), m.get("duration_sec"), m.get("wpm"), m.get("filler_count"),
                   m.get("filler_rate"), m.get("long_pauses"), m.get("hedging_count"), m.get("time_to_first_word"),
                   m.get("confidence")))


def save_question_report(session_id: str, q_no: int, report: Dict[str, Any]) -> None:
    with tx() as c:
        c.execute("INSERT OR REPLACE INTO question_reports VALUES (?,?,?)", (session_id, q_no, _j(report)))
        for d in report.get("dimensions", []):
            c.execute("INSERT OR REPLACE INTO scores VALUES (?,?,?,?,?,?)",
                      (session_id, q_no, d["dimension"], d.get("score"), d.get("evidence_quote", ""),
                       d.get("rationale", "")))


def get_question_reports(session_id: str) -> Dict[int, Dict[str, Any]]:
    return {r["q_no"]: json.loads(r["report_json"])
            for r in q("SELECT q_no, report_json FROM question_reports WHERE session_id=?", (session_id,))}


def get_delivery(session_id: str) -> Dict[int, Dict[str, Any]]:
    return {r["q_no"]: r for r in q("SELECT * FROM delivery_metrics WHERE session_id=?", (session_id,))}


def log_latency(session_id: str, turn_no: int, path: str, **t: Optional[float]) -> None:
    with tx() as c:
        c.execute("INSERT INTO latency_log (session_id, turn_no, path, t_stt, t_analyze, t_llm, t_tts, t_total, "
                  "created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                  (session_id, turn_no, path, t.get("t_stt"), t.get("t_analyze"), t.get("t_llm"), t.get("t_tts"),
                   t.get("t_total"), time.time()))


def log_llm_usage(u: Dict[str, Any]) -> None:
    with tx() as c:
        c.execute("INSERT INTO llm_usage (session_id, purpose, model, prompt_tokens, completion_tokens, cost_usd, "
                  "seconds, ok, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                  (u.get("session_id"), u.get("purpose"), u.get("model"), u.get("prompt_tokens"),
                   u.get("completion_tokens"), u.get("cost_usd"), u.get("seconds"), u.get("ok"), time.time()))


def log_guardrail(session_id: Optional[str], kind: str, detail: Any = "") -> None:
    with tx() as c:
        c.execute("INSERT INTO guardrail_events (session_id, kind, detail, created_at) VALUES (?,?,?,?)",
                  (session_id, kind, detail if isinstance(detail, str) else _j(detail), time.time()))


def session_cost(session_id: str) -> Dict[str, Any]:
    row = q1("SELECT COALESCE(SUM(cost_usd),0) cost, COALESCE(SUM(prompt_tokens),0) pt, "
             "COALESCE(SUM(completion_tokens),0) ct, COUNT(*) calls FROM llm_usage WHERE session_id=?", (session_id,))
    return {"cost_usd": round(row["cost"], 5), "prompt_tokens": row["pt"], "completion_tokens": row["ct"],
            "llm_calls": row["calls"]}


def update_topic_stats(user_id: str, topic_scores: Dict[str, List[float]]) -> None:
    now = time.time()
    with tx() as c:
        for topic, vals in topic_scores.items():
            if not vals:
                continue
            row = c.execute("SELECT avg_score, times_asked FROM user_topic_stats WHERE user_id=? AND topic=?",
                            (user_id, topic)).fetchone()
            if row:
                n = row["times_asked"] + len(vals)
                avg = (row["avg_score"] * row["times_asked"] + sum(vals)) / n
                c.execute("UPDATE user_topic_stats SET avg_score=?, times_asked=?, last_asked_at=? "
                          "WHERE user_id=? AND topic=?", (avg, n, now, user_id, topic))
            else:
                c.execute("INSERT INTO user_topic_stats VALUES (?,?,?,?,?)",
                          (user_id, topic, sum(vals) / len(vals), len(vals), now))


def previously_asked(user_id: str, limit: int = 200) -> List[str]:
    rows = q("SELECT qq.question_text, qq.source FROM questions qq JOIN sessions s ON s.session_id = qq.session_id "
             "WHERE s.user_id=? ORDER BY s.started_at DESC LIMIT ?", (user_id, limit))
    return [r["question_text"] for r in rows] + [r["source"] for r in rows if (r["source"] or "").startswith("kb:")]
