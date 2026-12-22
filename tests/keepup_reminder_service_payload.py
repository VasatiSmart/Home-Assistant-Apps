#!/usr/bin/env python3
"""Response-shape checks for To-do reminder service failures."""

from __future__ import annotations

import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PAYLOADS_PATH = ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder" / "service_payloads.py"


def load_payloads():
    spec = importlib.util.spec_from_file_location("keepup_service_payloads", PAYLOADS_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ReminderServicePayloadTest(unittest.TestCase):
    def test_empty_success_is_distinct_from_backend_failure(self):
        payloads = load_payloads()
        empty = payloads.reminders_result([], {}, "empty-action")
        failed = payloads.reminders_result(None, {}, "failed-action", error="HTTP 503")
        self.assertTrue(empty["success"])
        self.assertEqual(empty["reminders"], [])
        self.assertFalse(failed["success"])
        self.assertEqual(failed["error"], "HTTP 503")
        self.assertNotIn("reminders", failed)


if __name__ == "__main__":
    unittest.main()
