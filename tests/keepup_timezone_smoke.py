#!/usr/bin/env python3
"""Lightweight checks for add-on timezone option normalization."""

from __future__ import annotations

import importlib.util
import pathlib
import sys
import types
from datetime import datetime, timedelta, timezone


ROOT = pathlib.Path(__file__).resolve().parents[1]
UTILS_PATH = ROOT / "keepup_reminder" / "app" / "utils.py"


def load_utils():
    if "pytz" not in sys.modules:
        pytz = types.ModuleType("pytz")
        pytz.timezone = lambda value: value
        sys.modules["pytz"] = pytz
    spec = importlib.util.spec_from_file_location("keepup_backend_utils", UTILS_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def test_selector_labels_become_iana_names():
    utils = load_utils()
    assert (
        utils.normalize_timezone_name("UTC-06:00 - America/Chicago")
        == "America/Chicago"
    )
    assert utils.normalize_timezone_name("America/Chicago") == "America/Chicago"
    assert utils.normalize_timezone_name("UTC") == "UTC"
    assert utils.normalize_timezone_name(None) == "UTC"


def test_backend_datetime_format_preserves_stored_utc_instant():
    utils = load_utils()

    # SQLite returns UTC database values as naive datetimes. They must not be
    # reinterpreted using the container's local timezone.
    assert (
        utils.format_backend_datetime(datetime(2026, 8, 1, 11, 20))
        == "2026-08-01T11:20:00Z"
    )

    # Truly aware values still convert normally.
    chicago_summer = timezone(timedelta(hours=-5))
    assert (
        utils.format_backend_datetime(
            datetime(2026, 8, 1, 6, 20, tzinfo=chicago_summer)
        )
        == "2026-08-01T11:20:00Z"
    )


def test_reminder_response_serializes_naive_utc_with_explicit_offset():
    schema_path = ROOT / "keepup_reminder" / "app" / "schemas.py"
    spec = importlib.util.spec_from_file_location("keepup_response_schemas", schema_path)
    assert spec and spec.loader
    schemas = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(schemas)

    reminder = schemas.Reminder(title="Water plants", id=1, due_date=datetime(2027, 1, 10, 15, 0))
    response = reminder.model_dump_json()
    assert '"due_date":"2027-01-10T15:00:00+00:00"' in response


def main():
    test_selector_labels_become_iana_names()
    test_backend_datetime_format_preserves_stored_utc_instant()
    test_reminder_response_serializes_naive_utc_with_explicit_offset()
    print("OK")


if __name__ == "__main__":
    main()
