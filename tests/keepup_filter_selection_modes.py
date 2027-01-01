"""Behavior tests for include/exclude Any/All reminder filters."""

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


class FilterSelectionModesTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        models.Base.metadata.create_all(self.engine)
        self.session = sessionmaker(bind=self.engine)()
        self.work = models.Tag(name="Work")
        self.home = models.Tag(name="Home")
        self.urgent = models.Tag(name="Urgent")
        self.alex = models.Person(name="Alex")
        self.blair = models.Person(name="Blair")
        self.session.add_all([self.work, self.home, self.urgent, self.alex, self.blair])
        self.session.flush()
        self.both = models.Reminder(title="Work and home", tags=[self.work, self.home], people=[self.alex, self.blair])
        self.work_only = models.Reminder(title="Work only", tags=[self.work], people=[self.alex])
        self.home_only = models.Reminder(title="Home only", tags=[self.home], people=[self.blair])
        self.urgent_only = models.Reminder(title="Urgent only", tags=[self.urgent], people=[])
        self.untagged = models.Reminder(title="No tags or people", tags=[], people=[])
        self.session.add_all([self.both, self.work_only, self.home_only, self.urgent_only, self.untagged])
        self.session.commit()

    def tearDown(self):
        self.session.close()
        models.Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def titles(self, **filters):
        return {item.title for item in crud.get_reminders(self.session, **filters)}

    def test_include_all_requires_every_selected_tag(self):
        self.assertEqual(
            self.titles(tag_ids=[self.work.id, self.home.id], tag_match="all"),
            {"Work and home"},
        )

    def test_exclude_any_removes_reminders_with_any_excluded_tag(self):
        self.assertEqual(
            self.titles(exclude_tag_ids=[self.work.id, self.home.id], exclude_tag_match="any"),
            {"Urgent only", "No tags or people"},
        )

    def test_exclude_all_removes_only_reminders_with_every_excluded_tag(self):
        self.assertEqual(
            self.titles(exclude_tag_ids=[self.work.id, self.home.id], exclude_tag_match="all"),
            {"Work only", "Home only", "Urgent only", "No tags or people"},
        )

    def test_people_include_all_and_exclude_modes_are_independent(self):
        self.assertEqual(
            self.titles(
                person_ids=[self.alex.id, self.blair.id],
                person_match="all",
                exclude_person_ids=[self.alex.id],
                exclude_person_match="any",
            ),
            set(),
        )

    def test_empty_selection_is_no_constraint_including_all_mode(self):
        self.assertEqual(
            self.titles(tag_ids=[], tag_match="all", exclude_tag_ids=[], exclude_tag_match="all"),
            {"Work and home", "Work only", "Home only", "Urgent only", "No tags or people"},
        )

    def test_api_resolves_excluded_names_and_applies_match_modes(self):
        from app import main

        result = main.list_reminders(
            tag_ids="Work,Home",
            tag_match="all",
            exclude_tag_ids="Urgent",
            exclude_tag_match="any",
            db=self.session,
        )
        self.assertEqual({item.title for item in result}, {"Work and home"})

    def test_api_rejects_unknown_match_mode(self):
        from fastapi import HTTPException
        from app import main

        with self.assertRaises(HTTPException) as raised:
            main.list_reminders(tag_match="sometimes", db=self.session)
        self.assertEqual(raised.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
