"""Groq / LLM-based extraction. Output is validated + grounded before it is trusted."""
import json
import os
import re

from ..config import settings
from .prompts import SYSTEM_PROMPT, USER_TEMPLATE

DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_GROQ_BASE_URL = "https://api.groq.com/openai/v1"


class LLMError(Exception):
    pass


def _groq_api_key() -> str:
    return (getattr(settings, "groq_api_key", None) or os.getenv("GROQ_API_KEY") or "").strip()


def _groq_model() -> str:
    return (getattr(settings, "groq_model", None) or os.getenv("GROQ_MODEL") or DEFAULT_GROQ_MODEL).strip()


def _groq_base_url() -> str:
    return (getattr(settings, "groq_base_url", None) or os.getenv("GROQ_BASE_URL") or DEFAULT_GROQ_BASE_URL).strip()


def _anthropic_api_key() -> str:
    return (getattr(settings, "anthropic_api_key", None) or os.getenv("ANTHROPIC_API_KEY") or "").strip()


def llm_available():
    return bool(_groq_api_key() or _anthropic_api_key())


def _groq_client():
    try:
        from openai import OpenAI
    except ImportError as e:
        raise LLMError("openai package not installed") from e
    return OpenAI(
        api_key=_groq_api_key(),
        base_url=_groq_base_url(),
        max_retries=2,
        timeout=90,
    )


def _anthropic_client():
    try:
        import anthropic
    except ImportError as e:
        raise LLMError("anthropic package not installed") from e
    return anthropic.Anthropic(api_key=_anthropic_api_key(), max_retries=3, timeout=90)


def call_llm(text):
    """Returns the raw model text. Isolated so tests can monkeypatch it."""
    max_chars = getattr(settings, "llm_max_chars", 24000) or 24000
    prompt_text = USER_TEMPLATE.format(text=text[:max_chars])

    if _groq_api_key():
        resp = _groq_client().chat.completions.create(
            model=_groq_model(),
            max_tokens=4000,
            temperature=0.1,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt_text},
            ],
        )
        return resp.choices[0].message.content or ""

    resp = _anthropic_client().messages.create(
        model=settings.anthropic_model,
        max_tokens=4000,
        temperature=0,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": prompt_text}],
    )
    return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")


def parse_llm_json(raw):
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end < 0:
        raise LLMError("model did not return JSON")
    try:
        data = json.loads(raw[start:end + 1])
    except json.JSONDecodeError as e:
        raise LLMError(f"model returned invalid JSON: {e}") from e
    invs = data.get("invoices")
    if not isinstance(invs, list):
        raise LLMError("JSON missing 'invoices' list")
    return [i for i in invs if isinstance(i, dict)]


def extract_with_llm(text):
    try:
        return parse_llm_json(call_llm(text))
    except LLMError:
        raise
    except Exception as e:                       # network / API / auth / rate-limit errors
        raise LLMError(f"LLM request failed: {e}") from e