#!/usr/bin/env python3
"""Smoke tests for the LLM parser wrapper.

This keeps the heavy Home Assistant / database dependencies stubbed so we can
check the wrapper import path and built-in fallback behavior directly.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import pathlib
import os
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
PARSER_PATH = ROOT / "keepup_reminder" / "app" / "llm_parser.py"


class FixedOffsetTZ(dt.tzinfo):
    def __init__(self, hours: int = -5):
        self._offset = dt.timedelta(hours=hours)

    def utcoffset(self, _dt):
        return self._offset

    def dst(self, _dt):
        return dt.timedelta(0)

    def tzname(self, _dt):
        return "Fixed"

    def localize(self, naive_dt: dt.datetime):
        return naive_dt.replace(tzinfo=self)


class FixedDateTime(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        base = dt.datetime(2026, 5, 6, 10, 0, tzinfo=dt.timezone.utc)  # Wednesday
        return base.astimezone(tz) if tz else base.replace(tzinfo=None)


def install_stubs():
    pytz = types.ModuleType("pytz")
    pytz.UTC = dt.timezone.utc
    pytz.tzinfo = types.SimpleNamespace(BaseTzInfo=dt.tzinfo)
    pytz.timezone = lambda _name: FixedOffsetTZ(-5)
    sys.modules["pytz"] = pytz

    dateparser = types.ModuleType("dateparser")
    dateparser.parse = lambda *args, **kwargs: None
    sys.modules["dateparser"] = dateparser

    tzlocal = types.ModuleType("tzlocal")
    tzlocal.get_localzone = lambda: FixedOffsetTZ(-5)
    sys.modules["tzlocal"] = tzlocal

    sqlalchemy = types.ModuleType("sqlalchemy")
    sqlalchemy.__path__ = []
    sqlalchemy_orm = types.ModuleType("sqlalchemy.orm")
    sqlalchemy_orm.Session = object
    sys.modules["sqlalchemy"] = sqlalchemy
    sys.modules["sqlalchemy.orm"] = sqlalchemy_orm

    pkg = types.ModuleType("app")
    pkg.__path__ = [str(ROOT / "keepup_reminder" / "app")]
    models = types.ModuleType("app.models")
    crud = types.ModuleType("app.crud")
    utils = types.ModuleType("app.utils")
    utils.parse_iso_datetime = lambda value: dt.datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    utils.format_datetime_iso = lambda value: value.astimezone(dt.timezone.utc).isoformat() if getattr(value, "tzinfo", None) else value.replace(tzinfo=dt.timezone.utc).isoformat()
    utils.normalize_timezone_name = lambda value: (value or "UTC").rsplit(" - ", 1)[-1]

    class Person:
        pass

    class PersonAlias:
        pass

    class Tag:
        pass

    class TagAlias:
        pass

    models.Person = Person
    models.PersonAlias = PersonAlias
    models.Tag = Tag
    models.TagAlias = TagAlias
    crud.get_setting = lambda db, key, default="": "built_in" if key == "parser_mode" else default
    crud.find_closest_person = lambda name, db: None
    crud.find_closest_tag = lambda name, db: None
    sys.modules["app"] = pkg
    sys.modules["app.models"] = models
    sys.modules["app.crud"] = crud
    sys.modules["app.utils"] = utils


def load_llm_module():
    install_stubs()
    spec = importlib.util.spec_from_file_location("app.llm_parser", PARSER_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules["app.llm_parser"] = module
    spec.loader.exec_module(module)
    module.datetime = FixedDateTime
    return module


class Q:
    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return []


class DummyDB:
    def __init__(self, settings=None):
        self.settings = settings or {}

    def query(self, _model):
        return Q()


def test_gemini_api_key_is_sent_in_header_not_url():
    from types import SimpleNamespace

    mod = load_llm_module()
    calls = []

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}

    mod.requests.post = lambda url, **kwargs: (calls.append((url, kwargs)) or Response())
    config = SimpleNamespace(
        base_url="", api_key="private-test-key", model="gemini-test", temperature=0.2,
        top_p=0.9, max_tokens=64, top_k=None, json_mode=False, timeout_seconds=5,
    )

    mod._call_gemini(config, "parse this")

    url, kwargs = calls[0]
    assert "private-test-key" not in url
    assert kwargs["headers"]["x-goog-api-key"] == "private-test-key"


def test_provider_error_text_is_not_returned_in_fallback_summary():
    from types import SimpleNamespace

    mod = load_llm_module()
    config = SimpleNamespace(
        mode="llm", fallback_to_builtin=True, model="gemini-test", provider="gemini",
        base_url="", api_key="private-test-key", timeout_seconds=1,
    )
    mod.load_llm_parser_config = lambda _db: config
    mod._built_in_parse = lambda *args, **kwargs: ({"title": "safe"}, "built-in")
    mod._entity_context = lambda _db: {"people": [], "tags": []}
    mod._call_gemini = lambda *args: (_ for _ in ()).throw(
        RuntimeError("https://api.invalid/?key=private-test-key")
    )

    parsed, summary = mod.parse_reminder_with_llm("task", DummyDB())

    assert parsed["title"] == "safe"
    assert "private-test-key" not in summary
    assert "https://api.invalid" not in summary


def test_env_api_key_loading():
    mod = load_llm_module()
    old = os.environ.get("KEEPUP_PARSER_API_KEY")
    try:
        os.environ["KEEPUP_PARSER_API_KEY"] = "secret-123"
        cfg = mod.load_llm_parser_config(DummyDB())
        assert cfg.api_key == "secret-123"
        assert cfg.top_p == 0.95
    finally:
        if old is None:
            os.environ.pop("KEEPUP_PARSER_API_KEY", None)
        else:
            os.environ["KEEPUP_PARSER_API_KEY"] = old


def test_config_knobs():
    mod = load_llm_module()
    original = mod.crud.get_setting
    try:
        values = {
            "parser_mode": "llm",
            "parser_provider": "ollama",
            "parser_top_p": "0.7",
            "parser_top_k": "42",
            "parser_repeat_penalty": "1.2",
        }
        mod.crud.get_setting = lambda _db, key, default='': values.get(key, default)
        cfg = mod.load_llm_parser_config(DummyDB())
        assert cfg.top_p == 0.7
        assert cfg.top_k == 42
        assert cfg.repeat_penalty == 1.2
    finally:
        mod.crud.get_setting = original


def test_payload_sanitizing():
    mod = load_llm_module()
    cleaned = mod._sanitize_llm_payload({
        "title": "Task",
        "unexpected": "drop-me",
        "person_names": ["John"],
    })
    assert cleaned == {"title": "Task", "person_names": ["John"]}


def test_llm_wrapper_built_in_mode():
    mod = load_llm_module()
    parsed, summary = mod.parse_reminder_with_llm("buy milk tomorrow", DummyDB(), timezone="America/Chicago")
    assert parsed["title"]
    assert parsed["due_date"], (parsed, summary)
    assert summary


def test_wrapper_honors_disabled_fallback():
    llm = load_llm_module()
    values = {
        "parser_mode": "llm",
        "parser_fallback_to_builtin": "false",
        "parser_model": "",
    }
    llm.crud.get_setting = lambda _db, key, default="": values.get(key, default)
    llm_builtin_calls = []
    llm._built_in_parse = lambda *args, **kwargs: (llm_builtin_calls.append(1) or {"title": "built-in"}, "built-in")
    llm._entity_context = lambda _db: {"people": [], "tags": []}
    sys.modules["app.llm_parser"] = llm

    spec = importlib.util.spec_from_file_location(
        "app.parser", ROOT / "keepup_reminder" / "app" / "parser.py"
    )
    parser = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules["app.parser"] = parser
    spec.loader.exec_module(parser)

    outer_fallback_calls = []
    parser.ReminderParser.parse = lambda self, text: (outer_fallback_calls.append(1) or {"title": "outer fallback"}, "fallback")

    try:
        parser.parse_reminder_text("test", DummyDB())
    except RuntimeError as exc:
        assert "parser request failed" in str(exc)
        assert "model is required" not in str(exc)
    else:
        raise AssertionError("disabled parser fallback must propagate a sanitized LLM failure")

    assert len(llm_builtin_calls) == 1
    assert outer_fallback_calls == []


def test_wrapper_honors_enabled_fallback_once():
    llm = load_llm_module()
    values = {
        "parser_mode": "llm",
        "parser_fallback_to_builtin": "true",
        "parser_model": "",
    }
    llm.crud.get_setting = lambda _db, key, default="": values.get(key, default)
    llm_builtin_calls = []
    llm._built_in_parse = lambda *args, **kwargs: (llm_builtin_calls.append(1) or {"title": "built-in"}, "built-in")
    llm._entity_context = lambda _db: {"people": [], "tags": []}
    sys.modules["app.llm_parser"] = llm

    spec = importlib.util.spec_from_file_location(
        "app.parser", ROOT / "keepup_reminder" / "app" / "parser.py"
    )
    parser = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules["app.parser"] = parser
    spec.loader.exec_module(parser)

    parsed, summary = parser.parse_reminder_text("test", DummyDB())
    assert parsed["title"] == "built-in"
    assert "fallback" in summary.lower()
    assert llm_builtin_calls == [1]


def main():
    test_env_api_key_loading()
    test_config_knobs()
    test_payload_sanitizing()
    test_llm_wrapper_built_in_mode()
    test_wrapper_honors_disabled_fallback()
    test_wrapper_honors_enabled_fallback_once()
    print("OK")


if __name__ == "__main__":
    main()
