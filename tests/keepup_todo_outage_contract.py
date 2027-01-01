#!/usr/bin/env python3
"""Regression checks for distinguishable Home Assistant To-do outages."""

from __future__ import annotations

import ast
import asyncio
import importlib
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
TODO_PATH = ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder" / "todo.py"
TODO_TREE = ast.parse(TODO_PATH.read_text())


def find_function(tree: ast.AST, name: str) -> ast.AsyncFunctionDef:
    return next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == name
    )


class TodoOutageContractTest(unittest.TestCase):
    def test_asyncio_is_imported_for_timeout_exception_handlers(self):
        imported = any(
            isinstance(node, ast.Import) and any(alias.name == "asyncio" for alias in node.names)
            for node in TODO_TREE.body
        )
        self.assertTrue(imported)

    def test_recent_reminder_update_propagates_http_and_transport_failures(self):
        update = next(
            node for node in ast.walk(TODO_TREE)
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "async_update_todo_item"
            and node.lineno > 600
        )
        raises = [node for node in ast.walk(update) if isinstance(node, ast.Raise)]
        self.assertGreaterEqual(len(raises), 2)
        self.assertTrue(any(isinstance(node.exc, ast.Call) for node in raises))

    def test_coordinator_fetch_propagates_backend_outage(self):
        fetch = find_function(TODO_TREE, "fetch_tags_people_and_reminders")
        self.assertTrue(any(isinstance(node, ast.Raise) for node in ast.walk(fetch)))

    def test_filtered_reminder_fetch_requests_error_propagation(self):
        fetch = find_function(TODO_TREE, "fetch_tags_people_and_reminders")
        calls = [node for node in ast.walk(fetch) if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "fetch_all_reminders"]
        self.assertTrue(calls)
        self.assertTrue(all(any(keyword.arg == "raise_on_error" and isinstance(keyword.value, ast.Constant) and keyword.value.value is True for keyword in call.keywords) for call in calls))

    def test_every_writable_todo_list_propagates_failed_writes(self):
        classes = {
            node.name: node for node in TODO_TREE.body
            if isinstance(node, ast.ClassDef)
        }
        writable = [
            name for name in classes
            if name.endswith("TodoListEntity")
            or name.endswith("RandomRemindersTodoList")
        ]
        actions = ("async_create_todo_item", "async_update_todo_item", "async_delete_todo_items")
        for class_name in writable:
            for action in actions:
                with self.subTest(entity=class_name, action=action):
                    method = next(
                        (node for node in classes[class_name].body
                         if isinstance(node, ast.AsyncFunctionDef) and node.name == action),
                        None,
                    )
                    self.assertIsNotNone(method, f"{class_name} missing {action}")
                    self.assertTrue(
                        any(isinstance(node, ast.Raise) for node in ast.walk(method))
                        or any(
                            isinstance(node, ast.Call)
                            and isinstance(node.func, ast.Name)
                            and node.func.id == "_require_todo_status"
                            for node in ast.walk(method)
                        ),
                        f"{class_name}.{action} logs failed HTTP responses instead of raising",
                    )

    def test_writable_todo_crud_methods_share_one_request_context(self):
        classes = {
            node.name: node for node in TODO_TREE.body
            if isinstance(node, ast.ClassDef)
        }
        writable = [
            name for name in classes
            if name.endswith("TodoListEntity")
            or name.endswith("RandomRemindersTodoList")
        ]
        actions = ("async_create_todo_item", "async_update_todo_item", "async_delete_todo_items")
        for class_name in writable:
            for action in actions:
                with self.subTest(entity=class_name, action=action):
                    method = next(
                        node for node in classes[class_name].body
                        if isinstance(node, ast.AsyncFunctionDef) and node.name == action
                    )
                    self.assertTrue(
                        any(
                            isinstance(node, ast.Call)
                            and isinstance(node.func, ast.Name)
                            and node.func.id == "_todo_write_request"
                            for node in ast.walk(method)
                        ),
                        f"{class_name}.{action} duplicates HTTP request context handling",
                    )

    def test_failed_list_refreshes_preserve_last_successful_snapshot(self):
        for class_name in ("RecentRemindersTodoList", "UpcomingRemindersTodoList", "RandomRemindersTodoList"):
            cls = next(node for node in TODO_TREE.body if isinstance(node, ast.ClassDef) and node.name == class_name)
            method_name = "async_update" if class_name != "RandomRemindersTodoList" else "update_random"
            method = next(node for node in cls.body if isinstance(node, ast.AsyncFunctionDef) and node.name == method_name)
            clears = [
                node for node in ast.walk(method)
                if isinstance(node, ast.Assign)
                and isinstance(node.value, ast.List)
                and not node.value.elts
            ]
            self.assertFalse(clears, f"{class_name}.{method_name} discards cached reminders on fetch failure")


class _Response503:
    status = 503

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def text(self):
        return "simulated outage"


class _Session503:
    def get(self, *args, **kwargs):
        return _Response503()

    def post(self, *args, **kwargs):
        return _Response503()

    def put(self, *args, **kwargs):
        return _Response503()

    def delete(self, *args, **kwargs):
        return _Response503()


class TodoOutageRuntimeTest(unittest.IsolatedAsyncioTestCase):
    async def test_shared_write_request_passes_json_headers_and_expected_status(self):
        todo = importlib.import_module("custom_components.keepup_reminder.todo")

        class _Response:
            status = 201

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def text(self):
                return "unexpected response"

        class _Session:
            def __init__(self):
                self.calls = []

            def post(self, url, **kwargs):
                self.calls.append(("post", url, kwargs))
                return _Response()

        session = _Session()
        payload = {"title": "Test"}
        result = await todo._todo_write_request(
            session, "post", "http://backend/reminders", 201, json_payload=payload
        )

        self.assertEqual(result, (201, None))
        self.assertEqual(
            session.calls,
            [("post", "http://backend/reminders", {
                "json": payload,
                "headers": {"Content-Type": "application/json"},
            })],
        )

    async def test_shared_write_request_returns_error_body_for_unexpected_status(self):
        todo = importlib.import_module("custom_components.keepup_reminder.todo")

        class _Response:
            status = 503

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def text(self):
                return "simulated outage"

        class _Session:
            def delete(self, url):
                return _Response()

        result = await todo._todo_write_request(
            _Session(), "delete", "http://backend/reminders/7", 204
        )
        self.assertEqual(result, (503, "simulated outage"))

    async def test_writable_lists_keep_crud_requests_and_refresh_paths(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        todo = importlib.import_module("custom_components.keepup_reminder.todo")

        class _Response:
            def __init__(self, status, payload=None):
                self.status = status
                self.payload = payload

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def text(self):
                return ""

            async def json(self):
                return self.payload

        class _Session:
            def __init__(self):
                self.calls = []

            def get(self, url, **kwargs):
                self.calls.append(("get", url, kwargs))
                return _Response(200, [])

            def post(self, url, **kwargs):
                self.calls.append(("post", url, kwargs))
                return _Response(201)

            def put(self, url, **kwargs):
                self.calls.append(("put", url, kwargs))
                return _Response(200)

            def delete(self, url, **kwargs):
                self.calls.append(("delete", url, kwargs))
                return _Response(204)

        classes = (
            "TagTodoListEntity",
            "PersonTodoListEntity",
            "RecentRemindersTodoList",
            "UpcomingRemindersTodoList",
            "RandomRemindersTodoList",
            "PersonRandomRemindersTodoList",
            "TagRandomRemindersTodoList",
        )
        for class_name in classes:
            with self.subTest(entity=class_name):
                entity = object.__new__(getattr(todo, class_name))
                entity.hass = object()
                entity._reminders_url = "http://backend/reminders"
                entity._attr_name = class_name
                entity._reminders = []
                entity._tag = {"id": 23, "name": "Work"}
                entity._person = {"id": 17, "name": "Alex"}
                entity.coordinator = SimpleNamespace(
                    data={"tag_reminders": {23: []}, "person_reminders": {17: []}},
                    async_request_refresh=AsyncMock(),
                )
                session = _Session()
                item = todo.TodoItem(summary="created")
                updated = todo.TodoItem(summary="updated", uid="7")
                fetch = AsyncMock(return_value=[])

                with patch.object(todo, "async_get_clientsession", return_value=session):
                    with patch.object(todo, "fetch_all_reminders", new=fetch):
                        await entity.async_create_todo_item(item)
                        await entity.async_update_todo_item(updated)
                        await entity.async_delete_todo_items(["7", "8"])

                writes = [call for call in session.calls if call[0] != "get"]
                self.assertEqual(
                    [(method, url) for method, url, _ in writes],
                    [
                        ("post", "http://backend/reminders"),
                        ("put", "http://backend/reminders/7"),
                        ("delete", "http://backend/reminders/7"),
                        ("delete", "http://backend/reminders/8"),
                    ],
                )
                for method, _, kwargs in writes[:2]:
                    self.assertEqual(kwargs["headers"], {"Content-Type": "application/json"})
                    self.assertEqual(kwargs["json"]["title"], "created" if method == "post" else "updated")

                if class_name.startswith("Tag"):
                    self.assertIn(23, writes[0][2]["json"]["tag_ids"])
                elif class_name.startswith("Person"):
                    self.assertIn(17, writes[0][2]["json"]["person_ids"])

                if class_name in {"TagTodoListEntity", "PersonTodoListEntity"}:
                    self.assertEqual(entity.coordinator.async_request_refresh.await_count, 3)
                elif class_name in {"RecentRemindersTodoList", "UpcomingRemindersTodoList", "RandomRemindersTodoList"}:
                    self.assertEqual(sum(call[0] == "get" for call in session.calls), 3)
                else:
                    self.assertEqual(fetch.await_count, 3)

    async def test_person_and_tag_todo_entities_expose_filter_identity(self):
        todo = importlib.import_module("custom_components.keepup_reminder.todo")
        person = object.__new__(todo.PersonTodoListEntity)
        person._person = {"id": 17, "name": "Alex"}
        tag = object.__new__(todo.TagTodoListEntity)
        tag._tag = {"id": 23, "name": "Work"}
        random_person = object.__new__(todo.PersonRandomRemindersTodoList)
        random_person._person = {"id": 17, "name": "Alex"}
        random_tag = object.__new__(todo.TagRandomRemindersTodoList)
        random_tag._tag = {"id": 23, "name": "Work"}

        expected = {
            "person": {"keepup_filter_type": "person", "keepup_id": 17, "keepup_name": "Alex"},
            "tag": {"keepup_filter_type": "tag", "keepup_id": 23, "keepup_name": "Work"},
        }
        for entity, kind in ((person, "person"), (random_person, "person"), (tag, "tag"), (random_tag, "tag")):
            with self.subTest(entity=type(entity).__name__):
                self.assertEqual(entity.extra_state_attributes, expected[kind])

    async def test_recent_create_503_is_reported_to_home_assistant(self):
        todo = importlib.import_module("custom_components.keepup_reminder.todo")
        entity = object.__new__(todo.RecentRemindersTodoList)
        entity.hass = object()
        entity._reminders_url = "http://backend/reminders"
        entity._attr_name = "Recent Reminders"
        item = todo.TodoItem(summary="new reminder")

        with patch.object(todo, "async_get_clientsession", return_value=_Session503()):
            with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
                await entity.async_create_todo_item(item)

    async def test_all_writable_lists_surface_http_503_for_create_update_delete(self):
        from unittest.mock import AsyncMock

        todo = importlib.import_module("custom_components.keepup_reminder.todo")
        list_names = (
            "TagTodoListEntity",
            "PersonTodoListEntity",
            "RecentRemindersTodoList",
            "UpcomingRemindersTodoList",
            "RandomRemindersTodoList",
            "PersonRandomRemindersTodoList",
            "TagRandomRemindersTodoList",
        )

        for class_name in list_names:
            for action in (
                "async_create_todo_item",
                "async_update_todo_item",
                "async_delete_todo_items",
            ):
                with self.subTest(entity=class_name, action=action):
                    entity = object.__new__(getattr(todo, class_name))
                    entity.hass = object()
                    entity._reminders_url = "http://backend/reminders"
                    entity._attr_name = class_name
                    entity._reminders = []
                    entity._tag = {"id": 1, "name": "Work"}
                    entity._person = {"id": 1, "name": "Stephen"}
                    entity.coordinator = type("Coordinator", (), {
                        "data": {
                            "tag_reminders": {1: []},
                            "person_reminders": {1: []},
                        },
                        "async_request_refresh": AsyncMock(),
                    })()
                    item = todo.TodoItem(summary="outage", uid="1")

                    with patch.object(todo, "async_get_clientsession", return_value=_Session503()):
                        with patch.object(todo, "fetch_all_reminders", new=AsyncMock(return_value=[])):
                            with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
                                if action == "async_create_todo_item":
                                    await getattr(entity, action)(item)
                                elif action == "async_update_todo_item":
                                    await getattr(entity, action)(item)
                                else:
                                    await getattr(entity, action)(["1"])

    async def test_recent_and_upcoming_refresh_503_preserves_successful_snapshot(self):

        todo = importlib.import_module("custom_components.keepup_reminder.todo")

        class _Response:
            def __init__(self, status, payload=None):
                self.status = status
                self.payload = payload

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def json(self):
                return self.payload

            async def text(self):
                return "simulated outage"

        class _SequenceSession:
            def __init__(self):
                self.responses = [_Response(200, [{"id": "last-good"}]), _Response(503)]

            def get(self, *args, **kwargs):
                return self.responses.pop(0)

        for class_name in ("RecentRemindersTodoList", "UpcomingRemindersTodoList"):
            with self.subTest(entity=class_name):
                entity = object.__new__(getattr(todo, class_name))
                entity.hass = object()
                entity._reminders_url = "http://backend/reminders"
                entity._reminders = []
                session = _SequenceSession()
                with patch.object(todo, "async_get_clientsession", return_value=session):
                    await entity.async_update()
                    snapshot = entity._reminders
                    with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
                        await entity.async_update()
                self.assertIs(entity._reminders, snapshot)
                self.assertEqual([row["id"] for row in entity._reminders], ["last-good"])

    async def test_person_and_tag_random_refresh_failure_preserves_successful_snapshot(self):
        from unittest.mock import AsyncMock

        todo = importlib.import_module("custom_components.keepup_reminder.todo")
        for class_name in ("PersonRandomRemindersTodoList", "TagRandomRemindersTodoList"):
            with self.subTest(entity=class_name):
                entity = object.__new__(getattr(todo, class_name))
                entity.hass = object()
                entity._reminders_url = "http://backend/reminders"
                entity._reminders = [{"id": "last-good"}]
                entity._person = {"id": 1, "name": "Stephen"}
                entity._tag = {"id": 1, "name": "Work"}
                snapshot = entity._reminders
                with patch.object(
                    todo,
                    "fetch_all_reminders",
                    new=AsyncMock(side_effect=todo.aiohttp.ClientError("simulated outage")),
                ):
                    with self.assertRaisesRegex(RuntimeError, "Failed to fetch"):
                        await entity.update_random()
                self.assertIs(entity._reminders, snapshot)

    async def test_random_refresh_503_preserves_successful_snapshot(self):

        todo = importlib.import_module("custom_components.keepup_reminder.todo")

        class _Response:
            status = 200
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False
            async def json(self): return [{"id": "last-good"}]
            async def text(self): return "simulated outage"

        class _Session:
            def __init__(self): self.fail = False
            def get(self, *args, **kwargs):
                if self.fail: return _Response503()
                return _Response()

        entity = object.__new__(todo.RandomRemindersTodoList)
        entity.hass = object()
        entity._reminders_url = "http://backend/reminders"
        entity._reminders = []
        session = _Session()
        with patch.object(todo, "async_get_clientsession", return_value=session):
            await entity.update_random()
            snapshot = entity._reminders
            session.fail = True
            with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
                await entity.update_random()
        self.assertIs(entity._reminders, snapshot)
        self.assertEqual([row["id"] for row in entity._reminders], ["last-good"])


if __name__ == "__main__":
    unittest.main()
