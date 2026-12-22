#!/usr/bin/env python3
"""Regression test for To-do completion using the canonical transition."""

from __future__ import annotations

import asyncio
import pathlib
import sys
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "keepup_reminder"))

from app import main, models  # noqa: E402


class TodoCompletionTransitionTest(unittest.TestCase):
    def test_put_completion_advances_recurring_occurrence_and_records_completion(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)()
        due = datetime(2025, 1, 1, 9, 0, tzinfo=timezone.utc)
        reminder = models.Reminder(
            title="Daily medicine",
            due_date=due,
            is_recurring=True,
            rrule="FREQ=DAILY",
            completed=False,
        )
        session.add(reminder)
        session.commit()
        reminder_id = reminder.id
        request = type("Request", (), {"json": AsyncMock(return_value={"completed": True})})()

        try:
            with patch.object(main, "fire_ha_event"):
                asyncio.run(main.update_reminder(reminder_id, request, db=session))

            session.expire_all()
            saved = session.query(models.Reminder).filter_by(id=reminder_id).one()
            completions = session.query(models.ReminderCompletion).filter_by(reminder_id=reminder_id).all()
            self.assertEqual(len(completions), 1)
            saved_due_utc = saved.due_date.replace(tzinfo=timezone.utc) if saved.due_date.tzinfo is None else saved.due_date
            self.assertGreater(saved_due_utc, datetime.now(timezone.utc))
            self.assertFalse(saved.completed)
            self.assertIsNone(saved.completed_at)
        finally:
            session.close()
            models.Base.metadata.drop_all(engine)
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
