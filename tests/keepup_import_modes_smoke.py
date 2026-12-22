#!/usr/bin/env python3
"""Regression checks for LAN port exposure and backup import modes."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADDON_CONFIG = (ROOT / "keepup_reminder/config.yaml").read_text(encoding="utf-8")
MAIN = (ROOT / "keepup_reminder/app/main.py").read_text(encoding="utf-8")
RUN_SH = (ROOT / "keepup_reminder/run.sh").read_text(encoding="utf-8")
SCRIPT = (ROOT / "keepup_reminder/app/gui/script.js").read_text(encoding="utf-8")
GUI = (ROOT / "keepup_reminder/app/gui/index.html").read_text(encoding="utf-8")
INTEGRATION_INIT = (ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder/__init__.py").read_text(encoding="utf-8")
CALENDAR_BLUEPRINT = (ROOT / "../Keepup-Reminder-Home-Assistant-Blueprints/blueprints/automation/keepup_reminder/keepup_calendar_event_import.yaml").read_text(encoding="utf-8")


def test_ingress_is_always_allowed_and_lan_access_is_opt_in():
    assert "expose_lan: false" in ADDON_CONFIG
    assert "11446/tcp: null" in ADDON_CONFIG
    assert "11446/tcp: 11446" not in ADDON_CONFIG
    assert "unauthenticated" in ADDON_CONFIG.lower()
    assert "ingress: true" in ADDON_CONFIG
    assert "ingress_port: 11446" in ADDON_CONFIG
    assert "KEEPUP_EXPOSE_LAN" in MAIN
    assert "172.30.32.2" in MAIN
    assert "KEEPUP_EXPOSE_LAN" in RUN_SH and "/data/options.json" in RUN_SH


def test_import_ui_offers_explicit_modes_and_sends_selection():
    for mode in ("replace", "append", "merge"):
        assert mode in SCRIPT
        assert f'<option value="{mode}"' in GUI
    assert 'id="import-mode-select"' in GUI
    assert "getElementById('import-mode-select')" in SCRIPT
    assert "const modeInput = window.prompt(" not in SCRIPT
    assert "?mode=${encodeURIComponent(mode)}" in SCRIPT


def test_import_endpoint_validates_modes_and_implements_mode_semantics():
    assert 'mode: str = "merge"' in MAIN
    assert '"replace", "append", "merge"' in MAIN
    assert "Invalid import mode" in MAIN
    assert "reminder_tags.delete()" in MAIN
    assert "reminder_people.delete()" in MAIN
    assert "if mode == \"append\"" in MAIN
    assert "external_source" in MAIN and "external_id" in MAIN
    assert "completed_at" in MAIN and "subtask" in MAIN.lower()


def test_calendar_reconciliation_completes_missing_imports_in_scan_window():
    assert '@app.post("/reminders/import/reconcile")' in MAIN
    assert "models.Reminder.external_source == source" in MAIN
    assert "models.Reminder.external_id.notin_(event_ids)" in MAIN
    assert "patch_reminder_complete(db, reminder.id, True, commit=False)" in MAIN
    assert "fire_ha_event(\"keepup_backend_reminder_updated\", event_data, db=db)" in MAIN
    assert '"reconcile_calendar_events"' in INTEGRATION_INIT
    assert "'format_datetime'," in INTEGRATION_INIT
    assert "'reconcile_calendar_events'," in INTEGRATION_INIT
    assert '"/reminders/import/reconcile"' in INTEGRATION_INIT
    assert "keepup_reminder.reconcile_calendar_events" in CALENDAR_BLUEPRINT
    assert "response_variable: calendar_response" in CALENDAR_BLUEPRINT
    assert "external_ids: \"{{ calendar_event_ids }}\"" in CALENDAR_BLUEPRINT
    assert "reconciliation_start" in CALENDAR_BLUEPRINT
    assert "reconciliation_end" in CALENDAR_BLUEPRINT


def test_calendar_import_condition_renders_boolean_for_identified_and_missing_ids():
    import re
    from jinja2 import Environment

    match = re.search(
        r"- condition: template\n\s+value_template: >-\n(?P<template>(?:\s+.*\n)+?)\s+sequence:",
        CALENDAR_BLUEPRINT,
    )
    assert match, "calendar import template condition must exist"
    template = Environment().from_string(match.group("template").strip())
    identified = template.render(
        calendar_event={"summary": "Meeting", "uid": "event-42"}, event_start="2027-01-02"
    )
    unidentified = template.render(
        calendar_event={"summary": "Meeting"}, event_start="2027-01-02"
    )
    assert identified == "True"
    assert unidentified == "False"


def test_malformed_unidentified_events_block_reconciliation():
    import re
    from jinja2 import Environment

    match = re.search(
        r"has_unidentifiable_events: >-\n(?P<template>(?:[ \t]+.*\n)+?)[ \t]*\n[ \t]*- repeat:",
        CALENDAR_BLUEPRINT,
    )
    assert match, "scan completeness template must exist"
    template = Environment().from_string(match.group("template").strip())
    result = template.render(
        calendar_response={"calendar.household": {"events": [{"summary": "", "start": ""}]}},
        source_calendar="calendar.household",
    ).strip()
    assert result == "True"


def test_moved_or_renamed_events_without_stable_id_cannot_be_imported_or_reconciled():
    assert "has_unidentifiable_events: >-" in CALENDAR_BLUEPRINT
    identity_block = CALENDAR_BLUEPRINT.split("source_event_id:", 1)[1].split("imported_description:", 1)[0]
    assert "event.get('uid') or event.get('id')" in CALENDAR_BLUEPRINT
    assert "repeat.item.get('uid') or repeat.item.get('id')" in identity_block
    assert "recurrence_id" in identity_block
    assert "Use the Google" in CALENDAR_BLUEPRINT
    assert "calendar.get_events" in CALENDAR_BLUEPRINT
    for mutable_field in ("repeat.item.get('start'", "repeat.item.get('end'", "repeat.item.get('summary'", "repeat.item.get('location'"):
        assert mutable_field not in identity_block
    assert "has_unidentifiable_events" in CALENDAR_BLUEPRINT
    assert "not (has_unidentifiable_events | bool)" in CALENDAR_BLUEPRINT


def test_recurring_event_identity_includes_the_occurrence_id():
    import re
    from textwrap import dedent
    from jinja2 import Environment

    match = re.search(
        r"source_event_id: >-\n(?P<template>(?:\s+.*\n)+?)\s+imported_description:",
        CALENDAR_BLUEPRINT,
    )
    assert match, "source event identity template must exist"
    template = Environment().from_string(dedent(match.group("template")).strip())
    first = template.render(repeat={"item": {"uid": "series-42", "recurrence_id": "2027-01-02T09:00:00Z"}}).strip()
    second = template.render(repeat={"item": {"uid": "series-42", "recurrence_id": "2027-01-03T09:00:00Z"}}).strip()
    assert first == "series-42::occ::2027-01-02T09:00:00Z"
    assert second == "series-42::occ::2027-01-03T09:00:00Z"
    assert first != second


def main():
    test_ingress_is_always_allowed_and_lan_access_is_opt_in()
    test_import_ui_offers_explicit_modes_and_sends_selection()
    test_import_endpoint_validates_modes_and_implements_mode_semantics()
    test_calendar_reconciliation_completes_missing_imports_in_scan_window()
    print("OK")


if __name__ == "__main__":
    main()
