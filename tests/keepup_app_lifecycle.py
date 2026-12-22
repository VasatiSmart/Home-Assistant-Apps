#!/usr/bin/env python3
"""KeepUp backend startup and shutdown lifecycle regression checks."""

from __future__ import annotations

import asyncio
import pathlib
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP_ROOT = ROOT / "keepup_reminder"
sys.path.insert(0, str(APP_ROOT))

from app import main  # noqa: E402


class BackendLifespanTest(unittest.TestCase):
    def test_lifespan_starts_and_stops_tasks_and_closes_startup_session(self):
        self.assertEqual(main.app.router.on_startup, [])
        self.assertEqual(main.app.router.on_shutdown, [])
        calls = []
        db = Mock()

        async def run_lifespan():
            with (
                patch.object(main, "start_followup_background_task", side_effect=lambda: calls.append("start_followup")),
                patch.object(main, "start_due_event_scheduler", side_effect=lambda: calls.append("start_due")),
                patch.object(main, "start_cleanup_background_task", side_effect=lambda: calls.append("start_cleanup")),
                patch.object(main, "stop_followup_background_task", side_effect=lambda: calls.append("stop_followup")),
                patch.object(main, "stop_due_event_scheduler", side_effect=lambda: calls.append("stop_due")),
                patch.object(main, "stop_cleanup_background_task", side_effect=lambda: calls.append("stop_cleanup")),
                patch.object(main, "SessionLocal", return_value=db) as session_factory,
                patch.object(main, "initialize_default_settings") as initialize,
            ):
                async with main.app.router.lifespan_context(main.app):
                    self.assertEqual(
                        calls,
                        ["start_followup", "start_due", "start_cleanup"],
                    )
                    session_factory.assert_called_once_with()
                    initialize.assert_called_once_with(db)
                self.assertEqual(
                    calls,
                    [
                        "start_followup",
                        "start_due",
                        "start_cleanup",
                        "stop_followup",
                        "stop_due",
                        "stop_cleanup",
                    ],
                )
                db.close.assert_called_once_with()

        asyncio.run(run_lifespan())


if __name__ == "__main__":
    unittest.main()
