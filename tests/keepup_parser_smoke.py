#!/usr/bin/env python3
"""Smoke tests for KeepUp reminder date parsing.

This stubs the heavy Home Assistant / database dependencies so we can check the
parser's weekday and time handling directly.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import importlib.util
import pathlib
import sys
import time
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
PARSER_PATH = ROOT / "keepup_reminder" / "app" / "parser.py"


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
    pkg.__path__ = []
    models = types.ModuleType("app.models")
    utils = types.ModuleType("app.utils")
    utils.normalize_timezone_name = lambda value: (value or "UTC").rsplit(" - ", 1)[-1]

    class Person:  # noqa: D401 - tiny stub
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
    sys.modules["app"] = pkg
    sys.modules["app.models"] = models
    sys.modules["app.utils"] = utils


def load_parser_module():
    install_stubs()
    spec = importlib.util.spec_from_file_location("app.parser", PARSER_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules["app.parser"] = module
    spec.loader.exec_module(module)
    module.datetime = FixedDateTime
    return module


class StubObj:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class DummyDB:
    def query(self, _model):
        raise AssertionError("query() should not be called in this smoke test")


def _local_date(utc_dt):
    return utc_dt.astimezone(FixedOffsetTZ(-5)).date().isoformat()


def test_weekday_parsing():
    mod = load_parser_module()
    mod.ReminderParser._load_entities = lambda self: None
    parser = mod.ReminderParser(DummyDB(), timezone="America/Chicago", debug=False)
    parser.people = []
    parser.person_aliases = []
    parser.tags = []
    parser.tag_aliases = []

    samples = {
        "Thursday": "2026-05-07",
        "next Thursday": "2026-05-07",
        "Thursday at 11": "2026-05-07",
        "Friday at 11:30 pm": "2026-05-08",
        "Friday 11:30 pm": "2026-05-08",
        "Friday 11 pm": "2026-05-08",
        "Friday 11 p.m.": "2026-05-08",
        "8pm": "2026-05-06",
        "at 8pm": "2026-05-06",
        "tomorrow at 9": "2026-05-07",
        "tomorrow 9 pm": "2026-05-07",
        "tomorrow 9 p.m.": "2026-05-07",
    }
    for text, expected_date in samples.items():
        parsed, summary = parser.parse(text)
        assert parsed["due_date"], (text, summary)
        assert _local_date(mod.datetime.fromisoformat(parsed["due_date"])) == expected_date, (text, parsed["due_date"], summary)


def test_tag_only_followup():
    mod = load_parser_module()
    mod.ReminderParser._load_entities = lambda self: None
    parser = mod.ReminderParser(DummyDB(), timezone="America/Chicago", debug=False)
    parser.people = []
    parser.person_aliases = []
    parser.tags = [StubObj(id=1, name="work"), StubObj(id=2, name="home")]
    parser.tag_aliases = []

    parsed, summary = parser.parse("work and home")
    assert parsed["tag_ids"] == [1, 2], (parsed, summary)
    assert parsed["due_date"] is None


def test_weekday_time_with_tag():
    mod = load_parser_module()
    mod.ReminderParser._load_entities = lambda self: None
    parser = mod.ReminderParser(DummyDB(), timezone="America/Chicago", debug=False)
    parser.people = []
    parser.person_aliases = []
    parser.tags = [StubObj(id=1, name="work"), StubObj(id=2, name="home")]
    parser.tag_aliases = []

    parsed, summary = parser.parse("work Friday 11 p.m.")
    assert parsed["tag_ids"] == [1], (parsed, summary)
    assert parsed["due_date"], (parsed, summary)
    assert _local_date(mod.datetime.fromisoformat(parsed["due_date"])) == "2026-05-08", (parsed, summary)


def test_bare_time_with_text():
    mod = load_parser_module()
    mod.ReminderParser._load_entities = lambda self: None
    parser = mod.ReminderParser(DummyDB(), timezone="America/Chicago", debug=False)
    parser.people = []
    parser.person_aliases = []
    parser.tags = []
    parser.tag_aliases = []

    parsed, summary = parser.parse("8pm set the reminder to 9pm")
    assert parsed["due_date"], (parsed, summary)
    assert _local_date(mod.datetime.fromisoformat(parsed["due_date"])) == "2026-05-06", (parsed, summary)


def test_weekday_morning():
    mod = load_parser_module()
    mod.ReminderParser._load_entities = lambda self: None
    parser = mod.ReminderParser(DummyDB(), timezone="America/Chicago", debug=False)
    parser.people = []
    parser.person_aliases = []
    parser.tags = []
    parser.tag_aliases = []

    parsed, summary = parser.parse("next Thursday morning")
    assert parsed["due_date"], (parsed, summary)
    assert _local_date(mod.datetime.fromisoformat(parsed["due_date"])) == "2026-05-07", (parsed, summary)


def test_informal_relative_time():
    mod = load_parser_module()
    mod.ReminderParser._load_entities = lambda self: None
    parser = mod.ReminderParser(DummyDB(), timezone="America/Chicago", debug=False)
    parser.people = []
    parser.person_aliases = []
    parser.tags = []
    parser.tag_aliases = []

    cases = {
        "this afternoon": "2026-05-06",
        "later today": "2026-05-06",
    }
    for text, expected_date in cases.items():
        parsed, summary = parser.parse(text)
        assert parsed["due_date"], (text, summary)
        assert _local_date(mod.datetime.fromisoformat(parsed["due_date"])) == expected_date, (text, parsed["due_date"], summary)


def test_short_relative_time():
    mod = load_parser_module()
    mod.ReminderParser._load_entities = lambda self: None
    parser = mod.ReminderParser(DummyDB(), timezone="America/Chicago", debug=False)
    parser.people = []
    parser.person_aliases = []
    parser.tags = []
    parser.tag_aliases = []

    parsed, summary = parser.parse("in a bit")
    assert parsed["due_date"], (parsed, summary)
    dt_utc = mod.datetime.fromisoformat(parsed["due_date"])
    assert (dt_utc.hour, dt_utc.minute) == (10, 15), (parsed, summary)

    parsed, summary = parser.parse("soon")
    assert parsed["due_date"], (parsed, summary)
    dt_utc = mod.datetime.fromisoformat(parsed["due_date"])
    assert (dt_utc.hour, dt_utc.minute) == (10, 30), (parsed, summary)

    # A bare-number time matcher used to grab the "2" and schedule this for
    # 2:00 AM tomorrow instead of two minutes from now.
    parsed, summary = parser.parse("Remind me test in 2 minutes")
    assert parsed["due_date"], (parsed, summary)
    dt_utc = mod.datetime.fromisoformat(parsed["due_date"])
    assert (dt_utc.hour, dt_utc.minute) == (10, 2), (parsed, summary)
    assert parsed["title"] == "Test", (parsed, summary)


def test_async_parser_does_not_block_event_loop():
    mod = load_parser_module()
    parser_finished = __import__("threading").Event()

    def slow_parse(text, db, timezone=None):
        time.sleep(0.05)
        parser_finished.set()
        return {"title": text}, "done"

    mod.parse_reminder_text = slow_parse

    async def run():
        parse_task = asyncio.create_task(mod.parse_reminder_text_async("test", DummyDB()))
        await asyncio.sleep(0.005)
        assert not parser_finished.is_set(), "parser blocked the event loop until it finished"
        return await parse_task

    parsed, summary = asyncio.run(run())
    assert parsed["title"] == "test"
    assert summary == "done"


def test_async_routes_offload_parser_calls():
    import ast

    main_path = ROOT / "keepup_reminder" / "app" / "main.py"
    tree = ast.parse(main_path.read_text())
    async_route_names = {"create_reminder", "update_reminder"}
    routes = {
        node.name: node
        for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name in async_route_names
    }
    assert set(routes) == async_route_names
    for route in routes.values():
        calls = [
            node for node in ast.walk(route)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        ]
        assert any(call.func.id == "parse_reminder_text_async" for call in calls)
        assert all(call.func.id != "parse_reminder_text" for call in calls)


def main():
    test_weekday_parsing()
    test_tag_only_followup()
    test_weekday_time_with_tag()
    test_weekday_morning()
    test_informal_relative_time()
    test_short_relative_time()
    test_async_parser_does_not_block_event_loop()
    test_async_routes_offload_parser_calls()
    print("OK")


if __name__ == "__main__":
    main()
