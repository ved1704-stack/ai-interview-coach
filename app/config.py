"""Central config. Keep model names and limits here so you can tune without touching logic."""
import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    groq_api_key: str = os.getenv("GROQ_API_KEY", "")
    model_large: str = "openai/gpt-oss-120b"   # planning, scoring
    model_small: str = "openai/gpt-oss-20b"      # follow-ups, classification (fast + cheap)
    max_pdf_mb: int = 5
    max_text_chars: int = 12000
    min_resume_chars: int = 200                    # below this we assume scanned/empty PDF -> manual entry
    min_jd_chars: int = 80


settings = Settings()