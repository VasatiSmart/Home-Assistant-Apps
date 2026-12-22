#!/usr/bin/env python3
"""Regression test: Append must not revert completed subtasks."""

from __future__ import annotations

import asyncio
import pathlib
import sys
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP_ROOT = ROOT / "keepup_reminder"
sys.path.insert(0, str(APP_ROOT))

from app import main, models  # noqa: E402


class AppendSubtaskStateTest(unittest.TestCase):
    def test_append_keeps_existing_subtask_completion_state(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)()
        created_at = datetime.now(timezone.utc).replace(microsecond=0)
        reminder = models.Reminder(
            title="Water plants",
            external_source="calendar",
            external_id="event-123",
        )
        session.add(reminder)
        session.flush()
        subtask = models.Subtask(
            reminder_id=reminder.id,
            title="Fill watering can",
            completed=True,
            created_at=created_at,
        )
        session.add(subtask)
        session.commit()
        subtask_id = subtask.id

        backup = {
            "version": "1.0",
            "reminders": [
                {
                    "id": 9,
                    "title": "Water plants",
                    "external_source": "calendar",
                    "external_id": "event-123",
                    "tag_ids": [],
                    "person_ids": [],
                }
            ],
            "tags": [],
            "people": [],
            "settings": [],
            "reminder_templates": [],
            "reminder_completions": [],
            "subtasks": [
                {
                    "reminder_id": 9,
                    "title": "Fill watering can",
                    "completed": False,
                    "created_at": created_at.isoformat(),
                }
            ],
        }
        request = type("Request", (), {"json": AsyncMock(return_value=backup)})()

        try:
            asyncio.run(main.import_database(request, mode="append", db=session))
            session.expire_all()
            saved = session.query(models.Subtask).filter_by(id=subtask_id).one()
            self.assertTrue(saved.completed)
        finally:
            session.close()
            models.Base.metadata.drop_all(engine)
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
