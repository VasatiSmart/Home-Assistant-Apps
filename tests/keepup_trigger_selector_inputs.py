"""Contract checks for configurable triggers on reminder-list blueprints."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import jinja2
import yaml
import pytest

ROOT = Path(__file__).resolve().parents[1]
BLUEPRINT_DIR = ROOT / "../Keepup-Reminder-Home-Assistant-Blueprints/blueprints/automation/keepup_reminder"
CASES = (
    (
        "keepup_assist_reminder_list.yaml",
        {"keepup_reminder_reminder_followup", "assist_command", "keepup_reminder_reminder_completed", "keepup_reminder_reminders"},
    ),
    (
        "keepup_mobile_filtered_notifications.yaml",
        {"mobile_app_notification_action", "keepup_reminder_reminder_completed", "keepup_reminder_reminders"},
    ),
)


class BlueprintLoader(yaml.SafeLoader):
    pass


BlueprintLoader.add_constructor("!input", lambda loader, node: loader.construct_scalar(node))


def walk(node):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk(value)


def contains_service(node, service: str) -> bool:
    return any(isinstance(item, dict) and item.get("service") == service for item in walk(node))


@pytest.mark.parametrize(("filename", "expected_events"), CASES)
def test_reminder_list_blueprint_uses_additional_trigger_selector(filename, expected_events):
    doc = yaml.load((BLUEPRINT_DIR / filename).read_text(encoding="utf-8"), Loader=BlueprintLoader)
    inputs = doc["blueprint"]["input"]

    assert "trigger_template" not in inputs
    assert inputs["custom_triggers"]["name"] == "Additional Triggers"
    assert inputs["custom_triggers"]["default"] == []
    assert inputs["custom_triggers"]["selector"] == {"trigger": {}}
    assert doc["blueprint"]["homeassistant"]["min_version"] == "2024.10.0"
    assert doc["trigger"][-1] == {"triggers": "custom_triggers"}
    assert {item["event_type"] for item in doc["trigger"] if isinstance(item, dict) and item.get("platform") == "event"} == expected_events

    trigger_action = next(
        branch
        for branch in walk(doc["action"])
        if isinstance(branch, dict)
        and "conditions" in branch
        and "sequence" in branch
        and contains_service(branch["sequence"], "keepup_reminder.get_reminders")
        and any(
            condition.get("condition") == "template"
            and "trigger.platform != 'event' or event_type not in" in condition.get("value_template", "")
            for condition in branch["conditions"]
        )
    )
    condition = trigger_action["conditions"][0]["value_template"]
    render = jinja2.Environment().from_string(condition)

    def enabled(platform: str, event_type: str = "") -> bool:
        event = SimpleNamespace(event_type=event_type) if platform == "event" else None
        return render.render(trigger=SimpleNamespace(platform=platform, event=event)).strip().lower() == "true"

    assert enabled("state")
    assert enabled("event", "keepup_user_defined_event")
    assert not enabled("event", "keepup_reminder_reminders")

    condition_templates = [
        item["value_template"]
        for item in doc["condition"]
        if isinstance(item, dict) and item.get("condition") == "template"
    ]
    final_gate = jinja2.Environment().from_string(condition_templates[-1])

    def condition_enabled(platform: str, event_type: str = "") -> bool:
        event = SimpleNamespace(event_type=event_type) if platform == "event" else None
        return final_gate.render(trigger=SimpleNamespace(platform=platform, event=event)).strip().lower() == "true"

    assert condition_enabled("state")
    assert condition_enabled("event", "keepup_user_defined_event")
