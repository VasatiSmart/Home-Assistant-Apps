"""Creation-date ordering tests for reminder lists."""

from __future__ import annotations

import pathlib
import sys
import unittest
from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP_ROOT = ROOT / "keepup_reminder"
sys.path.insert(0, str(APP_ROOT))

from app import crud, models  # noqa: E402


class CreationDateSortTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        models.Base.metadata.create_all(self.engine)
        self.session = sessionmaker(bind=self.engine)()
        self.reminders = [
            models.Reminder(title="Oldest", created_at=datetime(2025, 1, 1, tzinfo=timezone.utc)),
            models.Reminder(title="Middle", created_at=datetime(2025, 1, 2, tzinfo=timezone.utc)),
            models.Reminder(title="Newest", created_at=datetime(2025, 1, 3, tzinfo=timezone.utc)),
        ]
        self.session.add_all(self.reminders)
        self.session.commit()

    def tearDown(self):
        self.session.close()
        models.Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def titles(self, order_by):
        return [item.title for item in crud.get_reminders(self.session, order_by=order_by)]

    def test_creation_date_ascending_shows_oldest_first(self):
        self.assertEqual(self.titles("created_at_asc"), ["Oldest", "Middle", "Newest"])

    def test_creation_date_descending_shows_newest_first(self):
        self.assertEqual(self.titles("created_at_desc"), ["Newest", "Middle", "Oldest"])

    def test_legacy_created_at_order_stays_newest_first(self):
        self.assertEqual(self.titles("created_at"), ["Newest", "Middle", "Oldest"])


if __name__ == "__main__":
    unittest.main()
