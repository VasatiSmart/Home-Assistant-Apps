#!/usr/bin/env python3
"""Calendar window/order helper tests plus HA method contract checks."""

from __future__ import annotations

import ast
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


if __name__ == "__main__":
    unittest.main()
