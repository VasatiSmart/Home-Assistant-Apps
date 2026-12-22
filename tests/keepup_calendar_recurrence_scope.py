#!/usr/bin/env python3
"""Recurrence-scoped calendar writes must be rejected before HTTP requests."""

from __future__ import annotations

import asyncio
import importlib.util
import pathlib
import sys
import types
import unittest
from enum import IntFlag
from types import SimpleNamespace

ROOT = pathlib.Path(__file__).resolve().parents[1]
INTEGRATION = ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder"


class FakeResponse:
    def __init__(self, status=200):
        self.status = status

    async def json(self):
        return {"id": 11}

    async def text(self):
        return "unexpected write"


class FakeRequest:
    def __init__(self, session, response=None):
        self.session = session
        self.response = response or FakeResponse()

    async def __aenter__(self):
        return self.response

    async def __aexit__(self, *args):
        return False


class FakeSession:
    def __init__(self):
        self.writes = []

    def put(self, *args, **kwargs):
        self.writes.append(("put", args, kwargs))
        return FakeRequest(self)

    def delete(self, *args, **kwargs):
        self.writes.append(("delete", args, kwargs))
        return FakeRequest(self, FakeResponse(status=204))


def load_calendar_module():
    ha = types.ModuleType("homeassistant")
    ha.__path__ = []
    components = types.ModuleType("homeassistant.components")
    components.__path__ = []
    calendar_component = types.ModuleType("homeassistant.components.calendar")

    class CalendarEntity:
        pass

    class CalendarEntityFeature(IntFlag):
        CREATE_EVENT = 1
        UPDATE_EVENT = 2
        DELETE_EVENT = 4

    calendar_component.CalendarEntity = CalendarEntity
    calendar_component.CalendarEntityFeature = CalendarEntityFeature
    class CalendarEvent:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    calendar_component.CalendarEvent = CalendarEvent

    helpers = types.ModuleType("homeassistant.helpers")
    helpers.__path__ = []
    entity_platform = types.ModuleType("homeassistant.helpers.entity_platform")
    entity_platform.AddEntitiesCallback = object
    event = types.ModuleType("homeassistant.helpers.event")
    event.async_track_time_interval = lambda *args, **kwargs: lambda: None
    typing = types.ModuleType("homeassistant.helpers.typing")
    typing.ConfigType = dict
    typing.DiscoveryInfoType = dict
    core = types.ModuleType("homeassistant.core")
    core.HomeAssistant = object
    config_entries = types.ModuleType("homeassistant.config_entries")
    config_entries.ConfigEntry = object

    sys.modules.update({
        "homeassistant": ha,
        "homeassistant.components": components,
        "homeassistant.components.calendar": calendar_component,
        "homeassistant.helpers": helpers,
        "homeassistant.helpers.entity_platform": entity_platform,
        "homeassistant.helpers.event": event,
        "homeassistant.helpers.typing": typing,
        "homeassistant.core": core,
        "homeassistant.config_entries": config_entries,
    })

    package_name = "keepup_calendar_scope_test"
    package = types.ModuleType(package_name)
    package.__path__ = [str(INTEGRATION)]
    package.DOMAIN = "keepup_reminder"
    sys.modules[package_name] = package

    helper_module = types.ModuleType(f"{package_name}.helpers")
    helper_module.get_api_session = lambda hass: None
    helper_module.build_calendar_update_payload = lambda event: {}
    helper_module.fetch_all_reminders = lambda *args, **kwargs: []
    helper_module.fetch_people_and_tags = lambda *args, **kwargs: ([], [])
    helper_module.get_entry_url = lambda *args, **kwargs: ""
    helper_module.normalize_api_url = lambda *args, **kwargs: ""
    helper_module.parse_backend_datetime = lambda value: value
    helper_module.reminder_id_from_event_uid = lambda value: str(value)
    sys.modules[f"{package_name}.helpers"] = helper_module

    spec = importlib.util.spec_from_file_location(
        f"{package_name}.calendar", INTEGRATION / "calendar.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class CalendarRecurrenceScopeTest(unittest.IsolatedAsyncioTestCase):
    def test_daily_recurrence_projection_keeps_chicago_wall_time_across_dst(self):
        from datetime import datetime, timezone
        from zoneinfo import ZoneInfo

        calendar = load_calendar_module()
        chicago = ZoneInfo("America/Chicago")
        cases = [
            (datetime(2027, 3, 13, 15, tzinfo=timezone.utc), datetime(2027, 3, 14, 8, 30, tzinfo=chicago), datetime(2027, 3, 14, 9, 30, tzinfo=chicago), "2027-03-14T09:00:00-05:00"),
            (datetime(2027, 11, 6, 14, tzinfo=timezone.utc), datetime(2027, 11, 7, 8, 30, tzinfo=chicago), datetime(2027, 11, 7, 9, 30, tzinfo=chicago), "2027-11-07T09:00:00-06:00"),
        ]

        for due, window_start, window_end, expected in cases:
            with self.subTest(expected=expected):
                events = calendar._build_calendar_events(
                    [{"id": 11, "title": "Daily task", "due_date": due,
                      "is_recurring": True, "rrule": "FREQ=DAILY"}],
                    window_start,
                    window_end,
                    lambda reminder: "",
                    timezone_name="America/Chicago",
                )
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0].start.isoformat(), expected)

    async def test_all_calendar_writes_reject_recurrence_scopes_before_http(self):
        calendar = load_calendar_module()
        entities = [
            calendar.KeepUpPersonCalendar({"id": 7, "name": "Sam"}, "http://keepup/reminders"),
            calendar.KeepUpAllRemindersCalendar("http://keepup/reminders"),
            calendar.KeepUpTagCalendar({"id": 9, "name": "Home"}, "http://keepup/reminders"),
        ]
        scopes = [
            {"recurrence_id": "2027-01-02T09:00:00+00:00", "recurrence_range": None},
            {"recurrence_id": None, "recurrence_range": "THIS"},
            {"recurrence_id": "2027-01-02T09:00:00+00:00", "recurrence_range": "THISANDFUTURE"},
        ]

        for entity in entities:
            entity.hass = SimpleNamespace(config=SimpleNamespace(time_zone="UTC"))

            async def no_refresh():
                return None

            entity.async_update = no_refresh
            for scope in scopes:
                for operation in ("update", "delete"):
                    with self.subTest(entity=type(entity).__name__, operation=operation, scope=scope):
                        session = FakeSession()
                        calendar.async_get_clientsession = lambda hass, session=session: session
                        try:
                            if operation == "update":
                                await entity.async_update_event(
                                    "11", {"summary": "Edited"}, **scope
                                )
                            else:
                                await entity.async_delete_event("11", **scope)
                        except ValueError:
                            pass
                        else:
                            self.fail("recurrence-scoped action must be rejected")
                        self.assertEqual(session.writes, [])


if __name__ == "__main__":
    unittest.main()
