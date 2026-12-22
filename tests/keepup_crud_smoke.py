#!/usr/bin/env python3
"""Lightweight smoke tests for KeepUp CRUD logic.

Uses import stubs so we can exercise recurring completion behavior without the
full SQLAlchemy/Home Assistant dependency stack installed.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
CRUD_PATH = ROOT / "keepup_reminder" / "app" / "crud.py"


class _DummyModule(types.ModuleType):
    def __getattr__(self, name):
        placeholder = type(name, (), {})
        setattr(self, name, placeholder)
        return placeholder


def install_stubs():
    # sqlalchemy
    sa = types.ModuleType("sqlalchemy")
    sa.and_ = lambda *conditions: ("and", *conditions)
    sa.case = lambda *args, **kwargs: None
    sa.or_ = lambda *conditions: ("or", *conditions)
    sa.__path__ = []
    sa_sql = types.ModuleType("sqlalchemy.sql")
    sa_sql.func = types.SimpleNamespace()
    sa_orm = types.ModuleType("sqlalchemy.orm")
    sa_orm.Session = object
    sa_orm.joinedload = lambda *args, **kwargs: None
    sys.modules["sqlalchemy"] = sa
    sys.modules["sqlalchemy.sql"] = sa_sql
    sys.modules["sqlalchemy.orm"] = sa_orm

    # dateutil
    dateutil = types.ModuleType("dateutil")
    dateutil.__path__ = []
    dateutil_rrule = types.ModuleType("dateutil.rrule")
    dateutil_rrule.rrulestr = lambda *args, **kwargs: None
    sys.modules["dateutil"] = dateutil
    sys.modules["dateutil.rrule"] = dateutil_rrule

    # pytz/tzlocal
    pytz = types.ModuleType("pytz")
    pytz.UTC = dt.timezone.utc
    sys.modules["pytz"] = pytz
    tzlocal = types.ModuleType("tzlocal")
    tzlocal.get_localzone = lambda: dt.timezone.utc
    sys.modules["tzlocal"] = tzlocal

    # local package stubs
    app_pkg = types.ModuleType("app")
    app_pkg.__path__ = []
    app_models = _DummyModule("app.models")
    app_schemas = _DummyModule("app.schemas")
    app_utils = _DummyModule("app.utils")

    class ReminderCompletion:
        reminder_id = object()
        due_date = object()

        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    class Reminder:
        pass

    class Person:
        id = object()

    app_models.ReminderCompletion = ReminderCompletion
    app_models.Reminder = Reminder
    app_models.Person = Person
    app_utils.ensure_utc_datetime = lambda x: x
    app_utils.get_user_configured_timezone = lambda: "UTC"
    app_utils.format_datetime_iso = lambda x: x.isoformat() if x else None

    app_pkg.models = app_models
    app_pkg.schemas = app_schemas
    app_pkg.utils = app_utils

    sys.modules["app"] = app_pkg
    sys.modules["app.models"] = app_models
    sys.modules["app.schemas"] = app_schemas
    sys.modules["app.utils"] = app_utils


def load_crud():
    install_stubs()
    spec = importlib.util.spec_from_file_location("app.crud", CRUD_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules["app.crud"] = module
    spec.loader.exec_module(module)
    return module


class FakeReminder:
    def __init__(self, *, reminder_id=1, due_date=None, recurring=False, rrule=None, completed=True):
        self.id = reminder_id
        self.due_date = due_date
        self.is_recurring = recurring
        self.rrule = rrule
        self.completed = completed
        self.points = 0
        self.completed_by_id = None
        self.completed_at = dt.datetime(2026, 4, 24, 17, 0, tzinfo=dt.timezone.utc) if completed else None


class FakeQuery:
    def filter(self, *_conditions):
        return self

    def first(self):
        return None

    def all(self):
        return []


class FakeDB:
    def __init__(self):
        self.added = []
        self.committed = False
        self.refreshed = []
        self.rolled_back = False

    def query(self, _model):
        return FakeQuery()

    def add(self, obj):
        self.added.append(obj)

    def flush(self):
        pass

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def refresh(self, obj):
        self.refreshed.append(obj)


class FakeRule:
    def __init__(self, occurrences):
        self._occurrences = occurrences

    def __iter__(self):
        return iter(self._occurrences)

    def after(self, _datetime, inc=False):
        future = self._occurrences[-1]
        return future


class FakeDueDateColumn:
    def is_(self, value):
        return ("is", value)

    def __ge__(self, value):
        return ("ge", value)

    def __le__(self, value):
        return ("le", value)


def test_due_date_and_undated_filters_are_inclusive_only_when_combined():
    crud = load_crud()
    crud.models.Reminder.due_date = FakeDueDateColumn()
    start = dt.datetime(2026, 7, 1, tzinfo=dt.timezone.utc)
    end = dt.datetime(2026, 7, 31, tzinfo=dt.timezone.utc)

    assert crud._build_due_date_filter(False, None, None) is None
    assert crud._build_due_date_filter(True, None, None) == ("is", None)
    assert crud._build_due_date_filter(False, start, end) == (
        "and", ("ge", start), ("le", end)
    )
    assert crud._build_due_date_filter(True, start, end) == (
        "or", ("is", None), ("and", ("ge", start), ("le", end))
    )


def test_recurring_completion_advances_and_reopens():
    crud = load_crud()
    now = dt.datetime.now(dt.timezone.utc)
    old_due = now - dt.timedelta(days=1)
    next_due = now + dt.timedelta(days=1)
    reminder = FakeReminder(due_date=old_due, recurring=True, rrule="FREQ=DAILY", completed=False)
    db = FakeDB()

    crud.get_reminder = lambda _db, _id: reminder
    crud.rrulestr = lambda *args, **kwargs: FakeRule([
        now - dt.timedelta(days=1, hours=2),
        next_due,
    ])

    result = crud.patch_reminder_complete(db, 1, True)

    assert result is reminder
    assert reminder.due_date == next_due
    assert reminder.completed is False
    assert reminder.completed_at is None
    assert db.committed is True
    assert db.refreshed == [reminder]
    assert len(db.added) == 1
    completion = db.added[0]
    assert completion.reminder_id == 1
    assert completion.due_date == old_due


def test_incomplete_clears_completion_state():
    crud = load_crud()
    reminder = FakeReminder(due_date=None, recurring=False, rrule=None, completed=True)
    db = FakeDB()

    crud.get_reminder = lambda _db, _id: reminder

    result = crud.patch_reminder_complete(db, 1, False)

    assert result is reminder
    assert reminder.completed is False
    assert reminder.completed_at is None
    assert db.added == []
    assert db.committed is True
    assert db.refreshed == [reminder]


def test_initialize_defaults_migrates_legacy_followup_keys():
    crud = load_crud()
    values = {"followup_enabled": "false", "followup_interval_minutes": "90"}
    crud.get_setting = lambda _db, key, default=None: values.get(key, default)
    crud.set_setting = lambda _db, key, value, description=None: values.__setitem__(key, value)

    crud.initialize_default_settings(object())

    assert values["default_followup_enabled"] == "false"
    assert values["default_followup_interval_minutes"] == "90"
    assert values["default_followup_duration_minutes"] == "1440"


def test_initialize_defaults_keeps_existing_canonical_values():
    crud = load_crud()
    values = {
        "followup_enabled": "true",
        "followup_interval_minutes": "90",
        "default_followup_enabled": "false",
        "default_followup_interval_minutes": "30",
        "default_followup_duration_minutes": "600",
    }
    crud.get_setting = lambda _db, key, default=None: values.get(key, default)
    crud.set_setting = lambda _db, key, value, description=None: values.__setitem__(key, value)

    crud.initialize_default_settings(object())

    assert values["default_followup_enabled"] == "false"
    assert values["default_followup_interval_minutes"] == "30"
    assert values["default_followup_duration_minutes"] == "600"


def test_imported_followup_settings_are_mapped_to_canonical_names():
    crud = load_crud()
    imported = [
        {"key": "followup_enabled", "value": "false"},
        {"key": "followup_interval_minutes", "value": "75"},
        {"key": "other_setting", "value": "x"},
    ]

    normalized = crud.normalize_followup_settings_for_import(imported)

    assert normalized == [
        {"key": "default_followup_enabled", "value": "false"},
        {"key": "default_followup_interval_minutes", "value": "75"},
        {"key": "other_setting", "value": "x"},
    ]

    canonical_wins = crud.normalize_followup_settings_for_import([
        {"key": "followup_enabled", "value": "true"},
        {"key": "default_followup_enabled", "value": "false"},
    ])
    assert canonical_wins == [
        {"key": "default_followup_enabled", "value": "false"},
    ]


def test_create_reminder_applies_defaults_without_parsed_text():
    crud = load_crud()
    class ReminderModel:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)
    crud.models.Reminder = ReminderModel
    values = {
        "default_followup_enabled": "true",
        "default_followup_interval_minutes": "45",
        "default_followup_duration_minutes": "720",
    }
    crud.get_setting = lambda _db, key, default=None: values.get(key, default)

    class DB(FakeDB):
        def refresh(self, obj):
            pass

    payload = types.SimpleNamespace(
        title="test", description="", parsed_text=None,
        external_source=None, external_id=None,
        due_date=dt.datetime(2026, 8, 1, tzinfo=dt.timezone.utc),
        eta=None, color=None, priority="normal", difficulty=None,
        points=None, estimated_hours=None, is_recurring=False, rrule=None,
        completed=False, assigned_by_id=None, completed_by_id=None,
        follow_up_interval_minutes=None, follow_up_duration_minutes=None,
        last_follow_up=None, followup_start_time=None, completed_at=None,
        tag_ids=[], person_ids=[],
    )
    created = crud.create_reminder(DB(), payload)

    assert created.follow_up_interval_minutes == 45
    assert created.follow_up_duration_minutes == 720


def main():
    test_due_date_and_undated_filters_are_inclusive_only_when_combined()
    test_recurring_completion_advances_and_reopens()
    test_incomplete_clears_completion_state()
    test_initialize_defaults_migrates_legacy_followup_keys()
    test_initialize_defaults_keeps_existing_canonical_values()
    test_imported_followup_settings_are_mapped_to_canonical_names()
    test_create_reminder_applies_defaults_without_parsed_text()
    print("OK")


if __name__ == "__main__":
    main()
