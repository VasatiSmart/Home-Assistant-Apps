#!/usr/bin/env python3
"""Regression checks for backend-to-Home-Assistant event routing."""

from __future__ import annotations

import importlib.util
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
ROUTING_PATH = ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder" / "event_routing.py"


def load_routing():
    spec = importlib.util.spec_from_file_location("keepup_event_routing", ROUTING_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def test_open_reminder_update_never_becomes_due_event() -> None:
    routing = load_routing()
    assert routing.public_event_type(
        "keepup_backend_reminder_updated",
        "due",  # Legacy payloads can still contain this misleading state.
    ) == "keepup_reminder_reminder_updated"


def test_due_and_followup_events_keep_their_meaning() -> None:
    routing = load_routing()
    assert routing.public_event_type(
        "keepup_backend_reminder_due", "due"
    ) == "keepup_reminder_reminder_due"
    assert routing.public_event_type(
        "keepup_backend_reminder_followup", "followup"
    ) == "keepup_reminder_reminder_followup"


def test_completed_status_still_clears_notifications() -> None:
    routing = load_routing()
    assert routing.public_event_type(
        "keepup_backend_reminder_updated", "completed"
    ) == "keepup_reminder_reminder_completed"


def test_dedupe_key_preserves_distinct_queued_updates() -> None:
    routing = load_routing()
    first = routing.event_dedupe_key("queue-101")
    second = routing.event_dedupe_key("queue-102")
    retry = routing.event_dedupe_key("queue-101")
    assert first != second
    assert first == retry


def test_action_dedupe_serializes_retries_and_allows_a_b_a_edits() -> None:
    import asyncio

    routing = load_routing()
    cache = {}
    locks = {}
    calls = []

    async def scenario():
        async def perform(label):
            calls.append(label)

        results = []
        for label in ("A", "B", "A"):
            duplicate = await routing.run_deduplicated_action(
                cache,
                locks,
                4,
                "update",
                {"title": label},
                lambda label=label: perform(label),
                now=100.0,
            )
            results.append(duplicate)
        return results

    assert asyncio.run(scenario()) == [False, False, False]
    assert calls == ["A", "B", "A"]


def test_concurrent_identical_actions_share_one_success() -> None:
    import asyncio

    routing = load_routing()
    cache = {}
    locks = {}
    calls = []

    async def scenario():
        async def perform():
            calls.append("write")
            await asyncio.sleep(0)

        return await asyncio.gather(*[
            routing.run_deduplicated_action(
                cache, locks, 4, "update", {"title": "A"}, perform, now=200.0
            )
            for _ in range(2)
        ])

    assert sorted(asyncio.run(scenario())) == [False, True]
    assert calls == ["write"]


def test_failed_action_remains_retryable() -> None:
    import asyncio

    routing = load_routing()
    cache = {}
    locks = {}
    calls = []

    async def scenario():
        async def fail():
            calls.append("fail")
            raise RuntimeError("write failed")

        async def succeed():
            calls.append("retry")

        try:
            await routing.run_deduplicated_action(
                cache, locks, 4, "update", {"title": "A"}, fail, now=300.0
            )
        except RuntimeError:
            pass
        return await routing.run_deduplicated_action(
            cache, locks, 4, "update", {"title": "A"}, succeed, now=301.0
        )

    assert asyncio.run(scenario()) is False
    assert calls == ["fail", "retry"]


def test_action_key_includes_payload() -> None:
    routing = load_routing()
    assert routing.action_dedupe_key(4, "update", {"title": "A"}) == routing.action_dedupe_key(4, "update", {"title": "A"})
    assert routing.action_dedupe_key(4, "update", {"title": "A"}) != routing.action_dedupe_key(4, "update", {"title": "B"})


def main() -> None:
    test_open_reminder_update_never_becomes_due_event()
    test_due_and_followup_events_keep_their_meaning()
    test_completed_status_still_clears_notifications()
    test_dedupe_key_preserves_distinct_queued_updates()
    test_action_key_includes_payload()
    print("OK")


if __name__ == "__main__":
    main()
