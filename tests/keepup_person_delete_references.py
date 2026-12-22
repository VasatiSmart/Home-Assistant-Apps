#!/usr/bin/env python3
"""Regression test: deleting a person must not orphan reminder references."""

from __future__ import annotations

import pathlib
import sys
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP_ROOT = ROOT / "keepup_reminder"
sys.path.insert(0, str(APP_ROOT))

from app import crud, models  # noqa: E402


class PersonDeleteReferencesTest(unittest.TestCase):
    def test_delete_person_clears_reminder_assigned_and_completed_by_references(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)()
        person = models.Person(name="Alex")
        session.add(person)
        session.flush()
        reminder = models.Reminder(
            title="Water plants",
            assigned_by_id=person.id,
            completed_by_id=person.id,
        )
        session.add(reminder)
        session.commit()
        reminder_id = reminder.id
        person_id = person.id

        try:
            crud.delete_person(session, person_id)
            session.expire_all()
            saved = session.query(models.Reminder).filter_by(id=reminder_id).one()

            self.assertIsNone(saved.assigned_by_id)
            self.assertIsNone(saved.completed_by_id)
        finally:
            session.close()
            models.Base.metadata.drop_all(engine)
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
