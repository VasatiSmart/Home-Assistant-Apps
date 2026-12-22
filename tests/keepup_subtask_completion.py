#!/usr/bin/env python3
"""Subtask completion endpoint regression tests."""

from __future__ import annotations

import pathlib
import sys
import unittest

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP_ROOT = ROOT / "keepup_reminder"
sys.path.insert(0, str(APP_ROOT))

from app import main, models  # noqa: E402


class SubtaskCompletionTest(unittest.TestCase):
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

    def make_reminder(self):
        person = models.Person(name="Alex")
        reminder = models.Reminder(title="Parent task", points=5, completed=False)
        reminder.subtasks.extend([
            models.Subtask(title="First child", completed=False),
            models.Subtask(title="Second child", completed=False),
        ])
        self.session.add_all([person, reminder])
        self.session.commit()
        return reminder, person

    def test_partial_selection_completes_only_selected_subtasks_and_not_parent(self):
        reminder, person = self.make_reminder()
        first_id, second_id = [item.id for item in reminder.subtasks]

        result = main.complete_reminder_with_subtasks_endpoint(
            reminder.id,
            [first_id],
            completed_by_id=person.id,
            db=self.session,
        )

        self.session.refresh(reminder)
        children = {item.id: item for item in self.session.query(models.Subtask).all()}
        self.assertFalse(result.completed)
        self.assertFalse(reminder.completed)
        self.assertTrue(children[first_id].completed)
        self.assertFalse(children[second_id].completed)
        self.session.refresh(person)
        self.assertEqual(person.score or 0, 0)

    def test_all_selected_subtasks_complete_parent_and_award_person(self):
        reminder, person = self.make_reminder()
        child_ids = [item.id for item in reminder.subtasks]

        result = main.complete_reminder_with_subtasks_endpoint(
            reminder.id,
            child_ids,
            completed_by_id=person.id,
            db=self.session,
        )

        self.session.refresh(reminder)
        self.session.refresh(person)
        self.assertTrue(result.completed)
        self.assertTrue(reminder.completed)
        self.assertEqual(self.session.query(models.Subtask).filter_by(completed=False).count(), 0)
        self.assertEqual(person.score, 5)

    def test_http_route_accepts_selected_subtask_ids_as_json_array(self):
        reminder, person = self.make_reminder()
        first_id, second_id = [item.id for item in reminder.subtasks]
        original_override = main.app.dependency_overrides.get(main.get_db)
        original_expose_lan = main.KEEPUP_EXPOSE_LAN
        main.KEEPUP_EXPOSE_LAN = True
        main.app.dependency_overrides[main.get_db] = lambda: self.session
        try:
            response = TestClient(main.app).patch(
                f"/reminders/{reminder.id}/complete-with-subtasks?completed_by_id={person.id}",
                json=[first_id],
            )
        finally:
            main.KEEPUP_EXPOSE_LAN = original_expose_lan
            if original_override is None:
                main.app.dependency_overrides.pop(main.get_db, None)
            else:
                main.app.dependency_overrides[main.get_db] = original_override

        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()["completed"])
        self.assertTrue(self.session.get(models.Subtask, first_id).completed)
        self.assertFalse(self.session.get(models.Subtask, second_id).completed)

    def test_rejects_subtask_id_from_another_reminder_without_changes(self):
        reminder, person = self.make_reminder()
        unrelated = models.Reminder(title="Unrelated")
        unrelated.subtasks.append(models.Subtask(title="Not mine", completed=False))
        self.session.add(unrelated)
        self.session.commit()
        foreign_id = unrelated.subtasks[0].id

        with self.assertRaises(HTTPException) as raised:
            main.complete_reminder_with_subtasks_endpoint(
                reminder.id,
                [foreign_id],
                completed_by_id=person.id,
                db=self.session,
            )
        self.assertEqual(raised.exception.status_code, 422)

        self.session.refresh(reminder)
        self.assertFalse(reminder.completed)
        self.assertEqual(self.session.query(models.Subtask).filter_by(completed=True).count(), 0)

    def test_partial_selection_rejects_stale_recurring_occurrence(self):
        reminder, _ = self.make_reminder()
        reminder.is_recurring = True
        reminder.due_date = __import__("datetime").datetime(2027, 1, 2, tzinfo=__import__("datetime").timezone.utc)
        self.session.commit()
        first_id = reminder.subtasks[0].id

        with self.assertRaises(HTTPException) as raised:
            main.complete_reminder_with_subtasks_endpoint(
                reminder.id,
                [first_id],
                expected_due_date="2027-01-01T00:00:00Z",
                db=self.session,
            )
        self.assertEqual(raised.exception.status_code, 409)
        self.assertFalse(self.session.get(models.Subtask, first_id).completed)

    def test_create_subtask_rejects_missing_parent(self):
        from app import schemas

        with self.assertRaises(HTTPException) as raised:
            main.create_subtask(
                schemas.SubtaskCreate(reminder_id=99999, title="Orphan", completed=False),
                db=self.session,
            )
        self.assertEqual(raised.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
