from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "keepup_reminder" / "app" / "gui"


def test_reminder_modal_exposes_eta_subtask_manager_and_compact_priority_controls():
    markup = (ROOT / "reminder-modals.html").read_text(encoding="utf-8")
    logic = (ROOT / "modal-logic.js").read_text(encoding="utf-8")
    css = (ROOT / "style.css").read_text(encoding="utf-8")

    assert 'id="reminder-eta"' in markup
    assert 'id="reminder-subtasks-list"' in markup
    assert 'id="reminder-subtask-input"' in markup
    assert 'id="add-reminder-subtask"' in markup
    assert "reminder.eta" in logic
    assert "saveModalSubtasks" in logic
    assert "reminders/' + reminderId + '/subtasks" in logic
    assert "if (!item.id && saved && saved.id != null) item.id = saved.id" in logic
    assert "position: fixed" in css
    assert "modal-actions-floating" in markup


def test_new_reminders_load_enabled_followup_defaults_and_edits_keep_saved_settings():
    logic = (ROOT / "modal-logic.js").read_text(encoding="utf-8")
    open_add = logic.split("ReminderModalLogic.openAdd = function", 1)[1].split("ReminderModalLogic.prefillAddReminderModal = function", 1)[0]
    open_edit = logic.split("ReminderModalLogic.openEdit = function", 1)[1].split("ReminderModalLogic.closeEdit = function", 1)[0]

    assert "loadDefaultFollowupSettings()" in open_add
    assert "default_followup_enabled" in logic
    assert "followupToggle.checked = reminder.follow_up_interval_minutes != null || reminder.follow_up_duration_minutes != null" in logic
    assert "loadDefaultFollowupSettings()" not in open_edit


def test_recurrence_is_derived_from_rule_without_a_separate_toggle():
    markup = (ROOT / "reminder-modals.html").read_text(encoding="utf-8")
    logic = (ROOT / "modal-logic.js").read_text(encoding="utf-8")

    assert 'id="reminder-recurring"' not in markup
    assert 'id="reminder-rrule"' in markup
    assert "is_recurring: !!(document.getElementById('reminder-rrule').value || '').trim()" in logic
    assert 'id="reminder-followup-enabled"' in markup


def test_recurrence_field_links_to_rrule_help_in_a_new_tab():
    markup = (ROOT / "reminder-modals.html").read_text(encoding="utf-8")
    recurrence_cell = markup.split('id="reminder-rrule"', 1)[0].rsplit('<div class="modal-form-cell">', 1)[-1]
    recurrence_cell += markup.split('id="reminder-rrule"', 1)[1].split('</div>', 1)[0]

    assert 'href="https://icalendar.org/rrule-tool.html"' in recurrence_cell
    assert 'target="_blank"' in recurrence_cell
    assert 'rel="noopener noreferrer"' in recurrence_cell
    assert "Need help?" in recurrence_cell
    assert ">Create an RRULE</a>" in recurrence_cell
