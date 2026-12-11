import importlib.util
import io
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import time
import sqlite3
import stat
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jsonschema import Draft202012Validator

from observation.config import ConfigError
from observation.hal import Event, Status
from observation.media.format import VIDEO, Y4MEncoder
from observation.media.metadata import CaptureInfo, RecordedBytes
from observation.media.storage import RecordingStore
from observation.notifications.outbox import SQLiteOutbox
from observation.notifications.reconcile import Reconciler
from observation.production import VERSION
from observation.production.backup import BackupError, _snapshot_db, backup, restore, verify
from observation.production.config import Deployment, load_secrets
from observation.production.diagnostics import Diagnostics, HISTORY, read_state, write_state, write_worker_state
from observation.production.hardware import inspect_manifest, validate_manifest
from observation.production.security import RateLimit
from observation.simulation import SimulationClock

USER = "fixture-operator"
PASSWORD = "fixture-password-held-outside-archive"
CREDENTIALS = {"OBS_DASHBOARD_USER": USER, "OBS_DASHBOARD_PASSWORD": PASSWORD}


def fixture(root, **overrides):
    root = Path(root)
    profile = json.loads(Path("config/notifications.example.json").read_text())
    (root / "profile.json").write_text(json.dumps(profile))
    path = root / "deployment.json"
    path.write_text(json.dumps({
        "schema_version": 1, "profile": "profile.json", "data_dir": "state", "minimum_free_bytes": 0, **overrides,
    }))
    return Deployment.load(path)


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_local_versioned_configuration_and_private_state(self):
        settings = fixture(self.root)
        self.assertEqual(settings.bind, "127.0.0.1")
        self.assertEqual(settings.credentials(CREDENTIALS), (USER, PASSWORD))
        profile = settings.profile()
        self.assertEqual(profile.media.directory, settings.data_dir)
        self.assertEqual(profile.notifications.database, settings.data_dir / "outbox.sqlite3")
        settings.prepare_data()
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(settings.data_dir.stat().st_mode), 0o700)
            settings.data_dir.chmod(0o755)
            with self.assertRaisesRegex(ConfigError, "private"):
                settings.prepare_data()

    def test_bad_network_bind_settings_and_missing_authentication(self):
        for overrides in (
            {"schema_version": 2}, {"schema_version": True}, {"bind": "0.0.0.0"},
            {"allowed_hosts": ["*"]}, {"allowed_hosts": ["elsewhere.invalid"]},
            {"port": False}, {"minimum_free_bytes": -1}, {"unrecognized": 1},
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ConfigError):
                fixture(self.root, **overrides)
        with self.assertRaisesRegex(ValueError, "authentication"):
            fixture(self.root).credentials({})
        with self.assertRaisesRegex(ValueError, "authentication"):
            fixture(self.root).credentials({**CREDENTIALS, "OBS_DASHBOARD_PASSWORD": "too-short"})

    def test_secret_file_validation_and_ambiguous_values(self):
        credential = self.root / "value"
        credential.write_text(PASSWORD + "\n")
        credential.chmod(0o600)
        self.assertEqual(load_secrets({"VALUE_FILE": str(credential)}, {"VALUE"}), {"VALUE": PASSWORD})
        with self.assertRaisesRegex(ConfigError, "choose either"):
            load_secrets({"VALUE": PASSWORD, "VALUE_FILE": str(credential)}, {"VALUE"})
        if os.name == "posix":
            credential.chmod(0o644)
            with self.assertRaises(ConfigError) as error:
                load_secrets({"VALUE_FILE": str(credential)}, {"VALUE"})
            self.assertNotIn(PASSWORD, str(error.exception))
            self.assertNotIn(str(credential), str(error.exception))

    def test_rate_limit_separates_authenticated_access_and_bounds_clients(self):
        now = [0.0]
        limit = RateLimit(120, clock=lambda: now[0], max_clients=3)

        def request(client, path="/api/v1/status"):
            return SimpleNamespace(client=SimpleNamespace(host=client), url=SimpleNamespace(path=path))

        for _ in range(8):
            self.assertTrue(limit(request("a"), False))
        self.assertFalse(limit(request("a"), False))
        self.assertTrue(limit(request("a"), True))
        now[0] += 8
        self.assertTrue(limit(request("a"), False))
        for client in ("b", "c", "d"):
            limit(request(client), False)
        self.assertLessEqual(len(limit.buckets), 3)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.settings = fixture(self.root)
        self.settings.prepare_data()
        self.profile = self.settings.profile()
        self.clock = SimulationClock()
        self.outbox = SQLiteOutbox(self.profile.notifications)
        self.store = RecordingStore(
            self.settings.data_dir, quota_bytes=4096, max_records=10, preserve_partials=True,
            notification_providers=("offline-demo",), clock=self.clock,
        )
        self.event = Event("backup-event", "demo-sensor", self.clock.utc_ms(), 12)
        buffer = io.BytesIO()
        video = Y4MEncoder(buffer, 2, 2, 10, 256)
        video.append(b"abcd")
        self.recording = RecordedBytes(video.finish(), CaptureInfo(
            self.event.event_id, "9" * 32, self.event.sensor_id, "fixture-camera", None, None,
        ))
        self.assertIs(self.store.save(self.event, self.recording), Status.OK)
        Reconciler(self.store, self.outbox, clock=self.clock).run_once()

    def test_online_backup_restore_and_old_state_untouched(self):
        report = backup(self.settings, self.root / "backup", {"version": VERSION})
        snapshot = Path(report["snapshot"])
        self.assertEqual(verify(snapshot)["recordings"], 1)
        result = restore(snapshot, self.root / "restored")
        destination = Deployment.load(result["deployment"])
        self.assertEqual(result["recordings"], 1)
        self.assertEqual(SQLiteOutbox(destination.profile().notifications).records(), self.outbox.records())
        self.assertIsNone(destination.ui_directory)
        self.assertEqual(destination.bind, "127.0.0.1")
        self.assertTrue((destination.data_dir / "backup-freshness.json").exists())
        self.assertNotIn(PASSWORD, (snapshot / "profile.json").read_text())
        self.assertEqual(list(self.store.namespace.glob("event-*"))[0].joinpath(VIDEO).read_bytes(), self.recording)
        with self.assertRaisesRegex(BackupError, "already exists"):
            backup(self.settings, self.root / "backup", {})
        with self.assertRaisesRegex(BackupError, "already exists"):
            restore(snapshot, self.root / "restored")

    def test_corrupt_backup_blocks_restore_without_destination(self):
        report = backup(self.settings, self.root / "backup", {"version": VERSION})
        snapshot = Path(report["snapshot"])
        path = next(snapshot.glob(f"data/*/event-*/{VIDEO}"))
        path.write_bytes(b"truncated")
        with self.assertRaisesRegex(BackupError, "checksum"):
            restore(snapshot, self.root / "restored")
        self.assertFalse((self.root / "restored").exists())
        self.assertIs(self.store.save(self.event, self.recording), Status.OK)

    def test_bad_recording_is_preserved_and_backup_reservation_rolls_back(self):
        path = next(self.store.namespace.glob(f"event-*/{VIDEO}"))
        path.write_bytes(b"broken")
        with self.assertRaises(ValueError):
            backup(self.settings, self.root / "backup", {"version": VERSION})
        self.assertFalse((self.root / "backup").exists())
        self.assertEqual(path.read_bytes(), b"broken")

    def test_production_pressure_preserves_interrupted_recordings(self):
        partial = self.store.namespace / ("pending-" + "1" * 32)
        partial.mkdir()
        (partial / ".transaction").write_text("observation-v1 " + "a" * 64 + " " + "1" * 32 + "\n")
        (partial / VIDEO).write_bytes(b"partial content")
        inventory = self.store.recover()
        self.assertEqual(inventory.partial, 1)
        self.assertEqual(inventory.recovered, 0)
        pressured = RecordingStore(
            self.settings.data_dir, quota_bytes=4096, max_records=2, preserve_partials=True,
        )
        other = replace(self.event, event_id="new")
        recording = RecordedBytes(self.recording, replace(self.recording.info, event_id="new", recording_id="2" * 32))
        self.assertIs(pressured.save(other, recording), Status.FULL)
        self.assertEqual((partial / VIDEO).read_bytes(), b"partial content")

    @unittest.skipUnless(os.name == "posix", "symlinks require host support")
    def test_snapshot_rejects_symlink_and_traversal_manifest(self):
        report = backup(self.settings, self.root / "backup", {"version": VERSION})
        snapshot = Path(report["snapshot"])
        target = self.root / "outside"
        target.write_text("outside")
        (snapshot / "link").symlink_to(target)
        with self.assertRaisesRegex(BackupError, "unexpected"):
            verify(snapshot)
        (snapshot / "link").unlink()
        manifest = snapshot / "backup.json"
        data = json.loads(manifest.read_text())
        data["files"]["../outside"] = {"bytes": 7, "sha256": ""}
        manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(BackupError, "inventory"):
            verify(snapshot)
        self.assertEqual(target.read_text(), "outside")

    def test_sqlite_online_backup_reads_committed_wal(self):
        source = self.root / "source.sqlite3"
        destination = self.root / "copy.sqlite3"
        with closing(sqlite3.connect(source)) as writer:
            writer.execute("PRAGMA journal_mode=WAL")
            writer.execute("PRAGMA wal_autocheckpoint=0")
            writer.execute("CREATE TABLE fixture(value INTEGER)")
            writer.execute("INSERT INTO fixture VALUES(42)")
            writer.commit()
            self.assertTrue(Path(str(source) + "-wal").exists())
            _snapshot_db(source, destination, "history")
        with closing(sqlite3.connect(destination)) as copy:
            self.assertEqual(copy.execute("SELECT value FROM fixture").fetchone(), (42,))
        self.assertFalse(Path(str(destination) + "-wal").exists())


class HardwareTests(unittest.TestCase):
    def setUp(self):
        self.path = Path("config/hardware.example.json")
        self.raw = json.loads(self.path.read_text())

    def test_hardware_schema_and_unverified_defaults(self):
        schema = json.loads(Path("schemas/hardware-v1.schema.json").read_text())
        Draft202012Validator(schema).validate(self.raw)
        result = inspect_manifest(self.path)
        self.assertEqual(result["physical_status"], "UNVERIFIED")
        self.assertEqual(set(result["components"].values()), {"UNVERIFIED"})

    def test_simulation_cannot_promote_hardware_to_verified(self):
        self.raw["mode"] = "SIMULATION"
        self.raw["components"]["wiring"]["status"] = "VERIFIED"
        with self.assertRaisesRegex(ConfigError, "approved physical bench"):
            validate_manifest(self.raw)

    def test_operator_approval_timestamp_and_evidence(self):
        self.raw["mode"] = "PHYSICAL"
        self.raw["approval"] = {"operator_id": "fixture", "bench_plan_id": "test", "approved_at_utc": "2026-01-01T12:00:00Z"}
        component = self.raw["components"]["camera"]
        component.update(status="VERIFIED", evidence_id="fixture-evidence", checked_at_utc="2026-01-01T11:00:00Z")
        component["facts"] = {"model": "test-fixture", "capture_api": "fixture-api"}
        with self.assertRaisesRegex(ConfigError, "follow operator approval"):
            validate_manifest(self.raw)
        component["checked_at_utc"] = "2026-01-01T13:00:00Z"
        self.assertEqual(validate_manifest(self.raw)["physical_status"], "UNVERIFIED")


@unittest.skipUnless(importlib.util.find_spec("fastapi") and importlib.util.find_spec("httpx"), "optional dashboard dependencies")
class DiagnosticsTests(unittest.TestCase):
    def test_bounded_history_redaction_and_disk_pressure(self):
        from fastapi.testclient import TestClient
        from observation.dashboard.api import create_app
        from observation.dashboard.data import DashboardData
        with tempfile.TemporaryDirectory() as directory:
            settings = fixture(directory, minimum_free_bytes=100)
            settings.prepare_data()
            data = DashboardData(settings.profile(), simulation=True)
            fake = mock.Mock()
            fake.Error = OSError
            fake.virtual_memory.return_value = SimpleNamespace(total=1000, used=300)
            fake.cpu_percent.return_value = 12
            fake.Process.return_value.cpu_percent.return_value = 7
            fake.Process.return_value.memory_info.return_value = SimpleNamespace(rss=256)
            history = settings.data_dir / "diagnostics.json"
            write_state(history, [{"utc_ms": index, "secret": PASSWORD, "issues": [PASSWORD]} for index in range(HISTORY)])
            diagnostics = Diagnostics(settings, data, ps=fake, clock=SimulationClock())
            with mock.patch("observation.production.diagnostics.shutil.disk_usage",
                            return_value=SimpleNamespace(total=1000, used=901, free=99)):
                diagnostics.sample()
                with TestClient(create_app(data, diagnostics=diagnostics, credentials=(USER, PASSWORD),
                                           allowed_hosts=("testserver",))) as client:
                    self.assertEqual(client.get("/api/v1/diagnostics").status_code, 401)
                    response = client.get("/api/v1/diagnostics", auth=(USER, PASSWORD))
                    self.assertIn("DISK_LOW", response.json()["current"]["issues"])
                    self.assertEqual(response.json()["current"]["process_rss_bytes"], 256)
                    self.assertNotIn(PASSWORD, response.text)
                    self.assertEqual(client.get("/api/v1/health", auth=(USER, PASSWORD)).json()["status"], "degraded")
            self.assertEqual(len(read_state(history)), HISTORY)

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL CLI needed for temporary TLS fixture")
    def test_tls_healthcheck_uses_an_explicit_trust_root(self):
        from observation.production.runtime import healthcheck, validate
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cert, key = root / "cert.pem", root / "key.pem"
            subprocess.run([
                "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                "-keyout", str(key), "-out", str(cert),
            ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            key.chmod(0o600)
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]
            settings = fixture(root, port=port, tls_cert=str(cert), tls_key=str(key), health_ca=str(cert),
                               health_host="localhost")
            validate(settings, CREDENTIALS)
            if os.name == "posix":
                key.chmod(0o644)
                with self.assertRaises(ConfigError):
                    validate(settings, CREDENTIALS)
                key.chmod(0o600)
            env = {k: v for k, v in os.environ.items() if not k.startswith("OBS_DASHBOARD_")}
            env.update(CREDENTIALS)
            process = subprocess.Popen(
                [sys.executable, "-m", "observation.production", "serve", "--config", str(settings.source)],
                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            try:
                deadline = time.monotonic() + 8
                health = None
                while time.monotonic() < deadline and process.poll() is None:
                    try:
                        health = healthcheck(settings, env)
                        break
                    except OSError:
                        time.sleep(0.05)
                self.assertIsNotNone(health)
                self.assertEqual(health["status"], "ok")
                with socket.create_connection(("127.0.0.1", port), timeout=2) as raw:
                    with ssl.create_default_context(cafile=str(cert)).wrap_socket(raw, server_hostname="localhost") as tls:
                        self.assertIn(tls.version(), ("TLSv1.2", "TLSv1.3"))
            finally:
                if process.poll() is None:
                    process.terminate()
                try:
                    process.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
                    self.fail("TLS server exceeded shutdown deadline")

    def test_worker_status_history_preserves_degraded_state(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "notification-health.json"
            write_worker_state(path, "degraded")
            write_worker_state(path, "running", "online")
            self.assertEqual([item["state"] for item in read_state(path)["history"]], ["degraded", "running"])
