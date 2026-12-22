"""LLM-backed reminder parsing helpers.

This module keeps the natural-language parser pluggable while preserving the
existing built-in parser as a fallback.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import requests

from . import crud, models
from .utils import format_datetime_iso, parse_iso_datetime

_LOGGER = logging.getLogger(__name__)


@dataclass
class LLMParserConfig:
    mode: str = "built_in"
    provider: str = "ollama"
    base_url: str = "http://localhost:11434"
    api_key: str = ""
    model: str = ""
    temperature: float = 0.1
    top_p: float = 0.95
    top_k: Optional[int] = None
    repeat_penalty: Optional[float] = None
    max_tokens: int = 800
    timeout_seconds: int = 30
    fallback_to_builtin: bool = True
    json_mode: bool = True


def _setting_str(db, key: str, default: str = "") -> str:
    value = crud.get_setting(db, key, default)
    return default if value is None else str(value)


def _env_first(*names: str) -> str:
    for name in names:
        value = os.getenv(name)
        if value:
            return value.strip()
    return ""


def _provider_api_key_env(provider: str) -> str:
    provider = (provider or "").strip().lower().replace("-", "_")
    names = ["KEEPUP_PARSER_API_KEY", f"KEEPUP_{provider.upper()}_API_KEY"] if provider else ["KEEPUP_PARSER_API_KEY"]
    if provider in {"openai", "openai_compatible", "localai", "lmstudio", "vllm", "openrouter", "groq"}:
        names.extend(["OPENAI_API_KEY"])
    if provider in {"openrouter"}:
        names.extend(["OPENROUTER_API_KEY"])
    if provider in {"groq"}:
        names.extend(["GROQ_API_KEY"])
    if provider in {"anthropic"}:
        names.extend(["ANTHROPIC_API_KEY"])
    if provider in {"gemini"}:
        names.extend(["GEMINI_API_KEY", "GOOGLE_API_KEY"])
    if provider in {"ollama"}:
        names.extend(["OLLAMA_API_KEY"])
    return _env_first(*names)


def load_llm_parser_config(db) -> LLMParserConfig:
    try:
        temperature = float(_setting_str(db, "parser_temperature", "0.1"))
    except (TypeError, ValueError):
        temperature = 0.1
    try:
        max_tokens = int(_setting_str(db, "parser_max_tokens", "800"))
    except (TypeError, ValueError):
        max_tokens = 800
    try:
        timeout_seconds = int(_setting_str(db, "parser_timeout_seconds", "30"))
    except (TypeError, ValueError):
        timeout_seconds = 30
    try:
        top_p = float(_setting_str(db, "parser_top_p", "0.95"))
    except (TypeError, ValueError):
        top_p = 0.95
    top_p = max(0.0, min(top_p, 1.0))
    top_k = _setting_str(db, "parser_top_k", "")
    repeat_penalty = _setting_str(db, "parser_repeat_penalty", "")
    provider = _setting_str(db, "parser_provider", "ollama").strip() or "ollama"
    provider_default_base = _provider_defaults(provider)[0]
    base_url = _setting_str(db, "parser_base_url", provider_default_base).strip()
    if not base_url and provider_default_base:
        base_url = provider_default_base
    return LLMParserConfig(
        mode=_setting_str(db, "parser_mode", "built_in").strip() or "built_in",
        provider=provider,
        base_url=base_url,
        api_key=_provider_api_key_env(provider) or _setting_str(db, "parser_api_key", "").strip(),
        model=_setting_str(db, "parser_model", "").strip(),
        temperature=temperature,
        top_p=top_p,
        top_k=_normalize_int(top_k),
        repeat_penalty=_normalize_float(repeat_penalty),
        max_tokens=max_tokens,
        timeout_seconds=max(timeout_seconds, 5),
        fallback_to_builtin=_setting_str(db, "parser_fallback_to_builtin", "true").lower() != "false",
        json_mode=_setting_str(db, "parser_json_mode", "true").lower() != "false",
    )


def _provider_defaults(provider: str) -> Tuple[str, str]:
    provider = (provider or "").strip().lower()
    defaults = {
        "ollama": ("http://localhost:11434", "Ollama"),
        "openai": ("https://api.openai.com/v1", "OpenAI"),
        "openai_compatible": ("", "OpenAI-compatible"),
        "localai": ("http://localhost:8080/v1", "LocalAI"),
        "lmstudio": ("http://localhost:1234/v1", "LM Studio"),
        "vllm": ("http://localhost:8000/v1", "vLLM"),
        "openrouter": ("https://openrouter.ai/api/v1", "OpenRouter"),
        "groq": ("https://api.groq.com/openai/v1", "Groq"),
        "anthropic": ("https://api.anthropic.com/v1", "Anthropic"),
        "gemini": ("https://generativelanguage.googleapis.com/v1beta", "Gemini"),
    }
    return defaults.get(provider, ("", provider or "LLM"))


def _entity_context(db) -> Dict[str, List[Dict[str, Any]]]:
    people = []
    for person in db.query(models.Person).order_by(models.Person.name.asc()).all():
        people.append({
            "id": person.id,
            "name": person.name,
            "aliases": [alias.name for alias in getattr(person, "aliases", [])],
        })
    tags = []
    for tag in db.query(models.Tag).order_by(models.Tag.name.asc()).all():
        tags.append({
            "id": tag.id,
            "name": tag.name,
            "aliases": [alias.name for alias in getattr(tag, "aliases", [])],
        })
    return {"people": people, "tags": tags}


def _built_in_parse(text: str, db, timezone: Optional[str]):
    from .parser import ReminderParser

    parser = ReminderParser(db, timezone=timezone)
    return parser.parse(text)


def _normalize_enum(value: Any, allowed: set[str], default: Optional[str] = None) -> Optional[str]:
    if value is None:
        return default
    value = str(value).strip().lower()
    return value if value in allowed else default


def _normalize_int(value: Any) -> Optional[int]:
    if value in (None, "", [], {}):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _normalize_float(value: Any) -> Optional[float]:
    if value in (None, "", [], {}):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _clean_text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    text = str(value).strip()
    return text or default


def _normalize_datetime(value: Any) -> Optional[str]:
    dt = parse_iso_datetime(value)
    if not dt:
        return None
    return format_datetime_iso(dt)


def _normalize_string_list(value: Any) -> List[str]:
    if value in (None, "", [], {}):
        return []
    if not isinstance(value, list):
        value = [value]
    cleaned = []
    for item in value:
        text = _clean_text(item)
        if text:
            cleaned.append(text)
    return list(dict.fromkeys(cleaned))


def _normalize_color(value: Any) -> Optional[str]:
    text = _clean_text(value)
    if not text:
        return None
    if text.startswith("#") and len(text) in {4, 7, 9}:
        return text
    return None


def _json_loads_loose(content: str) -> Optional[dict]:
    parsed = _extract_json(content)
    if parsed is None:
        return None
    return parsed


def _build_prompt(text: str, timezone_name: Optional[str], config: LLMParserConfig, entity_context: Dict[str, List[Dict[str, Any]]]) -> str:
    provider_label = _provider_defaults(config.provider)[1]
    return (
        "You convert reminder text into strict JSON for KeepUp. "
        "Return one JSON object only, with no markdown, prose, code fences, or trailing text. "
        "Use the user's timezone when interpreting dates. "
        f"Timezone: {timezone_name or 'UTC'}\n"
        f"Provider preset: {provider_label}\n"
        "Required keys: title, description, due_date, eta, color, priority, difficulty, points, estimated_hours, is_recurring, rrule, follow_up_interval_minutes, follow_up_duration_minutes, person_names, tag_names.\n"
        "Field rules:\n"
        "- title: short, task-focused string.\n"
        "- description: optional longer context or null.\n"
        "- due_date / eta: ISO 8601 UTC strings or null.\n"
        "- color: hex color string or null.\n"
        "- priority: low, normal, or high.\n"
        "- difficulty: easy, medium, hard, or null.\n"
        "- points / estimated_hours / follow_up_*: integers or null.\n"
        "- is_recurring: boolean.\n"
        "- rrule: RFC 5545 RRULE string or null.\n"
        "- person_names / tag_names: arrays of strings.\n"
        "Rules:\n"
        "- Prefer explicit null for unknown values instead of guessing.\n"
        "- Only include recurrence when the text clearly repeats.\n"
        "- Prefer ISO UTC timestamps over local times.\n"
        "- Do not invent assigned_by_id, completed_by_id, or database IDs.\n"
        "- Use the known people/tags when possible, but keep names as strings.\n"
        f"Schema reference: {json.dumps(_json_schema_hint(), ensure_ascii=False)}\n"
        f"Known people: {json.dumps(entity_context['people'], ensure_ascii=False)}\n"
        f"Known tags: {json.dumps(entity_context['tags'], ensure_ascii=False)}\n"
        f"Reminder text: {text}"
    )


def _json_schema_hint() -> Dict[str, Any]:
    return {
        "type": "object",
        "required": [
            "title",
            "description",
            "due_date",
            "eta",
            "color",
            "priority",
            "difficulty",
            "points",
            "estimated_hours",
            "is_recurring",
            "rrule",
            "follow_up_interval_minutes",
            "follow_up_duration_minutes",
            "person_names",
            "tag_names",
        ],
        "additionalProperties": False,
        "properties": {
            "title": {"type": "string"},
            "description": {"type": ["string", "null"]},
            "due_date": {"type": ["string", "null"]},
            "eta": {"type": ["string", "null"]},
            "color": {"type": ["string", "null"]},
            "priority": {"type": "string", "enum": ["low", "normal", "high"]},
            "difficulty": {"type": ["string", "null"], "enum": ["easy", "medium", "hard", None]},
            "points": {"type": ["integer", "null"]},
        "estimated_hours": {"type": ["integer", "null"]},
            "is_recurring": {"type": "boolean"},
            "rrule": {"type": ["string", "null"]},
            "follow_up_interval_minutes": {"type": ["integer", "null"]},
            "follow_up_duration_minutes": {"type": ["integer", "null"]},
            "person_names": {"type": "array", "items": {"type": "string"}},
            "tag_names": {"type": "array", "items": {"type": "string"}},
        },
    }


def _extract_json(content: str) -> Optional[dict]:
    if not content:
        return None
    content = content.strip()
    if content.startswith("```"):
        content = content.strip("`")
        if content.lower().startswith("json"):
            content = content[4:].strip()
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        start = content.find("{")
        end = content.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(content[start : end + 1])
            except json.JSONDecodeError:
                return None
        return None


def _resolve_entities(db, names: List[str], kind: str) -> List[int]:
    if not names:
        return []
    resolved: List[int] = []
    for raw_name in names:
        name = str(raw_name or "").strip()
        if not name:
            continue
        if kind == "person":
            entity = crud.find_closest_person(name, db)
        else:
            entity = crud.find_closest_tag(name, db)
        if entity and getattr(entity, "id", None) is not None:
            resolved.append(int(entity.id))
    return list(dict.fromkeys(resolved))


def _call_ollama(config: LLMParserConfig, prompt: str) -> str:
    base = config.base_url.rstrip('/') or 'http://localhost:11434'
    url = f"{base}/api/chat"
    payload = {
        "model": config.model,
        "messages": [
            {"role": "system", "content": "You are a strict JSON parser for reminders."},
            {"role": "user", "content": prompt},
        ],
        "stream": False,
        "options": {
            "temperature": config.temperature,
            "top_p": config.top_p,
            "num_predict": config.max_tokens,
        },
    }
    if config.top_k is not None:
        payload["options"]["top_k"] = config.top_k
    if config.repeat_penalty is not None:
        payload["options"]["repeat_penalty"] = config.repeat_penalty
    if config.json_mode:
        payload["format"] = "json"
    resp = requests.post(url, json=payload, timeout=config.timeout_seconds)
    resp.raise_for_status()
    data = resp.json()
    return (data.get("message") or {}).get("content") or ""


def _call_openai_compatible(config: LLMParserConfig, prompt: str, provider: str) -> str:
    base = config.base_url.rstrip('/')
    if not base:
        raise ValueError("LLM base URL is required for non-Ollama providers")
    url = f"{base}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"
    if provider == "openrouter":
        referer = _env_first("KEEPUP_OPENROUTER_REFERER", "OPENROUTER_SITE_URL")
        title = _env_first("KEEPUP_OPENROUTER_TITLE", "OPENROUTER_APP_NAME")
        if referer:
            headers["HTTP-Referer"] = referer
        if title:
            headers["X-Title"] = title
        else:
            headers["X-Title"] = "KeepUp Reminders"
    payload = {
        "model": config.model,
        "messages": [
            {"role": "system", "content": "You are a strict JSON parser for reminders."},
            {"role": "user", "content": prompt},
        ],
        "temperature": config.temperature,
        "top_p": config.top_p,
        "max_tokens": config.max_tokens,
    }
    if config.json_mode:
        payload["response_format"] = {"type": "json_object"}
    resp = requests.post(url, headers=headers, json=payload, timeout=config.timeout_seconds)
    resp.raise_for_status()
    data = resp.json()
    return data["choices"][0]["message"]["content"]


def _call_anthropic(config: LLMParserConfig, prompt: str) -> str:
    base = config.base_url.rstrip('/') or 'https://api.anthropic.com/v1'
    url = f"{base}/messages"
    headers = {
        "Content-Type": "application/json",
        "anthropic-version": "2023-06-01",
    }
    if config.api_key:
        headers["x-api-key"] = config.api_key
    payload = {
        "model": config.model,
        "max_tokens": config.max_tokens,
        "temperature": config.temperature,
        "top_p": config.top_p,
        "system": "You are a strict JSON parser for reminders.",
        "messages": [{"role": "user", "content": prompt}],
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=config.timeout_seconds)
    resp.raise_for_status()
    data = resp.json()
    parts = data.get("content") or []
    return "".join(part.get("text", "") for part in parts if isinstance(part, dict))


def _call_gemini(config: LLMParserConfig, prompt: str) -> str:
    base = config.base_url.rstrip('/') or 'https://generativelanguage.googleapis.com/v1beta'
    key = config.api_key or _env_first("GEMINI_API_KEY", "GOOGLE_API_KEY")
    if not key:
        raise ValueError("Gemini API key is required")
    url = f"{base}/models/{config.model}:generateContent"
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": config.temperature,
            "topP": config.top_p,
            "maxOutputTokens": config.max_tokens,
        },
    }
    if config.top_k is not None:
        payload["generationConfig"]["topK"] = config.top_k
    if config.json_mode:
        payload["generationConfig"]["responseMimeType"] = "application/json"
    resp = requests.post(
        url,
        headers={"x-goog-api-key": key},
        json=payload,
        timeout=config.timeout_seconds,
    )
    resp.raise_for_status()
    data = resp.json()
    candidates = data.get("candidates") or []
    if not candidates:
        return ""
    content = candidates[0].get("content") or {}
    parts = content.get("parts") or []
    return "".join(part.get("text", "") for part in parts if isinstance(part, dict))


def _normalize_payload(payload: dict, built_in: dict, text: str, db) -> dict:
    reminder = dict(built_in or {})
    if not isinstance(payload, dict):
        payload = {}

    reminder["title"] = _clean_text(payload.get("title") or reminder.get("title") or "Reminder", "Reminder")
    reminder["description"] = payload.get("description", reminder.get("description"))
    reminder["parsed_text"] = text
    reminder["due_date"] = _normalize_datetime(payload.get("due_date")) or reminder.get("due_date")
    reminder["eta"] = _normalize_datetime(payload.get("eta")) or reminder.get("eta")
    reminder["color"] = _normalize_color(payload.get("color")) or reminder.get("color")
    reminder["priority"] = _normalize_enum(payload.get("priority"), {"low", "normal", "high"}, reminder.get("priority", "normal"))
    reminder["difficulty"] = _normalize_enum(payload.get("difficulty"), {"easy", "medium", "hard"}, reminder.get("difficulty"))
    reminder["points"] = _normalize_int(payload.get("points")) if payload.get("points") is not None else reminder.get("points")
    reminder["estimated_hours"] = _normalize_int(payload.get("estimated_hours")) if payload.get("estimated_hours") is not None else reminder.get("estimated_hours")
    reminder["is_recurring"] = bool(payload.get("is_recurring", reminder.get("is_recurring", False)))
    reminder["rrule"] = _clean_text(payload.get("rrule")) or reminder.get("rrule")
    reminder["follow_up_interval_minutes"] = _normalize_int(payload.get("follow_up_interval_minutes")) if payload.get("follow_up_interval_minutes") is not None else reminder.get("follow_up_interval_minutes")
    reminder["follow_up_duration_minutes"] = _normalize_int(payload.get("follow_up_duration_minutes")) if payload.get("follow_up_duration_minutes") is not None else reminder.get("follow_up_duration_minutes")
    reminder["completed"] = False

    person_names = _normalize_string_list(payload.get("person_names"))
    tag_names = _normalize_string_list(payload.get("tag_names"))

    llm_person_ids = _resolve_entities(db, person_names, "person")
    llm_tag_ids = _resolve_entities(db, tag_names, "tag")

    built_person_ids = list(reminder.get("person_ids") or [])
    built_tag_ids = list(reminder.get("tag_ids") or [])
    reminder["person_ids"] = list(dict.fromkeys([*built_person_ids, *llm_person_ids]))
    reminder["tag_ids"] = list(dict.fromkeys([*built_tag_ids, *llm_tag_ids]))

    # Keep only schema-sanctioned keys from the model output, but preserve any
    # values already produced by the built-in parser.
    reminder["description"] = reminder.get("description") if reminder.get("description") is not None else None

    # If the LLM populated a due date, keep follow-up defaults consistent with the
    # built-in parser behavior by retaining any parser-provided values.
    return reminder


def _sanitize_llm_payload(payload: Any) -> dict:
    if not isinstance(payload, dict):
        return {}
    allowed = {
        "title",
        "description",
        "due_date",
        "eta",
        "color",
        "priority",
        "difficulty",
        "points",
        "estimated_hours",
        "is_recurring",
        "rrule",
        "follow_up_interval_minutes",
        "follow_up_duration_minutes",
        "person_names",
        "tag_names",
    }
    return {key: payload.get(key) for key in allowed if key in payload}


def parse_reminder_with_llm(text: str, db, timezone: Optional[str] = None) -> Tuple[Dict[str, Any], str]:
    """Parse reminder text using the configured LLM, with fallback to the built-in parser."""
    config = load_llm_parser_config(db)
    built_in_reminder, built_in_summary = _built_in_parse(text, db, timezone=timezone)

    if config.mode != "llm":
        return built_in_reminder, built_in_summary

    try:
        prompt = _build_prompt(text, timezone, config, _entity_context(db))
        provider = (config.provider or "ollama").strip().lower()
        timeout = config.timeout_seconds

        if not config.model:
            raise ValueError("LLM model is required when parser_mode is llm")

        if provider == "ollama":
            content = _call_ollama(config, prompt)
        elif provider in {"openai", "openai_compatible", "localai", "lmstudio", "vllm", "openrouter", "groq"}:
            content = _call_openai_compatible(config, prompt, provider)
        elif provider == "anthropic":
            content = _call_anthropic(config, prompt)
        elif provider == "gemini":
            content = _call_gemini(config, prompt)
        else:
            raise ValueError(f"Unsupported LLM provider: {provider}")

        parsed = _sanitize_llm_payload(_json_loads_loose(content))
        if not parsed:
            raise ValueError("LLM did not return valid JSON")
        reminder = _normalize_payload(parsed, built_in_reminder, text, db)
        summary = f"LLM parser ({config.provider}:{config.model or 'unknown model'})"
        return reminder, summary
    except Exception as exc:
        provider = (config.provider or "configured LLM provider").strip().lower()
        if config.fallback_to_builtin:
            _LOGGER.warning(
                "LLM parsing failed for provider %s (%s); using built-in fallback",
                provider,
                type(exc).__name__,
            )
            return built_in_reminder, "Built-in parser fallback after LLM request failure"
        _LOGGER.error(
            "LLM parsing failed for provider %s (%s); built-in fallback is disabled",
            provider,
            type(exc).__name__,
        )
        raise RuntimeError(f"{provider} parser request failed") from None
