"""Strict validation for runtime settings. No hardware is selected implicitly."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,32}")


class ConfigError(ValueError):
    pass


# Default, minimum, maximum. Timing values are milliseconds.
LIMITS = {
    "queue_capacity": (16, 1, 1024),
    "dedup_capacity": (64, 1, 4096),
    "dedup_ms": (10000, 0, 3600000),
    "debounce_ms": (50, 0, 60000),
    "sensor_cooldown_ms": (250, 0, 3600000),
    "sensor_probe_ms": (1000, 1, 60000),
    "observation_ms": (0, 0, 60000),
    "recording_ms": (1000, 1, 3600000),
    "operation_timeout_ms": (1000, 1, 60000),
    "retry_limit": (2, 0, 8),
    "retry_backoff_ms": (100, 1, 60000),
    "notification_cooldown_ms": (1000, 0, 3600000),
    "storage_capacity_bytes": (4096, 1, 2**31 - 1),
    "max_recording_bytes": (4096, 1, 2**31 - 1),
    "storage_max_records": (128, 1, 4096),
    "motor_min_milli": (-1000, -(2**31), 2**31 - 1),
    "motor_max_milli": (1000, -(2**31), 2**31 - 1),
    "simulation_sessions": (2, 1, 100),
    "simulation_tick_ms": (10, 1, 1000),
    "simulation_max_ticks": (100000, 1, 1000000),
}
FLAGS = {
    "camera_enabled": True,
    "storage_enabled": True,
    "motor_enabled": False,
    "watchdog_enabled": True,
    "notifications_enabled": False,
    "simulation_online": False,
}


@dataclass(frozen=True)
class Config:
    platform: str
    sensor_thresholds: Mapping[str, int | None]
    values: Mapping[str, int | bool] = field(repr=False)

    def __getitem__(self, key):
        return self.values[key]

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict):
            raise ConfigError("configuration must be a JSON object")
        if raw.keys() - (LIMITS.keys() | FLAGS.keys() | {"platform", "gpio", "sensor_thresholds"}):
            raise ConfigError("configuration contains an unknown field")
        if raw.get("platform", "mock") != "mock":
            raise ConfigError("platform must be mock until hardware adapters are verified")
        if raw.get("gpio", {}) != {}:
            raise ConfigError("gpio must be an empty object")
        values = {}
        for key, (default, minimum, maximum) in LIMITS.items():
            value = raw.get(key, default)
            if type(value) is not int or not minimum <= value <= maximum:
                raise ConfigError(f"{key} must be an integer from {minimum} to {maximum}")
            values[key] = value
        if "max_recording_bytes" not in raw:
            values["max_recording_bytes"] = values["storage_capacity_bytes"]
        if values["max_recording_bytes"] > values["storage_capacity_bytes"]:
            raise ConfigError("max_recording_bytes must fit within storage_capacity_bytes")
        if values["motor_min_milli"] > values["motor_max_milli"]:
            raise ConfigError("motor_min_milli must not exceed motor_max_milli")
        for key, default in FLAGS.items():
            value = raw.get(key, default)
            if type(value) is not bool:
                raise ConfigError(f"{key} must be a boolean")
            values[key] = value
        if values["camera_enabled"] != values["storage_enabled"]:
            raise ConfigError("camera and storage must be enabled or disabled together")
        thresholds = raw.get("sensor_thresholds", {"mock-sensor": None})
        if not isinstance(thresholds, dict) or not 1 <= len(thresholds) <= 16:
            raise ConfigError("sensor_thresholds must configure 1 to 16 sensors")
        for sensor, threshold in thresholds.items():
            if not isinstance(sensor, str) or not IDENTIFIER.fullmatch(sensor):
                raise ConfigError("sensor_thresholds contains an invalid sensor identifier")
            if threshold is not None and (
                type(threshold) is not int or not -(2**31) <= threshold < 2**31
            ):
                raise ConfigError("sensor thresholds must be null or signed 32-bit integers")
        return cls("mock", MappingProxyType(dict(thresholds)), MappingProxyType(values))


def unique_json_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ConfigError("configuration contains a duplicate field")
        result[key] = value
    return result


def read_json_config(path):
    try:
        with Path(path).open(encoding="utf-8") as source:
            data = source.read(65537)
        if len(data) > 65536:
            raise ConfigError("configuration exceeds 65536 characters")
        return json.loads(data, object_pairs_hook=unique_json_fields)
    except (OSError, ValueError, RecursionError) as error:
        if isinstance(error, ConfigError):
            raise
        raise ConfigError("configuration could not be read as JSON") from None


def load_config(path):
    return Config.parse(read_json_config(path))
