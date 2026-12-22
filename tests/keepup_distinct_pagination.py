#!/usr/bin/env python3
"""Regression test for distinct-row pagination across multiple tags."""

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


class DistinctReminderPaginationTest(unittest.TestCase):
    def test_multi_tag_filter_paginates_twenty_distinct_reminders(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)()
        first_tag = models.Tag(name="Work")
        second_tag = models.Tag(name="Home")
        session.add_all([first_tag, second_tag])
        session.flush()
        base = datetime.now(timezone.utc)
        reminders = [
            models.Reminder(
                title="Both tags",
                created_at=base,
                tags=[first_tag, second_tag],
            )
        ]
        reminders.extend(
            models.Reminder(
                title=f"Reminder {index}",
                created_at=base - timedelta(minutes=index),
                tags=[first_tag if index % 2 else second_tag],
            )
            for index in range(1, 21)
        )
        session.add_all(reminders)
        session.commit()

        try:
            page_one = crud.get_reminders(session, skip=0, limit=20, tag_ids=[first_tag.id, second_tag.id])
            page_two = crud.get_reminders(session, skip=20, limit=20, tag_ids=[first_tag.id, second_tag.id])

            page_one_ids = [item.id for item in page_one]
            page_two_ids = [item.id for item in page_two]
            self.assertEqual(len(page_one_ids), 20)
            self.assertEqual(len(set(page_one_ids)), 20)
            self.assertEqual(len(page_two_ids), 1)
            self.assertFalse(set(page_one_ids) & set(page_two_ids))
        finally:
            session.close()
            models.Base.metadata.drop_all(engine)
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
