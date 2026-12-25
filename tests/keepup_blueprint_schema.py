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
