"""Delivery metrics: computed from the transcript and Whisper word timestamps, never guessed by an LLM.

"Delivery confidence indicators (based on pace, fillers, pauses, hedging)" is a transparent formula, not an emotion
detector. Every deduction is returned so the UI can show exactly why the number is what it is."""
import re
from typing import Any, Dict, List, Optional

FILLERS_SINGLE = ["um", "umm", "uh", "uhh", "erm", "hmm", "ah", "basically", "actually", "literally"]
FILLERS_MULTI = ["you know", "i mean", "sort of", "kind of", "like,"]
HEDGES = ["i think maybe", "i guess", "i'm not sure", "i am not sure", "not really sure", "maybe", "probably",
          "i suppose", "kind of", "sort of", "i don't know if", "hopefully", "might be"]
LONG_PAUSE_S = 2.0
IDEAL_WPM = (110, 165)


def _count_phrases(text: str, phrases: List[str]) -> int:
    t = " " + re.sub(r"\s+", " ", text.lower()) + " "
    n = 0
    for p in phrases:
        if p.endswith(","):
            n += len(re.findall(rf"\b{re.escape(p[:-1])},", t))
        else:
            n += len(re.findall(rf"(?<![a-z']){re.escape(p)}(?![a-z'])", t))
    return n


def compute(transcript: str, words: Optional[List[Dict[str, Any]]] = None,
            duration_sec: Optional[float] = None) -> Dict[str, Any]:
    text = transcript or ""
    tokens = re.findall(r"[A-Za-z0-9']+", text)
    n_words = len(tokens)
    filler_count = _count_phrases(text, FILLERS_SINGLE) + _count_phrases(text, FILLERS_MULTI)
    hedging = _count_phrases(text, HEDGES)

    long_pauses, ttfw, speech_span = 0, None, None
    if words:
        starts = [float(w.get("start", 0)) for w in words]
        ends = [float(w.get("end", 0)) for w in words]
        ttfw = round(starts[0], 2) if starts else None
        speech_span = max(0.1, ends[-1] - starts[0]) if starts else None
        long_pauses = sum(1 for i in range(1, len(words)) if starts[i] - ends[i - 1] > LONG_PAUSE_S)
    span = speech_span or duration_sec
    wpm = round(n_words / span * 60, 1) if span and n_words else None

    per100 = 100.0 / max(n_words, 1)
    filler_rate = round(filler_count * per100, 2)
    hedge_rate = round(hedging * per100, 2)

    # ---- transparent confidence formula (0-100) ----
    deductions = []
    if wpm is not None:
        lo, hi = IDEAL_WPM
        off = (lo - wpm) if wpm < lo else (wpm - hi) if wpm > hi else 0
        if off > 0:
            deductions.append(("pace outside 110-165 wpm", min(20.0, off * 0.4)))
    if filler_rate:
        deductions.append(("filler words", min(25.0, filler_rate * 3.0)))
    if long_pauses:
        deductions.append(("long pauses (>2s)", min(20.0, long_pauses * 5.0)))
    if hedge_rate:
        deductions.append(("hedging phrases", min(20.0, hedge_rate * 4.0)))
    if n_words < 25:
        deductions.append(("very short answer", 10.0))
    confidence = round(max(0.0, 100.0 - sum(d for _, d in deductions)), 1)

    return {
        "words": n_words, "duration_sec": round(span, 2) if span else None, "wpm": wpm,
        "filler_count": filler_count, "filler_rate": filler_rate, "long_pauses": long_pauses,
        "hedging_count": hedging, "hedge_rate": hedge_rate, "time_to_first_word": ttfw,
        "confidence": confidence, "confidence_breakdown": [{"reason": r, "minus": round(d, 1)} for r, d in deductions],
        "has_timestamps": bool(words),
    }


def merge(metrics: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Aggregate several answers (main answer + follow-ups) of one question."""
    if not metrics:
        return {}
    words = sum(m.get("words") or 0 for m in metrics)
    dur = sum(m.get("duration_sec") or 0 for m in metrics)
    fill = sum(m.get("filler_count") or 0 for m in metrics)
    hedge = sum(m.get("hedging_count") or 0 for m in metrics)
    pauses = sum(m.get("long_pauses") or 0 for m in metrics)
    confs = [m["confidence"] for m in metrics if m.get("confidence") is not None]
    return {
        "words": words, "duration_sec": round(dur, 2) if dur else None,
        "wpm": round(words / dur * 60, 1) if dur and words else None,
        "filler_count": fill, "filler_rate": round(fill * 100 / max(words, 1), 2), "long_pauses": pauses,
        "hedging_count": hedge, "time_to_first_word": metrics[0].get("time_to_first_word"),
        "confidence": round(sum(confs) / len(confs), 1) if confs else None,
        "confidence_breakdown": metrics[-1].get("confidence_breakdown", []),
        "has_timestamps": any(m.get("has_timestamps") for m in metrics),
    }


def delivery_to_5(confidence: Optional[float]) -> Optional[float]:
    if confidence is None:
        return None
    return round(1 + 4 * confidence / 100.0, 2)
