"""Behavioral checks for title-based Assist reminder lookup."""

from __future__ import annotations

import pathlib

import jinja2
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
BLUEPRINT_DIR = ROOT / "../Keepup-Reminder-Home-Assistant-Blueprints/blueprints/automation/keepup_reminder"


class BlueprintLoader(yaml.SafeLoader):
    """Allow Home Assistant's blueprint input tag during YAML loading."""


BlueprintLoader.add_constructor("!input", lambda loader, node: loader.construct_scalar(node))


def _matching_templates(document: dict) -> list[str]:
    found: list[str] = []

    def walk(value: object) -> None:
        if isinstance(value, dict):
            variables = value.get("variables")
            if isinstance(variables, dict) and isinstance(variables.get("matching_reminders"), str):
                found.append(variables["matching_reminders"])
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(document["action"])
    return found


def test_assist_reminder_blueprints_match_titles_ids_and_ambiguous_keywords() -> None:
    from jinja2.nativetypes import NativeEnvironment

    reminders = {
        "success": True,
        "reminders": [
            {"id": 42, "title": "Buy milk", "completed": False},
            {"id": 43, "title": "Buy milk and bread", "completed": False},
            {"id": 44, "title": "Replace HVAC filter", "completed": False},
            {"id": 45, "title": "Buy milk archive", "completed": True},
            {"id": 46, "title": "Wait for approval", "completed": False},
        ],
    }
    env = NativeEnvironment()
    for filename in ("keepup_assist_reminder_list.yaml", "keepup_assist_due_announcements.yaml"):
        document = yaml.load((BLUEPRINT_DIR / filename).read_text(encoding="utf-8"), Loader=BlueprintLoader)
        templates = _matching_templates(document)
        assert len(templates) == 2, filename

        def match(template: str, command: str):
            return env.from_string(template).render(
                voice_command_text=command,
                reminder_lookup=reminders,
            )

        complete_template, postpone_template = templates
        assert [item["id"] for item in match(complete_template, "complete reminder buy milk")] == [42, 43]
        assert [item["id"] for item in match(complete_template, "complete reminder 42 occurrence 2026-12-25")] == [42]
        assert [item["id"] for item in match(postpone_template, "postpone reminder HVAC filter 2 hours")] == [44]
        assert [item["id"] for item in match(postpone_template, "postpone reminder wait for approval 2 hours")] == [46]
        assert match(postpone_template, "postpone reminder unknown item 2 hours") == []
