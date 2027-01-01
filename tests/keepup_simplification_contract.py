"""Focused regression coverage for low-risk KeepUp simplifications."""

from __future__ import annotations

import importlib
import importlib.util
from pathlib import Path
from typing import Any
import unittest

import yaml
from pydantic import BeforeValidator

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT.parent
INTEGRATION_ROOT = PUBLIC / "Keepup-Reminder-Home-Assistant-Integration"
BLUEPRINT_ROOT = PUBLIC / "Keepup-Reminder-Home-Assistant-Blueprints" / "blueprints" / "automation" / "keepup_reminder"


class BlueprintLoader(yaml.SafeLoader):
    pass


def construct_blueprint_input(loader: BlueprintLoader, node: Any) -> Any:
    return loader.construct_scalar(node)  # type: ignore[arg-type]


BlueprintLoader.add_constructor("!input", construct_blueprint_input)


class SimplificationContractTest(unittest.TestCase):
    def test_browser_timezone_detection_has_one_definition(self):
        source = (ROOT / "keepup_reminder/app/gui/script.js").read_text(encoding="utf-8")
        self.assertEqual(source.count("function getBrowserTimezone()"), 1)

    def test_shared_optional_color_type_preserves_validation_for_all_schemas(self):
        spec = importlib.util.spec_from_file_location(
            "keepup_simplification_schemas",
            ROOT / "keepup_reminder/app/schemas.py",
        )
        assert spec is not None and spec.loader is not None
        schemas = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(schemas)
        cases = (
            (schemas.TagCreate, {"name": "Work", "color": " #abc "}),
            (schemas.TagUpdate, {"name": "Work", "color": "#aabbcc"}),
            (schemas.PersonCreate, {"name": "Sam", "color": "#abcd"}),
            (schemas.PersonUpdate, {"name": "Sam", "color": "#aabbccdd"}),
            (schemas.ReminderCreate, {"title": "Test", "color": "#fff"}),
        )
        for model, _ in cases:
            with self.subTest(model=model.__name__, check="shared validator type"):
                self.assertTrue(
                    any(
                        isinstance(metadata, BeforeValidator)
                        for metadata in model.model_fields["color"].metadata
                    )
                )
        for model, payload in cases:
            with self.subTest(model=model.__name__):
                instance = model.model_validate(payload)
                self.assertEqual(instance.color, payload["color"].strip())
                invalid = dict(payload, color="red; color: black")
                with self.assertRaises(ValueError):
                    model.model_validate(invalid)

    def test_todo_entities_use_one_reminder_to_todo_item_mapper(self):
        todo = importlib.import_module("custom_components.keepup_reminder.todo")
        mapper = getattr(todo, "_reminder_to_todo_item")
        mapped = mapper({
            "id": 7,
            "title": "Take medicine",
            "completed": True,
            "description": None,
            "due_date": "2027-02-03T09:00:00Z",
        })
        self.assertEqual(mapped.summary, "Take medicine")
        self.assertEqual(mapped.uid, "7")
        self.assertEqual(mapped.status, "completed")
        self.assertEqual(mapped.description, "")
        self.assertIsNotNone(mapped.due)

    def test_mobile_filtered_update_handler_remains_available_for_custom_triggers(self):
        source = (BLUEPRINT_ROOT / "keepup_mobile_filtered_notifications.yaml").read_text(encoding="utf-8")
        document = yaml.load(source, Loader=BlueprintLoader)
        self.assertIn("custom_triggers", document["blueprint"]["input"])
        self.assertTrue(any(trigger.get("triggers") == "custom_triggers" for trigger in document["trigger"]))
        self.assertIn("keepup_reminder_reminder_updated", source)

    def test_mobile_due_blueprint_does_not_keep_untriggered_update_branches(self):
        source = (BLUEPRINT_ROOT / "keepup_mobile_due_reminder_notifications.yaml").read_text(encoding="utf-8")
        self.assertNotIn("keepup_reminder_reminder_updated", source)

    def test_assist_due_has_no_unused_reminder_id_parser_or_updated_event_arm(self):
        source = (BLUEPRINT_ROOT / "keepup_assist_due_announcements.yaml").read_text(encoding="utf-8")
        document = yaml.load(source, Loader=BlueprintLoader)
        self.assertNotIn("keepup_reminder_reminder_updated", source)
        self.assertNotIn("reminder_id", document["variables"])

    def test_assist_due_has_one_due_or_followup_action_branch(self):
        document = yaml.load(
            (BLUEPRINT_ROOT / "keepup_assist_due_announcements.yaml").read_text(encoding="utf-8"),
            Loader=BlueprintLoader,
        )
        branches = document["action"][0]["choose"]
        followup_branches = [
            branch
            for branch in branches
            if any(
                "keepup_reminder_reminder_followup" in condition.get("value_template", "")
                for condition in branch.get("conditions", [])
            )
        ]
        self.assertEqual(len(followup_branches), 1)

    def test_overdue_tier_message_is_rendered_once_and_shared_by_device_fallback(self):
        document = yaml.load(
            (BLUEPRINT_ROOT / "keepup_overdue_reminder_escalation.yaml").read_text(encoding="utf-8"),
            Loader=BlueprintLoader,
        )
        notifications = []

        def collect_notifications(value: Any) -> None:
            if isinstance(value, dict):
                if "title" in value and "message" in value:
                    notifications.append(value)
                for child in value.values():
                    collect_notifications(child)
            elif isinstance(value, list):
                for child in value:
                    collect_notifications(child)

        collect_notifications(document["action"])
        for level in ("gentle", "warning", "urgent", "critical"):
            with self.subTest(level=level):
                self.assertIn(f"{level}_message", document["variables"])
                level_notifications = [
                    item for item in notifications
                    if item.get("title") == f"{{{{ {level}_title }}}}"
                ]
                self.assertEqual(len(level_notifications), 2)
                self.assertTrue(
                    all(item.get("message") == f"{{{{ {level}_message }}}}" for item in level_notifications)
                )


if __name__ == "__main__":
    unittest.main()
