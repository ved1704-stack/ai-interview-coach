"""Shared helpers: every eval writes reports/<name>.json (raw numbers) and reports/<name>.md (table)."""
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
# models are cached after the first run; offline mode stops slow Hugging Face Hub checks from stalling evals
if (Path.home() / ".cache/huggingface/hub/models--BAAI--bge-small-en-v1.5").exists():
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
REPORTS = ROOT / "reports"
DATASETS = ROOT / "evals" / "datasets"


def save(name: str, result: dict, markdown: str) -> None:
    REPORTS.mkdir(exist_ok=True)
    result = {"eval": name, "ran_at": time.strftime("%Y-%m-%d %H:%M"), **result}
    (REPORTS / f"{name}.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    md = REPORTS / f"{name}.md"
    md.write_text(f"## {name}  ({result['ran_at']})\n\n{markdown.strip()}\n", encoding="utf-8")
    print(md.read_text(encoding="utf-8"))


def table(headers, rows) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)
