#!/usr/bin/env python3
"""Regression checks for safe colors and Ingress config flow handling."""
from pathlib import Path
import ast
import json
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "keepup_reminder"))
from app.schemas import Person, PersonCreate, PersonUpdate, Reminder, ReminderCreate, Tag, TagCreate, TagUpdate  # noqa: E402


MAIN = (ROOT / "keepup_reminder/app/main.py").read_text(encoding="utf-8")
CONFIG_FLOW = (ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder/config_flow.py").read_text(encoding="utf-8")
SCRIPT = (ROOT / "keepup_reminder/app/gui/script.js").read_text(encoding="utf-8")
FILTERED_SCRIPT = (ROOT / "keepup_reminder/app/gui/filtered.js").read_text(encoding="utf-8")


def rejects_color(model, payload):
    try:
        model(**payload)
    except Exception:
        return
    raise AssertionError(f"{model.__name__} accepted a non-hex color")


def test_color_fields_reject_html_attribute_injection():
    for model, payload in (
        (TagCreate, {"name": "x", "color": '#123456" onmouseover="alert(1)'}),
        (TagUpdate, {"name": "x", "color": '#123456" onmouseover="alert(1)'}),
        (PersonCreate, {"name": "x", "color": '#123456" onmouseover="alert(1)'}),
        (PersonUpdate, {"name": "x", "color": '#123456" onmouseover="alert(1)'}),
        (ReminderCreate, {"title": "x", "color": '#123456" onmouseover="alert(1)'}),
    ):
        rejects_color(model, payload)


def test_legacy_response_colors_do_not_break_serialization():
    injected = '#123456" onmouseover="alert(1)'
    tag = Tag(id=1, name="legacy", color=injected)
    person = Person(id=1, name="legacy", color=injected)
    reminder = Reminder(id=1, title="legacy", color=injected, tags=[tag], people=[person])
    assert reminder.tags[0].color == injected
    assert reminder.people[0].color == injected


def test_colors_are_sanitized_before_html_interpolation():
    assert "function safeColor(" in SCRIPT
    assert "safeColor(tag.color," in SCRIPT
    assert "safeColor(person.color," in SCRIPT
    assert "safeColor(reminder.color," in SCRIPT
    assert "function safeColor(" in FILTERED_SCRIPT
    assert "safeColor(reminder.color)" in FILTERED_SCRIPT
    assert not re.search(r"const color = reminder\.color \|\|", FILTERED_SCRIPT)


def test_ingress_branches_do_not_short_circuit_valid_urls():
    isolated_ingress_elif = re.compile(
        r"elif\s+url\.startswith\(['\"]\/api\/hassio_ingress['\"]\)\s*:"
    )
    assert not isolated_ingress_elif.search(CONFIG_FLOW)
    assert CONFIG_FLOW.count("/api/hassio_ingress") >= 4
    assert CONFIG_FLOW.count("elif poll < 1:") == 2
    assert CONFIG_FLOW.count("normalize_api_url(url, '/server_time'") == 2
    assert CONFIG_FLOW.count("self.async_create_entry(title=") == 2
    assert CONFIG_FLOW.count("expose_lan disabled (the default)") == 2
    assert "direct URLs such as http://homeassistant:11446 are blocked" in CONFIG_FLOW
    assert "direct backend URLs are blocked" in CONFIG_FLOW
    helpers = (ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder/helpers.py").read_text(encoding="utf-8")
    assert CONFIG_FLOW.count("async_prepare_ingress_session(self.hass, url)") == 2
    assert "CreateSessionOptions(user_id=owner.id)" in helpers
    assert '"ingress_session": ingress_session' in helpers


def load_main_helper(name):
    tree = ast.parse(MAIN)
    function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == name
    )
    namespace = {"json": json, "re": re}
    exec(compile(ast.Module(body=[function], type_ignores=[]), "main.py", "exec"), namespace)
    return namespace[name]


def test_ingress_bootstrap_encodes_and_validates_untrusted_values():
    assert "def validate_ingress_base_url(" in MAIN
    assert "json.dumps(" in MAIN
    assert "html_module.escape(" in MAIN
    assert 'window.BASE_URL = "{base_url}"' not in MAIN

    validate = load_main_helper("validate_ingress_base_url")
    assert validate("/api/hassio_ingress/token_123") == "/api/hassio_ingress/token_123"
    for invalid in (
        '";alert(1);//',
        "//evil.example/path",
        "/ingress/../outside",
        "/ingress/has space",
        "/ingress?query=1",
    ):
        assert validate(invalid) == ""

    serialize = load_main_helper("serialize_ingress_config")
    serialized = serialize("/ingress", "</script><script>alert(1)</script>")
    assert "<" not in serialized
    assert json.loads(serialized) == {
        "baseUrl": "/ingress",
        "defaultTimezone": "</script><script>alert(1)</script>",
    }


def test_valid_hex_colors_remain_accepted():
    assert TagCreate(name="work", color="#12aBcF").color == "#12aBcF"
    assert PersonCreate(name="Sam", color=None).color is None


def main():
    test_color_fields_reject_html_attribute_injection()
    test_legacy_response_colors_do_not_break_serialization()
    test_colors_are_sanitized_before_html_interpolation()
    test_ingress_branches_do_not_short_circuit_valid_urls()
    test_ingress_bootstrap_encodes_and_validates_untrusted_values()
    test_valid_hex_colors_remain_accepted()
    print("OK")


if __name__ == "__main__":
    main()
