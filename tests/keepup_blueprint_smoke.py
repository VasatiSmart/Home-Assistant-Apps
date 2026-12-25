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
    assert text.count('action: "COMPLETE_REMINDER_{{') == 2
    assert "dict()).due_date }}" in text
    assert "action.replace('COMPLETE_REMINDER_', '').split('_')[1]" in text
    assert 'expected_due_date: "{{ expected_due_date }}"' in text


def test_filtered_mobile_completion_preserves_the_notified_occurrence() -> None:
    import jinja2
    from types import SimpleNamespace

    path = BLUEPRINT_DIR / "keepup_mobile_filtered_notifications.yaml"
    text = path.read_text(encoding="utf-8")
    document = yaml.load(text, Loader=BlueprintLoader)
    assert 'action: "COMPLETE_REMINDER_{{' in text
    assert "trigger.event.data if trigger.platform == 'event' and trigger.event else dict()).due_date | default('', true) }}" in text
    assert "repeat.item.due_date | default('', true) }}" in text
    assert 'expected_due_date: "{{ expected_due_date }}"' in text
    assert "action.replace('COMPLETE_REMINDER_', '').split('_', 1)[0]" in text

    action = "COMPLETE_REMINDER_42_2026-12-21T09:00:00-06:00"
    trigger = SimpleNamespace(
        platform="event",
        event=SimpleNamespace(
            event_type="mobile_app_notification_action",
            data={"action": action},
        ),
    )
    env = jinja2.Environment()
    reminder_id = env.from_string(document["variables"]["reminder_id"]).render(
        trigger=trigger, mobile_action_text=action
    ).strip()
    expected_due_date = env.from_string(document["variables"]["expected_due_date"]).render(
        trigger=trigger, mobile_action_text=action
    ).strip()
    assert reminder_id == "42"
    assert expected_due_date == "2026-12-21T09:00:00-06:00"

    no_date_action = "COMPLETE_REMINDER_43_"
    trigger.event.data["action"] = no_date_action
    assert env.from_string(document["variables"]["reminder_id"]).render(
        trigger=trigger, mobile_action_text=no_date_action
    ).strip() == "43"
    assert env.from_string(document["variables"]["expected_due_date"]).render(
        trigger=trigger, mobile_action_text=no_date_action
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
    text = (BLUEPRINT_DIR / "keepup_assist_due_announcements.yaml").read_text(
        encoding="utf-8"
    )
    assert 'occurrence {{ (trigger.event.data' in text
    assert "words[loop.index0 + 1]" in text
    assert 'expected_due_date: "{{ expected_due_date }}"' in text
    assert "expected_due_date != ''" in text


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
