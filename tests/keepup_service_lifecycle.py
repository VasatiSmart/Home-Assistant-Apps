#!/usr/bin/env python3
"""Service lifecycle regression checks for the integration setup path."""

from __future__ import annotations

import ast
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
INIT = ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder" / "__init__.py"


def registration_names(tree: ast.AST) -> set[str]:
    names = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or getattr(node.func, "attr", None) != "async_register":
            continue
        if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
            names.add(node.args[1].value)
    return names


def removal_names(tree: ast.AST) -> set[str]:
    names = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(target, ast.Subscript) and ast.unparse(target) == "entry_data['registered_services']" for target in node.targets):
            continue
        if isinstance(node.value, (ast.List, ast.Tuple)):
            names.update(item.value for item in node.value.elts if isinstance(item, ast.Constant))
    return names


class ServiceLifecycleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tree = ast.parse(INIT.read_text())
        cls.platform_tree = ast.parse((ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder" / "todo.py").read_text())

    def test_advertised_get_next_reminder_is_registered(self):
        self.assertIn("get_next_reminder", registration_names(self.tree))

    def test_manage_reminder_forwards_expected_occurrence_timestamp(self):
        source = INIT.read_text()
        services = (ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder" / "services.yaml").read_text()
        self.assertIn('"expected_due_date"', source)
        self.assertIn('expected_due_date:', services)
        self.assertIn('params={"expected_due_date":', source)

    def test_every_setup_registered_service_is_tracked_for_removal(self):
        setup_names = registration_names(self.tree) | registration_names(self.platform_tree)
        # The Random To-do action is registered by its platform module but owned
        # by the same config entry and listed in the parent unload registry.
        removal = removal_names(self.tree)
        self.assertTrue(setup_names.issubset(removal))

    def test_ingress_session_is_validated_periodically_and_unloaded(self):
        source = INIT.read_text()
        self.assertIn("async_validate_ingress_session(hass)", source)
        self.assertIn("timedelta(seconds=50)", source)
        self.assertIn("'ingress_session_validator'", source)
        self.assertIn("'ingress_session_validator'", source[source.index("async_unload_entry"):])

    def test_backend_preflight_runs_before_platform_setup(self):
        setup = next(
            node for node in ast.walk(self.tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == "async_setup_entry"
        )
        calls = {
            ast.unparse(node.func): node.lineno
            for node in ast.walk(setup)
            if isinstance(node, ast.Call)
        }
        self.assertLess(
            calls["async_check_backend"],
            calls["hass.config_entries.async_forward_entry_setups"],
        )


if __name__ == "__main__":
    unittest.main()
