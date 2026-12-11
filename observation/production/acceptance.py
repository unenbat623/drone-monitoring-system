"""Offline host acceptance using only synthetic sensors and the mock provider."""

from __future__ import annotations

import argparse
import io
import json
import os
import secrets
import socket
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener

from observation.config import Config, ConfigError, read_json_config
from observation.engine import Clock, Engine
from observation.hal import Event, Status
from observation.media.format import Y4MEncoder
from observation.media.metadata import CaptureInfo, RecordedBytes
from observation.media.storage import RecordingStore
from observation.mock import MockCamera, MockMotor, MockSensor, MockStorage, MockWatchdog
from observation.notifications.__main__ import capture
from observation.notifications.outbox import SQLiteOutbox
from observation.production.backup import backup, restore, verify
from observation.production.config import Deployment
from observation.production.diagnostics import read_state, write_state
from observation.production.runtime import healthcheck, release_info, validate


def _dump(path, value):
    path.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")


def _assert(condition, label):
    if not condition:
        raise RuntimeError(f"acceptance failed: {label}")


def _wait(predicate, label, timeout=12):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        try:
            if predicate():
                return
        except OSError:
            pass
        sleep(0.05)
    raise RuntimeError(f"acceptance timed out: {label}")


@contextmanager
def _process(role, settings, environ, directory):
    with (directory / f"{role}.log").open("ab") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "observation.production", role, "--config", str(settings.source)],
            env=environ, stdout=output, stderr=output,
        )
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                result = process.wait(timeout=settings.shutdown_seconds + 3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
                raise RuntimeError(f"{role} exceeded the shutdown deadline") from None
            _assert(result in (0, -15), f"{role} process exit")


def _port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _recording(event, identifier):
    stream = io.BytesIO()
    encoder = Y4MEncoder(stream, 2, 2, 10, 256)
    encoder.append(b"\x10\x30\x50\x70")
    now = Clock().utc_ms()
    return RecordedBytes(encoder.finish(), CaptureInfo(event.event_id, identifier, event.sensor_id, "synthetic", now, now))


def _crash_after_commit(data):
    event = Event("acceptance-crash", "demo-sensor", Clock().utc_ms(), 100)
    store = RecordingStore(
        data, quota_bytes=8 * 1024**2, max_records=100, notification_providers=("offline-demo",),
        preserve_partials=True,
    )
    if store.save(event, _recording(event, "7" * 32)) is Status.OK:
        os._exit(73)
    os._exit(1)


def _check_estop():
    config = Config.parse({"motor_enabled": True})
    motor = MockMotor(-10, 10)
    engine = Engine(config, {"mock-sensor": MockSensor()}, camera=MockCamera(), storage=MockStorage(4096),
                    motor=motor, watchdog=MockWatchdog())
    engine.tick()
    _assert(engine.move_camera(0) is Status.OK, "mock motor admission")
    engine.emergency_stop()
    _assert(motor.stopped and engine.move_camera(0) is Status.DISABLED, "emergency stop propagation")


def run(directory, ui, fixture):
    directory = Path(directory).absolute()
    directory.mkdir(mode=0o700)
    ui = Path(ui).absolute()
    settings_path = directory / "deployment.json"
    raw = read_json_config(fixture)
    _assert(
        all(item["kind"] == "mock" for item in raw["notifications"]["providers"].values())
        and raw["drivers"]["network"] == "mock-network" and raw["drivers"]["camera"] == "synthetic-camera"
        and set(raw["drivers"]["sensors"].values()) == {"mock-event"},
        "acceptance requires simulation-only adapters",
    )
    raw["core"]["simulation_online"] = False
    _dump(directory / "profile.json", raw)
    deployment = {
        "schema_version": 1, "profile": "profile.json", "data_dir": "state", "ui_directory": str(ui),
        "port": _port(), "minimum_free_bytes": 0, "shutdown_seconds": 8,
    }
    _dump(settings_path, deployment)
    settings = Deployment.load(settings_path)
    credentials = {"OBS_DASHBOARD_USER": "acceptance", "OBS_DASHBOARD_PASSWORD": secrets.token_urlsafe(24)}
    environ = {key: value for key, value in os.environ.items()
               if key not in set(credentials) | {key + "_FILE" for key in credentials}}
    environ.update(credentials)
    profile = validate(settings, environ)
    settings.prepare_data()
    invalid = directory / "invalid.json"
    _dump(invalid, {**deployment, "bind": "0.0.0.0"})
    try:
        Deployment.load(invalid)
    except ConfigError:
        pass
    else:
        raise RuntimeError("acceptance accepted an unsafe network bind")

    result = capture(profile)
    _assert(result["status"] == "verified", "synthetic capture and checksum")
    outbox = SQLiteOutbox(profile.notifications)
    _assert(len(outbox.records()) == 1 and outbox.records()[0]["state"] == "pending", "persistent outbox")
    child = subprocess.run([
        sys.executable, "-c",
        "import sys; from observation.production.acceptance import _crash_after_commit; _crash_after_commit(sys.argv[1])",
        str(settings.data_dir),
    ], timeout=10)
    _assert(child.returncode == 73 and len(outbox.records()) == 1, "crash gap reproduced")

    def notification_state(network):
        state = read_state(settings.data_dir / "notification-health.json")
        return state is not None and state.get("state") == "running" and state.get("network") == network

    with _process("notify", settings, environ, directory):
        _wait(lambda: notification_state("offline") and len(outbox.records()) == 2, "offline reconciliation")
        _assert(all(row["attempts"] == 0 for row in outbox.records()), "offline retries remain unspent")
    raw["core"]["simulation_online"] = True
    _dump(directory / "profile.json", raw)
    with _process("notify", settings, environ, directory):
        _wait(lambda: len(outbox.records()) == 2 and all(row["state"] == "delivered" for row in outbox.records()),
              "notification worker restart and recovery")

    pressured = RecordingStore(settings.data_dir, quota_bytes=1024, max_records=100, min_free_bytes=2**62,
                               preserve_partials=True)
    event = Event("acceptance-pressure", "demo-sensor", Clock().utc_ms(), 101)
    _assert(pressured.save(event, _recording(event, "8" * 32)) is Status.FULL, "disk pressure containment")
    _check_estop()

    def reachable():
        try:
            return healthcheck(settings, environ).get("simulation")
        except (OSError, ConfigError):
            return False

    with _process("serve", settings, environ, directory):
        _wait(reachable, "authenticated dashboard")
        try:
            build_opener(ProxyHandler({})).open(f"http://127.0.0.1:{settings.port}/api/v1/diagnostics", timeout=3)
        except HTTPError as error:
            _assert(error.code == 401, "diagnostics authentication")
        else:
            raise RuntimeError("acceptance found an unauthenticated diagnostics endpoint")

    snapshot = backup(settings, directory / "backup", release_info())
    write_state(settings.data_dir / "backup-freshness.json", {"last_backup_utc_ms": snapshot["created_at_utc_ms"]})
    _assert(verify(snapshot["snapshot"])["recordings"] == 2, "verified online backup")
    restored = restore(snapshot["snapshot"], directory / "restored")
    restored_settings = Deployment.load(restored["deployment"])
    _assert(len(SQLiteOutbox(restored_settings.profile().notifications).records()) == 2, "restored notifications")
    _assert(restored["recordings"] == 2, "restored recordings")

    with _process("serve", settings, environ, directory):
        _wait(reachable, "dashboard restart")
    report = {
        "status": "passed", "mode": "SIMULATION", "physical_verification": "UNVERIFIED", "recordings_verified": 2,
        "notifications_recovered": 2, "service_restarts": 2, "backup_verified": True, "restore_verified": True,
        "authentication_verified": True, "disk_pressure_verified": True, "emergency_stop_verified": True,
    }
    _dump(directory / "acceptance-report.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--ui", type=Path, default=Path("dashboard/out"))
    parser.add_argument("--profile", type=Path, default=Path("config/notifications.example.json"))
    args = parser.parse_args()
    if args.directory:
        result = run(args.directory, args.ui, args.profile)
    else:
        with TemporaryDirectory() as root:
            result = run(Path(root) / "acceptance", args.ui, args.profile)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
