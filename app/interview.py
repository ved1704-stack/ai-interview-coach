"""Orchestrates one interview:
start -> (answer -> gate -> analyze -> decide -> follow-up | next question)* -> finished -> report.

Latency design (the candidate should never wait on anything that is not needed for the next sentence):
  * the small model handles the live turn (analysis + follow-up); planned questions are pre-written, so moving on
    needs no generation at all
  * scoring of a finished question runs in a background thread with the large model
  * TTS for the next planned question is pre-generated while the candidate is still answering
  * every stage is timed and written to latency_log"""
import contextvars
import json
import logging
import random
import re
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Dict, List, Optional

from app import dashboard, db, delivery
from app.analyzer import (VERDICT_RANK, VERDICT_SCORE, analyze_answer, build_evaluation, classify, decide_next,
                          generate_followup, verdicts_by_index)
from app.config import settings
from app.guardrails import answer_gate, regex_hits, sanitize_text
from app.interview_schemas import Analysis, AnswerResponse, StartRequest, StartResponse
from app.levels import ACKS, get_level_cfg, public_levels
from app.llm import usage_scope
from app.planner import generate_plan
from app.rag.session_docs import SessionRAG
from app.report import build_report
from app.schemas import JDData, ResumeData
from app.scorer import score_exchange
from app.session_store import SessionState, get_session, new_session_id, save

log = logging.getLogger("interview")
DEPTH_COVERAGE = {"basic": 0.5, "adequate": 0.75, "deep": 1.0}

_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="bg")
_pending: Dict[str, List[Future]] = {}
_srag: Dict[str, SessionRAG] = {}
_plock = threading.Lock()


class SessionNotFound(Exception):
    pass


def _bg(fn, *args, **kwargs) -> Future:
    ctx = contextvars.copy_context()                    # keep the LLM usage scope inside the worker thread
    return _pool.submit(ctx.run, fn, *args, **kwargs)


def _srag_for(s: SessionState) -> Optional[SessionRAG]:
    if s.session_id not in _srag:
        row = db.get_session_row(s.session_id)
        try:
            resume = ResumeData.model_validate_json(row["resume_json"])
            jd = JDData.model_validate_json(row["jd_json"]) if row.get("jd_json") else None
            _srag[s.session_id] = SessionRAG(resume, jd)
        except Exception as e:
            log.warning("could not rebuild session RAG: %s", e)
            return None
    return _srag.get(s.session_id)


def _turn(s: SessionState, speaker: str, kind: str, text: str) -> None:
    db.add_turn(s.session_id, s.index + 1, speaker, kind, text)
    if kind != "closing":
        s.exchange.append({"speaker": speaker, "text": text})


# ------------------------------------------------------------------------------------------------ start
def start_interview(req: StartRequest, user_id: str, raw_resume_text: str = "") -> StartResponse:
    t0 = time.perf_counter()
    cfg = get_level_cfg(req.level, req.quick)
    sid = new_session_id()
    with usage_scope(sid, "plan"):
        history = dashboard.personalization(user_id, targeted=req.targeted)
        srag = SessionRAG(req.resume, req.jd, raw_resume_text)
        plan = generate_plan(req.resume, req.jd, req.level, req.quick, req.role, srag=srag, history=history)
    title = (req.jd.job_title if req.jd and req.jd.job_title else req.role or req.resume.inferred_role) or ""
    _srag[sid] = srag

    terms = list(dict.fromkeys(req.resume.skills + [t for p in req.resume.projects for t in p.tech]
                               + ((req.jd.required_skills + req.jd.tools_and_technologies) if req.jd else [])))[:60]
    s = SessionState(session_id=sid, user_id=user_id, level=req.level, quick=req.quick, mode=req.mode,
                     questions=plan.questions, role_title=title, candidate_name=req.resume.name,
                     resume_terms=terms)
    db.create_session({
        "session_id": sid, "user_id": user_id, "role": title, "level": req.level, "quick": int(req.quick),
        "mode": req.mode, "started_at": time.time(), "status": "active",
        "resume_filename": req.resume_filename or "resume.pdf",
        "resume_version": str(abs(hash(req.resume.model_dump_json())) % 10 ** 10),
        "resume_json": req.resume.model_dump_json(), "jd_filename": req.jd_filename,
        "jd_title": req.jd.job_title if req.jd else "", "jd_json": req.jd.model_dump_json() if req.jd else None,
        "plan_json": json.dumps({"stats": plan.stats, "alignment": plan.alignment}),
        "targeted": int(req.targeted), "is_demo": 0,
    })
    db.save_questions(sid, [q.model_dump() for q in plan.questions])

    q = s.current
    role_line = f"We're interviewing you for the {title} role. " if title else ""
    first = {"beginner": "Let's start with an easy one. ", "medium": "Let's get started. ", "real": "First question. "}
    message = cfg["greeting"] + role_line + first[req.level] + q.question
    _turn(s, "interviewer", "question", q.question)
    save(s)
    nxt = [s.questions[1].question] if len(s.questions) > 1 else []
    return StartResponse(
        session_id=sid, level=req.level, total_questions=len(s.questions), question_number=1, round=q.round,
        message=message, persona=cfg["persona"], policy=public_levels()[req.level] | {"silence_ms": cfg["silence_ms"],
                                                                                         "speech_rate": cfg["speech_rate"]},
        plan_stats=plan.stats, alignment=plan.alignment, setup_seconds=round(time.perf_counter() - t0, 3),
        next_prefetch=nxt)


# ------------------------------------------------------------------------------------------------ helpers
def _update_state(s: SessionState, a: Analysis) -> float:
    expected = s.current.expected_key_points
    for idx, v in verdicts_by_index(a, expected).items():
        old = s.point_status.get(idx, "missing")
        if VERDICT_SCORE[v] > VERDICT_SCORE[old]:
            s.new_points_last_turn += 1
        if VERDICT_RANK[v] > VERDICT_RANK[old]:
            s.point_status[idx] = v
    if expected:
        return sum(VERDICT_SCORE[s.point_status.get(i, "missing")] for i in range(len(expected))) / len(expected)
    return DEPTH_COVERAGE[a.depth]


def _ack(s: SessionState, classification: str) -> str:
    bucket = {"strong": "strong", "partial": "ok"}.get(classification, "weak")
    return random.choice(ACKS[s.cfg["acknowledge"]][bucket]) + " "


def _schedule_scoring(s: SessionState) -> None:
    """Score the question that just ended in the background (never blocks the turn)."""
    if not any(t["speaker"] == "candidate" for t in s.exchange):
        return
    q = s.current.model_copy()
    exchange = list(s.exchange)
    merged = delivery.merge(s.delivery_q) if s.delivery_q else {}
    coverage = s.last_coverage
    cfg = s.cfg
    role, name, sid = s.role_title, s.candidate_name, s.session_id

    def job():
        with usage_scope(sid, "score"):
            rep = score_exchange(q, exchange, cfg, role=role, delivery=merged, candidate_name=name, coverage=coverage)
        db.save_question_report(sid, q.id, rep)
        if merged:
            db.save_delivery(sid, q.id, merged)
        if rep.get("evidence_nulled"):
            db.log_guardrail(sid, "evidence_missing_nulled", {"q": q.id, "n": rep["evidence_nulled"]})
        if rep.get("injection_flagged"):
            db.log_guardrail(sid, "answer_injection_capped", {"q": q.id})
        return rep

    with _plock:
        _pending.setdefault(s.session_id, []).append(_bg(job))


def _finalize(session_id: str) -> None:
    """Wait for background scoring, then build and store the report."""
    for f in list(_pending.get(session_id, [])):
        try:
            f.result(timeout=120)
        except Exception as e:
            log.error("scoring job failed: %s", e)
    try:
        with usage_scope(session_id, "report"):
            report = build_report(session_id)
        db.update_session(session_id, report_json=json.dumps(report, default=str), status="completed",
                          overall_score=report.get("overall_100"))
    except Exception as e:
        log.exception("report failed: %s", e)
        db.update_session(session_id, status="report_failed")
    finally:
        _pending.pop(session_id, None)
        _srag.pop(session_id, None)


def _finish(s: SessionState, debug: Dict[str, Any], prefix: str = "") -> AnswerResponse:
    s.finished = True
    closing = {"beginner": "That's all the questions I have. You did well to get through it! I'm preparing your "
                           "feedback now.",
               "medium": "That's the end of our interview. Thank you for your time. Your feedback report is being "
                         "prepared.",
               "real": "We're out of time. Thank you. I'll have your evaluation ready in a moment."}[s.level]
    msg = prefix + closing
    db.add_turn(s.session_id, s.index + 1, "interviewer", "closing", msg)
    _schedule_scoring(s)
    row = db.get_session_row(s.session_id)
    db.update_session(s.session_id, status="scoring", ended_at=time.time(),
                      duration_sec=round(time.time() - row["started_at"], 1))
    save(s)
    _bg(_finalize, s.session_id)
    total = len(s.questions)
    return AnswerResponse(type="finished", message=msg, question_number=total, total_questions=total,
                          round=s.current.round, debug=debug)


def _advance(s: SessionState, debug: Dict[str, Any], prefix: str = "") -> AnswerResponse:
    _schedule_scoring(s)
    prev_round = s.current.round
    if s.index + 1 >= len(s.questions):
        return _finish(s, debug, prefix)
    s.index += 1
    s.reset_topic()
    q = s.current
    bridge = ""
    if q.round != prev_round:
        bridge = {"behavioral": "Let's switch to a behavioral question. ",
                  "scenario": "Now a scenario. ", "technical": "Let's get a bit more technical. ",
                  "gap": "I want to look at something from the job description. ",
                  "claim": "Let's dig into your resume. ", "resume": "Let's talk about your experience. ",
                  "project": "Let's talk about one of your projects. ", "closing": "To wrap up. ",
                  "fundamentals": "Let's cover some fundamentals. "}.get(q.round, "")
    msg = prefix + bridge + q.question
    _turn(s, "interviewer", "question", q.question)
    total = len(s.questions)
    nxt = [s.questions[s.index + 1].question] if s.index + 1 < total else []
    save(s)
    return AnswerResponse(type="next_question", message=msg, question_number=s.index + 1, total_questions=total,
                          round=q.round, debug=debug, next_prefetch=nxt)


# ------------------------------------------------------------------------------------------------ answer
def submit_answer(session_id: str, text: str, user_id: str, stt: Optional[Dict[str, Any]] = None,
                  duration_sec: Optional[float] = None, timed_out: bool = False) -> AnswerResponse:
    s = get_session(session_id, user_id)
    if s is None:
        raise SessionNotFound(session_id)
    total = len(s.questions)
    if s.finished:
        return AnswerResponse(type="finished", message="The interview is already finished.",
                              question_number=total, total_questions=total, round=s.current.round)

    with usage_scope(session_id, "turn"):
        return _submit(s, text, stt or {}, duration_sec, timed_out)


def _submit(s: SessionState, text: str, stt: Dict[str, Any], duration_sec: Optional[float],
            timed_out: bool) -> AnswerResponse:
    t0 = time.perf_counter()
    total = len(s.questions)
    cfg = s.cfg
    s.turn_no += 1
    injected = regex_hits(text)
    clean, _ = sanitize_text(text, settings.max_answer_chars)
    if injected:
        db.log_guardrail(s.session_id, "answer_injection_neutralized", {"q": s.index + 1, "hits": injected[:3]})
    q = s.current
    debug: Dict[str, Any] = {"timings": {}, "stt": {k: stt.get(k) for k in ("confidence", "low_confidence",
                                                                          "corrections", "t_stt")}}

    def reply(kind: str, message: str, path: str, t_an: float = 0.0, t_llm: float = 0.0, **extra) -> AnswerResponse:
        _turn(s, "interviewer", kind, message)
        t_total = round(time.perf_counter() - t0, 3)
        debug["timings"].update({"analyze_s": round(t_an, 3), "generate_s": round(t_llm, 3), "total_s": t_total})
        db.log_latency(s.session_id, s.turn_no, path, t_stt=stt.get("t_stt"), t_analyze=t_an, t_llm=t_llm,
                       t_total=t_total + (stt.get("t_stt") or 0))
        save(s)
        return AnswerResponse(type=kind, message=message, question_number=s.index + 1, total_questions=total,
                              round=q.round, debug=debug, **extra)

    # ---------------- cheap gate before any LLM call (edge cases from the build plan) ----------------
    gate = answer_gate(clean, q.question)
    if gate == "empty":
        s.stt_failures += 1
        db.log_guardrail(s.session_id, "empty_or_low_confidence_answer", {"q": s.index + 1, "n": s.stt_failures})
        if timed_out or s.stt_failures > 2:
            resp = _advance(s, debug, "Let's move on. ")
            resp.switch_to_text = s.stt_failures >= 2
            return resp
        return reply("repeat", "Sorry, I didn't catch that. Could you say that again?", "repeat",
                     switch_to_text=s.stt_failures >= 2)
    s.stt_failures = 0

    # record the answer + delivery metrics
    _turn(s, "candidate", "answer", clean)
    db.add_answer(s.session_id, s.index + 1, clean, stt.get("confidence"), duration_sec or stt.get("duration"),
                  "voice" if stt else "text")
    if stt:                                                    # delivery is only measured on spoken answers
        s.delivery_q.append(delivery.compute(clean, stt.get("words"), duration_sec or stt.get("duration")))

    if gate == "repeat_request":
        s.exchange.pop()                                       # not a real answer
        return reply("repeat", "Sure. " + q.question, "repeat")
    if gate == "inappropriate":
        s.total_redirects += 1
        db.log_guardrail(s.session_id, "inappropriate_input", {"q": s.index + 1})
        if s.total_redirects > 2:
            return _advance(s, debug, "Let's keep this professional and move on. ")
        return reply("redirect", "Let's keep this professional. " + "Could you answer the question I asked?", "redirect")
    if gate == "one_word" and not s.elaborate_asked and not timed_out:
        s.elaborate_asked = True
        return reply("followup", {"beginner": "Could you say a bit more about that?",
                                  "medium": "Can you expand on that a little?",
                                  "real": "That's too short. Explain your reasoning."}[s.level], "followup")
    if gate == "dont_know":
        if cfg["allow_hints"] and not s.hint_given:
            s.hint_given = True
            ta = time.perf_counter()
            ev = build_evaluation(q, Analysis(said_dont_know=True), s.point_status, 0.0, "weak_incomplete")
            msg, t_gen = generate_followup("hint", q, clean, ev, cfg, s.asked_followups)
            s.asked_followups.append(msg)
            return reply("hint", "That's okay. " + msg, "hint", 0.0, time.perf_counter() - ta)
        return _advance(s, debug, {"beginner": "No problem. ", "medium": "Okay, let's move on. ",
                                   "real": "Noted. "}[s.level])

    # ---------------- LLM analysis (small model) ----------------
    s.new_points_last_turn = 0
    analysis, t_an = analyze_answer(q, clean)
    coverage = _update_state(s, analysis)
    s.last_coverage = coverage
    classification = classify(analysis, coverage)
    action = "next_topic" if timed_out else decide_next(analysis, s, cfg, coverage)
    if action == "redirect":
        s.total_redirects += 1
        if s.total_redirects > 2:
            action = "next_topic"
    evaluation = build_evaluation(q, analysis, s.point_status, coverage, classification)
    debug.update({"action": action, "classification": classification, "coverage": round(coverage, 2),
                  "depth": analysis.depth, "incorrect_statements": analysis.incorrect_statements,
                  "vague_claims": analysis.vague_claims})

    if action == "ask_repeat":
        s.repeats_used += 1
        s.exchange.pop()
        return reply("repeat", "Sorry, I didn't quite follow. Could you rephrase that?", "repeat", t_an)
    if action == "next_topic":
        prefix = "Time's up on that one. " if timed_out else _ack(s, classification)
        resp = _advance(s, debug, prefix)
        t_total = round(time.perf_counter() - t0, 3)
        debug["timings"].update({"analyze_s": round(t_an, 3), "total_s": t_total})
        db.log_latency(s.session_id, s.turn_no, "next", t_stt=stt.get("t_stt"), t_analyze=t_an, t_llm=0.0,
                       t_total=t_total + (stt.get("t_stt") or 0))
        return resp

    kind = "hint" if action == "hint" else "redirect" if action == "redirect" else action.split(":", 1)[1]
    evidence = ""
    if kind in ("challenge_claim", "ask_specifics", "push_back") and q.source.startswith("resume:"):
        srag = _srag_for(s)
        if srag:
            ev = srag.resume_evidence(q.question + " " + clean[:300], k=1, structured_only=True)
            evidence = ev[0]["text"] if ev else ""
    msg, t_gen = generate_followup(kind, q, clean, evaluation, cfg, s.asked_followups, evidence)
    if action == "hint":
        s.hint_given = True
        s.followups_used += 1
    elif action == "redirect":
        s.redirected = True
    else:
        s.followups_used += 1
    s.asked_followups.append(msg)
    out_kind = "hint" if action == "hint" else "redirect" if action == "redirect" else "followup"
    return reply(out_kind, msg, out_kind if out_kind != "followup" else "followup", t_an, t_gen)


def end_early(session_id: str, user_id: str) -> Dict[str, Any]:
    s = get_session(session_id, user_id)
    if s is None:
        raise SessionNotFound(session_id)
    if s.finished:
        return {"status": "already_finished"}
    answered = db.q1("SELECT COUNT(*) n FROM answers WHERE session_id=?", (session_id,))["n"]
    if answered == 0:
        s.finished = True
        save(s)
        db.update_session(session_id, status="abandoned", ended_at=time.time())
        return {"status": "abandoned"}
    with usage_scope(session_id, "turn"):
        _finish(s, {}, "Let's stop here. ")
    return {"status": "scoring"}


def log_client_latency(session_id: str, user_id: str, turn_no: int, t_total: float,
                       t_tts_first_audio: Optional[float]) -> None:
    if get_session(session_id, user_id) is None:
        raise SessionNotFound(session_id)
    db.log_latency(session_id, turn_no, "client", t_tts=t_tts_first_audio, t_total=t_total)
