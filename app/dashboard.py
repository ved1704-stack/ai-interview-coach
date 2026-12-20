"""Personal progress dashboard: growth metrics, history, recommendations, and the personalization fed back into
the next interview's planner. Pure metric functions are separated so tests/test_dashboard.py can check them with
hand-calculated values.

Honesty rules from the build plan: only completed sessions count; null scores are excluded (shown as "not scored");
no trend or % change before 2 sessions; growth is shown level-fair (within the same level) so moving to a harder
level does not look like a decline; demo data is flagged."""
import datetime as dt
import json
from typing import Any, Dict, List, Optional, Sequence

from app import db
from app.rag import kb
from app.scorer import DIM_LABELS, DIMENSIONS

LEVEL_ORDER = ["beginner", "medium", "real"]


# ------------------------------------------------------------------ pure metric functions (unit-tested)
def overall_growth(scores: Sequence[float]) -> Optional[float]:
    """(latest - first) / first, as a percent. None until there are 2 sessions."""
    if len(scores) < 2 or not scores[0]:
        return None
    return round((scores[-1] - scores[0]) / scores[0] * 100, 1)


def moving_average(scores: Sequence[float], window: int = 3) -> List[float]:
    out = []
    for i in range(len(scores)):
        w = scores[max(0, i - window + 1): i + 1]
        out.append(round(sum(w) / len(w), 2))
    return out


def level_fair_growth(sessions: Sequence[Dict[str, Any]]) -> Dict[str, Optional[float]]:
    """Growth computed separately inside each level."""
    out = {}
    for lv in LEVEL_ORDER:
        sc = [s["overall_score"] for s in sessions if s["level"] == lv and s["overall_score"] is not None]
        out[lv] = overall_growth(sc)
    return out


def dimension_delta(first: Dict[str, Optional[float]], latest: Dict[str, Optional[float]]) -> Dict[str, float]:
    return {d: round(latest[d] - first[d], 2) for d in latest
            if latest.get(d) is not None and first.get(d) is not None}


def pace_stability(wpms: Sequence[float]) -> Optional[float]:
    vals = [w for w in wpms if w]
    if not vals:
        return None
    return round(100 * sum(1 for w in vals if 110 <= w <= 160) / len(vals), 1)


def topic_mastery(history: Sequence[float], last_n: int = 3) -> Optional[float]:
    vals = [h for h in history if h is not None][-last_n:]
    return round(sum(vals) / len(vals), 2) if vals else None


def streak_days(timestamps: Sequence[float], today: Optional[dt.date] = None) -> int:
    """Consecutive days (ending today or yesterday) with at least one session."""
    days = {dt.date.fromtimestamp(t) for t in timestamps}
    if not days:
        return 0
    today = today or dt.date.today()
    cur = today if today in days else today - dt.timedelta(days=1)
    n = 0
    while cur in days:
        n += 1
        cur -= dt.timedelta(days=1)
    return n


def readiness(real_scores: Sequence[float]) -> str:
    """Band from the last 3 sessions at Real level."""
    last = [s for s in real_scores if s is not None][-3:]
    if not last:
        return "Getting started"
    avg = sum(last) / len(last)
    return "Interview-ready" if avg >= 75 and len(last) >= 2 else "Improving" if avg >= 55 else "Getting started"


def level_recommendation(sessions: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Move up when the last 2 sessions at a level average >= 4.0/5 (80/100); down/repeat when < 2.5/5 (50/100)."""
    done = [s for s in sessions if s["overall_score"] is not None]
    if not done:
        return {"level": "beginner", "reason": "Start with Beginner to set your baseline."}
    current = done[-1]["level"]
    same = [s["overall_score"] for s in done if s["level"] == current][-2:]
    avg = sum(same) / len(same)
    i = LEVEL_ORDER.index(current)
    if len(same) >= 2 and avg >= 80 and i < 2:
        return {"level": LEVEL_ORDER[i + 1], "reason": f"Your last 2 {current} sessions average {avg:.0f}/100. Time to level up."}
    if avg < 50 and i > 0:
        return {"level": LEVEL_ORDER[i - 1], "reason": f"Your recent {current} average is {avg:.0f}/100. Consolidate one level down first."}
    if len(same) < 2:
        return {"level": current, "reason": f"One more {current} session will confirm your level."}
    return {"level": current, "reason": f"Your {current} average is {avg:.0f}/100. Repeat this level until it reaches 80."}


# ------------------------------------------------------------------ data access
def _completed(user_id: str, include_demo: bool = True) -> List[Dict[str, Any]]:
    rows = [r for r in db.list_user_sessions(user_id) if r["status"] == "completed"]
    if not include_demo:
        rows = [r for r in rows if not r["is_demo"]]
    for r in rows:
        r["report"] = json.loads(r["report_json"]) if r.get("report_json") else {}
    return rows


def history(user_id: str) -> List[Dict[str, Any]]:
    out = []
    for r in reversed(db.list_user_sessions(user_id)):
        rep = json.loads(r["report_json"]) if r.get("report_json") else {}
        summ = rep.get("summary") or {}
        dims = rep.get("dimension_averages") or {}
        scored = {k: v for k, v in dims.items() if v is not None}
        out.append({
            "session_id": r["session_id"], "date": r["started_at"], "role": r["role"], "level": r["level"],
            "mode": r["mode"], "quick": bool(r["quick"]), "status": r["status"], "overall": r["overall_score"],
            "readiness": rep.get("readiness"), "resume_filename": r["resume_filename"],
            "jd_filename": r["jd_filename"], "jd_title": r["jd_title"], "duration_sec": r["duration_sec"],
            "top_strength": (summ.get("strengths") or [""])[0] if summ else "",
            "top_weakness": (summ.get("weaknesses") or [""])[0] if summ else "",
            "best_dimension": DIM_LABELS.get(max(scored, key=scored.get)) if scored else "",
            "weakest_dimension": DIM_LABELS.get(min(scored, key=scored.get)) if scored else "",
            "headline": summ.get("headline", ""), "hiring_signal": summ.get("hiring_signal", ""),
            "targeted": bool(r["targeted"]), "is_demo": bool(r["is_demo"]),
        })
    return out


def overview(user_id: str) -> Dict[str, Any]:
    all_rows = db.list_user_sessions(user_id)
    done = _completed(user_id)
    scores = [r["overall_score"] for r in done if r["overall_score"] is not None]
    real = [r["overall_score"] for r in done if r["level"] == "real"]
    return {
        "sessions_completed": len(done), "sessions_total": len(all_rows),
        "abandoned": sum(1 for r in all_rows if r["status"] == "abandoned"),
        "practice_minutes": round(sum((r["duration_sec"] or 0) for r in all_rows) / 60, 1),
        "streak_days": streak_days([r["started_at"] for r in all_rows]),
        "latest_score": scores[-1] if scores else None, "best_score": max(scores) if scores else None,
        "first_score": scores[0] if scores else None,
        "change_points": round(scores[-1] - scores[0], 1) if len(scores) >= 2 else None,
        "change_pct": overall_growth(scores),
        "readiness": readiness(real),
        "based_on": len(scores),
        "has_demo": any(r["is_demo"] for r in all_rows),
    }


def growth(user_id: str) -> Dict[str, Any]:
    done = _completed(user_id)
    scored = [r for r in done if r["overall_score"] is not None]
    trend = [{"session_id": r["session_id"], "date": r["started_at"], "level": r["level"],
              "score": r["overall_score"]} for r in scored]
    ma = moving_average([r["overall_score"] for r in scored])
    for t, m in zip(trend, ma):
        t["moving_avg"] = m
    dims_series = {d: [(r["report"].get("dimension_averages") or {}).get(d) for r in scored]
                   for d in DIMENSIONS + ["delivery"]}
    first_dims = (scored[0]["report"].get("dimension_averages") or {}) if scored else {}
    last_dims = (scored[-1]["report"].get("dimension_averages") or {}) if scored else {}
    delivery_series = [{"date": r["started_at"], "filler_rate": (r["report"].get("delivery") or {}).get("filler_rate"),
                        "wpm": (r["report"].get("delivery") or {}).get("avg_wpm"),
                        "long_pauses": (r["report"].get("delivery") or {}).get("long_pauses"),
                        "confidence": (r["report"].get("delivery") or {}).get("confidence")} for r in scored]
    topics = db.q("SELECT topic, avg_score, times_asked, last_asked_at FROM user_topic_stats WHERE user_id=? "
                  "ORDER BY avg_score ASC", (user_id,))
    wpms = [d["wpm"] for d in delivery_series if d["wpm"]]
    fr = [d["filler_rate"] for d in delivery_series if d["filler_rate"] is not None]
    return {
        "trend": trend, "dimension_series": dims_series, "dimension_labels": DIM_LABELS,
        "radar": {"first": first_dims, "latest": last_dims, "show": len(scored) >= 2},
        "dimension_delta": dimension_delta(first_dims, last_dims) if len(scored) >= 2 else {},
        "level_fair_growth": level_fair_growth(scored), "delivery": delivery_series,
        "filler_rate_change": round(fr[-1] - fr[0], 2) if len(fr) >= 2 else None,
        "pace_stability": pace_stability(wpms),
        "topics": [{**t, "avg_score_100": round(t["avg_score"] / 5 * 100)} for t in topics],
        "note": None if len(scored) >= 2 else "Trends appear after your second completed session.",
    }


def recommendations(user_id: str) -> Dict[str, Any]:
    done = _completed(user_id)
    rec = level_recommendation(done)
    topics = db.q("SELECT topic, avg_score, times_asked FROM user_topic_stats WHERE user_id=? AND avg_score < 3.4 "
                  "ORDER BY avg_score ASC LIMIT 4", (user_id,))
    last = done[-1]["report"] if done else {}
    weak_dims = last.get("weakest_dimensions") or []
    track = "general"
    if done:
        track = (json.loads(db.get_session_row(done[-1]["session_id"])["plan_json"] or "{}")
                 .get("stats", {}).get("track", "general"))
    focus_topics = [t["topic"] for t in topics]
    return {
        "level": rec, "focus_dimensions": [{"dimension": d, "label": DIM_LABELS.get(d, d),
                                            "score": (last.get("dimension_averages") or {}).get(d)} for d in weak_dims],
        "focus_topics": topics, "revision_notes": kb.revision_notes(focus_topics[:3], track) if focus_topics else [],
        "last_improvements": (last.get("summary") or {}).get("areas_to_improve", []),
        "action_plan": (last.get("summary") or {}).get("action_plan", []),
    }


def compare(user_id: str, a: str, b: str) -> Dict[str, Any]:
    out = []
    for sid in (a, b):
        r = db.get_session_row(sid, user_id)
        if r is None:
            raise PermissionError("session not found for this user")
        rep = json.loads(r["report_json"]) if r.get("report_json") else {}
        out.append({"session_id": sid, "date": r["started_at"], "level": r["level"], "role": r["role"],
                    "overall": rep.get("overall_100"), "dimensions": rep.get("dimension_averages"),
                    "delivery": rep.get("delivery"), "readiness": rep.get("readiness")})
    return {"a": out[0], "b": out[1], "labels": DIM_LABELS}


def personalization(user_id: str, targeted: bool = False) -> Dict[str, Any]:
    """What the planner receives: weak topics (weighted more when 'targeted'), past questions, past feedback."""
    weak = db.q("SELECT topic FROM user_topic_stats WHERE user_id=? AND avg_score < 3.4 ORDER BY avg_score ASC "
                "LIMIT ?", (user_id, 4 if targeted else 2))
    done = _completed(user_id)
    last_impr = (done[-1]["report"].get("summary") or {}).get("areas_to_improve", []) if done else []
    return {"weak_topics": [w["topic"] for w in weak], "previous_questions": db.previously_asked(user_id),
            "last_improvements": last_impr, "targeted": targeted}
