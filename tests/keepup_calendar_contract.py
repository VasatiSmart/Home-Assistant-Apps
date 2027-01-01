#!/usr/bin/env python3
"""Calendar window/order helper tests plus HA method contract checks."""

from __future__ import annotations

import ast
import importlib
import importlib.util
import pathlib
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

ROOT = pathlib.Path(__file__).resolve().parents[1]


def load_calendar_utils():
    path = ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder" / "calendar_utils.py"
    spec = importlib.util.spec_from_file_location("keepup_calendar_utils", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CalendarContractTest(unittest.TestCase):
    def test_event_window_uses_half_open_overlap_semantics(self):
        logic = load_calendar_utils()
        utc = timezone.utc
        window_start = datetime(2027, 1, 10, 10, tzinfo=utc)
        window_end = datetime(2027, 1, 10, 11, tzinfo=utc)
        self.assertTrue(logic.event_overlaps_window(
            datetime(2027, 1, 10, 9, 45, tzinfo=utc),
            datetime(2027, 1, 10, 10, 15, tzinfo=utc),
            window_start,
            window_end,
        ))
        self.assertFalse(logic.event_overlaps_window(
            window_end,
            datetime(2027, 1, 10, 11, 30, tzinfo=utc),
            window_start,
            window_end,
        ))

    def test_event_results_are_sorted_by_start_then_uid(self):
        logic = load_calendar_utils()
        utc = timezone.utc
        events = [
            SimpleNamespace(start=datetime(2027, 1, 10, 11, tzinfo=utc), end=datetime(2027, 1, 10, 11, 30, tzinfo=utc), uid="b"),
            SimpleNamespace(start=datetime(2027, 1, 10, 10, tzinfo=utc), end=datetime(2027, 1, 10, 10, 30, tzinfo=utc), uid="c"),
            SimpleNamespace(start=datetime(2027, 1, 10, 10, tzinfo=utc), end=datetime(2027, 1, 10, 10, 30, tzinfo=utc), uid="a"),
        ]
        self.assertEqual([event.uid for event in logic.sort_calendar_events(events)], ["a", "c", "b"])

    def test_date_only_dtstart_becomes_local_midnight(self):
        logic = load_calendar_utils()
        start = logic.normalize_calendar_start("2027-03-14", "America/Chicago")
        self.assertEqual(start.isoformat(), "2027-03-14T00:00:00-06:00")

    def test_calendar_write_method_signatures_match_core_contract(self):
        tree = ast.parse((ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder" / "calendar.py").read_text())
        classes = [node for node in tree.body if isinstance(node, ast.ClassDef) and node.name.endswith("Calendar")]
        self.assertEqual(len(classes), 3)
        for cls in classes:
            methods = {node.name: node for node in cls.body if isinstance(node, ast.AsyncFunctionDef)}
            update_args = methods["async_update_event"].args
            delete_args = methods["async_delete_event"].args
            self.assertGreaterEqual(len(update_args.args), 3)
            self.assertEqual(update_args.args[2].arg, "event")
            self.assertEqual([arg.arg for arg in update_args.args[-2:]], ["recurrence_id", "recurrence_range"])
            self.assertEqual([arg.arg for arg in delete_args.args[-2:]], ["recurrence_id", "recurrence_range"])

    def test_calendar_write_methods_share_request_context(self):
        tree = ast.parse((ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder" / "calendar.py").read_text())
        classes = [node for node in tree.body if isinstance(node, ast.ClassDef) and node.name.endswith("Calendar")]
        for cls in classes:
            methods = {node.name: node for node in cls.body if isinstance(node, ast.AsyncFunctionDef)}
            for name in ("async_create_event", "async_update_event", "async_delete_event"):
                with self.subTest(calendar=cls.name, method=name):
                    self.assertTrue(
                        any(
                            isinstance(node, ast.Call)
                            and isinstance(node.func, ast.Name)
                            and node.func.id == "_calendar_write_request"
                            for node in ast.walk(methods[name])
                        )
                    )


class CalendarRequestRuntimeTest(unittest.IsolatedAsyncioTestCase):
    async def test_shared_request_preserves_json_payload_and_parses_success(self):
        calendar = importlib.import_module("custom_components.keepup_reminder.calendar")

        class _Response:
            status = 201

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def json(self):
                return {"id": 41}

            async def text(self):
                return "unexpected response"

        class _Session:
            def __init__(self):
                self.calls = []

            def post(self, url, **kwargs):
                self.calls.append((url, kwargs))
                return _Response()

        session = _Session()
        payload = {"title": "Calendar reminder"}
        result = await calendar._calendar_write_request(
            session,
            "post",
            "http://backend/reminders",
            201,
            json_payload=payload,
            read_json=True,
        )
        self.assertEqual(result, (201, {"id": 41}))
        self.assertEqual(
            session.calls,
            [("http://backend/reminders", {
                "json": payload,
                "headers": {"Content-Type": "application/json"},
            })],
        )

    async def test_shared_request_returns_error_body_for_unexpected_status(self):
        calendar = importlib.import_module("custom_components.keepup_reminder.calendar")

        class _Response:
            status = 503

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def text(self):
                return "simulated outage"

        class _Session:
            def delete(self, url, **kwargs):
                return _Response()

        result = await calendar._calendar_write_request(
            _Session(), "delete", "http://backend/reminders/41", 204
        )
        self.assertEqual(result, (503, "simulated outage"))


if __name__ == "__main__":
    unittest.main()
