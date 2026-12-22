#!/usr/bin/env python3
"""Regression tests for unresolved name-based reminder filters."""

from __future__ import annotations

import pathlib
import sys
import unittest

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP_ROOT = ROOT / "keepup_reminder"
sys.path.insert(0, str(APP_ROOT))

from app import main, models  # noqa: E402


class UnresolvedFilterNameTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(self.engine)
        self.session = sessionmaker(bind=self.engine)()
        tag = models.Tag(name="Work")
        person = models.Person(name="Alex")
        reminder = models.Reminder(title="Existing item", tags=[tag], people=[person])
        self.session.add(reminder)
        self.session.commit()

    def tearDown(self):
        self.session.close()
        models.Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def test_unknown_tag_name_returns_validation_error_not_unfiltered_results(self):
        with self.assertRaises(HTTPException) as raised:
            main.list_reminders(tag_ids="Work,typo", db=self.session)
        self.assertEqual(raised.exception.status_code, 422)

    def test_unknown_person_name_returns_validation_error_not_unfiltered_results(self):
        with self.assertRaises(HTTPException) as raised:
            main.list_reminders(person_ids="nobody", db=self.session)
        self.assertEqual(raised.exception.status_code, 422)

    def test_known_name_filter_still_returns_matching_reminder(self):
        result = main.list_reminders(tag_ids="Work", db=self.session)
        self.assertEqual([item.title for item in result], ["Existing item"])


if __name__ == "__main__":
    unittest.main()
