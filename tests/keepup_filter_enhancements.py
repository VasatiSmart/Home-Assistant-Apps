"""Behavior tests for additional reminder filters and sort options."""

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

from app import crud, models  # noqa: E402


class FilterEnhancementsTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        models.Base.metadata.create_all(self.engine)
        self.session = sessionmaker(bind=self.engine)()
        self.tag_z = models.Tag(name="Zulu")
        self.tag_a = models.Tag(name="Alpha")
        self.person_z = models.Person(name="Zoe")
        self.person_a = models.Person(name="Aaron")
        self.session.add_all([self.tag_z, self.tag_a, self.person_z, self.person_a])
        self.session.flush()
        now = datetime.now(timezone.utc)
        self.reminders = [
            models.Reminder(
                title="Tag Z / Person Z",
                tags=[self.tag_z],
                people=[self.person_z],
                due_date=now + timedelta(days=2),
                estimated_hours=5,
                points=8,
                difficulty=models.DifficultyEnum.hard,
            ),
            models.Reminder(
                title="Tag A / Person A",
                tags=[self.tag_a],
                people=[self.person_a],
                due_date=now + timedelta(days=1),
                estimated_hours=1,
                points=2,
                difficulty=models.DifficultyEnum.easy,
            ),
            models.Reminder(
                title="Done recurring with follow-up",
                due_date=now - timedelta(days=1),
                completed=True,
                is_recurring=True,
                follow_up_interval_minutes=30,
                difficulty=models.DifficultyEnum.medium,
                estimated_hours=3,
                points=5,
            ),
            models.Reminder(
                title="Overdue open",
                due_date=now - timedelta(days=2),
                completed=False,
                is_recurring=True,
                difficulty=models.DifficultyEnum.hard,
                estimated_hours=4,
                points=7,
            ),
            models.Reminder(
                title="Open without follow-up",
                due_date=now + timedelta(days=4),
                completed=False,
                is_recurring=False,
                difficulty=models.DifficultyEnum.easy,
                estimated_hours=2,
                points=3,
            ),
            models.Reminder(
                title="Due today",
                due_date=now.replace(hour=23, minute=59, second=0, microsecond=0),
                completed=False,
            ),
        ]
        self.session.add_all(self.reminders)
        self.session.commit()

    def tearDown(self):
        self.session.close()
        models.Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def titles(self, **filters):
        return {item.title for item in crud.get_reminders(self.session, **filters)}

    def test_tag_and_person_sorts_order_by_first_associated_name(self):
        tag_order = [item.title for item in crud.get_reminders(self.session, order_by="tag")]
        person_order = [item.title for item in crud.get_reminders(self.session, order_by="person")]

        self.assertLess(tag_order.index("Tag A / Person A"), tag_order.index("Tag Z / Person Z"))
        self.assertLess(person_order.index("Tag A / Person A"), person_order.index("Tag Z / Person Z"))

    def test_status_recurring_followup_difficulty_and_effort_filters_compose(self):
        self.assertEqual(
            self.titles(
                completed=False,
                is_recurring=True,
                has_followup=False,
                difficulty="hard",
                estimated_hours_min=4,
                points_min=7,
                points_max=7,
            ),
            {"Overdue open"},
        )
        self.assertEqual(self.titles(completed=True), {"Done recurring with follow-up"})
        self.assertEqual(self.titles(has_followup=True), {"Done recurring with follow-up"})

    def test_overdue_bucket_excludes_completed_and_future_reminders(self):
        self.assertEqual(
            self.titles(due_bucket="overdue"),
            {"Overdue open"},
        )

    def test_today_and_next_seven_days_buckets(self):
        with patch("app.crud.get_user_configured_timezone", return_value="UTC"):
            today = self.titles(due_bucket="today")
            next_week = self.titles(due_bucket="next_7_days")

        self.assertIn("Due today", today)
        self.assertIn("Tag A / Person A", next_week)
        self.assertIn("Open without follow-up", next_week)
        self.assertNotIn("Overdue open", next_week)
        self.assertNotIn("Done recurring with follow-up", next_week)

    def test_api_accepts_the_new_filter_parameters(self):
        from app import main

        result = main.list_reminders(
            completed=False,
            due_bucket="overdue",
            is_recurring=True,
            has_followup=False,
            difficulty="hard",
            estimated_hours_min=4,
            points_min=7,
            points_max=7,
            db=self.session,
        )

        self.assertEqual({item.title for item in result}, {"Overdue open"})

    def test_api_rejects_invalid_filter_ranges_and_due_buckets(self):
        from fastapi import HTTPException
        from app import main

        for arguments in (
            {"due_bucket": "someday"},
            {"estimated_hours_min": 4, "estimated_hours_max": 2},
            {"points_min": 6, "points_max": 1},
        ):
            with self.subTest(arguments=arguments), self.assertRaises(HTTPException) as raised:
                main.list_reminders(db=self.session, **arguments)
            self.assertEqual(raised.exception.status_code, 422)

    def test_effort_and_point_sorts_use_numeric_order(self):
        effort_order = [item.title for item in crud.get_reminders(self.session, order_by="effort_asc")]
        points_order = [item.title for item in crud.get_reminders(self.session, order_by="points_desc")]

        self.assertLess(effort_order.index("Tag A / Person A"), effort_order.index("Tag Z / Person Z"))
        self.assertLess(points_order.index("Tag Z / Person Z"), points_order.index("Tag A / Person A"))


if __name__ == "__main__":
    unittest.main()
