#!/usr/bin/env python3
"""Static checks for KeepUp's user-facing notification blueprints."""

from __future__ import annotations

import pathlib

import yaml


ROOT = pathlib.Path(__file__).resolve().parents[1]
BLUEPRINT_DIR = ROOT / "../Keepup-Reminder-Home-Assistant-Blueprints/blueprints/automation/keepup_reminder"
ALL_BLUEPRINTS = (
    "keepup_calendar_event_import.yaml",
    "keepup_mobile_filtered_notifications.yaml",
    "keepup_assist_due_announcements.yaml",
    "keepup_assist_add_reminder.yaml",
    "keepup_smart_home_reminder_actions.yaml",
    "keepup_overdue_reminder_escalation.yaml",
    "keepup_assist_reminder_list.yaml",
    "keepup_scheduled_reminder_report.yaml",
    "keepup_mobile_due_reminder_notifications.yaml",
)
LOCAL_TIME_BLUEPRINTS = (
    "keepup_mobile_due_reminder_notifications.yaml",
    "keepup_mobile_filtered_notifications.yaml",
    "keepup_scheduled_reminder_report.yaml",
    "keepup_overdue_reminder_escalation.yaml",
)
ASSIST_TIMEZONE_BLUEPRINTS = (
    "keepup_assist_add_reminder.yaml",
    "keepup_assist_due_announcements.yaml",
    "keepup_assist_reminder_list.yaml",
)

MOBILE_NOTIFICATION_COUNTS = {
    "keepup_mobile_due_reminder_notifications.yaml": 2,
    "keepup_mobile_filtered_notifications.yaml": 2,
    "keepup_scheduled_reminder_report.yaml": 1,
    "keepup_overdue_reminder_escalation.yaml": 8,
}


class BlueprintLoader(yaml.SafeLoader):
    """Allow Home Assistant's ``!input`` tag during syntax validation."""


BlueprintLoader.add_constructor(
    "!input",
    lambda loader, node: loader.construct_scalar(node),
)


def test_mobile_completion_action_preserves_notification_occurrence() -> None:
    text = (BLUEPRINT_DIR / "keepup_mobile_due_reminder_notifications.yaml").read_text(
        encoding="utf-8"
    )
    assert text.count('action: "KEEPUP_ACTION_{{ mobile_action_scope }}_COMPLETE_') == 1
    assert "dict()).due_date }}" in text
    assert "action.replace('KEEPUP_ACTION_' ~ mobile_action_scope ~ '_COMPLETE_', '', 1)" in text
    assert 'expected_due_date: "{{ expected_due_date }}"' in text


def test_filtered_mobile_completion_preserves_the_notified_occurrence() -> None:
    import jinja2
    from types import SimpleNamespace

    path = BLUEPRINT_DIR / "keepup_mobile_filtered_notifications.yaml"
    text = path.read_text(encoding="utf-8")
    document = yaml.load(text, Loader=BlueprintLoader)
    assert 'action: "KEEPUP_ACTION_{{ mobile_action_scope }}_COMPLETE_' in text
    assert "trigger.event.data if trigger.platform == 'event' and trigger.event else dict()).due_date | default('', true) }}" in text
    assert "repeat.item.due_date | default('', true) }}" in text
    assert 'expected_due_date: "{{ expected_due_date }}"' in text
    assert "action.replace('KEEPUP_ACTION_' ~ mobile_action_scope ~ '_COMPLETE_', '', 1)" in text

    mobile_action_scope = "automation_keepup_mobile_filtered"
    action = f"KEEPUP_ACTION_{mobile_action_scope}_COMPLETE_42_2026-12-21T09:00:00-06:00"
    trigger = SimpleNamespace(
        platform="event",
        event=SimpleNamespace(
            event_type="mobile_app_notification_action",
            data={"action": action},
        ),
    )
    env = jinja2.Environment()
    reminder_id = env.from_string(document["variables"]["reminder_id"]).render(
        trigger=trigger, mobile_action_text=action, mobile_action_scope=mobile_action_scope
    ).strip()
    expected_due_date = env.from_string(document["variables"]["expected_due_date"]).render(
        trigger=trigger, mobile_action_text=action, mobile_action_scope=mobile_action_scope
    ).strip()
    assert reminder_id == "42"
    assert expected_due_date == "2026-12-21T09:00:00-06:00"

    no_date_action = f"KEEPUP_ACTION_{mobile_action_scope}_COMPLETE_43_"
    trigger.event.data["action"] = no_date_action
    assert env.from_string(document["variables"]["reminder_id"]).render(
        trigger=trigger, mobile_action_text=no_date_action, mobile_action_scope=mobile_action_scope
    ).strip() == "43"
    assert env.from_string(document["variables"]["expected_due_date"]).render(
        trigger=trigger, mobile_action_text=no_date_action, mobile_action_scope=mobile_action_scope
    ).strip() == ""


def test_filtered_mobile_reminder_title_can_be_omitted_from_message_body() -> None:
    import jinja2
    from types import SimpleNamespace

    path = BLUEPRINT_DIR / "keepup_mobile_filtered_notifications.yaml"
    document = yaml.load(path.read_text(encoding="utf-8"), Loader=BlueprintLoader)
    inputs = document["blueprint"]["input"]
    assert inputs["include_title_in_message"]["default"] is True
    assert "[Title]" in inputs["notification_title"]["description"]
    assert document["variables"]["include_title_in_message"] == "include_title_in_message"

    def walk(value: object):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from walk(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk(child)

    send_actions = [
        node
        for node in walk(document["action"])
        if isinstance(node, dict)
        and node.get("domain") == "mobile_app"
        and node.get("type") == "notify"
        and node.get("message") != "clear_notification"
    ]
    assert len(send_actions) == 2
    templates = [action["message"] for action in send_actions]
    assert all("include_title_in_message" in template for template in templates)

    env = jinja2.Environment()
    context = {
        "include_title_in_message": False,
        "include_priority": True,
        "include_due_date": False,
        "include_description": False,
        "trigger_name": "",
        "formatted_due_date": "",
        "trigger": SimpleNamespace(
            platform="event",
            event=SimpleNamespace(
                data={
                    "title": "Test reminder",
                    "priority": "high",
                    "due_date": None,
                    "description": "",
                    "status": "due",
                }
            ),
        ),
        "repeat": SimpleNamespace(
            item={"title": "Test reminder", "priority": "high", "due_date": None, "description": "", "overdue": False}
        ),
    }
    for template in templates:
        compiled = env.from_string(template)
        assert compiled.render(**context).strip() == "Priority: high"
        context["include_title_in_message"] = True
        assert compiled.render(**context).strip() == "Test reminder | Priority: high"
        context["include_title_in_message"] = False


def test_assist_completion_requires_the_announced_occurrence_timestamp() -> None:
    path = BLUEPRINT_DIR / "keepup_assist_due_announcements.yaml"
    text = path.read_text(encoding="utf-8")
    assert 'occurrence {{ (trigger.event.data' in text
    assert 'expected_due_date: "{{ expected_due_date | trim }}"' in text
    assert "trigger.platform == 'conversation'" in text


def test_assist_blueprint_does_not_keep_the_unused_reminder_id_parser() -> None:
    document = yaml.load(
        (BLUEPRINT_DIR / "keepup_assist_due_announcements.yaml").read_text(encoding="utf-8"),
        Loader=BlueprintLoader,
    )
    assert "reminder_id" not in document["variables"]


def test_assist_complete_and_postpone_matchers_ignore_occurrence_and_duration_tokens() -> None:
    import ast
    import jinja2

    document = yaml.load(
        (BLUEPRINT_DIR / "keepup_assist_due_announcements.yaml").read_text(encoding="utf-8"),
        Loader=BlueprintLoader,
    )

    def walk(value: object):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from walk(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk(child)

    matching_templates = [
        node["matching_reminders"]
        for node in walk(document["action"])
        if isinstance(node, dict) and "matching_reminders" in node
    ]
    assert len(matching_templates) == 2

    reminders = [
        {"id": 42, "title": "Buy groceries", "completed": False},
        {"id": 43, "title": "Buy groceries and coffee", "completed": False},
    ]
    env = jinja2.Environment()
    cases = (
        ("complete reminder 42 occurrence 2026-12-21T09:00:00-06:00", 42),
        ("postpone reminder 42 for 2 hours", 42),
    )
    for template, (command, expected_id) in zip(matching_templates, cases, strict=True):
        context = {"voice_command_text": command, "reminder_lookup": {"reminders": reminders}}
        result = ast.literal_eval(env.from_string(template).render(**context))
        assert [item["id"] for item in result] == [expected_id]


def test_assist_tutorial_speech_can_be_disabled_without_changing_actions() -> None:
    import jinja2

    for name in (
        "keepup_assist_due_announcements.yaml",
        "keepup_assist_add_reminder.yaml",
        "keepup_assist_reminder_list.yaml",
    ):
        document = yaml.load(
            (BLUEPRINT_DIR / name).read_text(encoding="utf-8"),
            Loader=BlueprintLoader,
        )
        assert document["blueprint"]["input"]["include_usage_tips"]["default"] is True

        def collect(value: object) -> list[str]:
            if isinstance(value, dict):
                return [template for child in value.values() for template in collect(child)]
            if isinstance(value, list):
                return [template for child in value for template in collect(child)]
            if isinstance(value, str) and "{% if include_usage_tips" in value:
                return [value]
            return []

        templates = collect(document["action"])
        assert templates, name
        context = {
            "include_usage_tips": True,
            "include_usage_tips_var": True,
            "success_message": "Added Test reminder.",
            "person_names": "",
            "tag_names": "",
            "include_priority": True,
            "include_due_date": True,
            "include_description": False,
            "announcement_title": "",
            "date_format": "%b %d",
            "timezone": "",
            "formatted_date_result": {"formatted_date": "Dec 21"},
            "trigger": type("T", (), {"platform": "event", "event": type("E", (), {"event_type": "keepup_reminder_reminder_due", "data": {"id": 7, "title": "Test", "due_date": "2026-12-21", "priority": "normal", "status": "due", "description": ""}})()})(),
            "repeat": type("R", (), {"item": {"id": 7}})(),
        }
        for template in templates:
            compiled = jinja2.Environment().from_string(template)
            assert "say " in compiled.render(**context).lower(), name
            context["include_usage_tips"] = False
            context["include_usage_tips_var"] = False
            assert "say " not in compiled.render(**context).lower(), name
            context["include_usage_tips"] = True
            context["include_usage_tips_var"] = True


def test_notification_blueprints_are_valid_yaml() -> None:
    for name in ALL_BLUEPRINTS:
        path = BLUEPRINT_DIR / name
        document = yaml.load(path.read_text(encoding="utf-8"), Loader=BlueprintLoader)
        assert isinstance(document, dict), name
        assert "blueprint" in document, name


def test_overdue_escalation_routes_each_age_bucket_independently() -> None:
    import datetime as dt
    import jinja2

    path = BLUEPRINT_DIR / "keepup_overdue_reminder_escalation.yaml"
    document = yaml.load(path.read_text(encoding="utf-8"), Loader=BlueprintLoader)
    root_conditions = []
    for action in document["action"]:
        if not isinstance(action, dict) or "choose" not in action:
            continue
        for branch in action["choose"]:
            conditions = branch.get("conditions", [])
            template = next(
                (
                    condition["value_template"]
                    for condition in conditions
                    if condition.get("condition") == "template"
                    and "age_hours" in condition.get("value_template", "")
                    and "ns.count > 0" in condition.get("value_template", "")
                ),
                None,
            )
            if template is not None:
                root_conditions.append(template)

    assert len(root_conditions) == 4, "all four severity routers must be top-level actions"
    env = jinja2.Environment()
    now = dt.datetime(2026, 12, 22, 12, tzinfo=dt.timezone.utc)
    expected_by_age = {
        2: [True, False, False, False],
        12: [False, True, False, False],
        48: [False, False, True, False],
        96: [False, False, False, True],
    }
    for age_hours, expected in expected_by_age.items():
        items = [{"due_date": (now - dt.timedelta(hours=age_hours)).isoformat()}]
        rendered = []
        for template in root_conditions:
            context = {
                "overdue_sensor": "sensor.keepup_overdue_reminders",
                "gentle_threshold_hours": 1,
                "warning_threshold_hours": 6,
                "urgent_threshold_hours": 24,
                "critical_threshold_hours": 72,
                "state_attr": lambda _entity, _name: items,
                "now": lambda: now,
                "as_timestamp": lambda value: (
                    dt.datetime.fromisoformat(value).timestamp()
                    if isinstance(value, str)
                    else value.timestamp()
                ),
            }
            rendered.append(env.from_string(template).render(**context).strip() == "True")
        assert rendered == expected, f"age {age_hours}h routed as {rendered}"


def test_due_dates_are_formatted_after_local_conversion() -> None:
    for name in LOCAL_TIME_BLUEPRINTS:
        text = (BLUEPRINT_DIR / name).read_text(encoding="utf-8")
        assert "as_local" in text, name
        assert "timestamp_custom(date_format" not in text, name
        assert "due_date | as_datetime | as_timestamp | timestamp_custom" not in text, name


def test_assist_timezones_use_the_integration_formatter() -> None:
    for name in ASSIST_TIMEZONE_BLUEPRINTS:
        text = (BLUEPRINT_DIR / name).read_text(encoding="utf-8")
        assert "keepup_reminder.format_datetime" in text, name
        assert "as_local" not in text, name
        assert "response_variable: formatted_date_result" in text, name


def test_due_notification_blueprints_can_suppress_followup_events() -> None:
    import jinja2

    for name in (
        "keepup_mobile_due_reminder_notifications.yaml",
        "keepup_assist_due_announcements.yaml",
    ):
        document = yaml.load(
            (BLUEPRINT_DIR / name).read_text(encoding="utf-8"),
            Loader=BlueprintLoader,
        )
        inputs = document["blueprint"]["input"]
        assert inputs["notify_on_followup"]["default"] is True, name

        conditions = document["condition"]
        templates = [
            condition["value_template"]
            for condition in conditions
            if isinstance(condition, dict)
            and condition.get("condition") == "template"
        ]
        followup_gate = next(
            (template for template in templates if "notify_on_followup" in template),
            None,
        )
        assert followup_gate is not None, name
        compiled = jinja2.Environment().compile_expression(
            followup_gate[2:-2].strip()
        )
        for event_type, enabled, expected in (
            ("keepup_reminder_reminder_due", False, True),
            ("keepup_reminder_reminder_followup", False, False),
            ("keepup_reminder_reminder_followup", True, True),
        ):
            trigger = type(
                "Trigger",
                (),
                {
                    "platform": "event",
                    "event": type("Event", (), {"event_type": event_type})(),
                },
            )()
            assert compiled(trigger=trigger, notify_on_followup=enabled) is expected, name


def test_assist_announcements_do_not_trigger_on_edits() -> None:
    for name in (
        "keepup_assist_due_announcements.yaml",
        "keepup_assist_reminder_list.yaml",
    ):
        document = yaml.load(
            (BLUEPRINT_DIR / name).read_text(encoding="utf-8"),
            Loader=BlueprintLoader,
        )
        trigger_events = {
            trigger.get("event_type")
            for trigger in document.get("trigger", [])
            if isinstance(trigger, dict)
        }
        assert "keepup_reminder_reminder_updated" not in trigger_events, name


def test_smart_home_actions_run_independently() -> None:
    document = yaml.load(
        (BLUEPRINT_DIR / "keepup_smart_home_reminder_actions.yaml").read_text(
            encoding="utf-8"
        ),
        Loader=BlueprintLoader,
    )
    sequence = document["action"][0]["choose"][0]["sequence"]
    tts_selector = document["blueprint"]["input"]["tts_service"]["selector"]
    branches = sequence[0]["parallel"]

    assert tts_selector == {"text": {}}
    assert len(sequence) == 1
    assert len(branches) == 3
    assert document["blueprint"]["input"]["light_entity"]["default"] == {}
    assert branches[0]["sequence"][0]["then"][0]["target"] == "light_entity"
    assert "only_after_sunset" in branches[0]["sequence"][0]["if"][0]["value_template"]
    assert branches[1]["sequence"][0]["if"][0]["value_template"] == "{{ tts_service != '' }}"
    assert branches[2]["sequence"][0]["domain"] == "mobile_app"


def test_smart_home_custom_tts_message_and_sunset_gate_are_used() -> None:
    import jinja2

    document = yaml.load(
        (BLUEPRINT_DIR / "keepup_smart_home_reminder_actions.yaml").read_text(
            encoding="utf-8"
        ),
        Loader=BlueprintLoader,
    )
    inputs = document["blueprint"]["input"]
    variables = document["variables"]
    branches = document["action"][0]["choose"][0]["sequence"][0]["parallel"]

    assert "tts_message" in inputs
    assert "only_after_sunset" in inputs
    assert variables["tts_message"] == "tts_message"
    assert variables["only_after_sunset"] == "only_after_sunset"

    tts_action = branches[1]["sequence"][0]["then"][0]
    message_template = jinja2.Environment().from_string(tts_action["data"]["message"])
    trigger = type("Trigger", (), {"event": type("Event", (), {"data": {"title": "Take medicine"}})()})()
    assert message_template.render(tts_message="Custom spoken text", trigger=trigger).strip() == "Custom spoken text"
    assert message_template.render(tts_message="  ", trigger=trigger).strip() == "Take medicine is due now"

    light_condition = branches[0]["sequence"][0]["if"][0]["value_template"]
    assert "only_after_sunset" in light_condition
    compiled = jinja2.Environment().compile_expression(light_condition[2:-2].strip())
    is_state = lambda _entity, state: state == "below_horizon"
    assert compiled(light_entity="light.bedroom", only_after_sunset=False, is_state=is_state) is True
    assert compiled(light_entity="light.bedroom", only_after_sunset=True, is_state=is_state) is True
    is_state = lambda _entity, _state: False
    assert compiled(light_entity="light.bedroom", only_after_sunset=True, is_state=is_state) is False
    assert compiled(light_entity="", only_after_sunset=False, is_state=is_state) is False


def test_lan_exposure_warning_is_explicit_and_api_docs_are_accurate() -> None:
    config = yaml.safe_load((ROOT / "keepup_reminder/config.yaml").read_text(encoding="utf-8"))
    docs = (ROOT / "keepup_reminder/DOCS.md").read_text(encoding="utf-8")

    assert config["options"]["expose_lan"] is False
    warning = config["ports_description"]["11446/tcp"].lower()
    assert "no authentication" in warning
    assert "leave expose_lan disabled" in warning
    assert "The API uses Home Assistant's built-in authentication" not in docs
    assert "direct host-port" in docs.lower()
    assert "unauthenticated" in docs.lower()
    assert "`PATCH /reminders/{id}/complete`" in docs
    assert "`PATCH /reminders/{id}/postpone`" in docs
    assert "Base URL is for local/direct access" in docs
    assert "Home Assistant Ingress" in docs


def test_automation_examples_use_explicit_notify_targets_and_template_priority() -> None:
    examples = yaml.safe_load((ROOT / "../Keepup-Reminder-Home-Assistant-Blueprints/examples/automation_examples.yaml").read_text(encoding="utf-8"))

    def walk(value):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from walk(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk(child)

    notification_actions = [node for node in walk(examples) if node.get("action") == "notify.mobile_app_your_device_id_here"]
    assert notification_actions
    assert not any(node.get("service") == "notify.mobile_app" for node in walk(examples))
    assert "{{ 'high' if trigger.event.data.priority == 'high' else 'normal' }}" in (ROOT / "../Keepup-Reminder-Home-Assistant-Blueprints/examples/automation_examples.yaml").read_text(encoding="utf-8")


def test_mobile_notification_group_and_channel_are_configurable_separately() -> None:
    def walk(value: object):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from walk(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk(child)

    mobile_blueprints = []
    for path in sorted(BLUEPRINT_DIR.rglob("*.yaml")):
        document = yaml.load(path.read_text(encoding="utf-8"), Loader=BlueprintLoader)
        sends = [
            node
            for node in walk(document.get("action", []))
            if isinstance(node, dict)
            and node.get("domain") == "mobile_app"
            and node.get("type") == "notify"
            and node.get("message") != "clear_notification"
        ]
        if not sends:
            continue
        mobile_blueprints.append(path.name)
        inputs = document["blueprint"]["input"]
        assert inputs["phone_notification_group"]["name"] == "Phone Notification Group", path.name
        assert inputs["phone_notification_group"]["default"] == "keepup", path.name
        assert "visual" in inputs["phone_notification_group"]["description"].lower(), path.name
        assert "recipient" in inputs["phone_notification_group"]["description"].lower(), path.name
        assert inputs["phone_notification_channel"]["name"] == "Phone Notification Channel", path.name
        assert inputs["phone_notification_channel"]["default"] == "Reminder", path.name
        assert "android" in inputs["phone_notification_channel"]["description"].lower(), path.name
        assert "settings" in inputs["phone_notification_channel"]["description"].lower(), path.name
        for action in sends:
            data = action.get("data", {})
            assert data.get("channel") == "phone_notification_channel", path.name
            assert data.get("group") == "phone_notification_group", path.name

    assert len(mobile_blueprints) >= 4


def main() -> None:
    test_notification_blueprints_are_valid_yaml()
    test_due_dates_are_formatted_after_local_conversion()
    test_filtered_mobile_reminder_title_can_be_omitted_from_message_body()
    test_assist_timezones_use_the_integration_formatter()
    test_assist_announcements_do_not_trigger_on_edits()
    test_smart_home_actions_run_independently()
    test_mobile_notification_group_and_channel_are_configurable_separately()
    print("OK")


if __name__ == "__main__":
    main()


def test_dynamic_person_and_tag_entity_selectors_feed_blueprint_filters() -> None:
    for name in (
        "keepup_assist_reminder_list.yaml",
        "keepup_mobile_filtered_notifications.yaml",
        "keepup_scheduled_reminder_report.yaml",
        "keepup_mobile_due_reminder_notifications.yaml",
        "keepup_assist_due_announcements.yaml",
    ):
        document = yaml.load((BLUEPRINT_DIR / name).read_text(encoding="utf-8"), Loader=BlueprintLoader)
        assert document["blueprint"]["homeassistant"]["min_version"] == "2026.8.0"
        inputs = document["blueprint"]["input"]
        person_selector = inputs["person_entities"]["selector"]["entity"]
        tag_selector = inputs["tag_entities"]["selector"]["entity"]

        assert person_selector["multiple"] is True
        assert person_selector["filter"] == [
            {"domain": "todo", "integration": "keepup_reminder", "device": {"model": "Person"}}
        ]
        assert tag_selector["multiple"] is True
        assert tag_selector["filter"] == [
            {"domain": "todo", "integration": "keepup_reminder", "device": {"model": "Tag"}}
        ]

        variables = document["variables"]
        assert "keepup_name" in str(variables["person_names"])
        assert "keepup_name" in str(variables["tag_names"])
        if "person_filter" in variables:
            assert "keepup_id" in str(variables["person_filter"])
            assert "keepup_id" in str(variables["tag_filter"])
        assert inputs["person_names"]["visible"] == [{"field": "show_legacy_name_filters", "value": True}]
        assert inputs["tag_names"]["visible"] == [{"field": "show_legacy_name_filters", "value": True}]


def test_dynamic_filter_templates_render_entity_ids_and_names_without_whitespace() -> None:
    import jinja2

    attributes = {
        "todo.keepup_person_alex": {"keepup_id": 17, "keepup_name": "Alex"},
        "todo.keepup_person_blair": {"keepup_id": 19, "keepup_name": "Blair"},
        "todo.keepup_tag_work": {"keepup_id": 23, "keepup_name": "Work"},
    }
    environment = jinja2.Environment()
    environment.globals["state_attr"] = lambda entity_id, key: attributes.get(entity_id, {}).get(key)
    environment.globals["has_value"] = lambda entity_id: entity_id in attributes

    for name in (
        "keepup_assist_reminder_list.yaml",
        "keepup_mobile_filtered_notifications.yaml",
        "keepup_scheduled_reminder_report.yaml",
        "keepup_mobile_due_reminder_notifications.yaml",
        "keepup_assist_due_announcements.yaml",
    ):
        document = yaml.load((BLUEPRINT_DIR / name).read_text(encoding="utf-8"), Loader=BlueprintLoader)
        variables = document["variables"]
        context = {
            "person_entities": ["todo.keepup_person_alex", "todo.keepup_person_blair"],
            "tag_entities": ["todo.keepup_tag_work"],
            "legacy_person_names": "Old Person",
            "legacy_tag_names": "Old Tag",
        }
        rendered = {
            key: environment.from_string(variables[key]).render(context)
            for key in ("person_names", "tag_names")
        }
        if "person_filter" in variables:
            rendered["person_filter"] = environment.from_string(variables["person_filter"]).render(context)
            rendered["tag_filter"] = environment.from_string(variables["tag_filter"]).render(context)

        assert rendered["person_names"] == "Alex,Blair"
        assert rendered["tag_names"] == "Work"
        if "person_filter" in variables:
            assert rendered["person_filter"] == "17,19"
            assert rendered["tag_filter"] == "23"
        context["person_entities"] = ["sensor.keepup_person_filter_deleted"]
        context["tag_entities"] = ["sensor.keepup_tag_filter_deleted"]
        if "person_filter" in variables:
            assert environment.from_string(variables["person_filter"]).render(context) == "Old Person"
            assert environment.from_string(variables["tag_filter"]).render(context) == "Old Tag"
        else:
            assert environment.from_string(variables["person_names"]).render(context) == "Old Person"
            assert environment.from_string(variables["tag_names"]).render(context) == "Old Tag"


def test_mobile_notification_actions_are_isolated_per_automation_instance() -> None:
    import jinja2
    from types import SimpleNamespace

    names = (
        "keepup_mobile_due_reminder_notifications.yaml",
        "keepup_mobile_filtered_notifications.yaml",
    )
    env = jinja2.Environment()

    def collect_action_templates(value: object) -> list[str]:
        found: list[str] = []
        if isinstance(value, dict):
            notification_actions = value.get("actions")
            if isinstance(notification_actions, list):
                found.extend(
                    item["action"]
                    for item in notification_actions
                    if isinstance(item, dict)
                    and isinstance(item.get("action"), str)
                    and item["action"].startswith("KEEPUP_ACTION_")
                )
            for child in value.values():
                found.extend(collect_action_templates(child))
        elif isinstance(value, list):
            for child in value:
                found.extend(collect_action_templates(child))
        return found

    def collect_route_conditions(value: object) -> list[str]:
        found: list[str] = []
        if isinstance(value, dict):
            template = value.get("value_template")
            if value.get("condition") == "template" and isinstance(template, str) and "mobile_action_text.startswith" in template:
                found.append(template)
            for child in value.values():
                found.extend(collect_route_conditions(child))
        elif isinstance(value, list):
            for child in value:
                found.extend(collect_route_conditions(child))
        return found

    for name in names:
        document = yaml.load((BLUEPRINT_DIR / name).read_text(encoding="utf-8"), Loader=BlueprintLoader)
        variables = document["variables"]
        assert "mobile_action_scope" in variables, name
        scope_template = env.from_string(variables["mobile_action_scope"])
        contexts = [
            {"this": SimpleNamespace(entity_id="automation.keepup_due_primary")},
            {"this": SimpleNamespace(entity_id="automation.keepup_due_secondary")},
        ]
        scopes = [scope_template.render(**context).strip() for context in contexts]
        assert scopes[0] != scopes[1], name

        trigger = SimpleNamespace(
            platform="event",
            event=SimpleNamespace(
                event_type="keepup_reminder_reminder_due",
                data={"id": 42, "due_date": "2026-12-21T09:00:00-06:00"},
            ),
        )
        repeat = SimpleNamespace(item={"id": 42, "due_date": "2026-12-21T09:00:00-06:00"})
        action_templates = collect_action_templates(document["action"])
        route_conditions = collect_route_conditions(document["action"])
        assert action_templates, name
        assert len(action_templates) == (3 if name == "keepup_mobile_due_reminder_notifications.yaml" else 6), name
        assert len(route_conditions) == 3, name

        for scope in scopes:
            context = {
                "mobile_action_scope": scope,
                "trigger": trigger,
                "repeat": repeat,
            }
            for template in action_templates:
                action = env.from_string(template).render(**context)
                assert scope in action, (name, action)
                action_trigger = SimpleNamespace(
                    platform="event",
                    event=SimpleNamespace(
                        event_type="mobile_app_notification_action",
                        data={"action": action},
                    ),
                )
                for receiving_scope in scopes:
                    reminder_id = env.from_string(variables["reminder_id"]).render(
                        trigger=action_trigger,
                        mobile_action_text=action,
                        mobile_action_scope=receiving_scope,
                    ).strip()
                    assert (reminder_id == "42") == (receiving_scope == scope), (
                        name,
                        action,
                        receiving_scope,
                        reminder_id,
                    )
                    expected_due_date = env.from_string(variables["expected_due_date"]).render(
                        trigger=action_trigger,
                        mobile_action_text=action,
                        mobile_action_scope=receiving_scope,
                    ).strip()
                    matched_routes = [
                        env.from_string(condition).render(
                            trigger=action_trigger,
                            mobile_action_text=action,
                            mobile_action_scope=receiving_scope,
                            reminder_id=reminder_id,
                            expected_due_date=expected_due_date,
                        ).strip().lower() == "true"
                        for condition in route_conditions
                    ]
                    assert sum(matched_routes) == (1 if receiving_scope == scope else 0), (
                        name,
                        action,
                        receiving_scope,
                        matched_routes,
                    )

        legacy_action = "POSTPONE_REMINDER_1_42"
        assert env.from_string(variables["reminder_id"]).render(
            trigger=SimpleNamespace(
                platform="event",
                event=SimpleNamespace(
                    event_type="mobile_app_notification_action",
                    data={"action": legacy_action},
                ),
            ),
            mobile_action_text=legacy_action,
            mobile_action_scope=scopes[0],
        ).strip() == "unknown", name


def test_mobile_notification_tags_are_isolated_per_automation_instance() -> None:
    for name in (
        "keepup_mobile_due_reminder_notifications.yaml",
        "keepup_mobile_filtered_notifications.yaml",
    ):
        document = yaml.load((BLUEPRINT_DIR / name).read_text(encoding="utf-8"), Loader=BlueprintLoader)
        variables = document["variables"]
        assert "mobile_action_scope" in variables, name
        assert "mobile_action_scope" in variables["notification_tag_prefix"], name

        def collect_tags(value: object) -> list[str]:
            found: list[str] = []
            if isinstance(value, dict):
                if isinstance(value.get("tag"), str):
                    found.append(value["tag"])
                for child in value.values():
                    found.extend(collect_tags(child))
            elif isinstance(value, list):
                for child in value:
                    found.extend(collect_tags(child))
            return found

        tags = collect_tags(document["action"])
        assert tags, name
        assert all("mobile_action_scope" in tag or "notification_tag_prefix" in tag for tag in tags), (name, tags)


def test_response_event_ids_are_scoped_per_automation() -> None:
    import jinja2
    from types import SimpleNamespace

    environment = jinja2.Environment()
    for name in (
        "keepup_assist_reminder_list.yaml",
        "keepup_mobile_filtered_notifications.yaml",
    ):
        document = yaml.load((BLUEPRINT_DIR / name).read_text(encoding="utf-8"), Loader=BlueprintLoader)
        variables = document["variables"]
        assert "event_action_scope" in variables
        assert "this.entity_id" in variables["event_action_scope"], name
        assert "event_action_scope" in variables["scoped_event_action_id"], name
        def scoped_id(entity_id: str) -> str:
            scope = environment.from_string(variables["event_action_scope"]).render(
                this=SimpleNamespace(entity_id=entity_id)
            )
            return environment.from_string(variables["scoped_event_action_id"]).render(
                event_action_scope=scope,
                event_action_id="same_base",
            ).strip()

        assert scoped_id("automation.first") != scoped_id("automation.second"), name
        description = document["blueprint"]["input"]["event_action_id"]["description"].lower()
        assert "legacy events without an id are still accepted" not in description, name


def test_assist_voice_commands_route_by_selected_satellite() -> None:
    import jinja2

    def walk_dicts(value: object):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from walk_dicts(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk_dicts(child)

    for name in (
        "keepup_assist_due_announcements.yaml",
        "keepup_assist_reminder_list.yaml",
        "keepup_assist_add_reminder.yaml",
    ):
        document = yaml.load((BLUEPRINT_DIR / name).read_text(encoding="utf-8"), Loader=BlueprintLoader)
        triggers = document["trigger"]
        if name != "keepup_assist_add_reminder.yaml":
            assert not any(
                isinstance(trigger, dict) and trigger.get("event_type") == "assist_command"
                for trigger in triggers
            ), name
        assert any(
            isinstance(trigger, dict)
            and trigger.get("platform") == "conversation"
            and "command" in trigger
            for trigger in triggers
        ), name
        assert "assist_command_satellites" in document["blueprint"]["input"], name
        source_selector = document["blueprint"]["input"]["assist_command_satellites"]["selector"]["entity"]
        assert source_selector["multiple"] is True
        assert source_selector["filter"] == [{"domain": "assist_satellite"}]
        assert document["blueprint"]["input"]["assist_command_satellites"]["default"] == []
        assert "assist_command_satellites" in str(document.get("variables", {})) + str(document["action"]), name
        assert "trigger.satellite_id" in str(document.get("variables", {})) + str(document["action"]), name

        environment = jinja2.Environment()
        source_template = (
            document["variables"].get("assist_command_source_matches")
            if "assist_command_source_matches" in document.get("variables", {})
            else next(
                value["value_template"]
                for value in walk_dicts(document["action"])
                if value.get("condition") == "template" and "trigger.satellite_id" in str(value.get("value_template", ""))
            )
        )
        selected = ["assist_satellite.kitchen"]
        assert environment.from_string(source_template).render(
            trigger=type("Trigger", (), {"satellite_id": selected[0]})(),
            assist_command_satellites=selected,
            assist_command_devices=[],
        ).strip().lower() in {"true", "true\n"}, name
        assert environment.from_string(source_template).render(
            trigger=type("Trigger", (), {"satellite_id": "assist_satellite.office"})(),
            assist_command_satellites=selected,
            assist_command_devices=[],
        ).strip().lower() in {"false", "false\n"}, name
        assert environment.from_string(source_template).render(
            trigger=type("Trigger", (), {"satellite_id": ""})(),
            assist_command_satellites=[],
            assist_command_devices=[],
        ).strip().lower() in {"", "false", "false\n"}, name


def test_text_assist_uses_a_single_dedicated_command_router() -> None:
    import jinja2

    router_path = BLUEPRINT_DIR / "keepup_assist_text_command_router.yaml"
    router = yaml.load(router_path.read_text(encoding="utf-8"), Loader=BlueprintLoader)
    commands = [trigger["command"] for trigger in router["trigger"] if trigger.get("platform") == "conversation"]

    assert set(commands) == {
        "Remind {Reminder}",
        "Update reminder {Reply}",
        "Complete reminder {reminder_command}",
        "Postpone reminder {reminder_command}",
    }
    assert "install exactly one" in router["blueprint"]["description"].lower()
    source_expression = router["condition"][0]["value_template"][2:-2].strip()
    source_matches = jinja2.Environment().compile_expression(source_expression)
    assert source_matches(trigger=type("Trigger", (), {"satellite_id": "", "id": "text_add_reminder"})()) is True
    assert source_matches(
        trigger=type("Trigger", (), {"satellite_id": "assist_satellite.office", "id": "text_add_reminder"})(),
    ) is False
    assert source_matches(
        trigger=type("Trigger", (), {"satellite_id": "", "device_id": "mobile-device-1", "id": "text_add_reminder"})(),
    ) is False
    assert source_matches(
        trigger=type("Trigger", (), {"satellite_id": "", "device_id": "mobile-device-1", "id": "text_update_reminder"})(),
    ) is False
    assert source_matches(
        trigger=type("Trigger", (), {"satellite_id": "", "device_id": "mobile-device-1", "id": "text_complete_reminder"})(),
    ) is True
    assert "register_followup" in str(router["action"])

    occurrence = "2026-12-30T09:00:00-06:00"
    reminder_command = f"42 occurrence {occurrence}"
    trigger = type(
        "Trigger",
        (),
        {"slots": {"reminder_command": reminder_command}},
    )()
    variables = router["variables"]
    assert jinja2.Environment().from_string(variables["reminder_id"]).render(
        reminder_command=reminder_command,
    ).strip() == "42"
    assert jinja2.Environment().from_string(variables["expected_due_date"]).render(
        reminder_command=reminder_command,
        trigger=trigger,
    ).strip() == occurrence


def test_add_assist_accepts_selected_mobile_device_ids() -> None:
    import jinja2

    def walk_dicts(value: object):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from walk_dicts(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk_dicts(child)

    document = yaml.load(
        (BLUEPRINT_DIR / "keepup_assist_add_reminder.yaml").read_text(encoding="utf-8"),
        Loader=BlueprintLoader,
    )
    device_input = document["blueprint"]["input"]["assist_command_devices"]
    device_selector = device_input["selector"]["device"]
    assert device_selector["multiple"] is True
    assert device_selector["filter"] == [{"integration": "mobile_app"}]
    assert device_input["default"] == []

    rendered_conditions = [
        item["value_template"]
        for item in walk_dicts(document["action"])
        if item.get("condition") == "template"
        and "assist_command_devices" in str(item.get("value_template", ""))
    ]
    assert len(rendered_conditions) == 2
    environment = jinja2.Environment()
    selected_satellites = ["assist_satellite.kitchen"]
    selected_devices = ["mobile-device-1"]
    for condition in rendered_conditions:
        source_matches = environment.compile_expression(condition[2:-2].strip())
        assert source_matches(
            trigger=type("Trigger", (), {"satellite_id": "", "device_id": "mobile-device-1"})(),
            assist_command_satellites=selected_satellites,
            assist_command_devices=selected_devices,
        ) is True
        assert source_matches(
            trigger=type("Trigger", (), {"satellite_id": "", "device_id": "mobile-device-2"})(),
            assist_command_satellites=selected_satellites,
            assist_command_devices=selected_devices,
        ) is False
        assert source_matches(
            trigger=type("Trigger", (), {"satellite_id": "assist_satellite.kitchen", "device_id": ""})(),
            assist_command_satellites=selected_satellites,
            assist_command_devices=selected_devices,
        ) is True


def test_assist_reminder_list_completion_passes_the_requested_occurrence() -> None:
    import jinja2

    document = yaml.load(
        (BLUEPRINT_DIR / "keepup_assist_reminder_list.yaml").read_text(encoding="utf-8"),
        Loader=BlueprintLoader,
    )
    variables = document["variables"]
    assert "expected_due_date" in variables
    def walk(value: object):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from walk(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk(child)

    completion = next(
        item
        for item in walk(document["action"])
        if item.get("service") == "keepup_reminder.manage_reminder"
        and item.get("data", {}).get("action") == "complete"
    )
    assert completion["data"]["expected_due_date"] == "{{ expected_due_date | trim }}"

    sentence = "Complete reminder 42 occurrence 2026-12-30T09:00:00-06:00"
    trigger = type(
        "Trigger",
        (),
        {"platform": "conversation", "sentence": sentence},
    )()
    rendered = jinja2.Environment().from_string(variables["expected_due_date"]).render(
        trigger=trigger,
        voice_command_text=sentence,
    ).strip()
    assert rendered == "2026-12-30T09:00:00-06:00"


def test_all_remaining_notification_tags_include_instance_scope() -> None:
    for name in (
        "keepup_overdue_reminder_escalation.yaml",
        "keepup_scheduled_reminder_report.yaml",
    ):
        document = yaml.load((BLUEPRINT_DIR / name).read_text(encoding="utf-8"), Loader=BlueprintLoader)
        variables = document["variables"]
        prefix_template = variables.get("scoped_notification_tag_prefix", variables.get("notification_tag_prefix", ""))
        assert "notification_instance_scope" in str(prefix_template), name

        def tags(value: object) -> list[str]:
            if isinstance(value, dict):
                found = [value["tag"]] if isinstance(value.get("tag"), str) else []
                return found + [tag for child in value.values() for tag in tags(child)]
            if isinstance(value, list):
                return [tag for child in value for tag in tags(child)]
            return []

        found = tags(document["action"])
        assert found, name
        assert all("notification_instance_scope" in tag or "notification_tag_prefix" in tag for tag in found), (name, found)


def test_calendar_import_identity_includes_automation_instance() -> None:
    document = yaml.load((BLUEPRINT_DIR / "keepup_calendar_event_import.yaml").read_text(encoding="utf-8"), Loader=BlueprintLoader)
    variables = document["variables"]
    assert "calendar_import_scope" in variables
    assert "this.entity_id" in variables["calendar_import_scope"]
    assert "calendar_import_scope" in variables["scoped_external_source"]
    def collect_values(value: object, key: str) -> list[object]:
        if isinstance(value, dict):
            found = [value[key]] if key in value else []
            return found + [item for child in value.values() for item in collect_values(child, key)]
        if isinstance(value, list):
            return [item for child in value for item in collect_values(child, key)]
        return []

    external_sources = collect_values(document["action"], "external_source")
    assert external_sources.count("{{ scoped_external_source }}") == 2
    assert "{{ source_calendar }}" in collect_values(document["action"], "legacy_external_source")
