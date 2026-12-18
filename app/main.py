"""FastAPI backend. Run from the project root:  uvicorn app.main:app --reload
Docs UI:  http://127.0.0.1:8000/docs"""
import logging
import time

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.llm import LLMError
from app.resume_parser import extract_text_from_docx, extract_text_from_pdf, parse_jd, parse_resume
from app.schemas import JDParseResponse, JDRequest, ResumeParseResponse

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("api")

app = FastAPI(title="AI Interview Coach API", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def timing_middleware(request: Request, call_next):
    """Logs latency of every request: your raw material for p50/p95 numbers later."""
    start = time.perf_counter()
    response = await call_next(request)
    elapsed = time.perf_counter() - start
    response.headers["X-Process-Time"] = f"{elapsed:.3f}"
    log.info("%s %s -> %d in %.3fs", request.method, request.url.path, response.status_code, elapsed)
    return response


@app.get("/health")
def health():
    return {"status": "ok", "llm_key_configured": bool(settings.groq_api_key)}


@app.post("/resume/parse", response_model=ResumeParseResponse)
def resume_parse(file: UploadFile = File(...)):
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(400, detail={"code": "not_pdf", "message": "Please upload a PDF file."})
    content = file.file.read()
    if len(content) > settings.max_pdf_mb * 1024 * 1024:
        raise HTTPException(413, detail={"code": "too_large", "message": f"Max size is {settings.max_pdf_mb} MB."})
    try:
        text = extract_text_from_pdf(content)
    except Exception:
        raise HTTPException(422, detail={"code": "unreadable_pdf", "fallback": "manual_entry",
                                         "message": "Could not read this PDF. Please enter your details manually."})
    if len(text) < settings.min_resume_chars:   # scanned / image-only PDF
        raise HTTPException(422, detail={"code": "no_text", "fallback": "manual_entry",
                                         "message": "Very little text found (scanned PDF?). Please enter details manually."})
    try:
        data, flags, secs = parse_resume(text)
    except LLMError as e:
        log.error("resume parse failed: %s", e)
        raise HTTPException(503, detail={"code": "llm_failed", "fallback": "manual_entry",
                                         "message": "Parsing failed. Please enter your details manually."})
    if flags:
        log.warning("resume contained %d injection-like phrases (neutralized)", flags)
    return ResumeParseResponse(data=data, injection_flags=flags, parse_seconds=round(secs, 3))


@app.post("/jd/parse", response_model=JDParseResponse)
def jd_parse(req: JDRequest):
    if len(req.text.strip()) < settings.min_jd_chars:
        raise HTTPException(422, detail={"code": "jd_too_short", "fallback": "role_dropdown",
                                         "message": "That looks too short for a job description."})
    try:
        data, flags, secs = parse_jd(req.text)
    except LLMError as e:
        log.error("jd parse failed: %s", e)
        raise HTTPException(503, detail={"code": "llm_failed", "fallback": "role_dropdown",
                                         "message": "Could not parse the JD. Please pick a role instead."})
    if not data.is_job_description:
        raise HTTPException(422, detail={"code": "not_a_jd", "fallback": "role_dropdown",
                                         "message": "This doesn't look like a job description."})
    return JDParseResponse(data=data, injection_flags=flags, parse_seconds=round(secs, 3))


@app.post("/jd/parse-file", response_model=JDParseResponse)
def jd_parse_file(file: UploadFile = File(...)):
    name = (file.filename or "").lower()
    content = file.file.read()
    if len(content) > settings.max_pdf_mb * 1024 * 1024:
        raise HTTPException(413, detail={"code": "too_large", "message": f"Max size is {settings.max_pdf_mb} MB."})
    try:
        if name.endswith(".pdf"):
            text = extract_text_from_pdf(content)
        elif name.endswith(".docx"):
            text = extract_text_from_docx(content)
        elif name.endswith(".txt"):
            text = content.decode("utf-8", errors="ignore")
        else:
            raise HTTPException(400, detail={"code": "bad_type", "message": "Upload a PDF, DOCX, or TXT file."})
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(422, detail={"code": "unreadable_file", "fallback": "role_dropdown",
                                         "message": "Could not read this file. Please paste the text instead."})
    return jd_parse(JDRequest(text=text))