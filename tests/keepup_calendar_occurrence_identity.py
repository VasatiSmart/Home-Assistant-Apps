#!/usr/bin/env python3
"""Regression tests for occurrence-specific calendar import identity."""

from __future__ import annotations

import pathlib
import sys
import unittest
from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "keepup_reminder"))

from app import main, models  # noqa: E402


class CalendarOccurrenceIdentityTest(unittest.TestCase):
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

    def import_occurrence(self, occurrence_id: str, title: str, hour: int):
        payload = main.CalendarEventImport(
            external_source="calendar.household",
            external_id=f"series-42::occ::{occurrence_id}",
            title=title,
            due_date=datetime(2027, 1, 2, hour, 0, tzinfo=timezone.utc),
        )
        return main.import_calendar_event(payload, db=self.session)

    def test_recurrence_occurrences_import_as_separate_reminders(self):
        first = self.import_occurrence("2027-01-02T09:00:00Z", "First occurrence", 9)
        second = self.import_occurrence("2027-01-03T09:00:00Z", "Second occurrence", 10)
        reminders = self.session.query(models.Reminder).filter_by(
            external_source="calendar.household"
        ).all()
        self.assertEqual(len(reminders), 2)
        self.assertNotEqual(first.id, second.id)
        self.assertNotEqual(first.external_id, second.external_id)

    def test_new_occurrence_does_not_reuse_completed_legacy_series_row(self):
        legacy_due = datetime(2027, 1, 6, 15, 0, tzinfo=timezone.utc)
        legacy = models.Reminder(
            title="Old imported occurrence",
            due_date=legacy_due,
            completed=True,
            completed_at=legacy_due,
            external_source="calendar.household",
            external_id="series-42",
        )
        self.session.add(legacy)
        self.session.commit()
        legacy_id = legacy.id

        imported = main.import_calendar_event(
            main.CalendarEventImport(
                external_source="calendar.household",
                external_id="series-42::occ::2027-01-13T15:00:00Z",
                title="Next occurrence",
                due_date=datetime(2027, 1, 13, 15, 0, tzinfo=timezone.utc),
            ),
            db=self.session,
        )

        self.assertNotEqual(imported.id, legacy_id)
        self.assertFalse(imported.completed)
        self.assertEqual(imported.due_date, datetime(2027, 1, 13, 15, 0))
        reminders = self.session.query(models.Reminder).filter_by(
            external_source="calendar.household"
        ).order_by(models.Reminder.id).all()
        self.assertEqual(len(reminders), 2)
        self.assertEqual(reminders[0].external_id, "series-42")
        self.assertTrue(reminders[0].completed)

    def test_legacy_series_import_is_migrated_in_place_for_first_occurrence(self):
        legacy = models.Reminder(
            title="Old imported occurrence",
            due_date=datetime(2027, 1, 2, 9, 0, tzinfo=timezone.utc),
            external_source="calendar.household",
            external_id="series-42",
        )
        self.session.add(legacy)
        self.session.commit()
        legacy_id = legacy.id

        imported = self.import_occurrence("2027-01-02T09:00:00Z", "First occurrence", 9)

        self.assertEqual(imported.id, legacy_id)
        self.assertEqual(imported.external_id, "series-42::occ::2027-01-02T09:00:00Z")
        self.assertEqual(
            self.session.query(models.Reminder).filter_by(external_source="calendar.household").count(),
            1,
        )

    def test_legacy_calendar_row_is_adopted_by_first_scoped_instance(self):
        legacy = models.Reminder(
            title="Existing imported event",
            due_date=datetime(2027, 1, 2, 9, 0, tzinfo=timezone.utc),
            external_source="calendar.household",
            external_id="series-42::occ::2027-01-02T09:00:00Z",
        )
        self.session.add(legacy)
        self.session.commit()
        legacy_id = legacy.id

        adopted = main.import_calendar_event(
            main.CalendarEventImport(
                external_source="calendar.household::automation_one",
                legacy_external_source="calendar.household",
                external_id="series-42::occ::2027-01-02T09:00:00Z",
                title="Instance One Event",
                due_date=datetime(2027, 1, 2, 9, 0, tzinfo=timezone.utc),
            ),
            db=self.session,
        )

        self.assertEqual(adopted.id, legacy_id)
        self.assertEqual(adopted.external_source, "calendar.household::automation_one")
        second_instance = main.import_calendar_event(
            main.CalendarEventImport(
                external_source="calendar.household::automation_two",
                legacy_external_source="calendar.household",
                external_id="series-42::occ::2027-01-02T09:00:00Z",
                title="Instance Two Event",
                due_date=datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc),
            ),
            db=self.session,
        )
        self.assertNotEqual(second_instance.id, legacy_id)
        self.assertEqual(self.session.query(models.Reminder).count(), 2)

    def test_scoped_import_adopts_matching_legacy_recurring_series_row(self):
        legacy = models.Reminder(
            title="Existing recurring import",
            due_date=datetime(2027, 1, 2, 9, 0, tzinfo=timezone.utc),
            external_source="calendar.household",
            external_id="series-42",
        )
        self.session.add(legacy)
        self.session.commit()
        legacy_id = legacy.id

        imported = main.import_calendar_event(
            main.CalendarEventImport(
                external_source="calendar.household::automation_one",
                legacy_external_source="calendar.household",
                external_id="series-42::occ::2027-01-02T09:00:00Z",
                title="First occurrence",
                due_date=datetime(2027, 1, 2, 9, 0, tzinfo=timezone.utc),
            ),
            db=self.session,
        )

        self.assertEqual(imported.id, legacy_id)
        self.assertEqual(imported.external_source, "calendar.household::automation_one")
        self.assertEqual(imported.external_id, "series-42::occ::2027-01-02T09:00:00Z")

    def test_second_scoped_instance_gets_its_own_calendar_reminder(self):
        first = main.CalendarEventImport(
            external_source="calendar.household::automation_one",
            external_id="series-42::occ::2027-01-02T09:00:00Z",
            title="Instance One Event",
            due_date=datetime(2027, 1, 2, 9, 0, tzinfo=timezone.utc),
            priority="low",
        )
        second = main.CalendarEventImport(
            external_source="calendar.household::automation_two",
            external_id="series-42::occ::2027-01-02T09:00:00Z",
            title="Instance Two Event",
            due_date=datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc),
            priority="high",
        )

        first_saved = main.import_calendar_event(first, db=self.session)
        second_saved = main.import_calendar_event(second, db=self.session)

        self.assertNotEqual(first_saved.id, second_saved.id)
        self.assertEqual(first_saved.priority, models.PriorityEnum.low)
        self.assertEqual(second_saved.priority, models.PriorityEnum.high)
        self.assertEqual(self.session.query(models.Reminder).count(), 2)


if __name__ == "__main__":
    unittest.main()
