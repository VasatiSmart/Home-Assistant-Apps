#!/usr/bin/env python3
"""Regression test for due-event scheduler delays and catch-up behavior."""

from __future__ import annotations

import pathlib
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP_ROOT = ROOT / "keepup_reminder"
sys.path.insert(0, str(APP_ROOT))

from app import main, models  # noqa: E402


class DueSchedulerCatchupTest(unittest.TestCase):
    def run_scheduler_once(self, age_seconds):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(engine)
        session_factory = sessionmaker(bind=engine)
        session = session_factory()
        due_at = datetime.now(timezone.utc) - timedelta(seconds=age_seconds)
        session.add(
            models.Reminder(
                title="Water plants",
                due_date=due_at,
                priority=models.PriorityEnum.normal,
                completed=False,
            )
        )
        session.commit()
        session.close()

        def stop_after_one_scan(_seconds):
            main.due_event_running = False

        main.recent_due_events.clear()
        main.due_event_running = True
        try:
            with (
                patch.object(main, "SessionLocal", session_factory),
                patch("time.sleep", side_effect=stop_after_one_scan),
            ):
                main.due_event_scheduler()
            check = session_factory()
            emitted = [item.event for item in check.query(models.QueuedEvent).all()]
            check.close()
        finally:
            main.due_event_running = False
            main.recent_due_events.clear()
            models.Base.metadata.drop_all(engine)
            engine.dispose()
        return emitted

    def test_due_event_is_emitted_after_scheduler_misses_two_second_window(self):
        emitted = self.run_scheduler_once(age_seconds=3)

        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0]["type"], "keepup_backend_reminder_due")
        self.assertEqual(emitted[0]["data"]["title"], "Water plants")

    def test_failed_database_commit_does_not_dedupe_the_next_scan(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(engine)
        base_factory = sessionmaker(bind=engine)
        setup = base_factory()
        setup.add(
            models.Reminder(
                title="Retry due alert",
                due_date=datetime.now(timezone.utc) - timedelta(seconds=3),
                priority=models.PriorityEnum.normal,
                completed=False,
            )
        )
        setup.commit()
        setup.close()

        fail_next_commit = [True]

        def session_factory():
            session = base_factory()
            if fail_next_commit[0]:
                def fail_once():
                    fail_next_commit[0] = False
                    raise RuntimeError("simulated database commit failure")

                session.commit = fail_once
            return session

        sleep_calls = [0]

        def stop_after_two_scans(_seconds):
            sleep_calls[0] += 1
            if sleep_calls[0] >= 2:
                main.due_event_running = False

        main.recent_due_events.clear()
        main.due_event_running = True
        try:
            with (
                patch.object(main, "SessionLocal", session_factory),
                patch("time.sleep", side_effect=stop_after_two_scans),
            ):
                main.due_event_scheduler()
            check = base_factory()
            events = check.query(models.QueuedEvent).all()
            check.close()
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0].event["type"], "keepup_backend_reminder_due")
        finally:
            main.due_event_running = False
            main.recent_due_events.clear()
            models.Base.metadata.drop_all(engine)
            engine.dispose()

    def test_due_event_older_than_catchup_window_is_not_replayed(self):
        emitted = self.run_scheduler_once(age_seconds=61)
        self.assertEqual(emitted, [])


if __name__ == "__main__":
    unittest.main()
