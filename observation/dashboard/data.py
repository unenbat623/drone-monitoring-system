"""Redacted snapshots of the existing recording and notification stores."""

from __future__ import annotations

import base64
import sqlite3
from collections import Counter
from dataclasses import dataclass
from time import monotonic, sleep

from observation.config import IDENTIFIER
from observation.media.format import FRAME, HEADER, FORMAT
from observation.media.storage import Inventory, RecordingStore
from observation.notifications.model import Failure
from observation.notifications.outbox import OutboxError, SQLiteOutbox
from observation.notifications.reconcile import Reconciler
from observation.state import State
from platform_adapters.registry import PlatformFactory

from observation.dashboard.history import History
from observation.dashboard.models import (
    ConfigView, DetectionView, DeviceView, ErrorView, NotificationView, PreviewView,
    RecordingView, StatusView, StorageView, VerificationView,
)


def _is_name(value):
    return isinstance(value, str) and bool(IDENTIFIER.fullmatch(value))


def _bool(value):
    return value if type(value) is bool else None


def _time(value):
    return value if type(value) is int and 0 <= value < 2**53 else None


def _preview(stream):
    match = HEADER.fullmatch(stream.readline(128))
    if match is None:
        return None
    width, height, fps = map(int, match.groups())
    if width > 640 or height > 480:
        return None
    out_w, out_h = min(width, 160), min(height, 120)
    ratio = min(out_w / width, out_h / height)
    out_w, out_h = max(1, int(width * ratio)), max(1, int(height * ratio))
    columns = [col * width // out_w for col in range(out_w)]
    rows = [row * height // out_h * width for row in range(out_h)]
    frames = []
    for _ in range(20):
        if stream.read(len(FRAME)) != FRAME:
            break
        data = stream.read(width * height)
        if len(data) != width * height:
            return None
        scaled = bytes(data[row + col] for row in rows for col in columns)
        frames.append(base64.b64encode(scaled).decode("ascii"))
    return PreviewView(width=out_w, height=out_h, fps=min(fps, 30), frames=frames) if frames else None


@dataclass(frozen=True)
class Snapshot:
    status: StatusView
    detections: tuple
    recordings: tuple
    notifications: tuple
    devices: tuple
    degraded: bool


class DashboardData:
    def __init__(self, profile, *, simulation=False, health_provider=None, device_provider=None, history=None):
        self.profile = profile
        self.simulation = simulation
        self.started = monotonic()
        self.health_provider = health_provider
        self.device_provider = device_provider
        self.history = history or (History(profile.media.directory / "dashboard-history.sqlite3") if profile.media else None)
        self.store = RecordingStore(
            profile.media.directory, quota_bytes=profile.core["storage_capacity_bytes"],
            max_records=profile.core["storage_max_records"],
        ) if profile.media else None
        self.outbox = SQLiteOutbox(profile.notifications) if profile.notifications else None
        self.reconciler = Reconciler(self.store, self.outbox) if self.store and self.outbox else None
        self.factory = PlatformFactory(runtime="native" if simulation else None)
        self.inventory = Inventory()
        self.raw_notifications = []
        self.history_rows = []
        self.telemetry = {}
        self.integrity = {}
        self.snapshot = self._project([])

    def config(self):
        settings = self.profile.notifications
        return ConfigView(
            platform=self.profile.platform, simulation=self.simulation,
            sensor_ids=list(self.profile.sensors), recording_duration_ms=self.profile.core["recording_ms"],
            event_queue_capacity=self.profile.core["queue_capacity"],
            storage_quota_bytes=self.profile.core["storage_capacity_bytes"],
            outbox_capacity=settings.capacity if settings else None,
            providers={provider.provider_id: provider.kind for provider in settings.providers} if settings else {},
        )

    def refresh(self):
        errors = []
        if self.store:
            try:
                self.inventory = self.store.catalog()
            except (OSError, ValueError):
                errors.append("RECORDING_CATALOG_UNAVAILABLE")
        if self.outbox and self.outbox.settings.database.exists():
            try:
                self.raw_notifications = self.outbox.records()
            except OutboxError:
                errors.append("OUTBOX_UNAVAILABLE")
        if self.history:
            try:
                self.history_rows, self.telemetry = self.history.read()
            except (OSError, sqlite3.Error, ValueError):
                errors.append("HISTORY_UNAVAILABLE")
        known = {item["recording_id"] for item in self.inventory.records}
        self.integrity = {key: status for key, status in self.integrity.copy().items() if key in known}
        self.snapshot = self._project(errors)

    def _project(self, errors):
        health = self.health_provider() if self.health_provider else self.telemetry.get("health", {})
        raw_devices = (
            self.device_provider() if self.device_provider else
            self.telemetry.get("devices") or self.factory.capabilities(self.profile, health=health)
        )
        devices = []
        for name, entry in raw_devices.get("sensors", {}).items():
            if name in self.profile.sensors:
                devices.append(self._device(name, "sensor", entry))
        for role in ("camera", "storage", "motor", "network", "notifier", "serial", "watchdog"):
            devices.append(self._device(role, role, raw_devices.get(role, {})))
        recordings = tuple(
            RecordingView(
                **item, integrity=self.integrity.get(item["recording_id"], "unchecked"),
                preview_available=item["recording_format"] == FORMAT,
            )
            for item in sorted(self.inventory.records, key=lambda row: (row["saved_at_utc_ms"] or 0, row["recording_id"]), reverse=True)
        )
        recording_by_event = {item.event_id: item for item in recordings}
        detections = {
            item["event_id"]: DetectionView(
                event_id=item["event_id"], sensor_id=item["sensor_id"],
                observed_at_utc_ms=_time(item.get("observed_at_utc_ms")),
                confidence=item["confidence"] if type(item.get("confidence")) in (int, float)
                and 0 <= item["confidence"] <= 1 else None,
            )
            for item in self.history_rows if _is_name(item.get("event_id")) and _is_name(item.get("sensor_id"))
        }
        for item in self.inventory.records:
            event_id = item["event_id"]
            if event_id not in detections:
                detections[event_id] = DetectionView(
                    event_id=event_id, sensor_id=item["sensor_id"],
                    observed_at_utc_ms=item.get("detection", {}).get("observed_at_utc_ms"),
                )
        kinds = self.config().providers
        notifications = []
        for item in self.raw_notifications:
            if not all(_is_name(item.get(key)) for key in ("provider", "notification_id", "event_id", "sensor_id")):
                continue
            event_id, provider = item["event_id"], item["provider"]
            if event_id not in detections:
                detections[event_id] = DetectionView(
                    event_id=event_id, sensor_id=item["sensor_id"], observed_at_utc_ms=item["detected_at_ms"],
                    recording_status=item["recording_status"] if item["recording_status"] in (
                        "saved", "failed", "not_requested", "unverified",
                    ) else "unknown",
                )
            elif item["recording_status"] == "failed" and event_id not in recording_by_event:
                detections[event_id] = detections[event_id].model_copy(update={"recording_status": "failed"})
            if item["state"] not in ("pending", "sending", "delivered", "dead"):
                continue
            notifications.append(NotificationView(
                **{**item, "last_failure": item["last_failure"] if item["last_failure"] in {value.value for value in Failure} else None},
                provider_type=kinds.get(provider, "unknown"), retry_count=max(0, item["attempts"] - 1),
            ))
        for event_id, recording in recording_by_event.items():
            detections[event_id] = detections[event_id].model_copy(update={
                "recording_id": recording.recording_id, "recording_status": "saved",
            })
        ordered = tuple(sorted(detections.values(), key=lambda row: (row.observed_at_utc_ms or 0, row.event_id), reverse=True))
        recent = []
        for entry in health.get("recent_errors", [])[-12:]:
            if _is_name(entry.get("component")) and _is_name(entry.get("error_code")):
                recent.append(ErrorView(
                    timestamp=_time(entry.get("timestamp")), component=entry["component"],
                    error_code=entry["error_code"], severity=entry.get("severity") if entry.get("severity") in ("WARNING", "ERROR") else "INFO",
                ))
        recent.extend(ErrorView(timestamp=None, severity="WARNING", component="dashboard", error_code=code) for code in errors)
        uptime = _time(health.get("uptime_ms"))
        state = health.get("state")
        counts = Counter(item.state for item in notifications)
        status = StatusView(
            simulation=self.simulation, engine_state=state if state in State.__members__ else None,
            uptime_ms=uptime if uptime is not None else int((monotonic() - self.started) * 1000),
            uptime_source="engine" if uptime is not None else "dashboard",
            camera_available=next(item.available for item in devices if item.role == "camera"),
            sensors_online=sum(item.role == "sensor" and item.available is True for item in devices),
            sensors_total=len(self.profile.sensors), detection_count=len(ordered),
            notification_counts={key: counts[key] for key in ("pending", "sending", "delivered", "dead")},
            storage=StorageView(
                used_bytes=self.inventory.occupied_bytes, quota_bytes=self.profile.core["storage_capacity_bytes"],
                free_bytes=self.inventory.free_bytes, records=len(recordings), corrupt_records=self.inventory.corrupt,
            ),
            recent_errors=recent, reconciliation=self.reconciler.snapshot() if self.reconciler else {},
        )
        return Snapshot(status, ordered, recordings, tuple(reversed(notifications)), tuple(devices), bool(errors))

    def _device(self, name, role, entry):
        driver = entry.get("driver")
        status = entry.get("status")
        return DeviceView(
            identifier=name, role=role, driver=driver if _is_name(driver) else None,
            status=status if _is_name(status) else "unknown", available=_bool(entry.get("available")),
            hardware_verification="simulated" if self.simulation else "unverified",
            event_types=[name for name in entry.get("event_types", []) if name == "presence"],
            recording_supported=_bool(entry.get("recording_supported")), connected=_bool(entry.get("connected")),
        )

    def recording(self, recording_id):
        return next((row for row in self.snapshot.recordings if row.recording_id == recording_id), None)

    def verify(self, recording_id, *, preview=False):
        record = self.recording(recording_id)
        if record is None:
            return None
        for attempt in range(8):
            try:
                result = self.store.verified(record.event_id, _preview if preview else None, recording_id=recording_id)
                break
            except BlockingIOError:
                if attempt == 7:
                    raise
                sleep(0.012)
            except FileNotFoundError:
                return None
            except ValueError:
                self.integrity[recording_id] = "corrupt"
                return VerificationView(recording_id=recording_id, integrity="corrupt")
        self.integrity[recording_id] = "verified"
        if preview:
            return result if result else False
        return VerificationView(recording_id=recording_id, integrity="verified", sha256=result["sha256"])
