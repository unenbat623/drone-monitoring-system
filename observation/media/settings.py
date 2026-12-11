"""Validated options for explicitly selected Phase 4 desktop drivers."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from observation.config import ConfigError, IDENTIFIER


@dataclass(frozen=True)
class MediaSettings:
    directory: Path
    width: int = 64
    height: int = 48
    fps: int = 10
    camera_id: str = "desktop-camera"
    usb_device_index: int | None = None
    min_free_bytes: int = 0
    retention_ms: int = 0
    evict_oldest: bool = False

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict) or raw.keys() - cls.__dataclass_fields__.keys():
            raise ConfigError("media must contain known recording settings")
        directory = raw.get("directory")
        if not isinstance(directory, str) or not directory.strip() or "\0" in directory or len(directory) > 4096:
            raise ConfigError("media.directory must be a nonempty filesystem path")
        settings = {}
        for key, default, upper in (
            ("width", 64, 640), ("height", 48, 480), ("fps", 10, 30),
            ("min_free_bytes", 0, 2**50), ("retention_ms", 0, 366 * 86400000),
        ):
            value = raw.get(key, default)
            minimum = 1 if key in ("width", "height", "fps") else 0
            if type(value) is not int or not minimum <= value <= upper:
                raise ConfigError(f"media.{key} must be an integer from {minimum} to {upper}")
            settings[key] = value
        camera_id = raw.get("camera_id", "desktop-camera")
        if not isinstance(camera_id, str) or IDENTIFIER.fullmatch(camera_id) is None:
            raise ConfigError("media.camera_id must be a valid identifier")
        device = raw.get("usb_device_index")
        if device is not None and (type(device) is not int or not 0 <= device <= 255):
            raise ConfigError("media.usb_device_index must be an integer from 0 to 255")
        evict = raw.get("evict_oldest", False)
        if type(evict) is not bool:
            raise ConfigError("media.evict_oldest must be a boolean")
        return cls(Path(directory), **settings, camera_id=camera_id, usb_device_index=device, evict_oldest=evict)
