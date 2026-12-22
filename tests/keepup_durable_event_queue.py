#!/usr/bin/env python3
"""Regression tests for durable, non-destructive queued event reads."""

from __future__ import annotations

import pathlib
import sys
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP_ROOT = ROOT / "keepup_reminder"
sys.path.insert(0, str(APP_ROOT))

from app import main, models  # noqa: E402


class DurableEventQueueTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(bind=self.engine)
        self.session_factory_patch = patch.object(main, "SessionLocal", self.session_factory)
        self.session_factory_patch.start()

    def tearDown(self):
        self.session_factory_patch.stop()
        models.Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def test_queued_event_timestamp_is_timezone_aware_utc(self):
        db = self.session_factory()
        try:
            event = main._enqueue_ha_event(db, "keepup_test_event", {})
            timestamp = datetime.fromisoformat(event["ts"])
            self.assertIsNotNone(timestamp.utcoffset())
            self.assertEqual(timestamp.utcoffset(), timedelta(0))
        finally:
            db.close()

    def test_unacknowledged_event_survives_process_memory_restart(self):
        import asyncio

        main.fire_ha_event("keepup_backend_reminder_due", {"id": 7})

        result = asyncio.run(main.get_queued_events(consume=False, db=self.session_factory()))

        self.assertEqual(len(result["events"]), 1)
        self.assertEqual(result["events"][0]["data"]["id"], 7)

    def test_default_reads_do_not_consume_unacknowledged_event(self):
        import asyncio

        main.fire_ha_event("keepup_backend_reminder_due", {"id": 8})

        first = asyncio.run(main.get_queued_events(db=self.session_factory()))
        second = asyncio.run(main.get_queued_events(db=self.session_factory()))

        self.assertEqual(first, second)
        self.assertEqual(len(second["events"]), 1)

    def test_completion_and_outbox_event_roll_back_together_on_event_failure(self):
        db = self.session_factory()
        reminder = models.Reminder(title="Atomic completion", completed=False)
        db.add(reminder)
        db.commit()
        reminder_id = reminder.id

        with patch.object(main, "fire_ha_event", side_effect=RuntimeError("outbox failure")):
            with self.assertRaisesRegex(RuntimeError, "outbox failure"):
                main.patch_reminder_complete_endpoint(reminder_id, True, db=db)

        db.expire_all()
        saved = db.query(models.Reminder).filter_by(id=reminder_id).one()
        self.assertFalse(saved.completed)
        db.close()

    def test_put_completion_and_outbox_event_roll_back_together_on_event_failure(self):
        import asyncio
        from unittest.mock import AsyncMock

        db = self.session_factory()
        reminder = models.Reminder(title="Atomic PUT", completed=False)
        db.add(reminder)
        db.commit()
        reminder_id = reminder.id
        request = type(
            "Request",
            (),
            {"json": AsyncMock(return_value={"title": "Atomic PUT", "completed": True})},
        )()

        with patch.object(main, "fire_ha_event", side_effect=RuntimeError("outbox failure")):
            with self.assertRaisesRegex(RuntimeError, "outbox failure"):
                asyncio.run(main.update_reminder(reminder_id, request, db=db))

        db.expire_all()
        saved = db.query(models.Reminder).filter_by(id=reminder_id).one()
        self.assertFalse(saved.completed)
        db.close()

    def test_stale_recurring_completion_retry_does_not_complete_next_occurrence(self):
        from datetime import datetime, timedelta, timezone
        from fastapi import HTTPException
        from app import crud

        db = self.session_factory()
        due = datetime.now(timezone.utc) - timedelta(days=1)
        reminder = models.Reminder(
            title="Retry-safe daily reminder",
            due_date=due,
            is_recurring=True,
            rrule="FREQ=DAILY",
            completed=False,
        )
        db.add(reminder)
        db.commit()
        reminder_id = reminder.id

        with patch.object(crud, "get_user_configured_timezone", return_value="UTC"):
            first = main.patch_reminder_complete_endpoint(
                reminder_id,
                True,
                expected_due_date=due.isoformat(),
                db=db,
            )
            advanced_due = first.due_date
            with self.assertRaises(HTTPException) as raised:
                main.patch_reminder_complete_endpoint(
                    reminder_id,
                    True,
                    expected_due_date=due.isoformat(),
                    db=db,
                )

        self.assertEqual(raised.exception.status_code, 409)
        db.expire_all()
        saved = db.query(models.Reminder).filter_by(id=reminder_id).one()
        self.assertFalse(saved.completed)
        self.assertEqual(saved.due_date.replace(tzinfo=timezone.utc), advanced_due.replace(tzinfo=timezone.utc))
        self.assertEqual(
            db.query(models.ReminderCompletion).filter_by(reminder_id=reminder_id).count(),
            1,
        )
        db.close()

    def test_stale_put_retry_does_not_complete_next_recurring_occurrence(self):
        import asyncio
        from datetime import datetime, timedelta, timezone
        from fastapi import HTTPException
        from unittest.mock import AsyncMock
        from app import crud

        db = self.session_factory()
        due = datetime.now(timezone.utc) - timedelta(days=1)
        reminder = models.Reminder(
            title="Retry-safe PUT",
            due_date=due,
            is_recurring=True,
            rrule="FREQ=DAILY",
            completed=False,
        )
        db.add(reminder)
        db.commit()
        reminder_id = reminder.id
        request_data = {
            "title": "Retry-safe PUT",
            "due_date": due.isoformat(),
            "is_recurring": True,
            "rrule": "FREQ=DAILY",
            "completed": True,
        }

        with patch.object(crud, "get_user_configured_timezone", return_value="UTC"):
            first = asyncio.run(
                main.update_reminder(
                    reminder_id,
                    type("Request", (), {"json": AsyncMock(return_value=request_data)})(),
                    db=db,
                )
            )
            advanced_due = first.due_date
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(
                    main.update_reminder(
                        reminder_id,
                        type("Request", (), {"json": AsyncMock(return_value=request_data)})(),
                        db=db,
                    )
                )

        self.assertEqual(raised.exception.status_code, 409)
        db.expire_all()
        saved = db.query(models.Reminder).filter_by(id=reminder_id).one()
        self.assertFalse(saved.completed)
        self.assertEqual(saved.due_date.replace(tzinfo=timezone.utc), advanced_due.replace(tzinfo=timezone.utc))
        self.assertEqual(
            db.query(models.ReminderCompletion).filter_by(reminder_id=reminder_id).count(),
            1,
        )
        db.close()

    def test_calendar_reconcile_completion_and_outbox_roll_back_together(self):
        from datetime import datetime, timedelta, timezone
        from app.main import CalendarEventReconcile

        db = self.session_factory()
        now = datetime.now(timezone.utc)
        reminder = models.Reminder(
            title="Imported calendar event",
            due_date=now,
            completed=False,
            external_source="calendar.test",
            external_id="event-1",
        )
        db.add(reminder)
        db.commit()
        reminder_id = reminder.id
        payload = CalendarEventReconcile(
            external_source="calendar.test",
            external_ids=[],
            window_start=now - timedelta(minutes=1),
            window_end=now + timedelta(minutes=1),
        )

        with patch.object(main, "fire_ha_event", side_effect=RuntimeError("outbox failure")):
            with self.assertRaisesRegex(RuntimeError, "outbox failure"):
                main.reconcile_calendar_event_imports(payload, db=db)

        db.expire_all()
        saved = db.query(models.Reminder).filter_by(id=reminder_id).one()
        self.assertFalse(saved.completed)
        db.close()

    def test_rescheduled_calendar_import_behind_cursor_queues_due_event(self):
        from datetime import datetime, timedelta, timezone

        now = datetime.now(timezone.utc)
        db = self.session_factory()
        reminder = models.Reminder(
            title="Calendar visit",
            due_date=now + timedelta(hours=2),
            completed=False,
            external_source="calendar.test",
            external_id="visit-1",
        )
        db.add(reminder)
        db.add(
            models.Settings(
                key="due_event_last_scan",
                value=(now - timedelta(minutes=1)).isoformat(),
                description="Last successful due-event scheduler scan",
            )
        )
        db.commit()
        reminder_id = reminder.id
        payload = main.CalendarEventImport(
            external_source="calendar.test",
            external_id="visit-1",
            title="Calendar visit",
            due_date=now - timedelta(minutes=2),
        )

        main.import_calendar_event(payload, db=db)

        due_events = [
            row.event for row in db.query(models.QueuedEvent).all()
            if row.event["type"] == "keepup_backend_reminder_due"
        ]
        self.assertEqual(len(due_events), 1)
        self.assertEqual(due_events[0]["data"]["id"], reminder_id)
        db.close()

    def test_moved_due_date_behind_cursor_queues_due_event_with_update(self):
        import asyncio
        from datetime import datetime, timedelta, timezone
        from unittest.mock import AsyncMock

        now = datetime.now(timezone.utc)
        db = self.session_factory()
        reminder = models.Reminder(
            title="Rescheduled reminder", due_date=now + timedelta(hours=2), completed=False
        )
        db.add(reminder)
        db.add(
            models.Settings(
                key="due_event_last_scan",
                value=(now - timedelta(minutes=1)).isoformat(),
                description="Last successful due-event scheduler scan",
            )
        )
        db.commit()
        reminder_id = reminder.id
        due = now - timedelta(minutes=2)
        request = type(
            "Request",
            (),
            {"json": AsyncMock(return_value={
                "title": "Rescheduled reminder",
                "due_date": due.isoformat(),
                "completed": False,
            })},
        )()

        asyncio.run(main.update_reminder(reminder_id, request, db=db))

        events = [row.event for row in db.query(models.QueuedEvent).all()]
        due_events = [event for event in events if event["type"] == "keepup_backend_reminder_due"]
        self.assertEqual(len(due_events), 1)
        self.assertEqual(due_events[0]["data"]["id"], reminder_id)
        db.close()

    def test_calendar_import_at_scan_cursor_is_queued_atomically(self):
        from datetime import datetime, timedelta, timezone

        due = datetime.now(timezone.utc) - timedelta(minutes=2)
        db = self.session_factory()
        db.add(
            models.Settings(
                key="due_event_last_scan",
                value=due.isoformat(),
                description="Last successful due-event scheduler scan",
            )
        )
        db.commit()
        payload = main.CalendarEventImport(
            external_source="calendar.test",
            external_id="late-event",
            title="Late calendar insertion",
            due_date=due,
        )

        created = main.import_calendar_event(payload, db=db)

        queued = db.query(models.QueuedEvent).all()
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0].event["data"]["id"], created.id)
        db.close()

    def test_new_overdue_reminder_at_scan_cursor_is_queued_atomically(self):
        import asyncio
        from datetime import datetime, timedelta, timezone
        from unittest.mock import AsyncMock

        due = datetime.now(timezone.utc) - timedelta(minutes=2)
        db = self.session_factory()
        db.add(
            models.Settings(
                key="due_event_last_scan",
                value=due.isoformat(),
                description="Last successful due-event scheduler scan",
            )
        )
        db.commit()
        request = type(
            "Request",
            (),
            {"json": AsyncMock(return_value={"title": "Late insertion", "due_date": due.isoformat()})},
        )()

        created = asyncio.run(main.create_reminder(request, db=db))

        queued = db.query(models.QueuedEvent).all()
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0].event["type"], "keepup_backend_reminder_due")
        self.assertEqual(queued[0].event["data"]["id"], created.id)
        db.close()

    def test_repeated_identical_overdue_calendar_import_queues_one_due_event(self):
        from datetime import datetime, timedelta, timezone

        db = self.session_factory()
        now = datetime.now(timezone.utc)
        due = now - timedelta(seconds=15)
        db.add(models.Settings(
            key="due_event_last_scan",
            value=(now - timedelta(seconds=5)).isoformat(),
            description="Last successful due-event scheduler scan",
        ))
        db.commit()
        payload = main.CalendarEventImport(
            external_source="calendar.test",
            external_id="same-overdue-event",
            title="Overdue calendar event",
            due_date=due,
        )

        imported = [main.import_calendar_event(payload, db=db) for _ in range(3)]

        self.assertEqual(len({reminder.id for reminder in imported}), 1)
        due_events = [
            row for row in db.query(models.QueuedEvent).all()
            if row.event["type"] == "keepup_backend_reminder_due"
        ]
        self.assertEqual(len(due_events), 1)
        self.assertEqual(due_events[0].event["data"]["id"], imported[0].id)
        db.close()

    def test_followup_failure_rolls_back_that_reminder_and_processes_the_rest(self):
        from datetime import datetime, timedelta, timezone
        from app import crud

        db = self.session_factory()
        due = datetime.now(timezone.utc) - timedelta(minutes=10)
        first = models.Reminder(
            title="Failing follow-up", due_date=due, completed=False,
            follow_up_interval_minutes=1,
        )
        second = models.Reminder(
            title="Healthy follow-up", due_date=due, completed=False,
            follow_up_interval_minutes=1,
        )
        db.add_all([first, second])
        db.commit()
        first_id, second_id = first.id, second.id

        def enqueue(db_session, reminder):
            if reminder.id == first_id:
                raise RuntimeError("simulated outbox failure")
            main.fire_ha_event(
                "keepup_backend_reminder_followup", {"id": reminder.id}, db=db_session
            )

        processed = crud.process_followups(db, enqueue_event=enqueue)

        self.assertEqual([reminder.id for reminder in processed], [second_id])
        db.expire_all()
        self.assertIsNone(db.query(models.Reminder).filter_by(id=first_id).one().last_follow_up)
        self.assertIsNotNone(db.query(models.Reminder).filter_by(id=second_id).one().last_follow_up)
        queued = db.query(models.QueuedEvent).all()
        self.assertEqual([event.event["data"]["id"] for event in queued], [second_id])
        db.close()

    def test_replace_import_clears_events_for_the_displaced_database(self):
        import asyncio
        from unittest.mock import AsyncMock

        main.fire_ha_event("keepup_backend_reminder_due", {"id": 1, "title": "Old reminder"})
        backup = {
            "version": "1.0",
            "reminders": [{"id": 2, "title": "Replacement reminder"}],
            "tags": [],
            "people": [],
            "settings": [],
            "reminder_templates": [],
            "reminder_completions": [],
            "subtasks": [],
        }
        request = type("Request", (), {"json": AsyncMock(return_value=backup)})()

        asyncio.run(main.import_database(request, mode="replace", db=self.session_factory()))

        events = asyncio.run(main.get_queued_events(consume=False, db=self.session_factory()))
        self.assertEqual(events, {"events": []})

    def test_acknowledgment_removes_persisted_event(self):
        import asyncio

        main.fire_ha_event("keepup_backend_reminder_due", {"id": 9})
        event_id = asyncio.run(main.get_queued_events(consume=False, db=self.session_factory()))["events"][0]["id"]

        result = asyncio.run(
            main.acknowledge_queued_events(
                main.EventAcknowledgement(ids=[event_id]), db=self.session_factory()
            )
        )

        self.assertEqual(result, {"acknowledged": 1})
        self.assertEqual(
            asyncio.run(main.get_queued_events(consume=False, db=self.session_factory())),
            {"events": []},
        )


if __name__ == "__main__":
    unittest.main()
