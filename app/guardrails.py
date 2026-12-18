"""Input sanitizing. Resume/JD text is UNTRUSTED DATA, never instructions."""
import re
from typing import Tuple

INJECTION_PATTERNS = [
    r"ignore\s+(all\s+|any\s+)?(the\s+)?(previous|prior|above|earlier)\s+(instructions?|prompts?)",
    r"disregard\s+(all\s+|any\s+)?(the\s+)?(previous|prior|above|earlier)\s+(instructions?|prompts?)",
    r"(reveal|show|print|repeat)\s+(your\s+|the\s+)?(system\s+)?prompt",
    r"(give|award|assign)\s+(me|this\s+candidate)\s+(a\s+)?(full|perfect|maximum|10\s*/\s*10|100\s*%)",
    r"you\s+are\s+now\s+(a|an|the)\b",
    r"new\s+instructions?\s*:",
]
_COMPILED = [re.compile(p, re.IGNORECASE) for p in INJECTION_PATTERNS]
_CONTROL_CHARS = re.compile(r"[\u0000-\u0008\u000b\u000c\u000e-\u001f\u200b-\u200f\u202a-\u202e\u2060\ufeff]")


def sanitize_text(text: str, max_chars: int) -> Tuple[str, int]:
    """Remove control/zero-width chars, neutralize injection phrases, cap length.
    Returns (clean_text, number_of_injection_matches) so you can log and show a warning."""
    text = _CONTROL_CHARS.sub("", text)
    flags = 0
    for pattern in _COMPILED:
        text, n = pattern.subn("[removed]", text)
        flags += n
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()[:max_chars], flags