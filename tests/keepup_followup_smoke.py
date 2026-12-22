#!/usr/bin/env python3
"""Smoke tests for KeepUp follow-up ambiguity handling."""

from __future__ import annotations

import importlib.util
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
MAIN_PATH = ROOT / "keepup_reminder" / "app" / "main.py"


class _DummyModule(types.ModuleType):
    def __getattr__(self, name):
        placeholder = type(name, (), {})
        setattr(self, name, placeholder)
        return placeholder


def install_stubs():
    sqlalchemy = types.ModuleType("sqlalchemy")
    sqlalchemy.__path__ = []
    sqlalchemy_orm = types.ModuleType("sqlalchemy.orm")
    sqlalchemy_orm.Session = object
    sqlalchemy_orm.joinedload = lambda *args, **kwargs: None
    sys.modules["sqlalchemy"] = sqlalchemy
    sys.modules["sqlalchemy.orm"] = sqlalchemy_orm

    dateutil = types.ModuleType("dateutil")
    dateutil.__path__ = []
    dateutil_tz = types.ModuleType("dateutil.tz")
    dateutil_tz.gettz = lambda *args, **kwargs: None
    sys.modules["dateutil"] = dateutil
    sys.modules["dateutil.tz"] = dateutil_tz

    tzlocal = types.ModuleType("tzlocal")
    tzlocal.get_localzone = lambda: None
    sys.modules["tzlocal"] = tzlocal

    requests = types.ModuleType("requests")
    sys.modules["requests"] = requests

    pydantic = types.ModuleType("pydantic")
    class BaseModel:
        def __init__(self, **kwargs):
            for k, v in kwargs.items():
                setattr(self, k, v)
    pydantic.BaseModel = BaseModel
    sys.modules["pydantic"] = pydantic

    fastapi = types.ModuleType("fastapi")

    class _App:
        def __init__(self, *args, **kwargs):
            pass

        def mount(self, *args, **kwargs):
            return None

        def __getattr__(self, name):
            def wrapper(*args, **kwargs):
                def deco(fn):
                    return fn
                return deco
            return wrapper

        def post(self, *args, **kwargs):
            def deco(fn):
                return fn
            return deco

        def get(self, *args, **kwargs):
            def deco(fn):
                return fn
            return deco

    fastapi.FastAPI = _App
    fastapi.Depends = lambda *args, **kwargs: None
    fastapi.HTTPException = type("HTTPException", (), {})
    fastapi.status = _DummyModule("fastapi.status")
    fastapi.Request = object
    fastapi.Body = lambda *args, **kwargs: None
    fastapi.BackgroundTasks = object
    sys.modules["fastapi"] = fastapi

    fastapi_responses = types.ModuleType("fastapi.responses")
    class _Response:
        def __init__(self, *args, **kwargs):
            pass
    fastapi_responses.HTMLResponse = _Response
    fastapi_responses.JSONResponse = _Response
    fastapi_responses.Response = _Response
    sys.modules["fastapi.responses"] = fastapi_responses

    fastapi_static = types.ModuleType("fastapi.staticfiles")
    class _StaticFiles:
        def __init__(self, *args, **kwargs):
            pass
    fastapi_static.StaticFiles = _StaticFiles
    sys.modules["fastapi.staticfiles"] = fastapi_static

    app_pkg = types.ModuleType("app")
    app_pkg.__path__ = []

    models = _DummyModule("app.models")
    models.SessionLocal = lambda: None
    schemas = _DummyModule("app.schemas")
    crud = _DummyModule("app.crud")
    crud.patch_reminder_complete = lambda *args, **kwargs: None
    crud.find_closest_person = lambda *args, **kwargs: None
    crud.find_closest_tag = lambda *args, **kwargs: None
    parser = _DummyModule("app.parser")
    parser.parse_reminder_text = lambda *args, **kwargs: ({"due_date": None, "tag_ids": []}, "")
    utils = _DummyModule("app.utils")
    utils.parse_iso_datetime = lambda value: value
    utils.format_backend_datetime = lambda value: value

    sys.modules["app"] = app_pkg
    sys.modules["app.models"] = models
    sys.modules["app.schemas"] = schemas
    sys.modules["app.crud"] = crud
    sys.modules["app.parser"] = parser
    sys.modules["app.utils"] = utils


def load_main():
    install_stubs()
    spec = importlib.util.spec_from_file_location("app.main", MAIN_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules["app.main"] = module
    spec.loader.exec_module(module)
    return module


def test_explicit_tag_reply_heuristic():
    mod = load_main()
    assert mod._looks_like_explicit_tag_reply("work and home") is True
    assert mod._looks_like_explicit_tag_reply("work, home") is True
    assert mod._looks_like_explicit_tag_reply("milk tomorrow") is False
    assert mod._looks_like_explicit_tag_reply("work") is True
    assert mod._looks_like_explicit_tag_reply("pay rent") is False


def test_ambiguous_followup_does_not_force_tags():
    mod = load_main()
    mod.parse_reminder_text = lambda text, db, timezone=None: ({"due_date": "2026-05-07T15:00:00+00:00", "tag_ids": [99]}, "parsed")
    req = mod.ParseFollowupRequest(text="milk tomorrow", missing_due_date=True, missing_tags=True)
    out = mod.parse_followup_reply(req, db=object())
    assert out["update"] == {"due_date": "2026-05-07T15:00:00+00:00"}, out


def test_titleish_followup_does_not_force_tags():
    mod = load_main()
    mod.parse_reminder_text = lambda text, db, timezone=None: ({"due_date": None, "tag_ids": [99]}, "parsed")
    req = mod.ParseFollowupRequest(text="pay rent home", missing_tags=True)
    out = mod.parse_followup_reply(req, db=object())
    assert out["update"] == {}, out


def test_people_followup_is_supported():
    mod = load_main()
    mod.parse_reminder_text = lambda text, db, timezone=None: ({"due_date": None, "tag_ids": [], "person_ids": [7, 8]}, "parsed")
    req = mod.ParseFollowupRequest(text="jamie and alex", missing_people=True)
    out = mod.parse_followup_reply(req, db=object())
    assert out["update"] == {"person_ids": [7, 8]}, out


def test_integration_followups_are_isolated_by_conversation():
    source = (ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder" / "__init__.py").read_text(encoding="utf-8")
    registration = source.split("async def handle_register_followup", 1)[1].split(
        "def _get_active_pending_followup", 1
    )[0]
    processor = source.split("async def handle_process_followup_reply", 1)[1].split(
        "hass.services.async_register(\n        DOMAIN,\n        \"process_followup_reply\"", 1
    )[0]
    assert "state.clear()" not in registration
    assert 'f"conversation:{conversation_key}"' in registration
    assert "not (conversation_id or reminder_id)" in processor
    assert "_find_pending_followup_key(" in processor
    manage = source.split("async def handle_manage_reminder", 1)[1].split(
        "# Register the service", 1
    )[0]
    assert 'call.data.get("action", "complete")' in manage
    assert 'call.data.get("postpone_hours")' in manage
    assert "if action == \"postpone\" and postpone_hours is None" in manage


def test_followup_lookup_requires_conversation_and_reminder_ids_to_agree():
    source = (ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder" / "__init__.py").read_text(encoding="utf-8")
    lookup = source.split("def _find_pending_followup_key", 1)[1].split(
        "hass.services.async_register(\n        DOMAIN,\n        \"register_followup\"", 1
    )[0]
    assert "if reminder_id is not None" in lookup
    assert 'str(pending_value.get("reminder_id")) != str(reminder_id).strip()' in lookup


def main():
    test_explicit_tag_reply_heuristic()
    test_ambiguous_followup_does_not_force_tags()
    test_titleish_followup_does_not_force_tags()
    test_people_followup_is_supported()
    print("OK")


if __name__ == "__main__":
    main()
