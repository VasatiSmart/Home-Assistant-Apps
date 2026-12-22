"""Offline behavior and runtime translation contracts for KeepUp flows.

Use the installed Home Assistant flow classes, not substitute flow methods. The
package shell supplies only DOMAIN so importing a flow cannot start integration
services; its config_flow and helpers modules are the real production files.
"""

from __future__ import annotations

import asyncio
import importlib
import json
from pathlib import Path
from string import Formatter
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
INTEGRATION = ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder"
DOMAIN = "keepup_reminder"


class OfflineSession:
    """Only a controlled GET is available; never open a client or socket."""

    def __init__(self):
        self.status = 200
        self.failure = None
        self.calls = []

    def get(self, url, *, timeout):
        self.calls.append((url, timeout))
        return self

    async def __aenter__(self):
        if self.failure is not None:
            raise self.failure
        return SimpleNamespace(status=self.status)

    async def __aexit__(self, *_exc):
        return False


@pytest.fixture
def runtime(monkeypatch):
    # Imports stay inside the fixture: older smoke tests temporarily stub HA.
    import aiohttp
    from homeassistant import config_entries

    async def forbid_http(*_args, **_kwargs):
        raise AssertionError("Flow tests must not make real HTTP requests")

    monkeypatch.setattr(aiohttp.ClientSession, "_request", forbid_http)
    package_name = "keepup_localization_test"
    package = ModuleType(package_name)
    package.__path__ = [str(INTEGRATION)]
    package.DOMAIN = DOMAIN
    monkeypatch.setitem(sys.modules, package_name, package)
    previous_handler = config_entries.HANDLERS.get(DOMAIN)
    try:
        flow_module = importlib.import_module(f"{package_name}.config_flow")
        session = OfflineSession()
        prepare = AsyncMock()
        monkeypatch.setattr(flow_module, "async_prepare_ingress_session", prepare)
        monkeypatch.setattr(flow_module, "async_get_clientsession", lambda _hass: session)

        def make_flow(kind, *, entries=(), components=(), entry=None, hass=None):
            if hass is None:
                hass = SimpleNamespace(
                    data={},
                    config=SimpleNamespace(
                        components=set(components),
                        internal_url="http://ha.example.test:8123",
                        external_url=None,
                    ),
                    config_entries=SimpleNamespace(
                        async_entries=lambda _domain, *_args, **_kwargs: list(entries)
                    ),
                )
            if kind == "setup":
                flow = flow_module.KeepUpReminderConfigFlow()
                step = flow.async_step_user
                flow.handler = DOMAIN
            else:
                entry = entry or SimpleNamespace(
                    data={"url": "http://saved.example.test:11446", "poll_interval": 3},
                    options={},
                )
                flow = flow_module.KeepUpReminderConfigFlow.async_get_options_flow(entry)
                step = flow.async_step_init
                flow.handler = "offline-entry"
            flow.hass = hass
            flow.flow_id = "offline-flow"
            flow.context = {"source": config_entries.SOURCE_USER}
            return flow, step

        yield SimpleNamespace(
            module=flow_module,
            config_entries=config_entries,
            session=session,
            prepare=prepare,
            make_flow=make_flow,
        )
    finally:
        if previous_handler is None:
            config_entries.HANDLERS.pop(DOMAIN, None)
        else:
            config_entries.HANDLERS[DOMAIN] = previous_handler
        for name in tuple(sys.modules):
            if name.startswith(package_name + "."):
                sys.modules.pop(name, None)


@pytest.mark.parametrize("kind", ["setup", "options"])
@pytest.mark.parametrize("url", ["/api/hassio_ingress", "/api/hassio_ingress/"])
def test_incomplete_ingress_returns_stable_error_code(runtime, kind, url):
    _flow, step = runtime.make_flow(kind)
    result = asyncio.run(step({"url": url, "poll_interval": 2}))

    assert result["type"] == "form"
    assert result["errors"] == {"url": "invalid_ingress"}
    runtime.prepare.assert_not_awaited()
    assert runtime.session.calls == []


def test_english_runtime_localizes_setup_options_forms(runtime, monkeypatch, tmp_path):
    from homeassistant import loader
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers import translation

    strings_path = INTEGRATION / "strings.json"
    english_path = INTEGRATION / "translations" / "en.json"
    assert strings_path.is_file(), "The flow needs authoring strings.json"
    assert english_path.is_file(), "Custom integrations load translations/en.json at runtime"
    strings = json.loads(strings_path.read_text(encoding="utf-8"))
    english = json.loads(english_path.read_text(encoding="utf-8"))
    assert strings == english

    async def scenario():
        # A real, never-started HA object uses only disposable storage and its
        # translation loader. No integration setup, auth, or server is started.
        hass = HomeAssistant(str(tmp_path))
        hass.data[loader.DATA_COMPONENTS] = {}
        hass.data[loader.DATA_MISSING_PLATFORMS] = set()
        hass.data[loader.DATA_PRELOAD_PLATFORMS] = set()
        integration = loader.Integration(
            hass,
            f"custom_components.{DOMAIN}",
            INTEGRATION,
            json.loads((INTEGRATION / "manifest.json").read_text(encoding="utf-8")),
            {path.name for path in INTEGRATION.iterdir()},
        )
        assert integration.has_translations
        monkeypatch.setattr(
            translation,
            "async_get_integrations",
            AsyncMock(return_value={DOMAIN: integration}),
        )
        try:
            title = await translation.async_get_translations(hass, "en", "title", {DOMAIN})
            assert title[f"component.{DOMAIN}.title"]
            for kind, category, step_id in (
                ("setup", "config", "user"),
                ("options", "options", "init"),
            ):
                resources = await translation.async_get_translations(
                    hass, "en", category, {DOMAIN}
                )
                prefix = f"component.{DOMAIN}.{category}."
                _flow, step = runtime.make_flow(kind)
                result = await step()
                assert result["type"] == "form"
                assert result["step_id"] == step_id
                assert result["errors"] == {}
                assert resources[prefix + f"step.{step_id}.title"]
                fields = {marker.schema for marker in result["data_schema"].schema}
                assert fields == {"url", "poll_interval"}
                for field in fields:
                    assert resources[prefix + f"step.{step_id}.data.{field}"]
                    assert resources[prefix + f"step.{step_id}.data_description.{field}"]
                assert "seconds" in resources[prefix + f"step.{step_id}.data.poll_interval"]
                url_description = resources[prefix + f"step.{step_id}.data_description.url"]
                assert "Ingress" in url_description
                assert "default" in url_description
                assert "unauthenticated" in url_description

                description = resources[prefix + f"step.{step_id}.description"]
                placeholders = {
                    name for _, name, _, _ in Formatter().parse(description)
                    if name is not None
                }
                assert placeholders == set(result["description_placeholders"]) == {"help_text"}
                rendered = description.format_map(result["description_placeholders"])
                assert "expose_lan disabled (the default)" in rendered
                assert "unauthenticated access" in rendered
                assert "11446/tcp" in rendered
                assert "KEEPUP_EXPOSE_LAN=true" in rendered
                assert "{help_text}" not in rendered
                for code in (
                    "invalid_url", "invalid_poll", "invalid_ingress",
                    "unauthorized", "cannot_connect",
                ):
                    assert resources[prefix + f"error.{code}"]

            _flow, step = runtime.make_flow("setup", entries=[object()])
            aborted = await step()
            assert aborted["type"] == "abort"
            assert aborted["reason"] == "single_instance_allowed"
            resources = await translation.async_get_translations(hass, "en", "config", {DOMAIN})
            assert resources[f"component.{DOMAIN}.config.abort.{aborted['reason']}"]
            assert runtime.session.calls == []
            runtime.prepare.assert_not_awaited()
        finally:
            hass.import_executor.shutdown(wait=True)

    asyncio.run(scenario())


def test_config_flow_declares_local_poll_contract(runtime):
    assert (
        runtime.module.KeepUpReminderConfigFlow.CONNECTION_CLASS
        == runtime.config_entries.CONN_CLASS_LOCAL_POLL
    )


@pytest.mark.parametrize("kind", ["setup", "options"])
@pytest.mark.parametrize("url", ["", "backend.example.test:11446", "ftp://backend.example.test"])
def test_invalid_url_is_local_and_uses_stable_code(runtime, kind, url):
    _flow, step = runtime.make_flow(kind)
    result = asyncio.run(step({"url": url, "poll_interval": 2}))
    assert result["type"] == "form"
    assert result["errors"] == {"url": "invalid_url"}
    runtime.prepare.assert_not_awaited()
    assert runtime.session.calls == []


@pytest.mark.parametrize("kind", ["setup", "options"])
@pytest.mark.parametrize("poll", [0, -1, "not-an-integer", None])
def test_invalid_poll_is_local_and_uses_stable_code(runtime, kind, poll):
    _flow, step = runtime.make_flow(kind)
    result = asyncio.run(step({"url": "http://backend.example.test:11446", "poll_interval": poll}))
    assert result["type"] == "form"
    assert result["errors"] == {"poll_interval": "invalid_poll"}
    runtime.prepare.assert_not_awaited()
    assert runtime.session.calls == []


@pytest.mark.parametrize("kind", ["setup", "options"])
@pytest.mark.parametrize(
    ("url", "expected_url"),
    [
        ("http://backend.example.test:11446", "http://backend.example.test:11446/server_time"),
        ("https://backend.example.test/keepup/", "https://backend.example.test/keepup/server_time"),
        (
            "/api/hassio_ingress/offline-test-token",
            "http://ha.example.test:8123/api/hassio_ingress/offline-test-token/server_time",
        ),
    ],
)
def test_success_saves_data_after_read_only_connection_check(runtime, kind, url, expected_url):
    flow, step = runtime.make_flow(kind)
    result = asyncio.run(step({"url": url, "poll_interval": "5"}))
    assert result["type"] == "create_entry"
    assert result["data"] == {"url": url, "poll_interval": 5}
    assert result["title"] == ("KeepUp Reminder" if kind == "setup" else "")
    runtime.prepare.assert_awaited_once_with(flow.hass, url)
    assert len(runtime.session.calls) == 1
    checked_url, timeout = runtime.session.calls[0]
    assert checked_url == expected_url
    assert timeout.total == 10


@pytest.mark.parametrize("kind", ["setup", "options"])
@pytest.mark.parametrize(("status", "code"), [(401, "unauthorized"), (404, "cannot_connect"), (503, "cannot_connect")])
def test_http_failure_returns_stable_error_instead_of_saving(runtime, kind, status, code):
    runtime.session.status = status
    flow, step = runtime.make_flow(kind)
    url = "http://backend.example.test:11446"
    result = asyncio.run(step({"url": url, "poll_interval": 2}))
    assert result["type"] == "form"
    assert result["errors"] == {"url": code}
    runtime.prepare.assert_awaited_once_with(flow.hass, url)
    assert len(runtime.session.calls) == 1
    assert runtime.session.calls[0][0] == url + "/server_time"


@pytest.mark.parametrize("kind", ["setup", "options"])
@pytest.mark.parametrize("failure", ["client", "timeout", "runtime"])
def test_connection_exception_returns_stable_error(runtime, kind, failure):
    runtime.session.failure = {
        "client": runtime.module.aiohttp.ClientError("offline"),
        "timeout": asyncio.TimeoutError(),
        "runtime": RuntimeError("offline"),
    }[failure]
    _flow, step = runtime.make_flow(kind)
    result = asyncio.run(step({"url": "http://backend.example.test:11446", "poll_interval": 2}))
    assert result["type"] == "form"
    assert result["errors"] == {"url": "cannot_connect"}
    assert len(runtime.session.calls) == 1


@pytest.mark.parametrize("kind", ["setup", "options"])
def test_ingress_session_failure_stays_a_connection_error(runtime, kind):
    runtime.prepare.side_effect = RuntimeError("Supervisor unavailable in offline test")
    flow, step = runtime.make_flow(kind)
    url = "/api/hassio_ingress/offline-test-token"
    result = asyncio.run(step({"url": url, "poll_interval": 2}))
    assert result["type"] == "form"
    assert result["errors"] == {"url": "cannot_connect"}
    runtime.prepare.assert_awaited_once_with(flow.hass, url)
    assert runtime.session.calls == []


@pytest.mark.parametrize("user_input", [None, {"url": "http://backend.example.test:11446", "poll_interval": 2}])
def test_setup_singleton_aborts_before_validation_or_network(runtime, user_input):
    _flow, step = runtime.make_flow("setup", entries=[object()])
    result = asyncio.run(step(user_input))
    assert result["type"] == "abort"
    assert result["reason"] == "single_instance_allowed"
    runtime.prepare.assert_not_awaited()
    assert runtime.session.calls == []


@pytest.mark.parametrize("component", ["hassio", "supervisor"])
@pytest.mark.parametrize("kind", ["setup", "options"])
def test_initial_form_defaults_to_ingress_for_addon_hosts(runtime, kind, component):
    entry = SimpleNamespace(data={}, options={})
    _flow, step = runtime.make_flow(kind, components=[component], entry=entry)
    result = asyncio.run(step())
    defaults = result["data_schema"]({})
    assert defaults == {"url": "/api/hassio_ingress/<token>", "poll_interval": 2}
    assert "unauthenticated access" in result["description_placeholders"]["help_text"]
    runtime.prepare.assert_not_awaited()
    assert runtime.session.calls == []


def test_options_keep_effective_saved_defaults_when_poll_is_omitted(runtime):
    entry = SimpleNamespace(
        data={"url": "http://old.example.test:11446", "poll_interval": 3},
        options={"url": "http://current.example.test:11446", "poll_interval": 7},
    )
    _flow, step = runtime.make_flow("options", entry=entry)
    initial = asyncio.run(step())
    assert initial["data_schema"]({}) == {
        "url": "http://current.example.test:11446", "poll_interval": 7,
    }
    result = asyncio.run(step({"url": "http://replacement.example.test:11446"}))
    assert result["type"] == "create_entry"
    assert result["data"] == {"url": "http://replacement.example.test:11446", "poll_interval": 7}
    assert entry.data == {"url": "http://old.example.test:11446", "poll_interval": 3}
    assert entry.options == {"url": "http://current.example.test:11446", "poll_interval": 7}
