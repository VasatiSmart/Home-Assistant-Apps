"""Regression checks for isolation of test-injected Python modules."""

from __future__ import annotations

import sys
import types

_ORIGINAL_APP = sys.modules.get("app")


def test_test_module_stub_is_restored_after_test():
    sys.modules["app"] = types.ModuleType("app")


def test_previous_test_did_not_leave_an_app_stub_behind():
    assert sys.modules.get("app") is _ORIGINAL_APP
