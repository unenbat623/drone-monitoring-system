"""Repeatable synthetic dashboard fixture. Never touches a non-demo recording directory."""

import io
import json
from dataclasses import replace
from pathlib import Path

from observation.config import Config
from observation.engine import Clock, Engine
from observation.hal import Event, Status
from observation.media.format import Y4MEncoder
from observation.media.metadata import CaptureInfo, RecordedBytes
from observation.mock import MockCamera, MockSensor, MockStorage, MockWatchdog
from observation.notifications.providers import MockProvider
from observation.notifications.service import DeliveryService
from observation.simulation import SimulationClock
from platform_adapters.configuration import PlatformConfig
from platform_adapters.desktop import MockLink

from observation.dashboard.data import DashboardData

MARKER = ".simulation.json"
FIXTURE_SENSORS = ("roof-sensor", "east-sensor", "perimeter-sensor")


def with_directory(profile, directory):
    if profile.media is None or profile.notifications is None:
        raise ValueError("dashboard simulation requires recording and notification settings")
    return replace(profile, media=replace(profile.media, directory=directory),
                   notifications=replace(profile.notifications, database=directory / "outbox.sqlite3"))


def _video(recording_id, event, which):
    stream = io.BytesIO()
    width, height = 96, 54
    encoder = Y4MEncoder(stream, width, height, 10, 131072)
    for frame in range(14):
        pixels = bytes(
            155 if (column - 12 - which * 9 - frame * 3) ** 2 + (row - 21 - which * 2) ** 2 < 50
            else 17 + (column * 2 + row * 3) % 45
            for row in range(height) for column in range(width)
        )
        encoder.append(pixels)
    start = event.observed_at_utc_ms
    return RecordedBytes(encoder.finish(), CaptureInfo(
        event.event_id, recording_id, event.sensor_id, "synthetic-camera", start, start + 1400,
    ))


def seed(profile):
    profile = with_directory(profile, Path(profile.media.directory))
    settings = profile.notifications
    if len(settings.providers) != 1 or settings.providers[0].kind != "mock":
        raise ValueError("dashboard simulation requires one mock notification provider")
    directory = profile.media.directory
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker = directory / MARKER
    if not marker.is_file():
        if any(directory.iterdir()):
            raise ValueError("use an empty directory for the simulation dataset")
        marker.write_text(json.dumps({"fixture": "observation-simulation-v1", "base_utc_ms": Clock().utc_ms()}))
    fixture = json.loads(marker.read_text())
    if fixture.get("fixture") != "observation-simulation-v1":
        raise ValueError("unrecognized simulation directory")

    provider_id = settings.providers[0].provider_id
    data = DashboardData(profile, simulation=True)
    base = fixture["base_utc_ms"]
    data.store.notification_providers = (provider_id,)
    clock = SimulationClock()
    offset = base - clock.utc_ms()
    clock.now = offset
    data.store.clock = clock
    data.reconciler.clock = clock

    for index in range(12):
        event = Event(
            f"sim-{index + 1:04d}", FIXTURE_SENSORS[index % len(FIXTURE_SENSORS)],
            base - (12 - index) * 67000, index * 67000,
        )
        data.history.record(event, None if index % 4 == 3 else round(0.72 + (index % 5) * 0.06, 2))
        if index < 8:
            result = data.store.save(event, _video(f"{index + 1:032x}", event, index))
            if result is not Status.OK:
                raise RuntimeError(f"simulation storage returned {result.name}")

    link = MockLink(False)
    provider = MockProvider()
    worker = DeliveryService(data.outbox, settings, {provider_id: provider}, link, clock=clock)
    data.reconciler.run_once()
    worker.step()
    link.online = True
    # Keep a mixed queue, including on a repeated seed in the same directory.
    delivered = sum(row["state"] == "delivered" for row in data.outbox.records())
    for _ in range(max(0, 5 - delivered)):
        worker.step()
        clock.now += max(1, settings.providers[0].minimum_interval_ms)

    sensors = {name: MockSensor() for name in FIXTURE_SENSORS}
    engine = Engine(Config.parse({
        "sensor_thresholds": dict.fromkeys(FIXTURE_SENSORS), "recording_ms": 2, "sensor_probe_ms": 5,
    }), sensors, camera=MockCamera(), storage=MockStorage(0), watchdog=MockWatchdog(), clock=clock)
    sensors["roof-sensor"].faulted = True
    sensors["perimeter-sensor"].faulted = True
    sensors["east-sensor"].events.append(Event("fixture-error", "east-sensor", base, 0))
    for index in range(16):
        if index == 5:
            sensors["roof-sensor"].faulted = False
        engine.tick()
        clock.now += 1

    health = engine.health()
    health["uptime_ms"] = 12 * 67000
    devices = data.factory.capabilities(profile, health=health)
    # The metadata fixture has three distinct sensor sources.
    devices["sensors"] = {
        name: {"driver": "mock-event", "status": "registered", "available": available, "event_types": ["presence"]}
        for name, available in health["adapters"]["sensors"].items()
    }
    devices["storage"]["available"] = True
    devices["network"].update(available=True, connected=worker.network == "online")
    data.history.telemetry(health, devices)
    return {"status": "verified", "simulation": True, "detections": 12, "recordings": 8,
            "delivered": sum(row["state"] == "delivered" for row in data.outbox.records())}


def demo_profile(profile):
    return replace(profile, sensors=dict.fromkeys(FIXTURE_SENSORS, "mock-event"))
