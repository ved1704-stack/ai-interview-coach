"""FastAPI backend + web UI.

Run from the project root:   venv\\Scripts\\python -m uvicorn app.main:app --port 8000
Open:  http://127.0.0.1:8000        API docs: http://127.0.0.1:8000/docs"""
import json
import logging
import secrets
import os
import threading
import time
from typing import Dict, Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import auth, dashboard, db, voice
from app.config import ROOT, settings
from app.guardrails import injection_check, rate_limited
from app.interview import SessionNotFound, end_early, log_client_latency, start_interview, submit_answer
from app.interview_schemas import AnswerRequest, AnswerResponse, StartRequest, StartResponse
from app.levels import public_levels
from app.llm import LLMError, usage_scope
from app.resume_parser import extract_text_from_docx, extract_text_from_pdf, parse_jd, parse_resume
from app.schemas import JDParseResponse, JDRequest, ResumeParseResponse
from app.session_store import get_session

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("api")

app = FastAPI(title="AI Interview Coach API", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
WEB_DIR = ROOT / "ui" / "web"

# Raw resume text stays in memory only for the session's RAG (privacy: the PDF itself is never stored).
_RESUME_TEXT: Dict[str, tuple] = {}
# "Review transcript before sending" mode: the STT result waits here until the candidate confirms/edits it.
_PENDING_STT: Dict[str, dict] = {}


@app.on_event("startup")
def _startup():
    db.init_db()

    def warm():                                    # load embeddings + KB index without blocking startup
        try:
            from app.rag import kb
            kb.get_index()
        except Exception as e:
            log.error("KB warm-up failed: %s", e)
    if os.getenv("SKIP_WARMUP") != "1":            # tests skip loading the embedding model
        threading.Thread(target=warm, daemon=True).start()


@app.middleware("http")
async def timing_middleware(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    elapsed = time.perf_counter() - start
    response.headers["X-Process-Time"] = f"{elapsed:.3f}"
    if request.url.path.startswith("/api"):
        log.info("%s %s -> %d in %.3fs", request.method, request.url.path, response.status_code, elapsed)
    return response


def _err(status: int, code: str, message: str, **extra):
    raise HTTPException(status, detail={"code": code, "message": message, **extra})


# ------------------------------------------------------------------------------------------------ meta
@app.get("/health")
def health():
    return {"status": "ok", "llm_key_configured": bool(settings.groq_api_key), "tts_available": voice.tts_available()}


@app.get("/api/levels")
def levels():
    return public_levels()


# ------------------------------------------------------------------------------------------------ auth
class Credentials(BaseModel):
    username: str
    passcode: str
    display_name: str = ""


@app.post("/api/auth/register")
def register(c: Credentials):
    return {"token": auth.register(c.username, c.passcode, c.display_name)}


@app.post("/api/auth/login")
def login(c: Credentials):
    return {"token": auth.login(c.username, c.passcode)}


@app.post("/api/auth/guest")
def guest():
    return {"token": auth.guest()}


@app.get("/api/auth/me")
def me(uid: str = Depends(auth.current_user)):
    return db.get_user(uid)


@app.post("/api/auth/logout")
def logout(uid: str = Depends(auth.current_user)):
    u = db.get_user(uid)
    if u and u["is_guest"]:
        db.delete_user_data(uid, delete_account=True)       # guest mode keeps nothing
    return {"ok": True}


@app.delete("/api/me/data")
def delete_my_data(uid: str = Depends(auth.current_user)):
    n = db.delete_user_data(uid)
    return {"deleted_sessions": n}


# ------------------------------------------------------------------------------------------------ uploads
def _read_upload(file: UploadFile) -> bytes:
    content = file.file.read()
    if len(content) > settings.max_pdf_mb * 1024 * 1024:
        _err(413, "too_large", f"Max size is {settings.max_pdf_mb} MB.")
    return content


@app.post("/api/resume/parse")
def resume_parse(file: UploadFile = File(...), uid: str = Depends(auth.current_user)):
    name = (file.filename or "").lower()
    content = _read_upload(file)
    try:
        if name.endswith(".pdf"):
            text = extract_text_from_pdf(content)
        elif name.endswith(".docx"):
            text = extract_text_from_docx(content)
        else:
            _err(400, "bad_type", "Please upload your resume as a PDF (or DOCX).")
    except HTTPException:
        raise
    except Exception:
        _err(422, "unreadable", "Could not read this file. Please fill in your details manually.",
             fallback="manual_entry")
    if len(text) < settings.min_resume_chars:
        _err(422, "no_text", "Very little text found (scanned image PDF?). Please fill in your details manually.",
             fallback="manual_entry")
    inj = injection_check(text)
    if inj["flagged"]:
        db.log_guardrail(None, "resume_injection_detected", inj)
    try:
        with usage_scope(None, "parse_resume"):
            data, flags, secs = parse_resume(text)
    except LLMError as e:
        log.error("resume parse failed: %s", e)
        _err(503, "llm_failed", "Parsing failed. Please fill in your details manually.", fallback="manual_entry")
    token = secrets.token_urlsafe(12)
    _RESUME_TEXT[token] = (text, time.time())
    for k in [k for k, (_, t) in _RESUME_TEXT.items() if time.time() - t > 6 * 3600]:
        _RESUME_TEXT.pop(k, None)
    return {"data": data.model_dump(), "injection_flags": flags, "injection": inj, "parse_seconds": round(secs, 2),
            "resume_token": token, "filename": file.filename, "text_chars": len(text)}


def _jd_from_text(text: str) -> dict:
    if len(text.strip()) < settings.min_jd_chars:
        _err(422, "jd_too_short", "That looks too short for a job description.", fallback="role_dropdown")
    inj = injection_check(text)
    if inj["flagged"]:
        db.log_guardrail(None, "jd_injection_detected", inj)
    try:
        with usage_scope(None, "parse_jd"):
            data, flags, secs = parse_jd(text)
    except LLMError:
        _err(503, "llm_failed", "Could not parse the job description. Please pick a role instead.",
             fallback="role_dropdown")
    if not data.is_job_description:
        _err(422, "not_a_jd", "This doesn't look like a job description. Pick a role instead.", fallback="role_dropdown")
    return {"data": data.model_dump(), "injection_flags": flags, "injection": inj, "parse_seconds": round(secs, 2)}


@app.post("/api/jd/parse")
def jd_parse(req: JDRequest, uid: str = Depends(auth.current_user)):
    return _jd_from_text(req.text)


@app.post("/api/jd/parse-file")
def jd_parse_file(file: UploadFile = File(...), uid: str = Depends(auth.current_user)):
    name = (file.filename or "").lower()
    content = _read_upload(file)
    try:
        if name.endswith(".pdf"):
            text = extract_text_from_pdf(content)
        elif name.endswith(".docx"):
            text = extract_text_from_docx(content)
        elif name.endswith(".txt"):
            text = content.decode("utf-8", errors="ignore")
        else:
            _err(400, "bad_type", "Upload the job description as PDF, DOCX or TXT.")
    except HTTPException:
        raise
    except Exception:
        _err(422, "unreadable", "Could not read this file. Paste the text instead.", fallback="role_dropdown")
    out = _jd_from_text(text)
    out["filename"] = file.filename
    return out


# ------------------------------------------------------------------------------------------------ interview
@app.post("/api/interview/start", response_model=StartResponse)
def start(req: StartRequest, uid: str = Depends(auth.current_user)):
    if rate_limited(uid):
        _err(429, "rate_limited", "You've started a lot of interviews this hour. Take a short break and try again.")
    raw = _RESUME_TEXT.get(req.resume_token, ("", 0))[0]
    resp = start_interview(req, uid, raw)
    return resp


@app.post("/api/interview/answer", response_model=AnswerResponse)
def answer(req: AnswerRequest, uid: str = Depends(auth.current_user)):
    stt = _PENDING_STT.pop(req.session_id, None) if req.from_voice else None
    try:
        return submit_answer(req.session_id, req.answer, uid, stt=stt, duration_sec=req.duration_sec,
                             timed_out=req.timed_out)
    except SessionNotFound:
        _err(404, "session_not_found", "Unknown or expired session.")


@app.post("/api/interview/transcribe")
def transcribe_only(session_id: str = Form(...), audio: UploadFile = File(...), uid: str = Depends(auth.current_user)):
    """Review mode: transcribe, show the (editable) transcript, then the client sends it to /answer."""
    s = get_session(session_id, uid)
    if s is None:
        _err(404, "session_not_found", "Unknown or expired session.")
    try:
        with usage_scope(session_id, "stt"):
            stt = voice.transcribe(audio.file.read(), audio.filename or "answer.webm", s.resume_terms)
    except Exception as e:
        db.log_guardrail(session_id, "stt_unavailable", str(e)[:200])
        return {"ok": False, "switch_to_text": True, "message": "Speech recognition is unavailable. Please type."}
    _PENDING_STT[session_id] = stt
    return {"ok": True, "text": stt["text"], "low_confidence": stt["low_confidence"],
            "corrections": stt["corrections"], "t_stt": stt["t_stt"]}


@app.post("/api/interview/answer-audio", response_model=AnswerResponse)
def answer_audio(session_id: str = Form(...), audio: UploadFile = File(...), duration_sec: float = Form(0.0),
                 timed_out: bool = Form(False), uid: str = Depends(auth.current_user)):
    s = get_session(session_id, uid)
    if s is None:
        _err(404, "session_not_found", "Unknown or expired session.")
    data = audio.file.read()
    try:
        with usage_scope(session_id, "stt"):
            stt = voice.transcribe(data, audio.filename or "answer.webm", s.resume_terms)
    except Exception as e:                                  # STT API down -> automatic text-mode fallback
        log.error("STT failed: %s", e)
        db.log_guardrail(session_id, "stt_unavailable", str(e)[:200])
        return AnswerResponse(type="repeat", message="I'm having trouble hearing you. Let's switch to typing for now.",
                              question_number=s.index + 1, total_questions=len(s.questions), round=s.current.round,
                              switch_to_text=True)
    finally:
        del data                                            # privacy: audio is never written to disk
    text = stt["text"] if not stt["low_confidence"] else ""
    if stt["low_confidence"] and stt["text"]:
        db.log_guardrail(session_id, "stt_low_confidence", {"conf": stt["confidence"], "text": stt["text"][:80]})
    try:
        resp = submit_answer(session_id, text, uid, stt=stt, duration_sec=duration_sec or stt.get("duration"),
                             timed_out=timed_out)
    except SessionNotFound:
        _err(404, "session_not_found", "Unknown or expired session.")
    resp.transcript = stt["text"]
    resp.stt = {k: stt[k] for k in ("confidence", "low_confidence", "corrections", "t_stt", "duration")}
    return resp


@app.post("/api/interview/{session_id}/end")
def end(session_id: str, uid: str = Depends(auth.current_user)):
    try:
        return end_early(session_id, uid)
    except SessionNotFound:
        _err(404, "session_not_found", "Unknown or expired session.")


class ClientLatency(BaseModel):
    session_id: str
    turn_no: int
    t_total: float
    t_tts_first_audio: Optional[float] = None


@app.post("/api/interview/latency")
def client_latency(m: ClientLatency, uid: str = Depends(auth.current_user)):
    try:
        log_client_latency(m.session_id, uid, m.turn_no, m.t_total, m.t_tts_first_audio)
    except SessionNotFound:
        _err(404, "session_not_found", "Unknown session.")
    return {"ok": True}


@app.get("/api/interview/{session_id}/state")
def state(session_id: str, uid: str = Depends(auth.current_user)):
    """Resume an interview after a refresh or a server restart."""
    s = get_session(session_id, uid)
    if s is None:
        _err(404, "session_not_found", "Unknown session.")
    cfg = s.cfg
    return {"session_id": s.session_id, "finished": s.finished, "level": s.level, "mode": s.mode,
            "question_number": s.index + 1, "total_questions": len(s.questions), "round": s.current.round,
            "current_question": s.current.question, "persona": cfg["persona"],
            "policy": public_levels()[s.level] | {"silence_ms": cfg["silence_ms"], "speech_rate": cfg["speech_rate"]},
            "transcript": db.get_turns(s.session_id)}


class TTSRequest(BaseModel):
    text: str
    rate: str = "+0%"


@app.post("/api/tts")
async def tts(req: TTSRequest):
    t0 = time.perf_counter()
    audio = await voice.synthesize(req.text[:600], req.rate)
    if audio is None:
        return Response(status_code=204, headers={"X-TTS": "browser-fallback"})
    return Response(content=audio, media_type="audio/mpeg",
                    headers={"X-TTS-Seconds": f"{time.perf_counter() - t0:.3f}", "Cache-Control": "max-age=86400"})


class PrewarmRequest(BaseModel):
    texts: list
    rate: str = "+0%"


@app.post("/api/tts/prewarm")
async def tts_prewarm(req: PrewarmRequest):
    import asyncio
    asyncio.create_task(voice.prewarm([str(t)[:600] for t in req.texts[:3]], req.rate))
    return {"ok": True}


# ------------------------------------------------------------------------------------------------ reports
@app.get("/api/sessions/{session_id}/report")
def report(session_id: str, uid: str = Depends(auth.current_user)):
    row = db.get_session_row(session_id, uid)
    if row is None:
        _err(404, "session_not_found", "Unknown session.")
    if row["status"] == "completed" and row["report_json"]:
        rep = json.loads(row["report_json"])
        rep["transcript"] = db.get_turns(session_id)
        rep["resume"] = json.loads(row["resume_json"]) if row["resume_json"] else None
        rep["jd"] = json.loads(row["jd_json"]) if row["jd_json"] else None
        return {"status": "ready", "report": rep}
    done = db.q1("SELECT COUNT(*) n FROM question_reports WHERE session_id=?", (session_id,))["n"]
    total = db.q1("SELECT COUNT(DISTINCT q_no) n FROM answers WHERE session_id=?", (session_id,))["n"]
    return {"status": row["status"], "progress": {"scored": done, "answered": total}}


@app.get("/api/sessions/{session_id}/report.md", response_class=PlainTextResponse)
def report_md(session_id: str, uid: str = Depends(auth.current_user)):
    row = db.get_session_row(session_id, uid)
    if row is None or not row["report_json"]:
        _err(404, "not_ready", "Report not ready.")
    r = json.loads(row["report_json"])
    s = r.get("summary", {})
    lines = [f"# Interview report: {r['role'] or 'Interview'} ({r['level_label']})", "",
             f"**Overall: {r['overall_100']}/100** - {r['readiness']} - {s.get('hiring_signal', '')}", "",
             s.get("headline", ""), "", "## Why this score", s.get("score_reasoning", ""), "", "## Dimensions"]
    for d, v in r["dimension_averages"].items():
        lines.append(f"- {r['dimension_labels'][d]}: {v if v is not None else 'not scored'} / 5")
    for title, key in (("Strengths", "strengths"), ("Weaknesses", "weaknesses"),
                       ("Areas to improve", "areas_to_improve"), ("Action plan", "action_plan")):
        lines += ["", f"## {title}"] + [f"- {x}" for x in s.get(key, [])]
    lines += ["", "## Questions"]
    for q in r["questions"]:
        lines += [f"### Q{q['q_no']}. {q['question']}", f"Score: {q['overall_100']}/100 ({q['verdict']})"]
        for d in q["dimensions"]:
            ev = f' - "{d["evidence_quote"]}"' if d["evidence_quote"] else ""
            lines.append(f"- {d['label']}: {d['score'] if d['score'] is not None else 'not scored'}{ev}")
        lines += [f"- Improve: {i}" for i in q.get("improvements", [])] + [""]
    lines += ["", f"_{r['disclaimer']}_"]
    return "\n".join(lines)


# ------------------------------------------------------------------------------------------------ dashboard
@app.get("/api/dashboard/overview")
def d_overview(uid: str = Depends(auth.current_user)):
    return dashboard.overview(uid)


@app.get("/api/dashboard/growth")
def d_growth(uid: str = Depends(auth.current_user)):
    return dashboard.growth(uid)


@app.get("/api/dashboard/history")
def d_history(uid: str = Depends(auth.current_user)):
    return dashboard.history(uid)


@app.get("/api/dashboard/recommendations")
def d_recs(uid: str = Depends(auth.current_user)):
    return dashboard.recommendations(uid)


@app.get("/api/dashboard/compare")
def d_compare(a: str, b: str, uid: str = Depends(auth.current_user)):
    try:
        return dashboard.compare(uid, a, b)
    except PermissionError:
        _err(404, "session_not_found", "Unknown session.")


# ------------------------------------------------------------------------------------------------ web UI
if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


@app.get("/")
def index():
    return FileResponse(str(WEB_DIR / "index.html"))
