import base64
import hashlib
import importlib.util
import sqlite3
import time
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

if not all(importlib.util.find_spec(module) for module in ("fastapi", "httpx", "pydantic")):
    raise unittest.SkipTest("dashboard dependencies are optional")

from fastapi.testclient import TestClient

from observation.dashboard.__main__ import deployment
from observation.dashboard.api import create_app
from observation.dashboard.data import DashboardData
from observation.dashboard.history import History, HistorySink
from observation.dashboard.runtime import DashboardRuntime
from observation.dashboard.seed import demo_profile, seed, with_directory
from observation.hal import Event
from observation.media.storage import RecordingStore
from observation.notifications.model import DELIVERED
from observation.notifications.outbox import APPLICATION_ID, SCHEMA, SQLiteOutbox
from observation.notifications.reconcile import Reconciler
from observation.simulation import SimulationClock
from platform_adapters.configuration import load_platform_config

CONFIG = "config/notifications.example.json"


def fixture(directory):
    return with_directory(load_platform_config(CONFIG), Path(directory))


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        profile = fixture(cls.temp.name)
        cls.seed_result = seed(profile)
        cls.data = DashboardData(demo_profile(profile), simulation=True)
        cls.app = create_app(cls.data, allowed_hosts=("testserver",), interval=0.02, stream_events=2)

    def test_api_status_detail_and_config_redaction(self):
        with TestClient(self.app) as client:
            self.assertTrue(client.get("/api/v1/health").json()["simulation"])
            status = client.get("/api/v1/status").json()
            self.assertEqual(status["engine_state"], "IDLE")
            self.assertEqual(status["sensors_online"], 2)
            self.assertEqual(status["detection_count"], 12)
            self.assertEqual(status["storage"]["records"], 8)
            self.assertEqual(status["notification_counts"]["pending"], 3)
            self.assertEqual(status["notification_counts"]["delivered"], 5)
            self.assertTrue(status["recent_errors"])
            config = client.get("/api/v1/config")
            self.assertTrue(config.json()["read_only"])
            self.assertNotIn(str(self.data.profile.media.directory), config.text)
            self.assertNotIn("secret", config.text.lower())
            devices = client.get("/api/v1/devices").json()
            self.assertEqual(sum(item["role"] == "sensor" for item in devices), 3)
            self.assertEqual(client.get("/api/v1/detections/sim-0001").json()["confidence"], 0.72)
            self.assertEqual(client.get("/api/v1/detections/sim-0012").json()["recording_id"], None)
            self.assertEqual(client.get("/api/v1/detections/no-such-event").status_code, 404)

    def test_paging_filters_and_low_risk_read_only_limits(self):
        with TestClient(self.app) as client:
            first = client.get("/api/v1/detections", params={"limit": 3}).json()
            second = client.get("/api/v1/detections", params={"limit": 3, "offset": 3}).json()
            self.assertEqual(first["total"], 12)
            self.assertFalse(set(item["event_id"] for item in first["items"]) & set(item["event_id"] for item in second["items"]))
            saved = client.get("/api/v1/detections", params={"sensor": "roof-sensor", "recorded": True}).json()
            self.assertTrue(all(item["recording_id"] for item in saved["items"]))
            self.assertTrue(all(item["sensor_id"] == "roof-sensor" for item in saved["items"]))
            pending = client.get("/api/v1/notifications", params={"state": "pending"}).json()
            self.assertEqual(pending["total"], 3)
            self.assertNotIn("lease_token", pending["items"][0])
            self.assertEqual(client.get("/api/v1/detections?limit=101").status_code, 422)
            self.assertEqual(client.get("/api/v1/detections?offset=-1").status_code, 422)
            self.assertEqual(client.get("/api/v1/detections", params={"q": "x" * 2000}).status_code, 413)
            self.assertEqual(client.post("/api/v1/devices").status_code, 405)
            self.assertEqual(client.request("GET", "/api/v1/status", content=b"bytes").status_code, 413)

    def test_integrity_preview_paths_and_live_events(self):
        with TestClient(self.app) as client:
            listing = client.get("/api/v1/recordings", params={"limit": 1}).json()
            record = listing["items"][0]
            prefix = "/api/v1/recordings/" + record["recording_id"]
            detail = client.get(prefix)
            self.assertEqual(detail.json()["event_id"], record["event_id"])
            self.assertNotIn("recording_path", detail.text)
            verification = client.get(prefix + "/verify").json()
            self.assertEqual(verification["integrity"], "verified")
            self.assertRegex(verification["sha256"], r"^[a-f0-9]{64}$")
            clip = client.get(prefix + "/preview").json()
            self.assertEqual(len(base64.b64decode(clip["frames"][0])), clip["width"] * clip["height"])
            self.assertLessEqual(len(clip["frames"]), 20)
            for unsafe in ("%2e%2e", "%2f", "metadata.json", "x%5cy"):
                response = client.get(f"/api/v1/recordings/{unsafe}/preview")
                self.assertIn(response.status_code, (404, 422))
                self.assertNotIn(str(self.data.profile.media.directory), response.text)
            response = client.get("/api/v1/stream")
            self.assertTrue(response.headers["content-type"].startswith("text/event-stream"))
            self.assertEqual(response.text.count("event: status"), 2)

    def test_corrupt_media_cannot_be_previewed(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = fixture(directory)
            seed(profile)
            data = DashboardData(demo_profile(profile), simulation=True)
            with TestClient(create_app(data, allowed_hosts=("testserver",))) as client:
                row = client.get("/api/v1/recordings").json()["items"][0]
                key = hashlib.sha256(row["event_id"].encode()).hexdigest()
                path = Path(directory) / "drone-recordings-v1" / f"event-{key}" / "capture.y4m"
                raw = path.read_bytes()
                path.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
                url = f"/api/v1/recordings/{row['recording_id']}"
                self.assertEqual(client.get(url + "/verify").json()["integrity"], "corrupt")
                self.assertEqual(client.get(url + "/preview").status_code, 409)

    def test_auth_covers_api_stream_and_pages_with_restricted_cors(self):
        with tempfile.TemporaryDirectory() as path:
            ui = Path(path)
            (ui / "_next").mkdir()
            (ui / "_next" / "asset.js").write_text("export {}")
            (ui / "index.html").write_text("<html><script>window.fixture = true</script></html>")
            app = create_app(self.data, credentials=("user", "long synthetic password"),
                             allowed_hosts=("testserver",), ui_directory=ui,
                             cors_origin="http://127.0.0.1:3000")
            with TestClient(app) as client:
                for route in ("/", "/_next/asset.js", "/api/v1/stream", "/api/v1/health"):
                    response = client.get(route)
                    self.assertEqual(response.status_code, 401)
                    self.assertIn("Basic", response.headers["www-authenticate"])
                self.assertEqual(client.get("/", auth=("user", "wrong")).status_code, 401)
                credentials = ("user", "long synthetic password")
                response = client.get("/", auth=credentials)
                self.assertEqual(response.status_code, 200)
                self.assertIn("sha256-", response.headers["content-security-policy"])
                self.assertEqual(response.headers["x-content-type-options"], "nosniff")
                self.assertEqual(response.headers["cache-control"], "no-store")
                allowed = client.get("/api/v1/health", auth=credentials, headers={"Origin": "http://127.0.0.1:3000"})
                self.assertEqual(allowed.headers["access-control-allow-origin"], "http://127.0.0.1:3000")
                denied = client.get("/api/v1/health", auth=credentials, headers={"Origin": "https://elsewhere.invalid"})
                self.assertNotIn("access-control-allow-origin", denied.headers)
                self.assertEqual(client.get("/api/v1/status", headers={"Host": "bad.invalid"}, auth=credentials).status_code, 400)

    def test_external_binding_requires_auth_tls_and_allowed_host(self):
        args = SimpleNamespace(host="0.0.0.0", require_auth=False, tls_cert=None, tls_key=None,
                               allowed_host=None, cors_origin=None)
        with self.assertRaisesRegex(ValueError, "authentication"):
            deployment(args, {})
        env = {"OBS_DASHBOARD_USER": "operator", "OBS_DASHBOARD_PASSWORD": "fixture-only-password"}
        with self.assertRaisesRegex(ValueError, "TLS"):
            deployment(args, env)
        args.tls_key, args.tls_cert = "key", "cert"
        with self.assertRaisesRegex(ValueError, "explicit"):
            deployment(args, env)
        args.allowed_host = ["monitor.example.invalid"]
        self.assertEqual(deployment(args, env)[1], ("monitor.example.invalid",))

    def test_optional_live_runtime_uses_existing_engine(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = DashboardRuntime(fixture(directory), History(Path(directory) / "history.sqlite3"))
            runtime.adapters.sensors["demo-sensor"].source.connected = False
            runtime.start()
            try:
                for _ in range(50):
                    if runtime.health["state"] == "IDLE":
                        break
                    time.sleep(0.02)
                self.assertEqual(runtime.health["state"], "IDLE")
                self.assertFalse(runtime.devices["sensors"]["demo-sensor"]["available"])
            finally:
                runtime.close()
            self.assertFalse(runtime.thread.is_alive())

    def test_history_observer_can_persist_without_blocking_engine(self):
        with tempfile.TemporaryDirectory() as directory:
            history = History(Path(directory) / "history.sqlite3")
            sink = HistorySink(history)
            event = Event("fixture", "sensor", 1, 0)
            try:
                sink(event, 0.84)
                sink(event, 0.84)
            finally:
                sink.close()
            self.assertEqual(history.read()[0][0]["confidence"], 0.84)
            self.assertEqual(len(history.read()[0]), 1)


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        profile = fixture(self.temp.name)
        self.outbox = SQLiteOutbox(replace(profile.notifications, retention_ms=1000))
        self.clock = SimulationClock()
        self.store = RecordingStore(
            profile.media.directory, quota_bytes=1_000_000, max_records=5, clock=self.clock,
            notification_providers=("offline-demo",),
        )

    def _commit_in_terminated_process(self):
        program = """
import io, os, sys
from observation.hal import Event, Status
from observation.media.format import Y4MEncoder
from observation.media.metadata import CaptureInfo, RecordedBytes
from observation.media.storage import RecordingStore
source = io.BytesIO()
encoder = Y4MEncoder(source, 2, 2, 10, 1000)
encoder.append(b'abcd')
event = Event('crash-case', 'fixture', 1760000000000, 7)
recording = RecordedBytes(encoder.finish(), CaptureInfo('crash-case', '1'*32, 'fixture', 'camera', None, None))
store = RecordingStore(sys.argv[1], quota_bytes=1000000, max_records=5, notification_providers=('offline-demo',))
assert store.save(event, recording) is Status.OK
os._exit(73)
"""
        child = subprocess.run([sys.executable, "-c", program, self.temp.name], check=False)
        self.assertEqual(child.returncode, 73)
        self.assertFalse(self.outbox.settings.database.exists())

    def test_real_process_exit_after_recording_commit_and_before_enqueue(self):
        self._commit_in_terminated_process()
        replay = Reconciler(self.store, self.outbox, clock=self.clock)
        replay.run_once()
        self.assertEqual(replay.stats.reconciled, 1)
        row = self.outbox.records()[0]
        self.assertEqual(row["detected_at_ms"], 1760000000000)
        self.assertEqual(row["monotonic_ms"], 7)
        self.assertEqual(row["recording_id"], "1" * 32)
        self.assertEqual(row["retention_hold"], 0)
        Reconciler(self.store, self.outbox, clock=self.clock).run_once()
        self.assertEqual(len(self.outbox.records()), 1)

    def test_interrupted_receipt_protects_delivered_record_until_reconciled_then_respects_retention(self):
        self._commit_in_terminated_process()
        replay = Reconciler(self.store, self.outbox, clock=self.clock)
        with mock.patch.object(self.store, "_write_receipt", side_effect=OSError("interrupted")):
            replay.run_once()
        self.assertEqual(self.outbox.records()[0]["retention_hold"], 1)
        delivery = self.outbox.claim("offline-demo", self.clock.utc_ms(), 0)
        self.outbox.finish(delivery, self.clock.utc_ms(), DELIVERED, 0)
        self.clock.now += 2500
        self.outbox.claim("offline-demo", self.clock.utc_ms(), 0)
        self.assertEqual(len(self.outbox.records()), 1)
        replay.run_once()
        self.assertEqual(self.outbox.records()[0]["state"], "delivered")
        self.outbox.claim("offline-demo", self.clock.utc_ms(), 0)
        self.assertFalse(self.outbox.records())
        replay.run_once()
        self.assertFalse(self.outbox.records())

    def test_outbox_v1_migrates_without_discarding_delivery_state(self):
        database = self.outbox.settings.database
        with sqlite3.connect(database) as con:
            con.execute(SCHEMA.replace("    retention_hold INTEGER NOT NULL DEFAULT 0,\n", ""))
            con.execute(f"PRAGMA application_id={APPLICATION_ID}")
            con.execute("PRAGMA user_version=1")
            con.execute("""INSERT INTO notifications (
                notification_id, provider, event_id, sensor_id, monotonic_ms, recording_status,
                created_at_ms, state, attempts, max_attempts, next_at_ms
            ) VALUES ('legacy', 'offline-demo', 'legacy-event', 'sensor', 0, 'not_requested', 1,
                      'delivered', 1, 2, 1)""")
        database.chmod(0o600)
        self.outbox.check()
        row = self.outbox.records()[0]
        self.assertEqual((row["notification_id"], row["state"], row["retention_hold"]), ("legacy", "delivered", 0))

    def test_corrupt_intent_media_is_deferred_without_enqueue(self):
        self._commit_in_terminated_process()
        video = next(self.store.namespace.glob("event-*/capture.y4m"))
        raw = video.read_bytes()
        video.write_bytes(raw[:-1] + bytes([raw[-1] ^ 8]))
        replay = Reconciler(self.store, self.outbox, clock=self.clock)
        replay.run_once()
        self.assertEqual(replay.stats.deferred, 1)
        self.assertFalse(self.outbox.records())
