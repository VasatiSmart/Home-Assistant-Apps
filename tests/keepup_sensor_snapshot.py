#!/usr/bin/env python3
"""Regression test that sensor state follows its coordinator snapshot."""

from __future__ import annotations

import importlib.util
import pathlib
import sys
import types
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

ROOT = pathlib.Path(__file__).resolve().parents[1]
INTEGRATION = ROOT / "../Keepup-Reminder-Home-Assistant-Integration/custom_components/keepup_reminder"


def load_sensor_module():
    ha = types.ModuleType("homeassistant")
    components = types.ModuleType("homeassistant.components")
    sensor_component = types.ModuleType("homeassistant.components.sensor")
    sensor_component.SensorEntity = type("SensorEntity", (), {})
    const = types.ModuleType("homeassistant.const")
    const.CONF_URL = "url"
    helpers = types.ModuleType("homeassistant.helpers")
    entity_platform = types.ModuleType("homeassistant.helpers.entity_platform")
    entity_platform.AddEntitiesCallback = object
    coordinator = types.ModuleType("homeassistant.helpers.update_coordinator")
    coordinator.DataUpdateCoordinator = type("DataUpdateCoordinator", (), {})
    coordinator.CoordinatorEntity = type(
        "CoordinatorEntity",
        (),
        {"__init__": lambda self, source: setattr(self, "coordinator", source)},
    )
    coordinator.UpdateFailed = type("UpdateFailed", (Exception,), {})
    core = types.ModuleType("homeassistant.core")
    core.HomeAssistant = object
    config_entries = types.ModuleType("homeassistant.config_entries")
    config_entries.ConfigEntry = object
    aiohttp = types.ModuleType("aiohttp")
    aiohttp.ClientError = type("ClientError", (Exception,), {})

    modules = {
        "homeassistant": ha,
        "homeassistant.components": components,
        "homeassistant.components.sensor": sensor_component,
        "homeassistant.const": const,
        "homeassistant.helpers": helpers,
        "homeassistant.helpers.entity_platform": entity_platform,
        "homeassistant.helpers.update_coordinator": coordinator,
        "homeassistant.core": core,
        "homeassistant.config_entries": config_entries,
        "aiohttp": aiohttp,
    }
    sys.modules.update(modules)

    package_name = "keepup_sensor_test"
    package = types.ModuleType(package_name)
    package.__path__ = [str(INTEGRATION)]
    package.DOMAIN = "keepup_reminder"
    sys.modules[package_name] = package
    helper_module = types.ModuleType(f"{package_name}.helpers")
    helper_module.get_api_session = lambda hass: None
    helper_module.fetch_all_reminders = lambda *args, **kwargs: []
    helper_module.get_entry_url = lambda *args, **kwargs: ""
    helper_module.normalize_api_url = lambda *args, **kwargs: ""
    setattr(
        helper_module,
        "parse_backend_datetime",
        lambda value: datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value,
    )
    fixed = datetime(2027, 1, 1, tzinfo=timezone.utc)
    helper_module.local_period_boundaries = lambda zone: (
        fixed, fixed.replace(hour=0), fixed.replace(hour=23), fixed, fixed
    )
    sys.modules[f"{package_name}.helpers"] = helper_module

    spec = importlib.util.spec_from_file_location(
        f"{package_name}.sensor", INTEGRATION / "sensor.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class SensorSnapshotTest(unittest.TestCase):
    def test_completed_today_counts_history_and_deduplicates_terminal_occurrence(self):
        sensor_module = load_sensor_module()
        completed_at = "2027-01-01T12:30:00Z"
        coordinator = SimpleNamespace(data={
            "reminders": [
                {
                    "id": 1,
                    "title": "Daily task",
                    "completed": False,
                    "completed_at": None,
                    "completions": [{"completed_at": completed_at}],
                },
                {
                    "id": 2,
                    "title": "Final task",
                    "completed": True,
                    "completed_at": completed_at,
                    "completions": [{"completed_at": completed_at}],
                },
            ]
        })
        sensor = sensor_module.KeepUpSystemSensor(
            coordinator, "completed_today", "Completed Today", "mdi:check"
        )
        sensor.hass = SimpleNamespace(config=SimpleNamespace(time_zone="UTC"))

        self.assertEqual(sensor.state, 2)
        details = sensor.extra_state_attributes["completed_today_reminders"]
        self.assertEqual(len(details), 2)
        self.assertEqual({item["id"] for item in details}, {1, 2})

    def test_state_and_attribute_count_change_with_coordinator_data(self):
        sensor_module = load_sensor_module()
        coordinator = SimpleNamespace(data={
            "reminders": [{"id": 1, "title": "A", "completed": False}]
        })
        sensor = sensor_module.KeepUpSystemSensor(
            coordinator, "total_reminders", "Total Reminders", "mdi:list"
        )
        sensor.hass = SimpleNamespace(config=SimpleNamespace(time_zone="UTC"))

        self.assertEqual(sensor.state, 1)
        self.assertEqual(sensor.extra_state_attributes["count"], 1)
        coordinator.data = {
            "reminders": [
                {"id": 1, "title": "A", "completed": False},
                {"id": 2, "title": "B", "completed": False},
            ]
        }
        self.assertEqual(sensor.state, 2)
        self.assertEqual(sensor.extra_state_attributes["count"], 2)

    def test_overdue_sensor_exposes_up_to_blueprint_max_items(self):
        sensor_module = load_sensor_module()
        coordinator = SimpleNamespace(data={
            "reminders": [
                {
                    "id": index,
                    "title": f"Overdue {index}",
                    "completed": False,
                    "due_date": "2026-12-01T00:00:00Z",
                }
                for index in range(60)
            ]
        })
        sensor = sensor_module.KeepUpSystemSensor(
            coordinator, "overdue_reminders", "Overdue Reminders", "mdi:alert"
        )
        sensor.hass = SimpleNamespace(config=SimpleNamespace(time_zone="UTC"))

        details = sensor.extra_state_attributes["overdue_reminders"]
        self.assertEqual(len(details), 50)

    def test_filter_sensor_exposes_stable_entity_id_and_type_for_blueprint_selectors(self):
        sensor_module = load_sensor_module()
        sensor = sensor_module.KeepUpFilterSensor(
            SimpleNamespace(data={"people": [{"id": 17, "name": "Alex"}]}),
            "person",
            {"id": 17, "name": "Alex"},
        )

        self.assertEqual(sensor._attr_name, "KeepUp Person Filter: Alex")
        self.assertEqual(sensor._attr_unique_id, "keepup_filter_person_17")
        self.assertEqual(sensor.device_info["model"], "KeepUp Person Filter")
        self.assertEqual(
            sensor.extra_state_attributes,
            {"keepup_filter_type": "person", "keepup_id": 17, "keepup_name": "Alex"},
        )
        self.assertTrue(sensor.available)
        sensor.coordinator.data = {"people": []}
        self.assertFalse(sensor.available)


if __name__ == "__main__":
    unittest.main()
