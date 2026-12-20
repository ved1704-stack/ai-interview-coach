"""One place for every LLM call: JSON mode, Pydantic validation, retries with backoff, backup-model fallback,
token/cost accounting and timing logs.

Usage is attributed to the current interview through a context variable (`usage_scope`), so every call made while
handling a session (including background scoring) is counted toward that session's cost."""
import contextvars
import hashlib
import json
import logging
import re
import time
from contextlib import contextmanager
from typing import Callable, Dict, List, Optional, Type, TypeVar

from groq import Groq
from pydantic import BaseModel, ValidationError

from app.config import settings

log = logging.getLogger("llm")
T = TypeVar("T", bound=BaseModel)
_client: Optional[Groq] = None

_current_scope: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("llm_scope", default=None)
_current_purpose: contextvars.ContextVar[str] = contextvars.ContextVar("llm_purpose", default="")
_usage_sink: Optional[Callable[[Dict], None]] = None


class LLMError(Exception):
    pass


def set_usage_sink(fn: Callable[[Dict], None]) -> None:
    """db.py registers a writer here (avoids a circular import)."""
    global _usage_sink
    _usage_sink = fn


@contextmanager
def usage_scope(session_id: Optional[str], purpose: str = ""):
    t1 = _current_scope.set(session_id)
    t2 = _current_purpose.set(purpose)
    try:
        yield
    finally:
        _current_scope.reset(t1)
        _current_purpose.reset(t2)


def get_client() -> Groq:
    global _client
    if _client is None:
        if not settings.groq_api_key:
            raise LLMError("GROQ_API_KEY is missing. Add it to your .env file.")
        _client = Groq(api_key=settings.groq_api_key, timeout=settings.llm_timeout_s, max_retries=0)
    return _client


def cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    p_in, p_out = settings.prices.get(model, (0.2, 0.6))
    return (prompt_tokens * p_in + completion_tokens * p_out) / 1_000_000


def _record(model: str, usage, seconds: float, ok: bool) -> None:
    pt = getattr(usage, "prompt_tokens", 0) or 0
    ct = getattr(usage, "completion_tokens", 0) or 0
    if _usage_sink is not None:
        try:
            _usage_sink({"session_id": _current_scope.get(), "purpose": _current_purpose.get(), "model": model,
                         "prompt_tokens": pt, "completion_tokens": ct, "cost_usd": cost_usd(model, pt, ct),
                         "seconds": round(seconds, 3), "ok": int(ok)})
        except Exception as e:  # accounting must never break an interview
            log.debug("usage sink failed: %s", e)


def _extra_args(model: str, json_mode: bool) -> Dict:
    args: Dict = {}
    if json_mode:
        args["response_format"] = {"type": "json_object"}
    if model.startswith("openai/gpt-oss"):
        args["reasoning_effort"] = settings.reasoning_effort
    elif model.startswith("qwen/"):
        args["reasoning_effort"] = "none"          # thinking output would blow the per-minute output limit
        args["max_tokens"] = 900                   # its free tier caps output tokens per minute at 1000
    return args


def _retry_after(err: Exception) -> Optional[float]:
    """Seconds to wait from a 429 'Please try again in 13.6s' message, or None if it is not a rate limit."""
    msg = str(err)
    if "429" not in msg and "rate limit" not in msg.lower() and "rate_limit" not in msg.lower():
        return None
    m = re.search(r"try again in\s+(?:(\d+)m)?([\d.]+)s", msg)
    if not m:
        return 5.0
    return (int(m.group(1) or 0) * 60) + float(m.group(2))


def chat_json(system: str, user: str, schema: Type[T], model: Optional[str] = None,
              temperature: float = 0.2, max_retries: int = 2, allow_backup: bool = True,
              wait_on_rate_limit: bool = False) -> T:
    """Call the LLM, force JSON, validate with Pydantic.
    Bad JSON -> retry with a corrective note. API error -> exponential backoff.
    Rate limit (429) -> switch to the backup model at once (live turns must not wait); background jobs
    (wait_on_rate_limit=True) then sleep for the server's retry-after and try again.
    After the primary model is exhausted, try the backup model before raising LLMError."""
    model = model or settings.model_large
    system_prompt = (
        f"{system}\n\nReturn ONLY a JSON object that matches this JSON schema. "
        f"No markdown, no extra text.\n{json.dumps(schema.model_json_schema())}"
    )
    models: List[str] = [model] + ([settings.model_backup] if allow_backup and settings.model_backup != model else [])
    if wait_on_rate_limit:
        models = models + [model]                    # one more patient pass on the primary after the backup
    last_err: Optional[Exception] = None

    for m_i, m in enumerate(models):
        user_msg = user
        attempts = max_retries + 1 if m_i == 0 else 2
        for attempt in range(attempts):
            start = time.perf_counter()
            resp = None
            try:
                resp = get_client().chat.completions.create(
                    model=m, temperature=temperature,
                    messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": user_msg}],
                    **_extra_args(m, json_mode=True),
                )
                content = resp.choices[0].message.content or ""
                result = schema.model_validate_json(content)
                _record(m, resp.usage, time.perf_counter() - start, True)
                log.info("llm_call model=%s purpose=%s attempt=%d seconds=%.2f", m, _current_purpose.get(),
                         attempt, time.perf_counter() - start)
                return result
            except (ValidationError, json.JSONDecodeError) as e:
                last_err = e
                if resp is not None:
                    _record(m, resp.usage, time.perf_counter() - start, False)
                log.warning("invalid_json model=%s attempt=%d err=%s", m, attempt, str(e)[:300])
                user_msg = user + "\n\nYour previous reply was invalid. Return strictly valid JSON for the schema."
            except LLMError:
                raise
            except Exception as e:                                  # network / rate limit / timeout -> backoff
                last_err = e
                wait = _retry_after(e)
                log.warning("api_error model=%s attempt=%d err=%s", m, attempt, str(e)[:200])
                if wait is not None:
                    is_last = m_i == len(models) - 1
                    if not is_last and not (wait_on_rate_limit and m_i > 0):
                        break                                   # rate limited: go to the next model right away
                    if wait_on_rate_limit:
                        time.sleep(min(wait + 0.5, 30))
                        continue
                    break
                time.sleep(0.4 * (2 ** attempt))
        if m_i == 0 and len(models) > 1:
            log.error("primary model %s failed, falling back to %s", m, models[1])

    raise LLMError(f"LLM call failed: {last_err}")


def chat_text(system: str, user: str, model: Optional[str] = None, temperature: float = 0.3,
              max_tokens: int = 600) -> str:
    """Plain-text completion with the same retry/backup policy."""
    model = model or settings.model_small
    last_err: Optional[Exception] = None
    for m in [model, settings.model_backup]:
        for attempt in range(2):
            start = time.perf_counter()
            try:
                resp = get_client().chat.completions.create(
                    model=m, temperature=temperature, max_tokens=max_tokens,
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                    **_extra_args(m, json_mode=False),
                )
                _record(m, resp.usage, time.perf_counter() - start, True)
                return (resp.choices[0].message.content or "").strip()
            except Exception as e:
                last_err = e
                if _retry_after(e) is not None:
                    break
                time.sleep(0.4 * (2 ** attempt))
    raise LLMError(f"LLM text call failed: {last_err}")


_PG_CACHE: Dict[str, float] = {}
_PG_BLOCKED_UNTIL = 0.0


def prompt_guard_status() -> Dict[str, float]:
    return {"blocked_for_s": max(0.0, round(_PG_BLOCKED_UNTIL - time.time())), "cached": len(_PG_CACHE)}


def prompt_guard_score(text: str) -> Optional[float]:
    """Probability (0..1) that `text` is a prompt-injection / jailbreak, from Llama Prompt Guard 2.
    Returns None if the classifier is unavailable (the regex layer still runs).

    The free tier allows only 100 requests/day, so results are cached by text (the scorer re-checks the same
    answer the live turn already checked) and a rate-limit error pauses the classifier until the limit resets
    instead of spending a failed call on every answer."""
    global _PG_BLOCKED_UNTIL
    if not settings.use_prompt_guard or not text.strip():
        return None
    key = hashlib.sha1(text.encode("utf-8")).hexdigest()
    if key in _PG_CACHE:
        return _PG_CACHE[key]
    if time.time() < _PG_BLOCKED_UNTIL:
        return None
    try:
        # Prompt Guard has a 512-token window: score overlapping windows and keep the max.
        chunks = [text[i:i + 1800] for i in range(0, min(len(text), 12000), 1500)] or [text]
        best = 0.0
        for ch in chunks:
            resp = get_client().chat.completions.create(
                model=settings.model_prompt_guard, messages=[{"role": "user", "content": ch}])
            best = max(best, float((resp.choices[0].message.content or "0").strip()))
        if len(_PG_CACHE) > 5000:
            _PG_CACHE.clear()
        _PG_CACHE[key] = best
        return best
    except Exception as e:
        wait = _retry_after(e)
        if wait is not None:
            _PG_BLOCKED_UNTIL = time.time() + min(wait + 1, 24 * 3600)
            log.warning("prompt guard rate limited, regex-only for %.0fs", wait)
        else:
            log.warning("prompt guard unavailable: %s", str(e)[:200])
        return None
