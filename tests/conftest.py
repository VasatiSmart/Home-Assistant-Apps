"""Sandbox import-time storage and keep dependency stubs local to each test."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

# The integration is an independent sibling checkout, not bundled with apps.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Keepup-Reminder-Home-Assistant-Integration"))


# Models create and migrate SQLite during collection, before fixtures can run.
# Always override developer storage settings with a fresh scratch directory.
os.environ["KEEPUP_DATA_DIR"] = tempfile.mkdtemp(prefix="keepup-tests-")


# Several smoke tests replace real packages in sys.modules with minimal stubs.
# Restore these namespaces after each test so collection order cannot alter the
# imports seen by later tests.
_ISOLATED_MODULE_ROOTS = (
    "app",
    "custom_components.keepup_reminder",
    "aiohasupervisor",
    "aiohttp",
    "dateparser",
    "dateutil",
    "homeassistant",
    "pydantic",
    "pytz",
    "sqlalchemy",
    "tzlocal",
    "yarl",
)


def _belongs_to_isolated_namespace(name: str) -> bool:
    return any(name == root or name.startswith(root + ".") for root in _ISOLATED_MODULE_ROOTS)


@pytest.fixture(autouse=True)
def restore_test_module_stubs():
    before = {
        name: module
        for name, module in sys.modules.items()
        if _belongs_to_isolated_namespace(name)
    }
    yield
    for name in tuple(sys.modules):
        if _belongs_to_isolated_namespace(name):
            sys.modules.pop(name, None)
    sys.modules.update(before)
