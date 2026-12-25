"""Behavior checks for scheduled and user-triggered KeepUp reports."""
from __future__ import annotations

import pathlib
from datetime import datetime, timedelta
from types import SimpleNamespace

import jinja2
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
PATH = ROOT / "../Keepup-Reminder-Home-Assistant-Blueprints/blueprints/automation/keepup_reminder/keepup_scheduled_reminder_report.yaml"


class BlueprintLoader(yaml.SafeLoader):
    pass


BlueprintLoader.add_constructor("!input", lambda loader, node: loader.construct_scalar(node))


def test_report_blueprint_exposes_clear_schedule_and_trigger_modes():
    doc = yaml.load(PATH.read_text(encoding="utf-8"), Loader=BlueprintLoader)
    inputs = doc["blueprint"]["input"]

    assert doc["blueprint"]["name"] == "KeepUp: Reminder Report"
    assert inputs["run_mode"]["default"] == "scheduled"
    assert inputs["run_mode"]["selector"]["select"]["options"] == ["scheduled", "trigger"]
    assert inputs["days"]["visible"] == [{"field": "run_mode", "value": "scheduled"}]
    assert inputs["times"]["visible"] == [{"field": "run_mode", "value": "scheduled"}]
    assert inputs["custom_triggers"]["visible"] == [{"field": "run_mode", "value": "trigger"}]
    assert inputs["custom_triggers"]["selector"] == {"trigger": {}}
    assert doc["blueprint"]["homeassistant"]["min_version"] == "2024.10.0"
    assert {"triggers": "custom_triggers"} in doc["trigger"]


def test_schedule_days_match_weekdays_and_calendar_days_independently():
    doc = yaml.load(PATH.read_text(encoding="utf-8"), Loader=BlueprintLoader)
    condition = next(
        item["value_template"]
        for item in doc["condition"]
        if isinstance(item, dict) and item.get("condition") == "template" and "days.split" in item.get("value_template", "")
    )
    rendered = jinja2.Environment().from_string(condition)

    def matches(days, times, current_day, current_date, current_time):
        return rendered.render(
            run_mode="scheduled",
            trigger=SimpleNamespace(id="report_schedule_tick"),
            days=days,
            times=times,
            current_day_short=current_day,
            current_day_of_month=str(current_date),
            current_time_hhmm=current_time,
        ).strip().lower() == "true"

    assert matches("mon, wed, 28, 30", "6:00, 11:45, 14:25, 18:00", "wed", 11, "11:45")
    assert matches("mon, wed, 28, 30", "6:00, 11:45, 14:25, 18:00", "fri", 28, "18:00")
    assert not matches("mon, wed, 28, 30", "6:00, 11:45, 14:25, 18:00", "fri", 27, "18:00")
    assert not matches("mon, wed, 28, 30", "6:00, 11:45, 14:25, 18:00", "fri", 28, "18:01")


def test_trigger_mode_accepts_multiple_template_triggers_and_bypasses_schedule_gate():
    doc = yaml.load(PATH.read_text(encoding="utf-8"), Loader=BlueprintLoader)
    custom_trigger_wrapper = next(item for item in doc["trigger"] if isinstance(item, dict) and "triggers" in item)
    assert custom_trigger_wrapper["triggers"] == "custom_triggers"

    conditions = [item["value_template"] for item in doc["condition"] if isinstance(item, dict) and item.get("condition") == "template"]
    schedule_gate = next(template for template in conditions if "run_mode" in template)
    render = jinja2.Environment().from_string(schedule_gate)
    shared = {"days": "", "times": "", "current_day_short": "mon", "current_day_of_month": "1", "current_time_hhmm": "08:00"}
    assert render.render(**shared, run_mode="trigger", trigger=SimpleNamespace(id="custom_template")).strip() == "True"
    assert render.render(**shared, run_mode="trigger", trigger=SimpleNamespace(id="report_schedule_tick")).strip().lower() == "false"
    assert render.render(**shared, run_mode="scheduled", trigger=SimpleNamespace(id="custom_template")).strip() == "False"


def test_report_title_uses_selected_run_mode_label():
    doc = yaml.load(PATH.read_text(encoding="utf-8"), Loader=BlueprintLoader)
    title = next(
        node["title"]
        for node in _walk(doc["action"])
        if isinstance(node, dict) and "title" in node
    )
    assert "run_mode_label" in title


def test_completed_today_report_reads_occurrence_history():
    doc = yaml.load(PATH.read_text(encoding="utf-8"), Loader=BlueprintLoader)
    message = next(
        node["message"]
        for node in _walk(doc["action"])
        if isinstance(node, dict) and "message" in node
    )
    assert "reminder.completions" in message
    assert "completion.completed_at" in message
    assert "reminder.get('completed_at')" in message


def test_no_due_date_toggle_adds_a_filtered_no_date_section():
    doc = yaml.load(PATH.read_text(encoding="utf-8"), Loader=BlueprintLoader)
    inputs = doc["blueprint"]["input"]
    assert inputs["show_no_due_date"]["default"] is False
    assert inputs["show_no_due_date"]["name"] == "Show Reminders With No Due Date"
    assert inputs["show_no_due_date"]["selector"] == {"boolean": {}}
    assert doc["variables"]["show_no_due_date"] == "show_no_due_date"
    message = next(
        node["message"]
        for node in _walk(doc["action"])
        if isinstance(node, dict) and "message" in node
    )
    assert "no_due_date" in message
    assert "due_ts is none" in message
    assert "No due date:" in message


def test_no_due_date_section_lists_only_active_undated_reminders_when_enabled():
    doc = yaml.load(PATH.read_text(encoding="utf-8"), Loader=BlueprintLoader)
    message = next(
        node["message"]
        for node in _walk(doc["action"])
        if isinstance(node, dict) and "message" in node
    )
    env = jinja2.Environment()
    env.filters["as_datetime"] = lambda value: datetime.fromisoformat(value) if value else None
    env.filters["as_timestamp"] = lambda value: value.timestamp() if value else None
    env.filters["as_local"] = lambda value: value
    template = env.from_string(message)
    now = datetime(2026, 12, 21, 12, 0)
    reminders = [
        {"title": "Undated task", "due_date": None, "completed": False},
        {"title": "Dated task", "due_date": "2026-12-21T13:00:00", "completed": False},
        {"title": "Completed undated task", "due_date": None, "completed": True},
    ]
    context = {
        "reminders_response": {"reminders": reminders},
        "now": lambda: now,
        "as_timestamp": lambda value: value.timestamp() if value else None,
        "timedelta": timedelta,
        "upcoming_window_seconds": 3600,
        "detail_level": "standard",
        "section_item_limit": 5,
        "show_no_due_date": True,
        "show_past_due": False,
        "show_due_today": False,
        "show_upcoming": False,
        "show_due_this_week": False,
        "show_high_priority": False,
        "show_completed_today": False,
        "show_completion_rate": False,
        "show_productivity_tips": False,
        "include_due_dates": True,
        "include_priorities": True,
        "upcoming_window_value": 24,
        "upcoming_window_unit": "hours",
    }

    output = template.render(**context)
    assert "No due date: 1" in output
    assert "- Undated task" in output
    assert "Dated task" not in output
    assert "Completed undated task" not in output

    context["show_no_due_date"] = False
    output = template.render(**context)
    assert "No due date:" not in output
    assert "Undated task" not in output


def _walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)
