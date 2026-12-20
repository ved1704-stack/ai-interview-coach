"""Voice pipeline.

STT: Groq Whisper (whisper-large-v3-turbo), verbose_json with word timestamps, a technical-glossary prompt
     (improves recognition of terms like PyTorch / Kubernetes) and a fuzzy post-correction pass.
TTS: edge-tts neural voice, sentence-level chunks, disk cache (repeated phrases are free), circuit breaker.
     When TTS is unavailable the browser speaks with its own voice, so the interview never stalls."""
import asyncio
import hashlib
import logging
import math
import re
import time
from typing import Any, Dict, Iterable, List, Optional

from rapidfuzz import fuzz, process

from app.config import ROOT, settings
from app.llm import get_client

log = logging.getLogger("voice")

GLOSSARY = [
    "Python", "Java", "JavaScript", "TypeScript", "C++", "Golang", "Rust", "Kotlin", "SQL", "MySQL", "PostgreSQL",
    "MongoDB", "Redis", "Kafka", "RabbitMQ", "Elasticsearch", "Snowflake", "BigQuery", "Databricks", "Spark",
    "PySpark", "Hadoop", "Airflow", "dbt", "Tableau", "Power BI", "Excel", "pandas", "NumPy", "SciPy",
    "scikit-learn", "XGBoost", "LightGBM", "CatBoost", "PyTorch", "TensorFlow", "Keras", "Hugging Face",
    "transformers", "BERT", "GPT", "LLM", "LLMs", "RAG", "LangChain", "LlamaIndex", "ChromaDB", "FAISS", "Pinecone",
    "embeddings", "fine-tuning", "LoRA", "CNN", "RNN", "LSTM", "GRU", "ResNet", "YOLO", "OpenCV", "NLP",
    "TF-IDF", "BM25", "regularization", "overfitting", "cross-validation", "hyperparameter", "precision", "recall",
    "F1 score", "ROC-AUC", "AUC", "A/B testing", "p-value", "Docker", "Kubernetes", "Terraform", "Jenkins",
    "GitHub Actions", "CI/CD", "AWS", "Azure", "GCP", "EC2", "S3", "Lambda", "FastAPI", "Flask", "Django",
    "Spring Boot", "Node.js", "Express", "React", "Next.js", "Angular", "Vue", "GraphQL", "REST", "gRPC",
    "microservices", "OAuth", "JWT", "Linux", "Git", "MLOps", "MLflow", "Streamlit", "Groq", "Whisper",
    "ETL", "ELT", "Adam", "ReLU", "softmax", "SHAP", "SMOTE", "k-means", "PCA", "cosine", "reranker",
    "Prometheus", "Grafana", "Looker", "Jupyter", "Matplotlib", "Seaborn", "Postman",
]

# Common mishearings of technical terms (lowercase key -> correct term)
MISHEARD = {
    "pie torch": "PyTorch", "py torch": "PyTorch", "pi torch": "PyTorch", "tensor flow": "TensorFlow",
    "cyber netties": "Kubernetes", "cooper netties": "Kubernetes", "kubernetis": "Kubernetes",
    "psychic learn": "scikit-learn", "sci kit learn": "scikit-learn", "scikit learn": "scikit-learn",
    "my sequel": "MySQL", "post gres": "PostgreSQL", "postgres sequel": "PostgreSQL", "no sequel": "NoSQL",
    "java script": "JavaScript", "type script": "TypeScript", "x g boost": "XGBoost", "light gbm": "LightGBM",
    "num pie": "NumPy", "num py": "NumPy", "pan das": "pandas", "fast api": "FastAPI", "lang chain": "LangChain",
    "chroma db": "ChromaDB", "hugging face": "Hugging Face", "el stm": "LSTM", "l s t m": "LSTM", "rack": "RAG",
    "a b testing": "A/B testing", "ci cd": "CI/CD", "dock er": "Docker", "jason": "JSON", "sequel": "SQL",
    "sick it learn": "scikit-learn", "sick at learn": "scikit-learn", "sickitlearn": "scikit-learn",
    "sick kit learn": "scikit-learn", "psychic it learn": "scikit-learn", "re lu": "ReLU", "rel u": "ReLU",
    "smoke": "SMOTE", "shap values": "SHAP values", "shop values": "SHAP values", "k means": "k-means",
}
# Mishearings that are also ordinary words: only corrected when a related technical word is nearby.
CONTEXT_FIXES = [
    (r"\batom(?=\s+optimi[sz]er)", "Adam", None),
    (r"\bcosign(?=\s+(similarity|distance|learning|schedule|annealing))", "cosine", None),
    (r"\b(eel|etel|e t l)\b", "ETL", r"\b(pipeline|airflow|warehouse|bigquery|snowflake|data|loaded|load|dbt)\b"),
    (r"\bsmoke\b", "SMOTE", r"\b(imbalance\w*|oversampl\w*|minority|class(es)?|rebalanc\w*)\b"),
]
# Words that look like glossary terms but are ordinary English: never "correct" them.
_PROTECTED = {"rest", "express", "spark", "lambda", "excel", "vue", "rust", "git", "gpt", "react", "precision",
              "recall", "jason"}

FILLER_PRIMER = " Umm, so, uh, I think, like, you know, I mean... hmm, basically, uh,"


def build_prompt(extra_terms: Iterable[str] = ()) -> str:
    """Whisper `prompt`: a glossary, then a filler primer so 'um/uh' are transcribed (needed for filler metrics).
    The primer goes last: Whisper imitates the style of the text right before the audio most strongly."""
    terms = list(dict.fromkeys([t for t in extra_terms if t and len(t) < 30] + GLOSSARY))
    head = "Technical interview answer mentioning "
    budget = 880 - len(head) - len(FILLER_PRIMER)          # Whisper prompt limit is ~224 tokens
    return head + ", ".join(terms)[:budget].rsplit(",", 1)[0] + "." + FILLER_PRIMER


def correct_terms(text: str, extra_terms: Iterable[str] = ()) -> (str, List[Dict[str, str]]):
    """Glossary post-correction: known mishearings, then fuzzy matching of single tokens against the glossary."""
    fixes: List[Dict[str, str]] = []
    out = text
    for wrong, right in sorted(MISHEARD.items(), key=lambda kv: -len(kv[0])):
        pattern = re.compile(rf"(?<![A-Za-z]){re.escape(wrong)}(?![A-Za-z])", re.I)
        if wrong == "sequel" and re.search(r"\b(the|a)\s+sequel\b", out, re.I):
            continue                                    # "the sequel" is probably the English word
        if wrong == "smoke":
            continue                                    # handled with a context check below
        if wrong in ("rack", "jason") and not re.search(r"\b(pipeline|retriev\w*|llm|vector|api|payload)\b", out, re.I):
            continue
        if pattern.search(out):
            out = pattern.sub(right, out)
            fixes.append({"from": wrong, "to": right})
    for pat, right, context in CONTEXT_FIXES:
        if context and not re.search(context, out, re.I):
            continue
        new = re.sub(pat, right, out, flags=re.I)
        if new != out:
            fixes.append({"from": pat, "to": right})
            out = new
    vocab = list(dict.fromkeys(list(GLOSSARY) + [t for t in extra_terms if t]))
    vocab_lower = {v.lower(): v for v in vocab}
    single = [v for v in vocab if " " not in v and len(v) >= 5]

    def repl(m: re.Match) -> str:
        w = m.group(0)
        lw = w.lower()
        if lw in _PROTECTED or len(w) < 5:
            return w
        if lw in vocab_lower:                              # exact term, just fix casing (pytorch -> PyTorch)
            fixed = vocab_lower[lw]
            return fixed if any(c.isupper() for c in fixed[1:]) else w
        best = process.extractOne(lw, [s.lower() for s in single], scorer=fuzz.ratio, score_cutoff=88)
        if best:
            right = single[best[2]]
            fixes.append({"from": w, "to": right})
            return right
        return w

    out = re.sub(r"[A-Za-z][A-Za-z0-9+#.\-]*[A-Za-z0-9+#]", repl, out)
    return out, fixes


def transcribe(audio: bytes, filename: str = "answer.webm", extra_terms: Iterable[str] = (),
               use_prompt: bool = True, use_correction: bool = True) -> Dict[str, Any]:
    t0 = time.perf_counter()
    extra = list(extra_terms)
    kwargs: Dict[str, Any] = dict(model=settings.stt_model, response_format="verbose_json",
                                  timestamp_granularities=["word", "segment"], language="en", temperature=0.0)
    if use_prompt:
        kwargs["prompt"] = build_prompt(extra)
    resp = get_client().audio.transcriptions.create(file=(filename, audio), **kwargs)
    data = resp.model_dump() if hasattr(resp, "model_dump") else dict(resp)
    raw = (data.get("text") or "").strip()
    words = data.get("words") or []
    segments = data.get("segments") or []
    duration = data.get("duration")

    # confidence signals: mean segment logprob -> probability, and no-speech probability
    logps = [s.get("avg_logprob") for s in segments if s.get("avg_logprob") is not None]
    nsp = [s.get("no_speech_prob") for s in segments if s.get("no_speech_prob") is not None]
    avg_logprob = sum(logps) / len(logps) if logps else None
    no_speech = max(nsp) if nsp else None
    conf = round(math.exp(avg_logprob), 3) if avg_logprob is not None else None

    # Whisper hallucinates stock phrases on silence/noise
    hallucination = bool(re.fullmatch(r"\s*(thank you\.?|thanks for watching\.?|you\.?|bye\.?|\.+)\s*", raw, re.I))
    text, fixes = correct_terms(raw, extra) if use_correction else (raw, [])
    low = (not text or hallucination or (no_speech is not None and no_speech > 0.6 and len(text.split()) < 6)
           or (conf is not None and conf < 0.35))
    return {"text": "" if hallucination else text, "raw_text": raw, "words": words, "duration": duration,
            "avg_logprob": avg_logprob, "no_speech_prob": no_speech, "confidence": conf, "low_confidence": low,
            "corrections": fixes, "t_stt": round(time.perf_counter() - t0, 3),
            "cost_usd": round((duration or 0) / 3600 * settings.stt_usd_per_hour, 6)}


# ---------------------------------------------------------------------------------------------- TTS
_CACHE_DIR = ROOT / "data" / "tts_cache"
_breaker = {"fails": 0, "open_until": 0.0}


def split_sentences(text: str) -> List[str]:
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])", (text or "").strip())
    out: List[str] = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if out and len(p) < 18:          # glue very short fragments to keep prosody natural
            out[-1] = out[-1] + " " + p
        else:
            out.append(p)
    return out


def tts_available() -> bool:
    return time.time() >= _breaker["open_until"]


def _cache_path(text: str, voice: str, rate: str):
    h = hashlib.sha1(f"{voice}|{rate}|{text}".encode()).hexdigest()[:20]
    return _CACHE_DIR / f"{h}.mp3"


async def _edge(text: str, voice: str, rate: str) -> bytes:
    import edge_tts
    buf = bytearray()
    async for chunk in edge_tts.Communicate(text, voice, rate=rate).stream():
        if chunk["type"] == "audio":
            buf.extend(chunk["data"])
    return bytes(buf)


async def synthesize(text: str, rate: str = "+0%", voice: Optional[str] = None) -> Optional[bytes]:
    """MP3 bytes, or None when TTS is down (caller tells the browser to use its own voice)."""
    voice = voice or settings.tts_voice
    text = (text or "").strip()
    if not text:
        return None
    path = _cache_path(text, voice, rate)
    if path.exists():
        return path.read_bytes()
    if not tts_available():
        return None
    try:
        audio = await asyncio.wait_for(_edge(text, voice, rate), timeout=settings.tts_timeout_s)
        if not audio:
            raise RuntimeError("empty audio")
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path.write_bytes(audio)
        _breaker["fails"] = 0
        return audio
    except Exception as e:
        _breaker["fails"] += 1
        if _breaker["fails"] >= 2:                     # circuit breaker: stop paying the timeout for 3 minutes
            _breaker["open_until"] = time.time() + 180
            _breaker["fails"] = 0
        log.warning("tts failed (%s): %s", type(e).__name__, str(e)[:160])
        return None


async def prewarm(texts: Iterable[str], rate: str) -> None:
    """Pre-generate audio for upcoming lines while the candidate is still answering."""
    for t in texts:
        for s in split_sentences(t):
            if not tts_available():
                return
            await synthesize(s, rate)
