#!/usr/bin/env python3
"""Integration regression test for remapping backup template references."""

from __future__ import annotations

import asyncio
import pathlib
import sys
import unittest
from unittest.mock import AsyncMock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP_ROOT = ROOT / "keepup_reminder"
sys.path.insert(0, str(APP_ROOT))

from app import main, models  # noqa: E402


class TemplateRestoreMappingTest(unittest.TestCase):
    def test_deleted_people_and_tags_do_not_leave_unrestorable_template_refs(self):
        from app import crud

        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)()
        person = models.Person(name="Former person")
        tag = models.Tag(name="Former tag")
        session.add_all([person, tag])
        session.flush()
        person_id, tag_id = person.id, tag.id
        template = models.ReminderTemplate(
            name="Reusable task",
            data={
                "assigned_by_id": person_id,
                "completed_by_id": person_id,
                "person_ids": [person_id],
                "tag_ids": [tag_id],
            },
        )
        session.add(template)
        session.commit()

        backup = {
            "version": "1.0",
            "reminders": [],
            "tags": [],
            "people": [],
            "settings": [],
            "reminder_templates": [],
            "reminder_completions": [],
            "subtasks": [],
        }

        try:
            crud.delete_person(session, person_id)
            crud.delete_tag(session, tag_id)
            session.expire_all()
            template = session.query(models.ReminderTemplate).filter_by(name="Reusable task").one()
            backup["reminder_templates"].append(
                {"name": template.name, "data": template.data}
            )
            session.expunge_all()
            request = type("Request", (), {"json": AsyncMock(return_value=backup)})()

            asyncio.run(main.import_database(request, mode="replace", db=session))
            restored = session.query(models.ReminderTemplate).filter_by(name="Reusable task").one()
            self.assertIsNone(restored.data["assigned_by_id"])
            self.assertIsNone(restored.data["completed_by_id"])
            self.assertEqual(restored.data["person_ids"], [])
            self.assertEqual(restored.data["tag_ids"], [])
        finally:
            session.close()
            models.Base.metadata.drop_all(engine)
            engine.dispose()

    def test_replace_maps_template_people_and_tags_to_restored_ids(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)()
        backup = {
            "version": "1.0",
            "reminders": [],
            "tags": [
                {"id": 5, "name": "Work", "aliases": []},
                {"id": 8, "name": "Home", "aliases": []},
            ],
            "people": [
                {"id": 2, "name": "Alex", "aliases": []},
                {"id": 3, "name": "Sam", "aliases": []},
            ],
            "settings": [],
            "reminder_templates": [
                {
                    "id": 99,
                    "name": "Shared task",
                    "data": {
                        "assigned_by_id": 2,
                        "completed_by_id": 3,
                        "person_ids": [2, 3],
                        "tag_ids": [5, 8],
                    },
                }
            ],
            "reminder_completions": [],
            "subtasks": [],
        }
        request = type("Request", (), {"json": AsyncMock(return_value=backup)})()

        try:
            asyncio.run(main.import_database(request, mode="replace", db=session))
            template = session.query(models.ReminderTemplate).filter_by(name="Shared task").one()

            self.assertEqual(template.data["assigned_by_id"], 1)
            self.assertEqual(template.data["completed_by_id"], 2)
            self.assertEqual(template.data["person_ids"], [1, 2])
            self.assertEqual(template.data["tag_ids"], [1, 2])
        finally:
            session.close()
            models.Base.metadata.drop_all(engine)
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
