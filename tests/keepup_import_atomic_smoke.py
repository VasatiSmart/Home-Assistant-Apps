#!/usr/bin/env python3
"""Static transaction invariants for KeepUp backup restore."""

from __future__ import annotations

import ast
import pathlib


ROOT = pathlib.Path(__file__).resolve().parents[1]
MAIN_PATH = ROOT / "keepup_reminder" / "app" / "main.py"


def import_function():
    tree = ast.parse(MAIN_PATH.read_text(encoding="utf-8"))
    return next(
        node
        for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "import_database"
    )


def db_calls(function, method):
    return [
        node
        for node in ast.walk(function)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "db"
        and node.func.attr == method
    ]


def test_restore_has_one_commit_and_failure_rollbacks():
    function = import_function()
    assert len(db_calls(function, "commit")) == 1
    assert len(db_calls(function, "flush")) >= 1
    assert len(db_calls(function, "rollback")) >= 4


def test_restore_does_not_collect_partial_success_errors():
    source = ast.get_source_segment(
        MAIN_PATH.read_text(encoding="utf-8"),
        import_function(),
    )
    assert source is not None
    assert 'import_summary["errors"].append' not in source
    assert "Missing assignment references" in source
    assert "Unknown reminder ID" in source


def main():
    test_restore_has_one_commit_and_failure_rollbacks()
    test_restore_does_not_collect_partial_success_errors()
    print("OK")


if __name__ == "__main__":
    main()
