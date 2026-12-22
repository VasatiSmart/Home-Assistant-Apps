"""Configured-timezone rendering for next-reminder responses."""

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

from app import main, models  # noqa: E402


class NextReminderTimezoneTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()

    def tearDown(self):
        self.db.close()
        models.Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def test_next_reminder_uses_configured_chicago_zone_in_winter_and_summer(self):
        person = models.Person(name="Stephen")
        self.db.add(person)
        self.db.flush()
        self.db.add_all([
            models.Reminder(
                title="Winter reminder",
                due_date=datetime(2027, 1, 10, 15, 0, tzinfo=timezone.utc),
                completed=False,
                people=[person],
            ),
            models.Reminder(
                title="Summer reminder",
                due_date=datetime(2027, 7, 10, 14, 0, tzinfo=timezone.utc),
                completed=False,
                people=[person],
            ),
        ])
        self.db.commit()

        with patch.object(main, "get_user_configured_timezone", return_value="America/Chicago", create=True):
            response = main.get_next_reminder(str(person.id), count=2, db=self.db)

        self.assertEqual(response["result"], [
            "Winter reminder at Sun, Jan 10, 2027 — 9:00 AM",
            "Summer reminder at Sat, Jul 10, 2027 — 9:00 AM",
        ])


if __name__ == "__main__":
    unittest.main()
