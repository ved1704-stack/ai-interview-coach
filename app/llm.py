"""One place for every LLM call: JSON mode, Pydantic validation, retries, timing logs."""
import json
import logging
import time
from typing import Optional, Type, TypeVar

from groq import Groq
from pydantic import BaseModel, ValidationError

from app.config import settings

log = logging.getLogger("llm")
T = TypeVar("T", bound=BaseModel)
_client: Optional[Groq] = None


class LLMError(Exception):
    pass


def get_client() -> Groq:
    global _client
    if _client is None:
        if not settings.groq_api_key:
            raise LLMError("GROQ_API_KEY is missing. Add it to your .env file.")
        _client = Groq(api_key=settings.groq_api_key)
    return _client


def chat_json(system: str, user: str, schema: Type[T], model: Optional[str] = None,
              temperature: float = 0.2, max_retries: int = 2) -> T:
    """Call the LLM, force JSON, validate with Pydantic. Retries on bad JSON and API errors."""
    model = model or settings.model_large
    system_prompt = (
        f"{system}\n\nReturn ONLY a JSON object that matches this JSON schema. "
        f"No markdown, no extra text.\n{json.dumps(schema.model_json_schema())}"
    )
    user_msg = user
    last_err: Optional[Exception] = None

    for attempt in range(max_retries + 1):
        start = time.perf_counter()
        try:
            resp = get_client().chat.completions.create(
                model=model,
                temperature=temperature,
                response_format={"type": "json_object"},
                messages=[{"role": "system", "content": system_prompt},
                          {"role": "user", "content": user_msg}],
            )
            result = schema.model_validate_json(resp.choices[0].message.content)
            log.info("llm_call model=%s attempt=%d seconds=%.2f", model, attempt, time.perf_counter() - start)
            return result
        except (ValidationError, json.JSONDecodeError) as e:      # bad JSON -> tell the model and retry
            last_err = e
            log.warning("invalid_json model=%s attempt=%d err=%s", model, attempt, e)
            user_msg = user + "\n\nYour previous reply was invalid. Return strictly valid JSON for the schema."
        except LLMError:
            raise
        except Exception as e:                                    # network / rate limit -> backoff
            last_err = e
            log.warning("api_error model=%s attempt=%d err=%s", model, attempt, e)
            time.sleep(0.5 * (2 ** attempt))

    raise LLMError(f"LLM call failed after {max_retries + 1} attempts: {last_err}")