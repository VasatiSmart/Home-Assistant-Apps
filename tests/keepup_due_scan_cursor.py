#!/usr/bin/env python3
"""Regression test for the persisted due-event scan cursor."""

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


class DueScanCursorTest(unittest.TestCase):
    def test_restart_does_not_requeue_an_occurrence_already_scanned(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(engine)
        factory = sessionmaker(bind=engine)
        session = factory()
        first_now = datetime(2027, 1, 2, 12, 0, 3, tzinfo=timezone.utc)
        session.add(
            models.Reminder(
                title="Water plants",
                due_date=first_now - timedelta(seconds=3),
                priority=models.PriorityEnum.normal,
                completed=False,
            )
        )
        session.commit()
        session.close()

        class FrozenDateTime(datetime):
            current = first_now

            @classmethod
            def now(cls, tz=None):
                return cls.current

        def run_one_scan(at):
            FrozenDateTime.current = at
            main.recent_due_events.clear()
            main.due_event_running = True

            def stop_after_one_scan(_seconds):
                main.due_event_running = False

            try:
                with (
                    patch.object(main, "SessionLocal", factory),
                    patch.object(main, "datetime", FrozenDateTime),
                    patch("time.sleep", side_effect=stop_after_one_scan),
                ):
                    main.due_event_scheduler()
            finally:
                main.due_event_running = False

        try:
            run_one_scan(first_now)
            run_one_scan(first_now + timedelta(seconds=1))
            check = factory()
            events = check.query(models.QueuedEvent).all()
            cursor = check.query(models.Settings).filter_by(key="due_event_last_scan").one_or_none()
            self.assertEqual(len(events), 1)
            self.assertIsNotNone(cursor)
            self.assertEqual(cursor.value, (first_now + timedelta(seconds=1)).isoformat())
            check.close()
        finally:
            models.Base.metadata.drop_all(engine)
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
