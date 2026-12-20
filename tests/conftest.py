"""Tests run against a throwaway SQLite file and never load the embedding model or call Groq."""
import os
import sys
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="coach_test_"))
os.environ["DB_PATH"] = str(_TMP / "test.db")
os.environ["SKIP_WARMUP"] = "1"
os.environ.setdefault("GROQ_API_KEY", "test-key-not-used")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
