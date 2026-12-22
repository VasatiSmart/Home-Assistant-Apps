"""Lifetime person-score awards for completed reminders."""

from __future__ import annotations

import pathlib
import sys
import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import fastapi.responses as fastapi_responses

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "keepup_reminder"))

from app import crud, main, models  # noqa: E402


class KeepUpScoresTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        models.Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()

    def tearDown(self):
        self.db.close()
        models.Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def person(self, name):
        person = models.Person(name=name, score=0)
        self.db.add(person)
        self.db.flush()
        return person

    def test_one_time_completion_awards_points_to_completed_by_once(self):
        person = self.person("Alex")
        reminder = models.Reminder(title="One-time", points=5, completed_by_id=person.id, completed=False)
        self.db.add(reminder)
        self.db.commit()

        crud.patch_reminder_complete(self.db, reminder.id, True)
        crud.patch_reminder_complete(self.db, reminder.id, False)
        crud.patch_reminder_complete(self.db, reminder.id, True)

        self.db.refresh(person)
        self.assertEqual(person.score, 5)
        history = self.db.query(models.ReminderCompletion).filter_by(reminder_id=reminder.id).all()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0].completed_by_id, person.id)
        self.assertEqual(history[0].points_earned, 5)

    def test_recurring_completion_awards_each_occurrence_to_its_completer(self):
        first_person = self.person("Alex")
        second_person = self.person("Blair")
        due = datetime.now(timezone.utc) - timedelta(days=1)
        reminder = models.Reminder(
            title="Daily task", points=3, completed_by_id=first_person.id,
            due_date=due, is_recurring=True, rrule="FREQ=DAILY", completed=False,
        )
        self.db.add(reminder)
        self.db.commit()

        crud.patch_reminder_complete(self.db, reminder.id, True)
        self.db.refresh(reminder)
        reminder.completed_by_id = second_person.id
        self.db.commit()
        crud.patch_reminder_complete(self.db, reminder.id, True)

        self.db.refresh(first_person)
        self.db.refresh(second_person)
        self.assertEqual(first_person.score, 3)
        self.assertEqual(second_person.score, 3)
        history = self.db.query(models.ReminderCompletion).filter_by(reminder_id=reminder.id).order_by(models.ReminderCompletion.id).all()
        self.assertEqual([row.completed_by_id for row in history], [first_person.id, second_person.id])
        self.assertEqual([row.points_earned for row in history], [3, 3])

    def test_completion_without_completer_does_not_change_any_score(self):
        person = self.person("Alex")
        reminder = models.Reminder(title="Unattributed", points=8, completed=False)
        self.db.add(reminder)
        self.db.commit()

        crud.patch_reminder_complete(self.db, reminder.id, True)

        self.db.refresh(person)
        self.assertEqual(person.score, 0)
        history = self.db.query(models.ReminderCompletion).filter_by(reminder_id=reminder.id).one()
        self.assertIsNone(history.completed_by_id)
        self.assertEqual(history.points_earned, 0)

    def test_score_and_completion_history_roll_back_with_failed_outbox(self):
        from unittest.mock import patch

        person = self.person("Alex")
        reminder = models.Reminder(title="Atomic score", points=6, completed_by_id=person.id, completed=False)
        self.db.add(reminder)
        self.db.commit()

        with patch.object(main, "fire_ha_event", side_effect=RuntimeError("outbox failure")):
            with self.assertRaisesRegex(RuntimeError, "outbox failure"):
                main.patch_reminder_complete_endpoint(reminder.id, True, db=self.db)

        self.db.expire_all()
        self.assertEqual(self.db.query(models.Person).filter_by(id=person.id).one().score, 0)
        self.assertEqual(self.db.query(models.ReminderCompletion).filter_by(reminder_id=reminder.id).count(), 0)

    def test_backup_includes_score_award_history(self):
        import json
        from unittest.mock import patch

        person = self.person("Alex")
        reminder = models.Reminder(title="Backup score", points=4, completed_by_id=person.id, completed=False)
        self.db.add(reminder)
        self.db.commit()
        crud.patch_reminder_complete(self.db, reminder.id, True)

        with patch.dict(sys.modules, {"fastapi.responses": fastapi_responses}):
            backup = json.loads(main.export_database(self.db).body)
        exported = backup["reminder_completions"][0]
        self.assertEqual(exported["completed_by_id"], person.id)
        self.assertEqual(exported["points_earned"], 4)

    def test_backup_import_maps_score_award_to_restored_person(self):
        import asyncio
        import json
        from unittest.mock import AsyncMock, patch

        source_person = self.person("Alex")
        reminder = models.Reminder(title="Portable score", points=4, completed_by_id=source_person.id, completed=False)
        self.db.add(reminder)
        self.db.commit()
        crud.patch_reminder_complete(self.db, reminder.id, True)
        with patch.dict(sys.modules, {"fastapi.responses": fastapi_responses}):
            backup = json.loads(main.export_database(self.db).body)

        target_engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        models.Base.metadata.create_all(target_engine)
        target_factory = sessionmaker(bind=target_engine)
        target = target_factory()
        target.add(models.Person(name="Existing person", score=10))
        target.commit()
        request = type("Request", (), {"json": AsyncMock(return_value=backup)})()
        asyncio.run(main.import_database(request, mode="merge", db=target))

        restored_person = target.query(models.Person).filter_by(name="Alex").one()
        restored_reminder = target.query(models.Reminder).filter_by(title="Portable score").one()
        restored_history = target.query(models.ReminderCompletion).filter_by(reminder_id=restored_reminder.id).one()
        self.assertEqual(restored_person.score, 4)
        self.assertEqual(restored_history.completed_by_id, restored_person.id)
        self.assertEqual(restored_history.points_earned, 4)
        target.close()
        models.Base.metadata.drop_all(target_engine)
        target_engine.dispose()

    def test_person_score_history_lists_only_the_selected_persons_completions(self):
        alex = self.person("Alex")
        blair = self.person("Blair")
        first = models.Reminder(title="Paint shed", points=5, completed_by_id=alex.id, completed=False)
        second = models.Reminder(title="Buy supplies", points=0, completed_by_id=alex.id, completed=False)
        other = models.Reminder(title="Other person's task", points=9, completed_by_id=blair.id, completed=False)
        self.db.add_all([first, second, other])
        self.db.commit()
        crud.patch_reminder_complete(self.db, first.id, True)
        crud.patch_reminder_complete(self.db, second.id, True)
        crud.patch_reminder_complete(self.db, other.id, True)

        history = main.get_person_score_history(alex.id, db=self.db)

        self.assertEqual([row["reminder_title"] for row in history], ["Buy supplies", "Paint shed"])
        self.assertEqual([row["points_earned"] for row in history], [0, 5])
        self.assertTrue(all(row["completed_by_id"] == alex.id for row in history))

    def test_completion_modal_choice_overrides_stale_completer(self):
        previous = self.person("Previous completer")
        selected = self.person("Selected completer")
        reminder = models.Reminder(title="Modal credit", points=7, completed_by_id=previous.id, completed=False)
        self.db.add(reminder)
        self.db.commit()

        main.patch_reminder_complete_endpoint(reminder.id, True, completed_by_id=selected.id, db=self.db)

        self.db.refresh(previous)
        self.db.refresh(selected)
        self.assertEqual(previous.score, 0)
        self.assertEqual(selected.score, 7)
        self.assertEqual(reminder.completed_by_id, selected.id)

    def test_completion_without_person_choice_clears_stale_completer(self):
        previous = self.person("Previous completer")
        reminder = models.Reminder(title="No score", points=7, completed_by_id=previous.id, completed=False)
        self.db.add(reminder)
        self.db.commit()

        main.patch_reminder_complete_endpoint(reminder.id, True, completed_by_id=0, db=self.db)

        self.db.refresh(previous)
        self.assertEqual(previous.score, 0)
        self.assertIsNone(reminder.completed_by_id)

    def test_legacy_completed_one_time_task_is_backfilled_once(self):
        from unittest.mock import patch
        from sqlalchemy import text

        legacy_engine = create_engine("sqlite://")
        with legacy_engine.begin() as conn:
            conn.execute(text("CREATE TABLE people (id INTEGER PRIMARY KEY, name VARCHAR, color VARCHAR)"))
            conn.execute(text("""
                CREATE TABLE reminders (
                    id INTEGER PRIMARY KEY, title VARCHAR NOT NULL, due_date DATETIME,
                    priority VARCHAR, completed BOOLEAN NOT NULL DEFAULT 0,
                    completed_at DATETIME, assigned_by_id INTEGER, completed_by_id INTEGER,
                    is_recurring BOOLEAN NOT NULL DEFAULT 0, rrule VARCHAR, points INTEGER,
                    created_at DATETIME
                )
            """))
            conn.execute(text("""
                CREATE TABLE reminder_completions (
                    id INTEGER PRIMARY KEY, reminder_id INTEGER NOT NULL,
                    completed_at DATETIME NOT NULL, due_date DATETIME
                )
            """))
            conn.execute(text("INSERT INTO people (id, name) VALUES (7, 'Alex')"))
            conn.execute(text("""
                INSERT INTO reminders (id, title, completed, completed_by_id, points)
                VALUES (9, 'Old scored task', 1, 7, 6)
            """))

        with patch.object(models, "engine", legacy_engine):
            models.migrate_database()
            models.migrate_database()

        with legacy_engine.connect() as conn:
            score = conn.execute(text("SELECT score FROM people WHERE id=7")).scalar_one()
            history = conn.execute(text("""
                SELECT completed_by_id, points_earned FROM reminder_completions WHERE reminder_id=9
            """)).one()
        self.assertEqual(score, 6)
        self.assertEqual(tuple(history), (7, 6))
        legacy_engine.dispose()


if __name__ == "__main__":
    unittest.main()
