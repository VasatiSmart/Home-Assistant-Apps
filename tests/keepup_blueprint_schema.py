"""Expand shipped blueprints with real Core schemas, without running automations."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BLUEPRINT_DIR = ROOT / "../Keepup-Reminder-Home-Assistant-Blueprints/blueprints/automation/keepup_reminder"
CASES = [(path.relative_to(BLUEPRINT_DIR).as_posix(), {}) for path in sorted(BLUEPRINT_DIR.rglob("*.yaml"))]
CASES.append(("keepup_smart_home_reminder_actions.yaml", {
    "light_entity": {"entity_id": ["light.keepup_schema_probe"]},
    "tts_service": "tts.keepup_schema_probe",
}))
CASES.append(("keepup_overdue_reminder_escalation.yaml", {
    "light_entity": {"entity_id": ["light.keepup_schema_probe"]},
}))
CASES.append(("keepup_scheduled_reminder_report.yaml", {
    "run_mode": "trigger",
    "custom_triggers": [{"platform": "event", "event_type": "keepup_schema_probe"}],
}))
for filename in ("keepup_assist_reminder_list.yaml", "keepup_mobile_filtered_notifications.yaml"):
    CASES.append((filename, {
        "custom_triggers": [
            {"platform": "event", "event_type": "keepup_schema_probe"},
            {"platform": "state", "entity_id": "input_boolean.keepup_schema_probe", "to": "on"},
        ],
    }))


@pytest.mark.parametrize(("filename", "overrides"), CASES, ids=[f"{name}-{'configured' if overrides else 'defaults'}" for name, overrides in CASES])
def test_blueprint_expands_to_valid_automation(filename, overrides, tmp_path):
    from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA, PLATFORM_SCHEMA
    from homeassistant.components.blueprint.models import Blueprint, BlueprintInputs
    from homeassistant.core import HomeAssistant
    from homeassistant.util import yaml

    raw = yaml.load_yaml(BLUEPRINT_DIR / filename)
    samples = {}
    for name, field in raw["blueprint"].get("input", {}).items():
        if "default" in field:
            continue
        selector = field.get("selector", {})
        if "device" in selector:
            samples[name] = "00000000000000000000000000000001"
        elif "target" in selector:
            samples[name] = {"entity_id": ["media_player.keepup_schema_probe"]}
        elif "entity" in selector:
            samples[name] = "calendar.keepup_schema_probe"
        else:
            raise AssertionError(f"Add an explicit schema-only input for {name}")
    samples.update(overrides)

    async def validate():
        hass = HomeAssistant(str(tmp_path))
        try:
            blueprint = Blueprint(deepcopy(raw), path=filename, expected_domain="automation", schema=AUTOMATION_BLUEPRINT_SCHEMA)
            assert blueprint.validate() is None
            inputs = BlueprintInputs(blueprint, {"alias": "KeepUp offline schema probe", "use_blueprint": {"path": filename, "input": samples}})
            inputs.validate()
            expanded = inputs.async_substitute()
            if "custom_triggers" in overrides:
                assert {"triggers": overrides["custom_triggers"]} in expanded["triggers"]
            PLATFORM_SCHEMA(deepcopy(expanded))
        finally:
            hass.import_executor.shutdown(wait=True)

    asyncio.run(validate())


def test_assist_person_and_tag_entity_pickers_map_to_keepup_ids(tmp_path):
    from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA, PLATFORM_SCHEMA
    from homeassistant.components.blueprint.models import Blueprint, BlueprintInputs
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.template import Template
    from homeassistant.util import yaml

    path = "keepup_assist_add_reminder.yaml"
    raw = yaml.load_yaml(BLUEPRINT_DIR / path)
    inputs = raw["blueprint"]["input"]
    assert raw["blueprint"]["homeassistant"]["min_version"] == "2026.8.0"
    device_selector = inputs["assist_command_devices"]["selector"]["device"]
    assert device_selector["multiple"] is True
    assert device_selector["filter"] == [{"integration": "mobile_app"}]
    for key, model in (("person_entities", "Person"), ("tag_entities", "Tag")):
        selector = inputs[key]["selector"]["entity"]
        assert selector["multiple"] is True
        assert selector["filter"] == [{
            "domain": "todo",
            "integration": "keepup_reminder",
            "device": {"model": model},
        }]

    blueprint = Blueprint(deepcopy(raw), path=path, expected_domain="automation", schema=AUTOMATION_BLUEPRINT_SCHEMA)
    assert blueprint.validate() is None
    selected_people = ["todo.maya_to_do", "todo.jamie_to_do"]
    selected_tags = ["todo.household_to_do"]
    selected_devices = ["00000000000000000000000000000001"]
    blueprint_inputs = BlueprintInputs(blueprint, {
        "alias": "KeepUp entity selector probe",
        "use_blueprint": {"path": path, "input": {
            "assist_command_devices": selected_devices,
            "person_entities": selected_people,
            "tag_entities": selected_tags,
        }},
    })
    blueprint_inputs.validate()
    expanded = blueprint_inputs.async_substitute()

    async def render_mapped_ids():
        from homeassistant.components.automation.config import PLATFORM_SCHEMA

        hass = HomeAssistant(str(tmp_path))
        try:
            PLATFORM_SCHEMA(deepcopy(expanded))
            for entity_id, keepup_id, keepup_name in (
                ("todo.maya_to_do", 17, "Maya"),
                ("todo.jamie_to_do", 21, "Jamie"),
                ("todo.household_to_do", 38, "Household"),
            ):
                hass.states.async_set(entity_id, "0", {
                    "keepup_id": keepup_id,
                    "keepup_name": keepup_name,
                })
            variables = expanded["variables"]
            person_ids = Template(variables["assigned_person_ids"], hass).async_render({
                "person_entities": selected_people,
            })
            tag_ids = Template(variables["assigned_tag_ids"], hass).async_render({
                "tag_entities": selected_tags,
            })
            assert person_ids == (17, 21)
            assert tag_ids == 38

            def walk(value):
                if isinstance(value, dict):
                    yield value
                    for child in value.values():
                        yield from walk(child)
                elif isinstance(value, list):
                    for child in value:
                        yield from walk(child)

            add_action = next(
                node for node in walk(expanded["actions"])
                if node.get("service", node.get("action")) == "keepup_reminder.add_reminder_natural"
            )
            from homeassistant.helpers.service import async_prepare_call_from_config

            prepared = async_prepare_call_from_config(
                hass,
                deepcopy(add_action),
                {
                    "text_to_send": "Remind test",
                    "conversation_id": "",
                    "assigned_person_ids": person_ids,
                    "assigned_tag_ids": tag_ids,
                },
                validate_config=True,
            )
            assert prepared["service_data"]["person_ids"] == (17, 21)
            assert prepared["service_data"]["tag_ids"] == 38
        finally:
            hass.import_executor.shutdown(wait=True)

    asyncio.run(render_mapped_ids())
