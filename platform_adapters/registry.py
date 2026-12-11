"""Driver discovery, capability reporting and fail-closed construction."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from observation.engine import Engine
from observation.hal import Status
from observation.media.camera import OpenCVFrames, RecordingCamera, SyntheticFrames
from observation.media.storage import FileStorage, RecordingStore
from observation.mock import MockCamera, MockStorage, MockWatchdog
from observation.notifications.outbox import SQLiteOutbox
from observation.notifications.reconcile import Reconciler
from observation.notifications.service import DurableNotifier, HostLink
from platform_adapters.configuration import ROLES, PlatformConfig
from platform_adapters.desktop import DesktopNotifier, DesktopSensor, MockLink, MockPanTilt
from platform_adapters.motion import LimitedPanTilt
from platform_adapters.raspberry_pi import detect_runtime


DRIVER_METHODS = {
    "sensor": ("poll",),
    "camera": ("start", "stop"),
    "motor": ("move", "emergency_stop", "reset"),
    "storage": ("save",),
    "network": ("status",),
    "serial": ("read", "write"),
    "notifier": ("send",),
    "watchdog": ("feed",),
}


class AdapterError(RuntimeError):
    pass


class UnsupportedAdapter(AdapterError):
    pass


class PlatformMismatch(AdapterError):
    pass


class InitializationError(AdapterError):
    pass


@dataclass(frozen=True)
class DriverSpec:
    role: str
    name: str
    platforms: tuple[str, ...]
    build: Callable[[BuildContext], object] | None = None
    event_types: tuple[str, ...] = ()
    recording: bool = False
    network_required: bool = False


@dataclass(frozen=True)
class BuildContext:
    profile: PlatformConfig
    sensor_id: str | None = None
    network: object | None = None

    @property
    def core(self):
        return self.profile.core


class DriverRegistry:
    def __init__(self, specs=()):
        self._specs = {}
        for spec in specs:
            self.register(spec)

    def register(self, spec):
        if spec.role not in DRIVER_METHODS:
            raise ValueError("unknown driver role")
        key = (spec.role, spec.name)
        if key in self._specs:
            raise ValueError("duplicate driver registration")
        self._specs[key] = spec

    def discover(self, platform=None):
        return tuple(
            spec for spec in self._specs.values() if platform is None or platform in spec.platforms
        )

    def get(self, role, name):
        return self._specs.get((role, name))


def _mock_motor(context):
    core = context.core
    tilt = context.profile.tilt_limits
    return LimitedPanTilt(
        MockPanTilt(), (core["motor_min_milli"], core["motor_max_milli"]), tilt,
        pan_only_tilt=max(tilt[0], min(0, tilt[1])),
    )


def _recording_camera(context, *, disk_spool=False, usb=False):
    media = context.profile.media
    source = (
        OpenCVFrames(media.usb_device_index, media.width, media.height)
        if usb else SyntheticFrames(media.width, media.height)
    )
    return RecordingCamera(
        source, media.camera_id, width=media.width, height=media.height, fps=media.fps,
        duration_ms=context.core["recording_ms"], max_bytes=context.core["max_recording_bytes"],
        disk_spool=disk_spool,
    )


def _file_storage(context):
    media = context.profile.media
    notifications = context.profile.notifications
    provider_ids = tuple(provider.provider_id for provider in notifications.providers) if notifications else ()
    return FileStorage(RecordingStore(
        media.directory, quota_bytes=context.core["storage_capacity_bytes"],
        max_records=context.core["storage_max_records"], min_free_bytes=media.min_free_bytes,
        retention_ms=media.retention_ms, evict_oldest=media.evict_oldest,
        notification_providers=provider_ids,
    ))


def _durable_notifier(context):
    settings = context.profile.notifications
    outbox = SQLiteOutbox(settings)
    handoff = Reconciler(_file_storage(context).store, outbox).handoff if context.profile.media else None
    return DurableNotifier(outbox, settings, recording_handoff=handoff)


def default_registry():
    desktop = ("native",)
    embedded = ("arduino", "esp32")
    pi = ("raspberry-pi",)
    physical = (*embedded, *pi)
    hosts = (*desktop, *pi)
    return DriverRegistry((
        DriverSpec("sensor", "mock-event", hosts,
                   lambda ctx: DesktopSensor(ctx.sensor_id, ctx.core["queue_capacity"]), ("presence",)),
        DriverSpec("camera", "mock-camera", desktop, lambda ctx: MockCamera(), recording=True),
        DriverSpec("camera", "synthetic-camera", desktop, _recording_camera, recording=True),
        DriverSpec("camera", "desktop-file-camera", desktop,
                   lambda ctx: _recording_camera(ctx, disk_spool=True), recording=True),
        DriverSpec("camera", "usb-camera", desktop,
                   lambda ctx: _recording_camera(ctx, disk_spool=True, usb=True), recording=True),
        DriverSpec("storage", "file-storage", desktop, _file_storage),
        DriverSpec("motor", "mock-motor", desktop, _mock_motor),
        DriverSpec("storage", "mock-storage", desktop,
                   lambda ctx: MockStorage(ctx.core["storage_capacity_bytes"], ctx.core["storage_max_records"])),
        DriverSpec("network", "mock-network", hosts, lambda ctx: MockLink(ctx.core["simulation_online"])),
        DriverSpec("network", "host-network", hosts, lambda ctx: HostLink()),
        DriverSpec("notifier", "durable-outbox", hosts,
                   _durable_notifier,
                   network_required=True),
        DriverSpec("notifier", "mock-notifier", desktop,
                   lambda ctx: DesktopNotifier(ctx.network), network_required=True),
        DriverSpec("watchdog", "mock-watchdog", desktop, lambda ctx: MockWatchdog()),
        DriverSpec("sensor", "digital-input", physical),
        DriverSpec("sensor", "serial-events", physical),
        DriverSpec("sensor", "structured-events", physical),
        DriverSpec("camera", "platform-camera", physical),
        DriverSpec("motor", "pan-tilt", physical),
        DriverSpec("storage", "sd-card", physical),
        DriverSpec("storage", "local-filesystem", pi),
        DriverSpec("network", "wifi", physical),
        DriverSpec("network", "ethernet", physical),
        DriverSpec("serial", "serial-port", physical),
        DriverSpec("notifier", "platform-notifier", physical),
        DriverSpec("watchdog", "platform-watchdog", physical),
    ))


@dataclass
class PlatformAdapters:
    profile: PlatformConfig
    sensors: dict
    drivers: dict

    def engine(self, *, clock=None, on_detection=None):
        return Engine(
            self.profile.core, self.sensors, clock=clock, on_detection=on_detection,
            **{role: self.drivers.get(role) for role in ("camera", "storage", "motor", "notifier", "watchdog")},
        )


class PlatformFactory:
    def __init__(self, registry=None, *, runtime=None):
        self.registry = registry if registry is not None else default_registry()
        self.runtime = detect_runtime() if runtime is None else runtime

    def _describe(self, role, name, platform):
        spec = self.registry.get(role, name) if name is not None else None
        if name is None:
            state = "disabled"
        elif spec is None:
            state = "unknown_driver"
        elif platform not in spec.platforms:
            state = "incompatible_driver"
        elif spec.build is None:
            state = "unverified_hardware"
        else:
            state = "registered"
        return spec, {"driver": name, "status": state, "available": None if state == "registered" else False}

    def capabilities(self, profile, *, adapters=None, health=None):
        if adapters is not None and adapters.profile != profile:
            raise ValueError("adapter bundle does not match capability profile")
        core = profile.core
        detected = (health or {}).get("adapters", {})
        compatible = self.runtime == profile.platform and profile.platform in ("native", "raspberry-pi")
        sensors = {}
        for name, driver in profile.sensors.items():
            spec, entry = self._describe("sensor", driver, profile.platform)
            sensors[name] = {
                **entry,
                "event_types": list(spec.event_types) if entry["status"] == "registered" else [],
            }
            if entry["status"] == "registered":
                sensors[name]["available"] = detected.get("sensors", {}).get(name) if compatible else False
        report = {
            "schema_version": 1, "platform": profile.platform, "runtime": self.runtime,
            "compatible_runtime": compatible, "sensors": sensors,
            "memory": {
                "allocation": "fixed-capacity" if profile.platform in ("arduino", "esp32") else "host-managed",
                "ram_bytes": None,
                "event_queue_capacity": core["queue_capacity"] if profile.platform == "native" else None,
            },
        }
        for role in ROLES:
            spec, entry = self._describe(role, profile.drivers.get(role), profile.platform)
            report[role] = entry
            if entry["status"] == "registered":
                entry["available"] = detected.get(role, {}).get("available") if compatible else False
            if role == "camera":
                entry.update(recording_supported=bool(spec and spec.recording and entry["status"] == "registered"),
                             tracking_supported=False)
            if role == "motor":
                entry.update(pan_limits_milli=None, tilt_limits_milli=None)
                if entry["driver"] == "mock-motor" and entry["status"] == "registered":
                    entry.update(pan_limits_milli=[core["motor_min_milli"], core["motor_max_milli"]],
                                 tilt_limits_milli=list(profile.tilt_limits))
            if role == "storage":
                entry["capacity_bytes"] = (
                    core["storage_capacity_bytes"]
                    if entry["driver"] in ("mock-storage", "file-storage") and entry["status"] == "registered" else None
                )
        report["network"]["connected"] = None
        if compatible and adapters is not None and "network" in adapters.drivers:
            try:
                status = adapters.drivers["network"].status()
            except Exception:
                status = Status.FAULT
            report["network"]["available"] = status in (Status.OK, Status.OFFLINE, Status.IDLE, Status.BUSY)
            report["network"]["connected"] = (
                None if status in (Status.IDLE, Status.BUSY) else status is Status.OK
            )
        return report

    def _require(self, role, driver, platform):
        spec, entry = self._describe(role, driver, platform)
        if entry["status"] != "registered":
            raise UnsupportedAdapter(f"{role} adapter {driver}: {entry['status']}")
        return spec

    @staticmethod
    def _build(spec, context):
        try:
            driver = spec.build(context)
            if not all(callable(getattr(driver, method, None)) for method in DRIVER_METHODS[spec.role]):
                raise ValueError("driver does not implement its HAL")
        except Exception:
            raise InitializationError(f"{spec.role} adapter {spec.name} failed to initialize") from None
        return driver

    def open(self, profile):
        if self.runtime != profile.platform or profile.platform not in ("native", "raspberry-pi"):
            raise PlatformMismatch(f"{profile.platform} profile cannot run on {self.runtime} Python runtime")
        # Check every choice before calling any constructor, including optional dependencies.
        sensor_specs = {
            name: self._require("sensor", driver, profile.platform) for name, driver in profile.sensors.items()
        }
        specs = {
            role: self._require(role, driver, profile.platform) for role, driver in profile.drivers.items()
        }
        if any(spec.network_required for spec in specs.values()) and "network" not in specs:
            raise UnsupportedAdapter("selected driver requires a configured network adapter")
        drivers = {}
        if "network" in specs:
            drivers["network"] = self._build(specs["network"], BuildContext(profile))
        context = BuildContext(profile, network=drivers.get("network"))
        for role, spec in specs.items():
            if role != "network":
                drivers[role] = self._build(spec, context)
        sensors = {
            name: self._build(spec, BuildContext(profile, sensor_id=name, network=context.network))
            for name, spec in sensor_specs.items()
        }
        return PlatformAdapters(profile, sensors, drivers)
