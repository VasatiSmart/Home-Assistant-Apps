#!/usr/bin/env python3
"""Regression test for parsed reminder edits preserving unrelated state."""

from __future__ import annotations

import asyncio
import pathlib
import sys
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP_ROOT = ROOT / "keepup_reminder"
sys.path.insert(0, str(APP_ROOT))

from app import main, models  # noqa: E402
from app.utils import format_backend_datetime  # noqa: E402


class ParsedReminderEditTest(unittest.TestCase):
    def test_unchanged_relative_text_is_not_reparsed_during_title_edit(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)()
        due = datetime(2027, 1, 5, 15, 0, tzinfo=timezone.utc)
        reminder = models.Reminder(
            title="Water plants",
            parsed_text="Water plants tomorrow at 9 am",
            due_date=due,
        )
        session.add(reminder)
        session.commit()
        request = type(
            "Request",
            (),
            {"json": AsyncMock(return_value={
                "title": "Water plants carefully",
                "parsed_text": "Water plants tomorrow at 9 am",
            })},
        )()
        parser = AsyncMock(return_value=(
            {"title": "Water plants", "due_date": datetime(2027, 1, 6, 15, tzinfo=timezone.utc)},
            "",
        ))

        try:
            with patch.object(main, "parse_reminder_text_async", parser), patch.object(main, "fire_ha_event"):
                asyncio.run(main.update_reminder(reminder.id, request, db=session))

            parser.assert_not_awaited()
            session.expire_all()
            saved = session.query(models.Reminder).filter_by(id=reminder.id).one()
            self.assertEqual(saved.title, "Water plants carefully")
            self.assertEqual(format_backend_datetime(saved.due_date), due.isoformat().replace("+00:00", "Z"))
        finally:
            session.close()
            models.Base.metadata.drop_all(engine)
            engine.dispose()

    def test_changed_parsed_text_applies_parsed_people_tags_and_recurrence(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)()
        person = models.Person(name="Sally")
        tag = models.Tag(name="Projects")
        session.add_all([person, tag])
        session.commit()
        reminder = models.Reminder(
            title="Old reminder",
            parsed_text="Old reminder tomorrow",
            priority=models.PriorityEnum.normal,
            is_recurring=False,
            rrule=None,
        )
        session.add(reminder)
        session.commit()
        request = type(
            "Request",
            (),
            {
                "json": AsyncMock(return_value={
                    "parsed_text": "Remind Sally to review project every day",
                    "title": "Review project",
                })
            },
        )()
        parsed = {
            "title": "Review project",
            "due_date": None,
            "priority": "high",
            "is_recurring": True,
            "rrule": "FREQ=DAILY",
            "person_ids": [person.id],
            "tag_ids": [tag.id],
        }

        try:
            with (
                patch.object(main, "parse_reminder_text_async", AsyncMock(return_value=(parsed, ""))),
                patch.object(main, "fire_ha_event"),
            ):
                asyncio.run(main.update_reminder(reminder.id, request, db=session))

            session.expire_all()
            saved = session.query(models.Reminder).filter_by(id=reminder.id).one()
            self.assertEqual([item.id for item in saved.people], [person.id])
            self.assertEqual([item.id for item in saved.tags], [tag.id])
            self.assertEqual(saved.priority, models.PriorityEnum.high)
            self.assertTrue(saved.is_recurring)
            self.assertEqual(saved.rrule, "FREQ=DAILY")
        finally:
            session.close()
            models.Base.metadata.drop_all(engine)
            engine.dispose()

    def test_rewording_daily_reminder_without_recurrence_keeps_daily_rule(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)()
        reminder = models.Reminder(
            title="Water plants",
            parsed_text="Water plants every day",
            due_date=datetime(2027, 1, 5, 15, 0, tzinfo=timezone.utc),
            is_recurring=True,
            rrule="FREQ=DAILY",
        )
        session.add(reminder)
        session.commit()
        request = type(
            "Request",
            (),
            {"json": AsyncMock(return_value={
                "parsed_text": "Please water the plants regularly",
            })},
        )()
        parsed_without_recurrence = {
            "title": "Please water the plants regularly",
            "is_recurring": False,
            "rrule": None,
        }

        try:
            with (
                patch.object(main, "parse_reminder_text_async", AsyncMock(return_value=(parsed_without_recurrence, ""))),
                patch.object(main, "fire_ha_event"),
            ):
                asyncio.run(main.update_reminder(reminder.id, request, db=session))

            session.expire_all()
            saved = session.query(models.Reminder).filter_by(id=reminder.id).one()
            self.assertTrue(saved.is_recurring)
            self.assertEqual(saved.rrule, "FREQ=DAILY")
        finally:
            session.close()
            models.Base.metadata.drop_all(engine)
            engine.dispose()

    def test_explicit_stop_repeating_clears_daily_rule(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)()
        reminder = models.Reminder(
            title="Water plants",
            parsed_text="Water plants every day",
            due_date=datetime(2027, 1, 5, 15, 0, tzinfo=timezone.utc),
            is_recurring=True,
            rrule="FREQ=DAILY",
        )
        session.add(reminder)
        session.commit()
        request = type(
            "Request",
            (),
            {"json": AsyncMock(return_value={
                "parsed_text": "Stop repeating: water the plants",
            })},
        )()
        parsed_without_recurrence = {
            "title": "Water the plants",
            "is_recurring": False,
            "rrule": None,
        }

        try:
            with (
                patch.object(main, "parse_reminder_text_async", AsyncMock(return_value=(parsed_without_recurrence, ""))),
                patch.object(main, "fire_ha_event"),
            ):
                asyncio.run(main.update_reminder(reminder.id, request, db=session))

            session.expire_all()
            saved = session.query(models.Reminder).filter_by(id=reminder.id).one()
            self.assertFalse(saved.is_recurring)
            self.assertIsNone(saved.rrule)
        finally:
            session.close()
            models.Base.metadata.drop_all(engine)
            engine.dispose()

    def test_rewording_text_keeps_existing_priority_and_color_when_parser_uses_defaults(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)()
        reminder = models.Reminder(
            title="Water plants",
            parsed_text="Water plants urgently",
            priority=models.PriorityEnum.high,
            color="#225577",
        )
        session.add(reminder)
        session.commit()
        request = type(
            "Request",
            (),
            {"json": AsyncMock(return_value={
                "parsed_text": "Please water the plants carefully",
            })},
        )()
        parser_defaults = {
            "title": "Please water the plants carefully",
            "priority": "normal",
            "color": "#FF6F1F",
            "is_recurring": False,
            "rrule": None,
        }

        try:
            with (
                patch.object(main, "parse_reminder_text_async", AsyncMock(return_value=(parser_defaults, ""))),
                patch.object(main, "fire_ha_event"),
            ):
                asyncio.run(main.update_reminder(reminder.id, request, db=session))

            session.expire_all()
            saved = session.query(models.Reminder).filter_by(id=reminder.id).one()
            self.assertEqual(saved.priority, models.PriorityEnum.high)
            self.assertEqual(saved.color, "#225577")
        finally:
            session.close()
            models.Base.metadata.drop_all(engine)
            engine.dispose()

    def test_title_edit_preserves_manual_fields_completion_and_timestamps(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)()
        due = datetime(2026, 12, 22, 15, 0, tzinfo=timezone.utc)
        eta = datetime(2026, 12, 22, 17, 30, tzinfo=timezone.utc)
        last_followup = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
        followup_start = datetime(2026, 12, 20, 11, 0, tzinfo=timezone.utc)
        completed_at = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
        reminder = models.Reminder(
            title="Water plants",
            parsed_text="Water plants tomorrow at 9 am",
            due_date=due,
            eta=eta,
            difficulty=models.DifficultyEnum.hard,
            points=16,
            estimated_hours=2,
            completed=True,
            completed_at=completed_at,
            follow_up_interval_minutes=15,
            follow_up_duration_minutes=60,
            last_follow_up=last_followup,
            followup_start_time=followup_start,
        )
        session.add(reminder)
        session.commit()
        reminder_id = reminder.id
        request = type(
            "Request",
            (),
            {
                "json": AsyncMock(
                    return_value={
                        "title": "Water plants carefully",
                        "parsed_text": "Water plants tomorrow at 9 am",
                    }
                )
            },
        )()
        limited_parse_result = {
            "title": "Water plants",
            "due_date": None,
            "tag_ids": [],
            "person_ids": [],
        }

        try:
            with (
                patch.object(main, "parse_reminder_text_async", AsyncMock(return_value=(limited_parse_result, ""))),
                patch.object(main, "fire_ha_event"),
            ):
                asyncio.run(main.update_reminder(reminder_id, request, db=session))

            session.expire_all()
            saved = session.query(models.Reminder).filter_by(id=reminder_id).one()
            self.assertEqual(saved.title, "Water plants carefully")
            self.assertEqual(saved.difficulty, models.DifficultyEnum.hard)
            self.assertEqual(saved.points, 16)
            self.assertEqual(saved.estimated_hours, 2)
            self.assertTrue(saved.completed)
            self.assertEqual(format_backend_datetime(saved.due_date), due.isoformat().replace("+00:00", "Z"))
            self.assertEqual(format_backend_datetime(saved.eta), eta.isoformat().replace("+00:00", "Z"))
            self.assertEqual(format_backend_datetime(saved.last_follow_up), last_followup.isoformat().replace("+00:00", "Z"))
            self.assertEqual(format_backend_datetime(saved.followup_start_time), followup_start.isoformat().replace("+00:00", "Z"))
            self.assertEqual(format_backend_datetime(saved.completed_at), completed_at.isoformat().replace("+00:00", "Z"))
        finally:
            session.close()
            models.Base.metadata.drop_all(engine)
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
