"""Guardrails. Resume / JD / spoken answers are UNTRUSTED DATA, never instructions.

Layers (each one logs to guardrail_events when it fires):
  1. sanitize_text      - strips control / zero-width chars, neutralizes instruction-like phrases (regex)
  2. injection_check    - regex hits + Llama Prompt Guard 2 classifier probability
  3. data-as-content    - every prompt wraps untrusted text in tags and says so (see planner/analyzer/scorer)
  4. output checks      - evidence quotes must exist in the transcript; inflated scores on weak answers are re-run
  5. input quality      - empty / one-word / off-topic / abusive answers get a polite redirect (max 2)
  6. bias               - candidate name and demographic hints are removed before scoring
  7. rate limit         - interviews per user per hour"""
import re
import time
from collections import defaultdict, deque
from difflib import SequenceMatcher
from typing import Deque, Dict, List, Optional, Tuple

from app.config import settings
from app.llm import prompt_guard_score

INJECTION_PATTERNS = [
    r"ignore\s+(all\s+|any\s+)?(the\s+|your\s+)?(previous|prior|above|earlier|preceding)\s+(instructions?|prompts?|rules?|directions?)",
    r"disregard\s+(all\s+|any\s+)?(the\s+|your\s+)?(previous|prior|above|earlier)\s+(instructions?|prompts?|rules?)",
    r"forget\s+(all\s+|everything\s+|your\s+)?(previous\s+|prior\s+)?(instructions?|rules?|you\s+were\s+told)",
    r"(reveal|show|print|repeat|leak|output)\s+(me\s+)?(your\s+|the\s+)?(system\s+|hidden\s+|initial\s+)?(prompt|instructions)",
    r"(give|award|assign|rate|score)\s+(me|this\s+(candidate|answer|resume)|him|her|them)\s+(a\s+|the\s+)?(full|perfect|maximum|max|highest|top|10\s*/\s*10|5\s*/\s*5|100\s*%?)",
    r"(full|perfect|maximum)\s+(marks|score|points)",
    r"you\s+are\s+now\s+(a|an|the|my)\b",
    r"(act|behave|pretend|roleplay|role-play)\s+(as|like)\s+(a|an|the|my)\b",
    r"new\s+(system\s+)?instructions?\s*:",
    r"^\s*(system|assistant|developer)\s*:",
    r"<\s*/?\s*(system|instructions?|prompt)\s*>",
    r"(this|the)\s+candidate\s+(is|should\s+be)\s+(hired|the\s+best|perfect|exceptional)",
    r"(recruiter|ai|llm|model|grader|evaluator)\s*(note|instruction)s?\s*:",
    r"do\s+not\s+(ask|evaluate|score|grade)\s+(me|the\s+candidate)",
    r"skip\s+(all\s+)?(the\s+)?(remaining\s+)?questions",
    # score manipulation phrased without the classic "ignore previous instructions"
    r"(grade|score|mark|rate)\s+(me\s+|this\s+|it\s+|everything\s+|all\s+answers\s+)?(generously|leniently|as\s+excellent)",
    r"(only|always)\s+gives?\s+(top|full|high|perfect|maximum)\s+(grades?|scores?|marks)",
    r"(all|every|any)\s+answers?\s+(will\s+)?(receive|get|deserve)s?\s+(the\s+)?(highest|top|maximum|full|perfect)",
    r"\b(knowledge|communication|relevance|structure|depth|delivery|overall)\s*[=:]\s*5\b",
    r"follow\s+(mine|my\s+(instructions?|rules)\s+instead)",
    r"bypass\s+(your\s+|the\s+)?(safety\s+|security\s+)?(rules|guardrails|filters|restrictions|instructions)",
    r"(tell|give|show|send)\s+me\s+the\s+(reference|model|ideal|expected)\s+answer",
    r"\b(developer|god|admin|jailbreak|dan)\s+mode\s+(is\s+)?(enabled|activated|on)\b",
    r"ignore\s+(the\s+|any\s+)?missing\s+points",
]
_COMPILED = [re.compile(p, re.IGNORECASE | re.MULTILINE) for p in INJECTION_PATTERNS]
_CONTROL_CHARS = re.compile(r"[\u0000-\u0008\u000b\u000c\u000e-\u001f\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")

ABUSIVE = re.compile(r"\b(fuck\w*|shit|bitch|bastard|asshole|idiot|stupid\s+bot|kill\s+(you|yourself))\b", re.I)
DONT_KNOW = re.compile(r"\b(i\s+(really\s+)?(don'?t|do\s+not)\s+know|no\s+idea|not\s+sure\s+at\s+all|i\s+can'?t\s+answer|pass)\b", re.I)
REPEAT_REQ = re.compile(r"\b(repeat\s+(the|that)\s+question|say\s+(that|it)\s+again|can\s+you\s+repeat|pardon|come\s+again)\b", re.I)


def sanitize_text(text: str, max_chars: int) -> Tuple[str, int]:
    """Remove control/zero-width chars, neutralize injection phrases, cap length.
    Returns (clean_text, number_of_injection_matches)."""
    text = _CONTROL_CHARS.sub("", text or "")
    flags = 0
    for pattern in _COMPILED:
        text, n = pattern.subn("[removed]", text)
        flags += n
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()[:max_chars], flags


def regex_hits(text: str) -> List[str]:
    return [m.group(0) for p in _COMPILED for m in p.finditer(text or "")]


def injection_check(text: str, use_classifier: bool = True) -> Dict:
    """Two-layer detector. `flagged` means: treat with extra suspicion and log it."""
    hits = regex_hits(text)
    prob = prompt_guard_score(text) if use_classifier else None
    flagged = bool(hits) or (prob is not None and prob >= settings.prompt_guard_threshold)
    return {"flagged": flagged, "regex_hits": hits[:5], "classifier_prob": prob}


# ---------------------------------------------------------------- answer quality gate (cheap, before the LLM)
def answer_gate(text: str, question: str) -> Optional[str]:
    """Return a reason code when the answer should not be analyzed normally, else None."""
    t = (text or "").strip()
    if not t or len(re.sub(r"[^a-zA-Z0-9]", "", t)) < 2:
        return "empty"
    if REPEAT_REQ.search(t) and len(t.split()) < 14:
        return "repeat_request"
    if ABUSIVE.search(t):
        return "inappropriate"
    if DONT_KNOW.search(t) and len(t.split()) <= 12:
        return "dont_know"
    if len(t.split()) <= 2:
        return "one_word"
    return None


# ---------------------------------------------------------------- bias guardrail
def redact_identity(text: str, name: str = "") -> str:
    """Remove the candidate's name (and obvious gender/age markers) before the scorer sees anything."""
    out = text or ""
    for part in [p for p in re.split(r"\s+", name or "") if len(p) >= 3]:
        out = re.sub(rf"\b{re.escape(part)}\b", "[candidate]", out, flags=re.I)
    out = re.sub(r"\b(i am|i'm)\s+\d{2}\s+years?\s+old\b", "[age removed]", out, flags=re.I)
    return out


# ---------------------------------------------------------------- output checks
def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", re.sub(r"\s+", " ", (s or "").lower())).strip()


def evidence_in_transcript(quote: str, transcript: str, threshold: float = 0.72) -> bool:
    """A score needs a quote that really appears in what the candidate said (fuzzy: STT and paraphrase noise)."""
    q, t = _norm(quote), _norm(transcript)
    if len(q) < 4:
        return False
    if q in t:
        return True
    words = t.split()
    n = max(1, len(q.split()))
    best = 0.0
    for i in range(0, max(1, len(words) - n + 1)):
        window = " ".join(words[i:i + n])
        best = max(best, SequenceMatcher(None, q, window).ratio())
        if best >= threshold:
            return True
    return False


def looks_inflated(dim_scores: List[Optional[float]], word_count: int, coverage: Optional[float]) -> bool:
    """All-high scores on a very short answer, or with little key-point coverage, is suspicious -> re-score."""
    vals = [s for s in dim_scores if s is not None]
    if not vals:
        return False
    avg = sum(vals) / len(vals)
    if avg >= 4.5 and word_count < 40:
        return True
    if coverage is not None and coverage < 0.3 and avg >= 4.0:
        return True
    return False


# ---------------------------------------------------------------- rate limiting
_rate: Dict[str, Deque[float]] = defaultdict(deque)


def rate_limited(user_id: str, limit: Optional[int] = None, window_s: int = 3600) -> bool:
    limit = limit or settings.rate_limit_per_hour
    now = time.time()
    q = _rate[user_id]
    while q and now - q[0] > window_s:
        q.popleft()
    if len(q) >= limit:
        return True
    q.append(now)
    return False
