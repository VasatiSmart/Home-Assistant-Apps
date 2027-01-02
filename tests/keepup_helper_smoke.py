#!/usr/bin/env python3
"""Lightweight smoke tests for KeepUp integration helpers.

This avoids pytest/Home Assistant dependencies by stubbing the HA modules
needed to import `INTEGRATION.helpers`.
"""

from __future__ import annotations

import asyncio
import importlib.util
import pathlib
import sys
import types
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parents[1]
HELPERS_PATH = ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder" / "helpers.py"
CONFIG_FLOW_PATH = ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder" / "config_flow.py"
INTEGRATION_INIT_PATH = ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder" / "__init__.py"


def install_stubs():
    if "homeassistant" not in sys.modules:
        ha = types.ModuleType("homeassistant")
        helpers = types.ModuleType("homeassistant.helpers")
        network = types.ModuleType("homeassistant.helpers.network")
        aiohttp_client = types.ModuleType("homeassistant.helpers.aiohttp_client")

        async def async_get_url(_hass):
            return _hass._resolved_url

        def async_get_clientsession(hass):
            return hass._session

        def async_create_clientsession(hass, **kwargs):
            session = FakeSession({})
            session.cookie_jar = kwargs["cookie_jar"]
            hass._created_session = session
            hass._created_session_kwargs = kwargs
            return session

        network.async_get_url = async_get_url
        aiohttp_client.async_get_clientsession = async_get_clientsession
        aiohttp_client.async_create_clientsession = async_create_clientsession

        sys.modules["homeassistant"] = ha
        sys.modules["homeassistant.helpers"] = helpers
        sys.modules["homeassistant.helpers.network"] = network
        sys.modules["homeassistant.helpers.aiohttp_client"] = aiohttp_client

    if "aiohttp" not in sys.modules:
        aiohttp = types.ModuleType("aiohttp")

        class ClientError(Exception):
            pass

        class ClientTimeout:
            def __init__(self, total=None, connect=None):
                self.total = total
                self.connect = connect

        aiohttp.CookieJar = lambda unsafe=False: FakeCookieJar(unsafe=unsafe)

        aiohttp.ClientError = ClientError
        aiohttp.ClientTimeout = ClientTimeout
        sys.modules["aiohttp"] = aiohttp


class FakeResponse:
    def __init__(self, status, payload=None):
        self.status = status
        self._payload = payload if payload is not None else []

    async def json(self):
        return self._payload

    async def text(self):
        return str(self._payload)


class FakeRequestContext:
    def __init__(self, response):
        self._response = response

    async def __aenter__(self):
        return self._response

    async def __aexit__(self, exc_type, exc, tb):
        return False


class FakeSession:
    def __init__(self, mapping):
        self.mapping = mapping
        self.calls = []
        self.cookie_jar = FakeCookieJar()
        self.closed = False

    def detach(self):
        self.closed = True

    def get(self, url, timeout=None, params=None):
        self.calls.append((url, timeout, params))
        response = self.mapping.get(url, FakeResponse(404, []))
        return FakeRequestContext(response)


class FakeHass:
    def __init__(self, resolved_url=None, internal_url=None, external_url=None, session=None):
        self._resolved_url = resolved_url
        self._session = session
        self.data = {}
        self.config = types.SimpleNamespace(internal_url=internal_url, external_url=external_url)


class FakeCookieJar:
    def __init__(self, unsafe=False):
        self.unsafe = unsafe
        self.cookies = None
        self.response_url = None

    def update_cookies(self, cookies, response_url=None):
        self.cookies = cookies
        self.response_url = response_url


def load_helpers():
    install_stubs()
    spec = importlib.util.spec_from_file_location("keepup_helpers", HELPERS_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def test_normalize_api_url():
    helpers = load_helpers()

    assert asyncio.run(helpers.normalize_api_url("http://localhost:11446", "/reminders")) == "http://localhost:11446/reminders"

    hass = FakeHass(resolved_url="http://homeassistant.local:8123")
    got = asyncio.run(helpers.normalize_api_url("/api/hassio_ingress/abc123", "/events", hass))
    assert got == "http://homeassistant.local:8123/api/hassio_ingress/abc123/events"

    hass = FakeHass(resolved_url=None, internal_url="http://internal:8123")
    got = asyncio.run(helpers.normalize_api_url("/api/hassio_ingress/abc123", "/events", hass))
    assert got == "http://internal:8123/api/hassio_ingress/abc123/events"


def test_prepare_ingress_session_installs_supervisor_cookie():
    helpers = load_helpers()
    supervisor_calls = []

    class CreateSessionOptions:
        def __init__(self, user_id):
            self.user_id = user_id

    class FakeIngress:
        async def create_session(self, options):
            supervisor_calls.append(options.user_id)
            return "supervisor-session"

    class FakeUser:
        id = "owner-user-id"
        is_owner = True
        is_active = True

    async def async_get_users():
        return [FakeUser()]

    session = FakeSession({})
    hass = FakeHass(resolved_url="http://192.168.1.20:8123", session=session)
    hass.auth = types.SimpleNamespace(async_get_users=async_get_users)

    handler = types.ModuleType("homeassistant.components.hassio.handler")
    handler.get_supervisor_client = lambda _hass: types.SimpleNamespace(ingress=FakeIngress())
    components = types.ModuleType("homeassistant.components")
    hassio = types.ModuleType("homeassistant.components.hassio")
    models = types.ModuleType("aiohasupervisor.models")
    models.CreateSessionOptions = CreateSessionOptions
    aiohasupervisor = types.ModuleType("aiohasupervisor")
    yarl = types.ModuleType("yarl")
    yarl.URL = str
    sys.modules["homeassistant.components"] = components
    sys.modules["homeassistant.components.hassio"] = hassio
    sys.modules["homeassistant.components.hassio.handler"] = handler
    sys.modules["aiohasupervisor"] = aiohasupervisor
    sys.modules["aiohasupervisor.models"] = models
    sys.modules["yarl"] = yarl

    asyncio.run(helpers.async_prepare_ingress_session(hass, "/api/hassio_ingress/addon-token"))
    assert supervisor_calls == ["owner-user-id"]
    ingress_session = helpers.get_api_session(hass)
    assert ingress_session is hass._created_session
    assert ingress_session.cookie_jar.unsafe is True
    assert ingress_session.cookie_jar.cookies == {"ingress_session": "supervisor-session"}
    assert ingress_session.cookie_jar.response_url == "http://192.168.1.20:8123/api/hassio_ingress/addon-token/"
    assert hass._created_session_kwargs["cookie_jar"].unsafe is True

    # Entry setup follows config-flow validation and reuses the same session.
    asyncio.run(helpers.async_prepare_ingress_session(hass, "/api/hassio_ingress/addon-token"))
    assert supervisor_calls == ["owner-user-id", "owner-user-id"]
    assert helpers.get_api_session(hass) is ingress_session

    # Direct URLs do not request a Supervisor session.
    asyncio.run(helpers.async_prepare_ingress_session(hass, "http://localhost:11446"))
    assert supervisor_calls == ["owner-user-id", "owner-user-id"]
    helpers.close_api_session(hass)
    assert ingress_session.closed is True
    assert helpers.get_api_session(hass) is session


def test_validate_ingress_session_recreates_stale_cookie():
    helpers = load_helpers()
    supervisor_calls = []
    created_sessions = iter(["old-session", "new-session"])

    class CreateSessionOptions:
        def __init__(self, user_id):
            self.user_id = user_id

    class FakeIngress:
        async def create_session(self, options):
            supervisor_calls.append(("create", options.user_id))
            return next(created_sessions)

        async def validate_session(self, session):
            supervisor_calls.append(("validate", session))
            raise RuntimeError("Supervisor no longer recognizes the session")

    class FakeUser:
        id = "owner-user-id"
        is_owner = True
        is_active = True

    async def async_get_users():
        return [FakeUser()]

    handler = types.ModuleType("homeassistant.components.hassio.handler")
    handler.get_supervisor_client = lambda _hass: types.SimpleNamespace(
        ingress=FakeIngress()
    )
    components = types.ModuleType("homeassistant.components")
    hassio = types.ModuleType("homeassistant.components.hassio")
    models = types.ModuleType("aiohasupervisor.models")
    models.CreateSessionOptions = CreateSessionOptions
    sys.modules["homeassistant.components"] = components
    sys.modules["homeassistant.components.hassio"] = hassio
    sys.modules["homeassistant.components.hassio.handler"] = handler
    sys.modules["aiohasupervisor"] = types.ModuleType("aiohasupervisor")
    sys.modules["aiohasupervisor.models"] = models
    sys.modules["yarl"] = types.SimpleNamespace(URL=str)

    hass = FakeHass(resolved_url="http://192.168.1.20:8123", session=FakeSession({}))
    hass.auth = types.SimpleNamespace(async_get_users=async_get_users)
    base_url = "/api/hassio_ingress/addon-token"
    asyncio.run(helpers.async_prepare_ingress_session(hass, base_url))
    ingress_session = helpers.get_api_session(hass)

    renewed = asyncio.run(helpers.async_validate_ingress_session(hass))

    assert renewed is True
    assert supervisor_calls == [
        ("create", "owner-user-id"),
        ("validate", "old-session"),
        ("create", "owner-user-id"),
    ]
    assert ingress_session.cookie_jar.cookies == {"ingress_session": "new-session"}


def test_backend_preflight_surfaces_forbidden_ingress_response():
    helpers = load_helpers()
    base_url = "/api/hassio_ingress/addon-token"
    check_url = "http://homeassistant.local:8123/api/hassio_ingress/addon-token/server_time"
    hass = FakeHass(
        resolved_url="http://homeassistant.local:8123",
        session=FakeSession({check_url: FakeResponse(403, "403: Forbidden")}),
    )

    try:
        asyncio.run(helpers.async_check_backend(hass, base_url))
    except RuntimeError as exc:
        assert "403" in str(exc)
    else:
        raise AssertionError("backend preflight must surface an Ingress authorization failure")

    working_hass = FakeHass(
        resolved_url="http://homeassistant.local:8123",
        session=FakeSession({check_url: FakeResponse(200, {"time": "now"})}),
    )
    assert asyncio.run(helpers.async_check_backend(working_hass, base_url)) is None


def test_fetch_all_reminders_strict_mode_reports_http_errors():
    helpers = load_helpers()
    reminders_url = "http://localhost:11446/reminders"
    hass = FakeHass(session=FakeSession({reminders_url: FakeResponse(503, {"error": "offline"})}))

    try:
        asyncio.run(helpers.fetch_all_reminders(hass, reminders_url, raise_on_error=True))
    except RuntimeError as exc:
        assert "503" in str(exc)
    else:
        raise AssertionError("strict reminder fetch must not return an empty list on HTTP errors")


def test_fetch_people_and_tags():
    helpers = load_helpers()
    people_url = "http://localhost:11446/people"
    tags_url = "http://localhost:11446/tags"
    session = FakeSession(
        {
            people_url: FakeResponse(200, [{"id": 1, "name": "A"}]),
            tags_url: FakeResponse(500, {"error": "nope"}),
        }
    )
    hass = FakeHass(session=session)

    people, tags = asyncio.run(helpers.fetch_people_and_tags(hass, "http://localhost:11446"))
    assert people == [{"id": 1, "name": "A"}]
    assert tags == []
    assert len(session.calls) == 2


def test_fetch_all_reminders_paginates():
    helpers = load_helpers()

    class PagingSession:
        def __init__(self):
            self.params = []

        def get(self, _url, timeout=None, params=None):
            self.params.append(dict(params or {}))
            skip = (params or {}).get("skip", 0)
            payload = [{"id": skip + 1}, {"id": skip + 2}] if skip == 0 else [{"id": 3}]
            return FakeRequestContext(FakeResponse(200, payload))

    session = PagingSession()
    hass = FakeHass(session=session)
    reminders = asyncio.run(
        helpers.fetch_all_reminders(
            hass,
            "http://localhost:11446/reminders",
            {"tag_ids": "4"},
            page_size=2,
        )
    )
    assert [reminder["id"] for reminder in reminders] == [1, 2, 3]
    assert session.params == [
        {"tag_ids": "4", "skip": 0, "limit": 2},
        {"tag_ids": "4", "skip": 2, "limit": 2},
    ]


def test_resolve_entity_references():
    helpers = load_helpers()
    entities = [
        {"id": 1, "name": "Stephen", "aliases": [{"name": "Steve"}]},
        {"id": 2, "name": "Work", "aliases": []},
    ]

    resolved, missing = helpers.resolve_entity_references("steve, 2, Missing", entities)
    assert resolved == [1, 2]
    assert missing == ["Missing"]

    resolved, missing = helpers.resolve_entity_references(["Stephen", 1, "work"], entities)
    assert resolved == [1, 2]
    assert missing == []


def test_merge_entity_references_keeps_configured_assignments_and_deduplicates():
    helpers = load_helpers()
    merged = helpers.merge_entity_references(
        ["Maya", "work"],
        "maya, family",
    )
    assert merged == ["Maya", "work", "family"]
    resolved, missing = helpers.resolve_entity_references(
        merged,
        [
            {"id": 4, "name": "Maya"},
            {"id": 5, "name": "Work"},
            {"id": 6, "name": "Family"},
        ],
    )
    assert resolved == [4, 5, 6]
    assert missing == []


def test_apply_reminder_assignments_merges_configured_and_spoken_values():
    helpers = load_helpers()
    reminder, missing_people, missing_tags = helpers.apply_reminder_assignments(
        {"title": "Buy milk", "person_ids": (1, 2), "tag_ids": 7},
        3,
        (8, 9),
        [
            {"id": 1, "name": "Stephen"},
            {"id": 2, "name": "Maya"},
            {"id": 3, "name": "Jamie"},
        ],
        [
            {"id": 7, "name": "shopping"},
            {"id": 8, "name": "family"},
            {"id": 9, "name": "urgent"},
        ],
    )
    assert reminder["person_ids"] == [1, 2, 3]
    assert reminder["tag_ids"] == [7, 8, 9]
    assert missing_people == []
    assert missing_tags == []


def test_apply_reminder_assignments_reports_unknown_configuration():
    helpers = load_helpers()
    reminder, missing_people, missing_tags = helpers.apply_reminder_assignments(
        {"title": "Buy milk"},
        "Unknown person",
        "unknown tag",
        [],
        [],
    )
    assert reminder["person_ids"] == []
    assert reminder["tag_ids"] == []
    assert missing_people == ["Unknown person"]
    assert missing_tags == ["unknown tag"]


def test_assist_create_service_uses_keepup_person_and_tag_entity_pickers():
    integration_source = INTEGRATION_INIT_PATH.read_text(encoding="utf-8")
    service_source = (INTEGRATION_INIT_PATH.parent / "services.yaml").read_text(encoding="utf-8")
    blueprint_source = (
        ROOT
        / "../Keepup-Reminder-Home-Assistant-Blueprints/blueprints/automation/keepup_reminder/keepup_assist_add_reminder.yaml"
    ).read_text(encoding="utf-8")
    assert 'vol.Optional("person_ids", default=[]): vol.Any(list, tuple, cv.string, int)' in integration_source
    assert 'vol.Optional("tag_ids", default=[]): vol.Any(list, tuple, cv.string, int)' in integration_source
    assert 'apply_reminder_assignments(' in integration_source
    assert "person_entities:" in blueprint_source
    assert "tag_entities:" in blueprint_source
    assert 'integration: keepup_reminder' in blueprint_source
    assert 'model: "Person"' in blueprint_source
    assert 'model: "Tag"' in blueprint_source
    assert "state_attr(entity_id, 'keepup_id')" in blueprint_source
    assert 'person_ids: "{{ assigned_person_ids }}"' in blueprint_source
    assert 'tag_ids: "{{ assigned_tag_ids }}"' in blueprint_source
    assert "person_ids:" in service_source
    assert "tag_ids:" in service_source
    assert 'default_people' not in blueprint_source
    assert 'default_tags' not in blueprint_source


def test_entry_options_override_original_data():
    helpers = load_helpers()
    entry = types.SimpleNamespace(
        data={"url": "http://old:11446", "poll_interval": 2},
        options={"url": "http://new:11446", "poll_interval": "7"},
    )
    assert helpers.get_entry_url(entry) == "http://new:11446"
    assert helpers.get_entry_poll_interval(entry) == 7


def test_reminder_assignment_shapes():
    helpers = load_helpers()
    response = {
        "tags": [{"id": 4, "name": "Home"}, {"id": 9, "name": "Calls"}],
        "people": [{"id": 2, "name": "Stephen"}],
    }
    assert helpers.reminder_assignment_ids(response, "tags") == [4, 9]
    assert helpers.reminder_assignment_ids(response, "people") == [2]

    request = {"tag_ids": [4, 4, 9], "person_ids": [2]}
    assert helpers.reminder_assignment_ids(request, "tags") == [4, 9]
    assert helpers.reminder_assignment_ids(request, "people") == [2]


def test_calendar_partial_updates_preserve_unmentioned_metadata():
    helpers = load_helpers()
    start = datetime(2026, 8, 3, 19, 0, tzinfo=timezone.utc)
    payload = helpers.build_calendar_update_payload(
        {"summary": "Updated", "start": start}
    )
    assert payload == {
        "title": "Updated",
        "due_date": "2026-08-03T19:00:00+00:00",
    }
    assert "person_ids" not in payload
    assert "tag_ids" not in payload
    assert "priority" not in payload
    assert "is_recurring" not in payload
    assert helpers.reminder_id_from_event_uid(
        "11_2026-08-03T19:00:00+00:00"
    ) == "11"


def test_calendar_update_accepts_dtstart_and_localizes_all_day_dates():
    helpers = load_helpers()
    timed = datetime(2026, 8, 3, 19, 0, tzinfo=timezone.utc)
    assert helpers.build_calendar_update_payload(
        {"dtstart": timed}, "America/Chicago"
    ) == {"due_date": "2026-08-03T19:00:00+00:00"}

    from datetime import date
    assert helpers.build_calendar_update_payload(
        {"dtstart": date(2026, 8, 3)}, "America/Chicago"
    ) == {"due_date": "2026-08-03T00:00:00-05:00"}


def test_local_sensor_boundaries_are_converted_to_utc():
    helpers = load_helpers()
    now = datetime(2026, 7, 30, 12, 0, tzinfo=timezone.utc)
    _, day_start, day_end, week_start, week_end = (
        helpers.local_period_boundaries("America/Chicago", now)
    )
    assert day_start.isoformat() == "2026-07-30T05:00:00+00:00"
    assert day_end.isoformat() == "2026-07-31T05:00:00+00:00"
    assert week_start.isoformat() == "2026-07-27T05:00:00+00:00"
    assert week_end.isoformat() == "2026-08-03T05:00:00+00:00"


def test_assist_datetime_format_uses_selected_timezone():
    helpers = load_helpers()
    result = helpers.format_datetime_in_timezone(
        "2026-08-07T13:00:00Z",
        "%Y-%m-%d %I:%M %p",
        "America/New_York",
        "America/Chicago",
    )
    assert result == {
        "formatted_date": "2026-08-07 09:00 AM",
        "timezone": "America/New_York",
    }


def test_assist_datetime_format_falls_back_for_invalid_timezone():
    helpers = load_helpers()
    result = helpers.format_datetime_in_timezone(
        "2026-08-07T13:00:00Z",
        "%Y-%m-%d %I:%M %p",
        "Not/A_Real_Zone",
        "America/Chicago",
    )
    assert result == {
        "formatted_date": "2026-08-07 08:00 AM",
        "timezone": "America/Chicago",
    }


def test_assist_datetime_formatter_service_uses_home_assistant_fallback():
    integration_source = INTEGRATION_INIT_PATH.read_text(encoding="utf-8")
    assert "format_datetime_in_timezone" in integration_source
    assert 'hass.services.async_register(\n        DOMAIN,\n        "format_datetime"' in integration_source
    assert 'hass.config.time_zone' in integration_source


def test_assist_response_datetime_has_explicit_utc_marker():
    helpers = load_helpers()

    # SQLite drops the timezone marker from stored UTC values. Assist needs the
    # marker so Home Assistant can convert 1:00 PM UTC back to 8:00 AM Central.
    assert (
        helpers.normalize_backend_datetime_iso("2026-08-07T13:00:00")
        == "2026-08-07T13:00:00Z"
    )
    assert (
        helpers.normalize_backend_datetime_iso("2026-08-07T08:00:00-05:00")
        == "2026-08-07T13:00:00Z"
    )
    assert helpers.normalize_backend_datetime_iso("not-a-date") == "not-a-date"

    integration_source = INTEGRATION_INIT_PATH.read_text(encoding="utf-8")
    assert 'created["due_date"] = normalize_backend_datetime_iso(' in integration_source


def test_config_validation_does_not_drain_events():
    source = CONFIG_FLOW_PATH.read_text(encoding="utf-8")
    assert "normalize_api_url(url, '/server_time'" in source
    assert "normalize_api_url(url, '/events'" not in source


def test_event_poller_uses_acknowledgements():
    source = INTEGRATION_INIT_PATH.read_text(encoding="utf-8")
    assert "params={\"consume\": \"false\"}" in source
    assert "normalize_api_url(api_url, '/events/ack'" in source


def test_integration_is_explicitly_single_instance():
    config_source = CONFIG_FLOW_PATH.read_text(encoding="utf-8")
    integration_source = INTEGRATION_INIT_PATH.read_text(encoding="utf-8")
    assert "self._async_current_entries()" in config_source
    assert 'reason="single_instance_allowed"' in config_source
    assert 'domain_data.get("active_entry_id")' in integration_source


def main():
    test_normalize_api_url()
    test_prepare_ingress_session_installs_supervisor_cookie()
    test_validate_ingress_session_recreates_stale_cookie()
    test_backend_preflight_surfaces_forbidden_ingress_response()
    test_fetch_people_and_tags()
    test_fetch_all_reminders_strict_mode_reports_http_errors()
    test_fetch_all_reminders_paginates()
    test_resolve_entity_references()
    test_merge_entity_references_keeps_configured_assignments_and_deduplicates()
    test_apply_reminder_assignments_merges_configured_and_spoken_values()
    test_apply_reminder_assignments_reports_unknown_configuration()
    test_assist_create_service_uses_keepup_person_and_tag_entity_pickers()
    test_entry_options_override_original_data()
    test_reminder_assignment_shapes()
    test_calendar_partial_updates_preserve_unmentioned_metadata()
    test_local_sensor_boundaries_are_converted_to_utc()
    test_assist_datetime_format_uses_selected_timezone()
    test_assist_datetime_format_falls_back_for_invalid_timezone()
    test_assist_datetime_formatter_service_uses_home_assistant_fallback()
    test_assist_response_datetime_has_explicit_utc_marker()
    test_config_validation_does_not_drain_events()
    test_event_poller_uses_acknowledgements()
    test_integration_is_explicitly_single_instance()
    print("OK")


if __name__ == "__main__":
    main()
