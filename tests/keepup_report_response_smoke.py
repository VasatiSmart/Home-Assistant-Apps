"""Regression checks for reminder event routing and report responses."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INTEGRATION = (ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder/__init__.py").read_text(encoding="utf-8")
REPORT = (ROOT / "../Keepup-Reminder-Home-Assistant-Blueprints/blueprints/automation/keepup_reminder/keepup_scheduled_reminder_report.yaml").read_text(encoding="utf-8")
MOBILE = (ROOT / "../Keepup-Reminder-Home-Assistant-Blueprints/blueprints/automation/keepup_reminder/keepup_mobile_filtered_notifications.yaml").read_text(encoding="utf-8")
ASSIST = (ROOT / "../Keepup-Reminder-Home-Assistant-Blueprints/blueprints/automation/keepup_reminder/keepup_assist_reminder_list.yaml").read_text(encoding="utf-8")


def test_get_reminders_can_return_results_without_removing_legacy_event():
    assert 'DOMAIN,\n        "get_reminders",\n        handle_get_reminders,\n        supports_response=SupportsResponse.OPTIONAL,' in INTEGRATION
    assert 'return result if call.return_response else None' in INTEGRATION
    assert 'hass.bus.async_fire(f"{DOMAIN}_reminders", result)' in INTEGRATION


def test_scheduled_report_uses_its_own_service_response_not_global_events():
    assert "event_type: keepup_reminder_reminders" not in REPORT
    assert "response_variable: reminders_response" in REPORT
    assert "Matched reminders:" not in REPORT
    assert 'action_id: "keepup.scheduled_reminder_report"' in REPORT
    assert "reminders_response.reminders" in REPORT
    assert "trigger.event.data.reminders" not in REPORT


def test_action_id_routes_tagged_events_and_rejects_untagged_events():
    assert 'action_id = call.data.get("action_id", "")' in INTEGRATION
    assert "reminders_result(reminders, params, action_id)" in INTEGRATION
    filter_keys = INTEGRATION.split("for key in [", 1)[1].split("]:", 1)[0]
    assert "'action_id'" not in filter_keys
    services = (ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder/services.yaml").read_text(encoding="utf-8")
    assert "    action_id:" in services
    for blueprint, expected_default in (
        (MOBILE, "keepup.mobile_filtered_notifications"),
        (ASSIST, "keepup.assist_reminder_list"),
    ):
        assert f'default: "{expected_default}"' in blueprint
        assert 'action_id: "{{ scoped_event_action_id }}"' in blueprint
        assert "{{ incoming_action_id and incoming_action_id == scoped_event_action_id }}" in blueprint
        assert "{{ not incoming_action_id or incoming_action_id == event_action_id }}" not in blueprint


def test_assist_reminder_list_announces_one_complete_filtered_list():
    list_handler = ASSIST.split("# Handle service response event (announce one list of matching reminders)", 1)[1].split(
        "# Handle user-selected triggers", 1
    )[0]
    assert "{{ actionable_reminders | count > 0 }}" in list_handler
    assert list_handler.count("service: assist_satellite.announce") == 1
    assert 'for_each: "{{ actionable_reminders }}"' in list_handler
    assert "service: keepup_reminder.format_datetime" in list_handler
    assert "for item in formatted_reminder_entries" in list_handler
    assert "ns.entries | join('. ')" in list_handler
    assert "replace('[Count]', actionable_reminders | count | string)" in list_handler
    for selected_detail in ("include_due_date", "include_priority", "include_description"):
        assert selected_detail in list_handler


def main():
    test_get_reminders_can_return_results_without_removing_legacy_event()
    test_scheduled_report_uses_its_own_service_response_not_global_events()
    test_action_id_routes_tagged_events_and_rejects_untagged_events()
    test_assist_reminder_list_announces_one_complete_filtered_list()
    print("OK")


if __name__ == "__main__":
    main()
