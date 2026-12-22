"""Prepare real blueprint light targets offline; never dispatch services."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from pathlib import Path
import socket

import pytest

BLUEPRINT_DIR = Path(__file__).resolve().parents[2] / "Keepup-Reminder-Home-Assistant-Blueprints/blueprints/automation/keepup_reminder"
OVERDUE = "keepup_overdue_reminder_escalation.yaml"
SMART_HOME = "keepup_smart_home_reminder_actions.yaml"
LIGHT_CASES = [
    pytest.param(OVERDUE, 255, {"brightness": 255, "color_name": "red", "flash": "short"}, id="overdue-critical"),
    pytest.param(OVERDUE, 220, {"brightness": 220, "color_name": "red"}, id="overdue-urgent"),
    pytest.param(OVERDUE, 180, {"brightness": 180, "color_name": "orange"}, id="overdue-warning"),
    pytest.param(OVERDUE, 120, {"brightness": 120, "color_name": "yellow"}, id="overdue-gentle"),
    pytest.param(SMART_HOME, 255, {"brightness": 255, "color_name": "red"}, id="smart-home-control"),
]
TARGETS = [
    pytest.param({"entity_id": ["light.keepup_schema_probe"]}, id="one-entity"),
    pytest.param({"entity_id": ["light.keepup_schema_probe", "light.keepup_schema_probe_two"]}, id="multiple-entities"),
    pytest.param({
        "entity_id": ["light.keepup_schema_probe"],
        "area_id": ["keepup_schema_probe"],
        "device_id": ["00000000000000000000000000000001"],
    }, id="selector-mapping"),
]


@pytest.fixture(autouse=True)
def forbid_network_and_service_dispatch(monkeypatch):
    from homeassistant.core import ServiceRegistry

    attempts = []

    def blocked(*args, **kwargs):
        attempts.append("network or service dispatch")
        raise AssertionError("Light target tests must not use the network or dispatch services")

    for name in ("connect", "connect_ex", "sendto", "sendmsg", "bind", "listen"):
        monkeypatch.setattr(socket.socket, name, blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(ServiceRegistry, "async_call", blocked)
    yield
    assert attempts == [], "An offline light target test attempted network/service dispatch"


def _walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _expand(filename, overrides):
    from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA, PLATFORM_SCHEMA
    from homeassistant.components.blueprint.models import Blueprint, BlueprintInputs
    from homeassistant.util import yaml

    raw = yaml.load_yaml(BLUEPRINT_DIR / filename)
    device_input = "primary_device" if filename == OVERDUE else "notify_device"
    samples = {device_input: "00000000000000000000000000000001", **deepcopy(overrides)}
    blueprint = Blueprint(deepcopy(raw), path=filename, expected_domain="automation", schema=AUTOMATION_BLUEPRINT_SCHEMA)
    assert blueprint.validate() is None
    inputs = BlueprintInputs(blueprint, {
        "alias": "KeepUp offline light target probe",
        "use_blueprint": {"path": filename, "input": samples},
    })
    inputs.validate()
    expanded = inputs.async_substitute()
    PLATFORM_SCHEMA(deepcopy(expanded))
    return expanded


def _light_actions(expanded):
    return [node for node in _walk(expanded["actions"]) if node.get("service", node.get("action")) == "light.turn_on"]


def _light_guard(hass, expanded):
    from homeassistant.helpers.template import Template

    guards = [node["value_template"] for node in _walk(expanded["actions"])
              if node.get("condition") == "template" and "light_entity" in node.get("value_template", "")]
    assert len(guards) == 1
    return Template(guards[0], hass)


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize(("filename", "brightness", "expected_data"), LIGHT_CASES)
def test_selected_light_mapping_prepares_with_real_core(filename, brightness, expected_data, target, tmp_path):
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers import condition
    from homeassistant.helpers.service import async_prepare_call_from_config

    async def prepare():
        hass = HomeAssistant(str(tmp_path))
        try:
            expanded = _expand(filename, {"light_entity": target})
            actions = _light_actions(expanded)
            assert len(actions) == (4 if filename == OVERDUE else 1)
            action = next(node for node in actions if node["data"]["brightness"] == brightness)
            variables = {"light_entity": expanded["variables"]["light_entity"], "only_after_sunset": False}
            assert condition.async_template(hass, _light_guard(hass, expanded), variables, trace_result=False)
            prepared = async_prepare_call_from_config(hass, deepcopy(action), variables, validate_config=True)
            assert prepared == {
                "domain": "light", "service": "turn_on", "service_data": expected_data, "target": target,
            }
            assert prepared["target"]["entity_id"] == target["entity_id"]
        finally:
            hass.import_executor.shutdown(wait=True)

    asyncio.run(prepare())


@pytest.mark.parametrize("filename", [OVERDUE, SMART_HOME])
@pytest.mark.parametrize("overrides", [{}, {"light_entity": {}}], ids=["disabled-by-default", "explicit-empty-target"])
def test_empty_light_target_guard_disables_actions(filename, overrides, tmp_path):
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers import condition

    async def check_guard():
        hass = HomeAssistant(str(tmp_path))
        try:
            expanded = _expand(filename, overrides)
            variables = {"light_entity": expanded["variables"]["light_entity"], "only_after_sunset": False}
            assert not condition.async_template(hass, _light_guard(hass, expanded), variables, trace_result=False)
        finally:
            hass.import_executor.shutdown(wait=True)

    asyncio.run(check_guard())


@pytest.mark.parametrize("filename", [OVERDUE, SMART_HOME])
def test_unselected_light_selector_defaults_to_empty_mapping(filename):
    from homeassistant.util import yaml

    raw = yaml.load_yaml(BLUEPRINT_DIR / filename)
    assert raw["blueprint"]["input"]["light_entity"]["default"] == {}
