"""Platform profile validation, separate from the Phase 2 engine settings."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from observation.config import IDENTIFIER, Config, ConfigError, read_json_config

PLATFORMS = ("native", "raspberry-pi", "arduino", "esp32")
DRIVER_FLAGS = {
    "camera": "camera_enabled", "storage": "storage_enabled", "motor": "motor_enabled",
    "watchdog": "watchdog_enabled", "notifier": "notifications_enabled",
}
ROLES = (*DRIVER_FLAGS, "network", "serial")


def driver_id(value):
    return isinstance(value, str) and IDENTIFIER.fullmatch(value) is not None


@dataclass(frozen=True)
class PlatformConfig:
    platform: str
    core: Config
    sensors: Mapping[str, str]
    drivers: Mapping[str, str]
    tilt_limits: tuple[int, int] | None

    @classmethod
    def desktop(cls, core):
        return cls(
            "native", core, MappingProxyType(dict.fromkeys(core.sensor_thresholds, "mock-event")),
            MappingProxyType({
                **{role: f"mock-{role}" for role, flag in DRIVER_FLAGS.items() if core[flag]},
                "network": "mock-network",
            }),
            (-1000, 1000),
        )

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict):
            raise ConfigError("platform profile must be a JSON object")
        platform = raw.get("platform", "mock")
        if platform == "mock":
            return cls.desktop(Config.parse(raw))
        if platform not in PLATFORMS:
            raise ConfigError("unknown platform profile")
        if raw.keys() - {"platform", "gpio", "core", "drivers", "tilt_limits_milli"}:
            raise ConfigError("platform profile contains an unknown field")
        if raw.get("gpio", {}) != {}:
            raise ConfigError("gpio must be an empty object")
        core = Config.parse(raw.get("core", {}))
        choices = raw.get("drivers")
        if not isinstance(choices, dict) or choices.keys() - {*ROLES, "sensors"}:
            raise ConfigError("drivers must map known adapter roles")
        sensors = choices.get("sensors")
        if not isinstance(sensors, dict) or sensors.keys() != core.sensor_thresholds.keys():
            raise ConfigError("drivers.sensors must match core.sensor_thresholds")
        drivers = {role: driver for role, driver in choices.items() if role != "sensors"}
        if not all(driver_id(driver) for driver in (*sensors.values(), *drivers.values())):
            raise ConfigError("each adapter selection must be a valid driver identifier")
        for role, flag in DRIVER_FLAGS.items():
            if (role in drivers) != core[flag]:
                raise ConfigError(f"drivers.{role} must match core.{flag}")
        tilt = raw.get("tilt_limits_milli", [-1000, 1000])
        if platform != "native" and "tilt_limits_milli" in raw:
            raise ConfigError("physical tilt limits must be left unset until verified")
        if (
            not isinstance(tilt, list) or len(tilt) != 2
            or any(type(limit) is not int or not -(2**31) <= limit < 2**31 for limit in tilt)
            or tilt[0] > tilt[1]
        ):
            raise ConfigError("tilt_limits_milli must contain two ordered signed 32-bit integers")
        return cls(
            platform, core, MappingProxyType(dict(sensors)), MappingProxyType(drivers),
            tuple(tilt) if platform == "native" else None,
        )


def load_platform_config(path):
    return PlatformConfig.parse(read_json_config(path))
