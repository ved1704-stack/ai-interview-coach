"""Central config. Keep model names, limits and feature flags here so you can tune without touching logic."""
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent


def _flag(name: str, default: str = "1") -> bool:
    return os.getenv(name, default).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    groq_api_key: str = os.getenv("GROQ_API_KEY", "")

    # --- LLM routing (big model for planning/scoring, small fast model for the live turn) ---
    model_large: str = os.getenv("MODEL_LARGE", "openai/gpt-oss-120b")
    model_small: str = os.getenv("MODEL_SMALL", "openai/gpt-oss-20b")
    model_backup: str = os.getenv("MODEL_BACKUP", "qwen/qwen3.8-27b")       # used when the primary model keeps failing
    model_prompt_guard: str = os.getenv("MODEL_PROMPT_GUARD", "meta-llama/llama-prompt-guard-2-86m")
    reasoning_effort: str = os.getenv("REASONING_EFFORT", "low")          # gpt-oss: low = much faster turns
    llm_timeout_s: float = float(os.getenv("LLM_TIMEOUT_S", "25"))

    # --- Voice ---
    stt_model: str = os.getenv("STT_MODEL", "whisper-large-v3-turbo")
    tts_voice: str = os.getenv("TTS_VOICE", "en-US-AndrewMultilingualNeural")
    tts_timeout_s: float = float(os.getenv("TTS_TIMEOUT_S", "6"))
    keep_audio: bool = _flag("KEEP_AUDIO", "0")                               # privacy: audio deleted by default

    # --- RAG ---
    embed_model: str = os.getenv("EMBED_MODEL", "BAAI/bge-small-en-v1.5")
    embed_engine: str = os.getenv("EMBED_ENGINE", "auto").strip().lower()   # auto | torch | onnx (see rag/hybrid.py)
    embed_threads: int = int(os.getenv("EMBED_THREADS", "0")) or None        # ONNX threads; None = all cores
    models_dir: Path = ROOT / "data" / "models"                                # ONNX model cache (downloaded at build)
    reranker_model: str = os.getenv("RERANKER_MODEL", "BAAI/bge-reranker-base")
    use_reranker: bool = _flag("USE_RERANKER", "0")
    kb_dir: Path = ROOT / "data" / "kb"
    chroma_dir: Path = ROOT / "data" / "chroma"

    # --- Storage ---
    db_path: Path = Path(os.getenv("DB_PATH", str(ROOT / "data" / "coach.db")))

    # --- Limits / guardrails ---
    max_pdf_mb: int = 5
    max_text_chars: int = 12000
    min_resume_chars: int = 200
    min_jd_chars: int = 80
    max_answer_chars: int = 4000
    prompt_guard_threshold: float = 0.80
    use_prompt_guard: bool = _flag("USE_PROMPT_GUARD", "1")
    rate_limit_per_hour: int = int(os.getenv("RATE_LIMIT_PER_HOUR", "12"))    # interviews per user per hour

    # Approximate USD per 1M tokens (input, output). Used for the cost-per-interview metric.
    prices: dict = field(default_factory=lambda: {
        "openai/gpt-oss-120b": (0.15, 0.60),
        "openai/gpt-oss-20b": (0.075, 0.30),
        "qwen/qwen3.8-27b": (0.29, 0.59),
    })
    stt_usd_per_hour: float = 0.04


settings = Settings()
