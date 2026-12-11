"""The recording envelope preserves the Phase 2 bytes-based HAL."""

from __future__ import annotations

import re
from dataclasses import dataclass

from observation.config import IDENTIFIER
from observation.engine import MAX_TIMESTAMP
from observation.media.format import FORMAT, VIDEO

HEX_ID = re.compile(r"[0-9a-f]{32}")
CHECKSUM = re.compile(r"[0-9a-f]{64}")


def identifier(value, pattern=IDENTIFIER):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def utc(value):
    return value if type(value) is int and 0 <= value <= MAX_TIMESTAMP else None


@dataclass(frozen=True)
class CaptureInfo:
    event_id: str
    recording_id: str
    sensor_id: str
    camera_id: str
    started_at_utc_ms: int | None
    ended_at_utc_ms: int | None
    recording_format: str = FORMAT


class RecordedBytes(bytes):
    def __new__(cls, data, info):
        result = super().__new__(cls, data)
        result.info = info
        return result


def valid_capture(info):
    return (
        isinstance(info, CaptureInfo)
        and identifier(info.event_id)
        and identifier(info.recording_id, HEX_ID)
        and identifier(info.sensor_id)
        and identifier(info.camera_id)
        and info.recording_format == FORMAT
        and all(stamp is None or utc(stamp) is not None for stamp in (
            info.started_at_utc_ms, info.ended_at_utc_ms,
        ))
        and (info.started_at_utc_ms is None or info.ended_at_utc_ms is None
             or info.started_at_utc_ms <= info.ended_at_utc_ms)
    )


def manifest(info, size, digest, saved_at, *, detection=None, providers=()):
    data = {
        "schema_version": 1, "event_id": info.event_id, "recording_id": info.recording_id,
        "started_at_utc_ms": info.started_at_utc_ms, "ended_at_utc_ms": info.ended_at_utc_ms,
        "saved_at_utc_ms": saved_at, "sensor_id": info.sensor_id, "camera_id": info.camera_id,
        "recording_path": VIDEO, "recording_format": info.recording_format, "file_size": size,
        "capture_status": "complete", "save_status": "saved", "sha256": digest,
    }
    if detection is not None:
        data["detection"] = detection
    if providers:
        data["notification_providers"] = list(providers)
    return data


def valid_manifest(data):
    if not isinstance(data, dict):
        return False
    try:
        info = CaptureInfo(**{name: data[name] for name in CaptureInfo.__dataclass_fields__})
        size = data["file_size"]
        digest = data["sha256"]
        saved_at = data["saved_at_utc_ms"]
        detection = data.get("detection")
        providers = data.get("notification_providers", [])
        return (
            valid_capture(info)
            and (detection is None or (
                isinstance(detection, dict) and detection.keys() == {"observed_at_utc_ms", "monotonic_ms"}
                and (detection["observed_at_utc_ms"] is None or utc(detection["observed_at_utc_ms"]) is not None)
                and utc(detection["monotonic_ms"]) is not None
            ))
            and isinstance(providers, list) and len(providers) <= 8
            and all(identifier(name) for name in providers)
            and providers == sorted(set(providers))
            and (not providers or detection is not None)
            and type(size) is int and size > 0
            and identifier(digest, CHECKSUM)
            and (saved_at is None or utc(saved_at) is not None)
            and type(data["schema_version"]) is int
            and data == manifest(info, size, digest, saved_at, detection=detection, providers=providers)
        )
    except (KeyError, TypeError):
        return False
