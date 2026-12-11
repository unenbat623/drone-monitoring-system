"""Platform profile validation, separate from the Phase 2 engine settings."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from observation.config import IDENTIFIER, Config, ConfigError, read_json_config

from observation.media.settings import MediaSettings
from observation.notifications.settings import NotificationSettings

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
    media: MediaSettings | None = None
    notifications: NotificationSettings | None = None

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
        if raw.keys() - {"platform", "gpio", "core", "drivers", "tilt_limits_milli", "media", "notifications"}:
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
        camera = drivers.get("camera")
        uses_media_camera = camera in ("synthetic-camera", "desktop-file-camera", "usb-camera")
        uses_file_storage = drivers.get("storage") == "file-storage"
        media = MediaSettings.parse(raw["media"]) if "media" in raw else None
        if uses_media_camera or uses_file_storage or media is not None:
            if platform != "native" or not uses_media_camera or not uses_file_storage or media is None:
                raise ConfigError("desktop media requires a media camera, file-storage, and media settings")
            if (camera == "usb-camera") != (media.usb_device_index is not None):
                raise ConfigError("select an explicit USB device index only with usb-camera")
            frames = max(1, (core["recording_ms"] * media.fps + 999) // 1000)
            header = f"YUV4MPEG2 W{media.width} H{media.height} F{media.fps}:1 Ip A1:1 Cmono\n"
            capture_budget = len(header) + frames * (media.width * media.height + 6)
            if capture_budget > min(core["max_recording_bytes"], 64 * 1024 * 1024):
                raise ConfigError("configured media capture exceeds the desktop or core byte limit")
        notifications = NotificationSettings.parse(raw["notifications"]) if "notifications" in raw else None
        if drivers.get("notifier") == "durable-outbox":
            if notifications is None or platform not in ("native", "raspberry-pi"):
                raise ConfigError("durable-outbox requires host notification settings")
            if core["camera_enabled"] and not uses_file_storage:
                raise ConfigError("durable recording notifications require integrity-checked file-storage")
            if choices.get("network") not in ("mock-network", "host-network"):
                raise ConfigError("durable-outbox requires a configured host or mock network")
        elif notifications is not None:
            raise ConfigError("notification settings require the durable-outbox driver")
        return cls(
            platform, core, MappingProxyType(dict(sensors)), MappingProxyType(drivers),
            tuple(tilt) if platform == "native" else None, media, notifications,
        )


def load_platform_config(path):
    return PlatformConfig.parse(read_json_config(path))
