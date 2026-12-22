"""Real-process checks for fresh SQLite storage and collection-time isolation."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "keepup_reminder" / "app"


def _copy_app(destination: Path) -> Path:
    app = destination / "app"
    shutil.copytree(APP, app, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    assert not (destination / "data").exists()
    return app


def _subprocess_environment() -> dict[str, str]:
    env = os.environ.copy()
    for name in ("PYTHONPATH", "PYTHONHOME", "KEEPUP_DATA_DIR"):
        env.pop(name, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _import_models(app: Path, data_directory: str | None = None) -> Path:
    env = _subprocess_environment()
    if data_directory is not None:
        env["KEEPUP_DATA_DIR"] = data_directory
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            "import json, pathlib, sys; "
            "sys.path.insert(0, sys.argv[1]); "
            "from app import models; "
            "print(json.dumps({'database': str(pathlib.Path(models.engine.url.database).resolve())})); "
            "models.engine.dispose()",
            str(app.parent),
        ],
        cwd=app.parent,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return Path(json.loads(result.stdout)["database"])


def _assert_initialized_database(database: Path) -> None:
    assert database.is_file()
    with sqlite3.connect(database) as connection:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        indexes = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
        }
    assert {"reminders", "people", "queued_events", "reminder_templates"} <= tables
    assert "idx_people_score" in indexes


def test_default_fresh_import_creates_missing_data_directory(tmp_path):
    app = _copy_app(tmp_path / "native")

    database = _import_models(app)

    assert database == app.parent / "data" / "reminders.db"
    _assert_initialized_database(database)


def test_empty_data_directory_option_uses_default(tmp_path):
    app = _copy_app(tmp_path / "native")

    database = _import_models(app, "")

    assert database == app.parent / "data" / "reminders.db"
    _assert_initialized_database(database)


@pytest.mark.parametrize("relative", [False, True], ids=["absolute", "relative"])
def test_explicit_nonexistent_data_directory_is_created_and_used(tmp_path, relative):
    app = _copy_app(tmp_path / "native")
    configured = Path("custom storage") / "nested" if relative else tmp_path / "custom storage" / "nested"
    expected = app.parent / configured if relative else configured
    assert not expected.exists()

    database = _import_models(app, str(configured))

    assert database == expected / "reminders.db"
    assert not (app.parent / "data").exists()
    _assert_initialized_database(database)


@pytest.mark.parametrize("configured", [False, True], ids=["unset", "developer-configured"])
def test_collection_imports_use_disposable_storage_before_fixtures(tmp_path, configured):
    suite = tmp_path / "collection-suite"
    app = _copy_app(suite / "keepup_reminder")
    tests = suite / "tests"
    tests.mkdir()
    shutil.copy2(ROOT / "pytest.ini", suite / "pytest.ini")
    shutil.copy2(ROOT / "tests" / "conftest.py", tests / "conftest.py")
    (tests / "keepup_collection_probe.py").write_text(
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "root = Path(__file__).resolve().parents[1]\n"
        "sys.path.insert(0, str(root / 'keepup_reminder'))\n"
        "from app import models\n"
        "Path(os.environ['KEEPUP_BOOTSTRAP_PROBE']).write_text(json.dumps({\n"
        "    'database': str(Path(models.engine.url.database).resolve()),\n"
        "    'configured': os.environ.get('KEEPUP_DATA_DIR'),\n"
        "}))\n"
        "models.engine.dispose()\n"
        "def test_fixtures_must_not_run_during_this_probe():\n"
        "    raise AssertionError('collection-only probe executed a test')\n"
    )
    scratch = tmp_path / "collection scratch"
    scratch.mkdir()
    developer_data = tmp_path / "developer-configured-data"
    report_file = tmp_path / "collection-report.json"
    env = _subprocess_environment()
    env.update(TMPDIR=str(scratch), KEEPUP_BOOTSTRAP_PROBE=str(report_file))
    if configured:
        env["KEEPUP_DATA_DIR"] = str(developer_data)

    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "--collect-only",
            "-q",
            "tests/keepup_collection_probe.py",
        ],
        cwd=suite,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 test collected" in result.stdout
    report = json.loads(report_file.read_text())
    database = Path(report["database"])
    assert database.parent.is_relative_to(scratch)
    assert database.parent != scratch
    assert Path(report["configured"]) == database.parent
    assert not developer_data.exists()
    assert not (app.parent / "data").exists()
    _assert_initialized_database(database)
