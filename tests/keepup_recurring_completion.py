#!/usr/bin/env python3
"""Regression tests for recurring reminder completion semantics."""

from __future__ import annotations

import pathlib
import sys
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "keepup_reminder"))

from app import crud, models  # noqa: E402


class FrozenDateTime(datetime):
    frozen_now = datetime(2027, 3, 13, 15, 5, tzinfo=timezone.utc)

    @classmethod
    def now(cls, tz=None):
        if tz is None:
            return cls.frozen_now.replace(tzinfo=None)
        return cls.frozen_now.astimezone(tz)


class RecurringCompletionTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(self.engine)
        self.session = sessionmaker(bind=self.engine)()

    def tearDown(self):
        self.session.close()
        models.Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def test_daily_occurrence_keeps_local_wall_time_across_dst(self):
        reminder = models.Reminder(
            title="Daily medicine",
            due_date=datetime(2027, 3, 13, 15, 0, tzinfo=timezone.utc),
            is_recurring=True,
            rrule="FREQ=DAILY",
            completed=False,
        )
        self.session.add(reminder)
        self.session.commit()

        with (
            patch.object(crud, "datetime", FrozenDateTime),
            patch.object(crud, "get_user_configured_timezone", return_value="America/Chicago"),
        ):
            saved = crud.patch_reminder_complete(self.session, reminder.id, True)

        self.assertEqual(saved.due_date.replace(tzinfo=timezone.utc), datetime(2027, 3, 14, 14, 0, tzinfo=timezone.utc))

    def test_recurring_occurrence_resets_followup_state(self):
        reminder = models.Reminder(
            title="Daily follow-up",
            due_date=datetime(2027, 3, 13, 15, 0, tzinfo=timezone.utc),
            is_recurring=True,
            rrule="FREQ=DAILY",
            completed=False,
            last_follow_up=datetime(2027, 3, 13, 15, 2, tzinfo=timezone.utc),
            followup_start_time=datetime(2027, 3, 13, 14, 0, tzinfo=timezone.utc),
        )
        self.session.add(reminder)
        self.session.commit()

        with (
            patch.object(crud, "datetime", FrozenDateTime),
            patch.object(crud, "get_user_configured_timezone", return_value="America/Chicago"),
        ):
            saved = crud.patch_reminder_complete(self.session, reminder.id, True)

        self.assertIsNone(saved.last_follow_up)
        self.assertIsNone(saved.followup_start_time)

    def test_recurring_occurrence_resets_subtasks_for_next_occurrence(self):
        reminder = models.Reminder(
            title="Daily checklist",
            due_date=datetime(2027, 3, 13, 15, 0, tzinfo=timezone.utc),
            is_recurring=True,
            rrule="FREQ=DAILY",
            completed=False,
        )
        reminder.subtasks.extend([
            models.Subtask(title="Step one", completed=True),
            models.Subtask(title="Step two", completed=False),
        ])
        self.session.add(reminder)
        self.session.commit()

        with (
            patch.object(crud, "datetime", FrozenDateTime),
            patch.object(crud, "get_user_configured_timezone", return_value="America/Chicago"),
        ):
            crud.patch_reminder_complete(self.session, reminder.id, True)

        self.assertEqual(
            self.session.query(models.Subtask).filter_by(reminder_id=reminder.id, completed=True).count(),
            0,
        )

    def test_early_completion_advances_past_the_scheduled_occurrence(self):
        due = datetime(2027, 3, 13, 15, 0, tzinfo=timezone.utc)
        reminder = models.Reminder(
            title="Morning medicine",
            due_date=due,
            is_recurring=True,
            rrule="FREQ=DAILY",
            completed=False,
        )
        self.session.add(reminder)
        self.session.commit()
        with (
            patch.object(crud, "datetime", FrozenDateTime),
            patch.object(FrozenDateTime, "frozen_now", datetime(2027, 3, 13, 13, 0, tzinfo=timezone.utc)),
            patch.object(crud, "get_user_configured_timezone", return_value="America/Chicago"),
        ):
            saved = crud.patch_reminder_complete(self.session, reminder.id, True)

        self.assertEqual(saved.due_date.replace(tzinfo=timezone.utc), datetime(2027, 3, 14, 14, 0, tzinfo=timezone.utc))
        self.assertFalse(saved.completed)
        self.assertEqual(
            self.session.query(models.ReminderCompletion).filter_by(reminder_id=reminder.id).count(),
            1,
        )

    def test_recurrence_expansion_failure_rolls_back_completion(self):
        reminder = models.Reminder(
            title="Broken recurrence",
            due_date=datetime(2027, 3, 13, 15, 0, tzinfo=timezone.utc),
            is_recurring=True,
            rrule="FREQ=DAILY",
            completed=False,
        )
        self.session.add(reminder)
        self.session.commit()
        reminder_id = reminder.id

        with (
            patch.object(crud, "datetime", FrozenDateTime),
            patch.object(crud, "rrulestr", side_effect=ValueError("invalid recurrence")),
            patch.object(crud, "get_user_configured_timezone", return_value="America/Chicago"),
        ):
            with self.assertRaisesRegex(ValueError, "invalid recurrence"):
                crud.patch_reminder_complete(self.session, reminder_id, True)

        self.session.expire_all()
        saved = self.session.query(models.Reminder).filter_by(id=reminder_id).one()
        self.assertFalse(saved.completed)
        self.assertIsNone(saved.completed_at)
        self.assertEqual(
            self.session.query(models.ReminderCompletion).filter_by(reminder_id=reminder_id).count(),
            0,
        )

    def test_final_counted_occurrence_is_recorded_and_stays_completed(self):
        due = datetime(2027, 3, 13, 15, 0, tzinfo=timezone.utc)
        reminder = models.Reminder(
            title="One-time final dose",
            due_date=due,
            is_recurring=True,
            rrule="FREQ=DAILY;COUNT=1",
            completed=False,
        )
        self.session.add(reminder)
        self.session.commit()

        with patch.object(crud, "datetime", FrozenDateTime):
            saved = crud.patch_reminder_complete(self.session, reminder.id, True)

        completions = self.session.query(models.ReminderCompletion).filter_by(reminder_id=reminder.id).all()
        self.assertEqual(len(completions), 1)
        self.assertEqual(completions[0].due_date.replace(tzinfo=timezone.utc), due)
        self.assertTrue(saved.completed)
        self.assertIsNotNone(saved.completed_at)


if __name__ == "__main__":
    unittest.main()
