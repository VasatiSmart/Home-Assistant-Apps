#!/usr/bin/env python3
"""Static regressions for filtered-view theme behavior."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
GUI = ROOT / "keepup_reminder" / "app" / "gui"


def test_filtered_quick_add_omits_unset_date_to_preserve_parser_result() -> None:
    filtered_js = (GUI / "filtered.js").read_text(encoding="utf-8")
    quick_add = filtered_js.split("const handleQuickAdd = () => {", 1)[1].split(
        "async function loadDefaultFollowupSettingsForQuickAdd", 1
    )[0]

    assert "due_date: dueDate" not in quick_add
    assert "if (dueDate) reminderData.due_date = dueDate" in quick_add
    assert "is_recurring: false" not in quick_add
    assert "rrule: null" not in quick_add


def test_filtered_quick_add_only_sends_entity_ids_when_filters_are_set() -> None:
    filtered_js = (GUI / "filtered.js").read_text(encoding="utf-8")
    quick_add = filtered_js.split("const handleQuickAdd = () => {", 1)[1].split(
        "async function loadDefaultFollowupSettingsForQuickAdd", 1
    )[0]

    assert "if (params.tag_ids)" in quick_add
    assert "if (params.person_ids)" in quick_add
    assert "tag_ids: params.tag_ids ?" not in quick_add
    assert "person_ids: params.person_ids ?" not in quick_add


def test_filtered_completion_renders_server_returned_occurrence() -> None:
    filtered_js = (GUI / "filtered.js").read_text(encoding="utf-8")
    completion_handler = filtered_js.split("checkbox.addEventListener('change'", 1)[1].split(
        "// Edit reminder listeners", 1
    )[0]

    assert "await response.json()" in completion_handler
    assert "updatedReminder.due_date" in completion_handler
    assert "updatedReminder.completed" in completion_handler
    assert "window.ReminderModals.openCompletion(id, parentTitle, async function(completedById, selectedSubtaskIds, hasSubtasks)" in completion_handler
    assert "completed_by_id=' + encodeURIComponent(completedById)" in completion_handler
    assert "complete-with-subtasks" in completion_handler
    assert "function() {\n                    item.checked = false;\n                }" in completion_handler
    assert "filteredRemindersParams.hide_completed === '1'" in completion_handler
    assert "card.remove()" in completion_handler


def test_completion_modal_defaults_to_no_person_and_has_separate_actions() -> None:
    markup = (GUI / "reminder-modals.html").read_text(encoding="utf-8")
    css = (GUI / "style.css").read_text(encoding="utf-8")
    completion_modal = markup.split('id="complete-reminder-modal"', 1)[1]

    assert 'id="completion-parent-checkbox"' in completion_modal
    assert 'id="completion-subtasks-list"' in completion_modal
    assert 'id="completion-person-select"' in completion_modal
    assert '<option value="0">No person — complete without points</option>' in completion_modal
    assert 'Choose a person...' not in completion_modal
    assert 'id="confirm-reminder-completion"' in completion_modal
    assert 'id="cancel-reminder-completion"' in completion_modal
    modal_logic = (GUI / "modal-logic.js").read_text(encoding="utf-8")
    assert "parentCheckbox.checked = checkboxes.length > 0 && checkboxes.every" in modal_logic
    assert "checkbox.checked = selected" in modal_logic
    assert 'id="reminder-completed-by"' not in markup
    assert ".completion-confirm-btn {\n    background: #218838;" in css
    assert ".completion-cancel-btn {\n    background: #c82333;" in css


def test_filtered_view_uses_saved_accent() -> None:
    filtered_js = (GUI / "filtered.js").read_text(encoding="utf-8")
    main_js = (GUI / "script.js").read_text(encoding="utf-8")
    css = (GUI / "style.css").read_text(encoding="utf-8")

    assert "localStorage.getItem('display-accent') || '#FF6F1F'" in filtered_js
    assert "params.accent_color" not in filtered_js
    assert "fromColor" not in filtered_js
    assert "params.append('accent_color'" not in main_js
    assert "#filtered-root {\n  --accent-color: #000000" not in css


if __name__ == "__main__":
    test_filtered_view_uses_saved_accent()
    test_filtered_quick_add_omits_unset_date_to_preserve_parser_result()
    print("OK")
