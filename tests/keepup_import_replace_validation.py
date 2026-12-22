#!/usr/bin/env python3
"""Regression test: invalid replacement backups must not erase existing data."""

from __future__ import annotations

import asyncio
import pathlib
import sys
import unittest
from unittest.mock import AsyncMock

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP_ROOT = ROOT / "keepup_reminder"
sys.path.insert(0, str(APP_ROOT))

from fastapi import HTTPException  # noqa: E402
from app.main import import_database  # noqa: E402


class DeleteQuery:
    def __init__(self, db):
        self.db = db

    def delete(self, **kwargs):
        self.db.deletions += 1
        return 0


class FakeDB:
    def __init__(self):
        self.deletions = 0
        self.commits = 0
        self.rollbacks = 0

    def execute(self, statement):
        self.deletions += 1

    def query(self, model):
        return DeleteQuery(self)

    def flush(self):
        pass

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class ImportReplaceValidationTest(unittest.TestCase):
    def assert_invalid_backup_is_non_destructive(self, backup):
        db = FakeDB()
        request = type("Request", (), {"json": AsyncMock(return_value=backup)})()

        with self.assertRaises(HTTPException) as raised:
            asyncio.run(import_database(request, mode="replace", db=db))

        self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(db.deletions, 0, "invalid backup must not delete existing data")
        self.assertEqual(db.commits, 0)
        self.assertEqual(db.rollbacks, 1)

    def test_version_only_replace_backup_is_rejected_before_deleting_data(self):
        self.assert_invalid_backup_is_non_destructive({"version": "1.0"})

    def test_unsupported_backup_version_is_rejected_before_deleting_data(self):
        backup = {
            "version": "999.0",
            "reminders": [],
            "tags": [],
            "people": [],
            "settings": [],
            "reminder_templates": [],
            "reminder_completions": [],
            "subtasks": [],
        }
        self.assert_invalid_backup_is_non_destructive(backup)

    def test_malformed_reminder_date_is_rejected_before_deleting_data(self):
        backup = {
            "version": "1.0",
            "reminders": [{"id": 1, "title": "Water plants", "due_date": "not-a-date"}],
            "tags": [],
            "people": [],
            "settings": [],
            "reminder_templates": [],
            "reminder_completions": [],
            "subtasks": [],
        }
        self.assert_invalid_backup_is_non_destructive(backup)

    def test_complete_empty_export_remains_a_valid_replace_backup(self):
        db = FakeDB()
        backup = {
            "version": "1.0",
            "reminders": [],
            "tags": [],
            "people": [],
            "settings": [],
            "reminder_templates": [],
            "reminder_completions": [],
            "subtasks": [],
        }
        request = type("Request", (), {"json": AsyncMock(return_value=backup)})()

        result = asyncio.run(import_database(request, mode="replace", db=db))

        self.assertEqual(result["message"], "Import completed")
        self.assertGreater(db.deletions, 0)
        self.assertEqual(db.commits, 1)
        self.assertEqual(db.rollbacks, 0)


if __name__ == "__main__":
    unittest.main()
