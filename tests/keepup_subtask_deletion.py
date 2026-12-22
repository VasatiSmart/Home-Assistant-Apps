#!/usr/bin/env python3
"""Regression tests for deleting reminders with dependent subtasks."""

from __future__ import annotations

import pathlib
import sys
import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP_ROOT = ROOT / "keepup_reminder"
sys.path.insert(0, str(APP_ROOT))

from app import crud, models  # noqa: E402


class SubtaskDeletionTest(unittest.TestCase):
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

    def test_deleting_reminder_also_deletes_its_subtasks(self):
        reminder = models.Reminder(title="Parent")
        reminder.subtasks.append(models.Subtask(title="Child", completed=False))
        self.session.add(reminder)
        self.session.commit()
        reminder_id = reminder.id

        crud.delete_reminder(self.session, reminder_id)
        self.session.expire_all()

        self.assertIsNone(self.session.query(models.Reminder).filter_by(id=reminder_id).first())
        self.assertEqual(self.session.query(models.Subtask).count(), 0)

    def test_cleanup_deletes_mixed_batch_with_and_without_subtasks(self):
        old_completion = datetime.now(timezone.utc) - timedelta(days=3)
        with_children = models.Reminder(
            title="With child", completed=True, completed_at=old_completion
        )
        with_children.subtasks.append(models.Subtask(title="Old child", completed=True))
        without_children = models.Reminder(
            title="Without child", completed=True, completed_at=old_completion
        )
        self.session.add_all([with_children, without_children])
        self.session.add(
            models.Settings(key="completed_reminder_cleanup_days", value="1")
        )
        self.session.commit()

        deleted = crud.cleanup_completed_reminders(self.session)
        self.session.expire_all()

        self.assertEqual(deleted, 2)
        self.assertEqual(self.session.query(models.Reminder).count(), 0)
        self.assertEqual(self.session.query(models.Subtask).count(), 0)


if __name__ == "__main__":
    unittest.main()
