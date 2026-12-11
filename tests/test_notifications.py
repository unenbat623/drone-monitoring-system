import hashlib
import hmac
import json
import os
import sqlite3
import ssl
import stat
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event as Signal, Thread
from types import SimpleNamespace
from unittest import mock
from urllib.error import URLError

from observation.config import ConfigError
from observation.hal import Event, Notice, Status
from observation.notifications.__main__ import capture, demo
from observation.notifications.model import DELIVERED, Delivery, Failure, Outcome, Result
from observation.notifications.outbox import OutboxBusy, OutboxError, OutboxFull, SQLiteOutbox
from observation.notifications.providers import (
    BODY_LIMIT, HttpsClient, MqttProvider, MockProvider, NoRedirect, ProviderSetupError, Reply,
    TelegramProvider, WebhookProvider, _retry_after, classify_telegram, http_result,
)
from observation.notifications.service import DeliveryService, DurableNotifier, HostLink
from observation.notifications.settings import NotificationSettings, ProviderSettings
from observation.simulation import SimulationClock
from observation.state import State
from platform_adapters.configuration import PlatformConfig, load_platform_config
from platform_adapters.desktop import MockLink
from platform_adapters.registry import PlatformFactory
from platform_adapters.sensors import Detection

FIXED = 1760000000000
EVENT = Event("test-event", "sensor", FIXED, 5)
NOTICE = Notice(EVENT, "saved", "recording-id")
DELIVERY = Delivery("notification-id", "provider", NOTICE, 1, FIXED)


def wait_for(predicate):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.001)
    raise AssertionError("condition did not complete")


class OutboxTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.clock = SimulationClock()

    def settings(self, **changes):
        return NotificationSettings.parse({
            "database": str(self.directory / "outbox.sqlite3"),
            "providers": {"test": {"kind": "mock", "timeout_ms": 100}},
            "base_backoff_ms": 10, "max_backoff_ms": 100, "lease_ms": 1000,
            "retention_ms": 1000, "capacity": 8, "max_attempts": 3, **changes,
        })

    def worker(self, outbox, provider, link=None):
        return DeliveryService(
            outbox, outbox.settings, {"test": provider}, link or MockLink(True),
            clock=self.clock, jitter=lambda: 1.0,
        )

    def test_offline_persistence_restart_and_success(self):
        settings = self.settings()
        outbox = SQLiteOutbox(settings)
        outbox.check()
        notifier = DurableNotifier(outbox, settings, clock=self.clock)

        def enqueued():
            return notifier.enqueue(NOTICE) is Status.OK

        wait_for(enqueued)
        link = MockLink(False)
        outcome = MockProvider()
        worker = self.worker(outbox, outcome, link)
        self.assertEqual(worker.step(), 0)
        self.assertEqual(worker.network, "offline")
        self.assertEqual(outbox.records()[0]["attempts"], 0)
        worker.stop()
        self.assertEqual(worker.step(), 0)

        restarted = SQLiteOutbox(settings)
        restarted.check()
        worker = self.worker(restarted, outcome, link)
        worker.step()
        link.online = True
        self.assertEqual(worker.step(), 1)
        row = restarted.records()[0]
        self.assertEqual((row["state"], row["attempts"], row["delivered_at_ms"]), ("delivered", 1, FIXED))
        self.assertEqual(outcome.deliveries[0]["recording_id"], NOTICE.recording_id)
        self.assertEqual(worker.recoveries, 1)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(settings.database.stat().st_mode), 0o600)

    def test_transient_backoff_then_retry_exhaustion(self):
        outbox = SQLiteOutbox(self.settings())
        outbox.enqueue(NOTICE, ("test",), FIXED)
        provider = mock.Mock()
        provider.deliver.return_value = Result(Outcome.TRANSIENT, Failure.NETWORK)
        service = self.worker(outbox, provider, HostLink())
        self.assertEqual(service.step(), 1)
        self.assertEqual(service.network, "offline")
        first = outbox.records()[0]
        self.assertEqual(first["next_at_ms"], FIXED + 10)
        self.assertEqual(service.step(), 0)
        self.clock.now = 10
        self.assertEqual(service.step(), 1)
        self.assertEqual(outbox.records()[0]["next_at_ms"], FIXED + 30)
        self.clock.now = 30
        self.assertEqual(service.step(), 1)
        row = outbox.records()[0]
        self.assertEqual((row["state"], row["attempts"], row["last_failure"]), ("dead", 3, "network"))
        self.clock.now = 100
        self.assertEqual(service.step(), 0)

    def test_permanent_failure_and_retention(self):
        outbox = SQLiteOutbox(self.settings(capacity=1))
        outbox.enqueue(NOTICE, ("test",), FIXED)
        provider = mock.Mock()
        provider.deliver.return_value = Result(Outcome.PERMANENT, Failure.AUTH)
        service = self.worker(outbox, provider)
        service.step()
        self.assertEqual(outbox.records()[0]["last_failure"], "authentication")
        self.assertEqual(outbox.records()[0]["attempts"], 1)
        with self.assertRaises(OutboxFull):
            outbox.enqueue(Notice(replace(EVENT, event_id="other")), ("test",), FIXED + 999)
        outbox.enqueue(Notice(replace(EVENT, event_id="other")), ("test",), FIXED + 1000)
        self.assertEqual(outbox.records()[0]["event_id"], "other")

    def test_rate_limit_retry_after_is_persisted_across_restarts(self):
        settings = self.settings(providers={
            "test": {"kind": "mock", "timeout_ms": 100, "minimum_interval_ms": 25}
        })
        outbox = SQLiteOutbox(settings)
        outbox.enqueue(NOTICE, ("test",), FIXED)
        outbox.enqueue(Notice(replace(EVENT, event_id="next")), ("test",), FIXED + 1)
        provider = mock.Mock()
        provider.deliver.side_effect = [Result(Outcome.TRANSIENT, Failure.RATE_LIMIT, 200), DELIVERED, DELIVERED]
        worker = self.worker(outbox, provider)
        self.assertEqual(worker.step(), 1)
        self.clock.now = 199
        worker = self.worker(SQLiteOutbox(settings), provider)
        self.assertEqual(worker.step(), 0)
        self.clock.now = 200
        self.assertEqual(worker.step(), 1)
        self.assertEqual(worker.step(), 0)
        self.clock.now = 225
        self.assertEqual(worker.step(), 1)
        self.assertTrue(all(row["state"] == "delivered" for row in outbox.records()))

    def test_claim_lease_recovery_and_stale_ack(self):
        settings = self.settings()
        outbox = SQLiteOutbox(settings)
        outbox.enqueue(NOTICE, ("test",), FIXED)
        first = outbox.claim("test", FIXED, 0)
        self.assertIsNone(SQLiteOutbox(settings).claim("test", FIXED + 999, 0))
        second = SQLiteOutbox(settings).claim("test", FIXED + 1000, 0)
        self.assertEqual(first.notification_id, second.notification_id)
        self.assertEqual(second.attempts, 2)
        self.assertFalse(outbox.finish(first, FIXED + 1001, DELIVERED, 0))
        self.assertTrue(outbox.finish(second, FIXED + 1001, DELIVERED, 0))

    def test_last_interrupted_attempt_is_not_replayed_forever(self):
        outbox = SQLiteOutbox(self.settings(max_attempts=1))
        outbox.enqueue(NOTICE, ("test",), FIXED)
        self.assertIsNotNone(outbox.claim("test", FIXED, 0))
        self.assertIsNone(outbox.claim("test", FIXED + 1000, 0))
        self.assertEqual(outbox.records()[0]["last_failure"], "interrupted")
        self.assertEqual(outbox.records()[0]["state"], "dead")

    def test_duplicate_payload_and_transactional_queue_capacity(self):
        settings = self.settings(capacity=1, providers={"test": {"kind": "mock", "timeout_ms": 100}, "other": {"kind": "mock", "timeout_ms": 100}})
        outbox = SQLiteOutbox(settings)
        with self.assertRaises(OutboxFull):
            outbox.enqueue(NOTICE, ("test", "other"), FIXED)
        self.assertEqual(outbox.records(), [])
        outbox.enqueue(NOTICE, ("test",), FIXED)
        outbox.enqueue(NOTICE, ("test",), FIXED + 10)
        self.assertEqual(len(outbox.records()), 1)
        self.assertEqual(outbox.records()[0]["created_at_ms"], FIXED)
        with self.assertRaisesRegex(OutboxError, "conflicting"):
            outbox.enqueue(Notice(EVENT, "failed"), ("test",), FIXED)
        with self.assertRaisesRegex(OutboxError, "invalid notification payload"):
            outbox.enqueue(Notice(replace(EVENT, event_id="https://bad.invalid")), ("test",), FIXED)

    def test_database_budget_reserves_space_to_drain_when_full(self):
        settings = self.settings(capacity=2000, database_bytes=131072)
        outbox = SQLiteOutbox(settings)
        for index in range(settings.capacity):
            try:
                event = replace(EVENT, event_id=f"test-event-{index:04d}")
                outbox.enqueue(Notice(event), ("test",), FIXED)
            except OutboxFull:
                break
        self.assertLess(index, settings.capacity - 1)
        self.assertGreater(index, 1)
        self.assertLessEqual(settings.database.stat().st_size, settings.database_bytes)
        delivery = outbox.claim("test", FIXED, 0)
        self.assertTrue(outbox.finish(delivery, FIXED, DELIVERED, 0))

    def test_corrupt_or_unrelated_database_is_preserved(self):
        settings = self.settings()
        settings.database.write_bytes(b"unrecognized database data")
        settings.database.chmod(0o600)
        with self.assertRaisesRegex(OutboxError, "unavailable or corrupt"):
            SQLiteOutbox(settings).check()
        self.assertEqual(settings.database.read_bytes(), b"unrecognized database data")
        settings.database.unlink()
        with sqlite3.connect(settings.database) as con:
            con.execute("CREATE TABLE unrelated (value INTEGER)")
        settings.database.chmod(0o600)
        with self.assertRaisesRegex(OutboxError, "unrecognized"):
            SQLiteOutbox(settings).check()

    def test_busy_database_and_enqueue_are_bounded(self):
        outbox = SQLiteOutbox(self.settings())
        outbox.check()
        with outbox._transaction():
            with self.assertRaises(OutboxBusy):
                outbox.enqueue(NOTICE, ("test",), FIXED)
        blocked = mock.Mock()
        release = Signal()
        blocked.enqueue.side_effect = lambda *_: release.wait(3)
        adapter = DurableNotifier(blocked, outbox.settings)
        try:
            self.assertIs(adapter.enqueue(NOTICE), Status.BUSY)
            self.assertIs(adapter.send(replace(EVENT, event_id="other")), Status.BUSY)
        finally:
            release.set()
        wait_for(lambda: adapter.enqueue(NOTICE) is Status.OK)
        blocked.enqueue.assert_called_once()

    def test_graceful_worker_shutdown_finishes_in_flight_only(self):
        outbox = SQLiteOutbox(self.settings(providers={
            "test": {"kind": "mock", "timeout_ms": 100}, "other": {"kind": "mock", "timeout_ms": 100},
        }))
        outbox.enqueue(NOTICE, ("test", "other"), FIXED)
        enter, release = Signal(), Signal()

        def deliver(_):
            enter.set()
            release.wait(3)
            return DELIVERED

        provider = mock.Mock()
        provider.deliver.side_effect = deliver
        other = MockProvider()
        service = DeliveryService(outbox, outbox.settings, {"test": provider, "other": other}, MockLink(True),
                                  clock=self.clock)
        thread = Thread(target=service.run)
        thread.start()
        try:
            self.assertTrue(enter.wait(3))
            service.stop()
        finally:
            release.set()
            thread.join(3)
        self.assertFalse(thread.is_alive())
        rows = {row["provider"]: row["state"] for row in outbox.records()}
        self.assertEqual(rows, {"test": "delivered", "other": "pending"})
        self.assertEqual(len(other.deliveries), 0)


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.client = mock.Mock()
        self.telegram = ProviderSettings.parse("telegram", {
            "kind": "telegram", "token_env": "TOKEN", "chat_id_env": "CHAT",
        })
        # Intentionally invalid for real delivery. The HTTP client is always mocked.
        self.secret = "123456:" + "fake_" * 6

    def test_telegram_classification_and_retry_after(self):
        for body, code, expected in (
            (b'{"ok": true}', 200, DELIVERED),
            (b'{"ok": false, "error_code": 403}', 200, Result(Outcome.PERMANENT, Failure.AUTH)),
            (b'{"ok": false, "error_code": 429, "parameters": {"retry_after": 7}}', 429,
             Result(Outcome.TRANSIENT, Failure.RATE_LIMIT, 7000)),
            (b'gateway error', 502, Result(Outcome.TRANSIENT, Failure.UNAVAILABLE, 2000)),
            (b'{"ok": true}', 401, Result(Outcome.PERMANENT, Failure.AUTH)),
            (b" " * (BODY_LIMIT + 1), 200, Result(Outcome.TRANSIENT, Failure.BAD_RESPONSE)),
        ):
            with self.subTest(code=code, body=body[:40]):
                self.assertEqual(classify_telegram(Reply(code, {"Retry-After": "2"}, body)), expected)
        self.assertEqual(_retry_after("Thu, 01 Jan 1970 00:00:10 GMT", now=5), 5000)
        self.assertEqual(_retry_after("invalid"), 0)
        self.assertEqual(http_result(302), Result(Outcome.PERMANENT, Failure.REJECTED))

    def test_telegram_template_credentials_and_redaction(self):
        provider = TelegramProvider(self.telegram, {"TOKEN": self.secret, "CHAT": "100"}, self.client)
        self.client.post.return_value = Reply(200, {}, b'{"ok":true}')
        self.assertEqual(provider.deliver(DELIVERY), DELIVERED)
        url, payload, _, timeout = self.client.post.call_args.args
        self.assertTrue(url.startswith("https://api.telegram.org/"))
        data = json.loads(payload)
        self.assertEqual(data["chat_id"], 100)
        self.assertIn("2025-10-09T08:53:20.000Z", data["text"])
        self.assertIn("recording-id", data["text"])
        self.assertEqual(timeout, 5)
        self.client.post.side_effect = URLError(f"transport exposed {self.secret}")
        outcome = provider.deliver(DELIVERY)
        self.assertEqual(outcome, Result(Outcome.TRANSIENT, Failure.NETWORK))
        self.assertNotIn(self.secret, repr(provider) + repr(outcome))
        for env in ({}, {"TOKEN": "actual-invalid-token", "CHAT": "-100"},
                    {"TOKEN": self.secret, "CHAT": "-100"}):
            with self.assertRaises(ProviderSetupError) as error:
                TelegramProvider(self.telegram, env, self.client)
            self.assertNotIn(self.secret, str(error.exception))
            self.assertNotIn("actual-invalid-token", str(error.exception))

    def test_webhook_hmac_fixed_url_tls_and_idempotency_key(self):
        settings = ProviderSettings.parse("signed", {"kind": "webhook", "url_env": "URL", "secret_env": "KEY"})
        endpoint = "https://receiver.example.invalid/hooks"
        provider = WebhookProvider(settings, {"URL": endpoint, "KEY": "private-key"}, self.client)
        self.client.post.return_value = Reply(204, {}, b"")
        self.assertEqual(provider.deliver(DELIVERY), DELIVERED)
        url, payload, headers, _ = self.client.post.call_args.args
        self.assertEqual(url, endpoint)
        self.assertEqual(headers["Idempotency-Key"], NOTICE.event.event_id)
        digest = hmac.new(b"private-key", payload, hashlib.sha256).hexdigest()
        self.assertEqual(headers["X-Observation-Signature"], "sha256=" + digest)
        self.assertNotIn("private-key", repr(headers) + repr(payload))
        self.assertNotIn("recording_path", json.loads(payload))
        self.client.post.side_effect = URLError(ssl.SSLCertVerificationError("untrusted certificate"))
        self.assertEqual(provider.deliver(DELIVERY), Result(Outcome.PERMANENT, Failure.TLS))
        for address in ("http://bad.invalid", "https://secret@bad.invalid", "https://bad.invalid/#fragment"):
            with self.assertRaises(ProviderSetupError):
                WebhookProvider(settings, {"URL": address, "KEY": "private-key"}, self.client)
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, "", {}, "https://elsewhere.invalid"))
        tls = next(handler._context for handler in HttpsClient().opener.handlers if hasattr(handler, "_context"))
        self.assertTrue(tls.check_hostname)
        self.assertEqual(tls.verify_mode, ssl.CERT_REQUIRED)

    def test_mqtt_qos_one_and_connection_errors(self):
        settings = ProviderSettings.parse("m", {
            "kind": "mqtt", "host": "broker.example.invalid", "topic": "events", "timeout_ms": 100,
        })
        mqtt = mock.Mock()
        client = mqtt.Client.return_value
        client.connect.return_value = 0
        message = client.publish.return_value
        message.rc = 0
        message.is_published.return_value = True
        reason = SimpleNamespace(value=0)

        def loop(**_):
            client.on_connect(client, None, None, reason, None)
            return 0

        client.loop.side_effect = loop
        provider = MqttProvider(settings, {}, library=mqtt)
        self.assertEqual(provider.deliver(DELIVERY), DELIVERED)
        self.assertEqual(client.publish.call_args.kwargs, {"qos": 1, "retain": False})
        self.assertEqual(json.loads(client.publish.call_args.args[1])["event_id"], NOTICE.event.event_id)
        self.assertTrue(client.tls_set_context.call_args.args[0].check_hostname)
        reason.value = 0x87
        self.assertEqual(provider.deliver(DELIVERY), Result(Outcome.PERMANENT, Failure.AUTH))
        client.connect.side_effect = ConnectionRefusedError("no connection")
        self.assertEqual(provider.deliver(DELIVERY), Result(Outcome.TRANSIENT, Failure.NETWORK))
        client.connect.side_effect = TimeoutError()
        self.assertEqual(provider.deliver(DELIVERY), Result(Outcome.TRANSIENT, Failure.TIMEOUT))

    def test_invalid_provider_configuration(self):
        for provider in (
            {"kind": "telegram", "token_env": "bad env", "chat_id_env": "CHAT"},
            {"kind": "telegram", "token_env": "TOKEN", "chat_id_env": "CHAT", "template": "{event_id.__class__}"},
            {"kind": "webhook", "url_env": "URL", "secret": "value"},
            {"kind": "mqtt", "host": "mqtt://broker.invalid", "topic": "test"},
            {"kind": "mqtt", "host": "broker.invalid", "topic": "wild/#"},
        ):
            with self.subTest(kind=provider["kind"]), self.assertRaises(ConfigError):
                ProviderSettings.parse("test", provider)


class RecordingNotificationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        example = load_platform_config("config/notifications.example.json")
        self.profile = replace(example, media=replace(example.media, directory=base),
                               notifications=replace(example.notifications, database=base / "outbox.sqlite3"))

    def test_restarted_mock_delivery_does_not_mutate_recording(self):
        report = demo(self.profile)
        self.assertEqual((report["state_before_restart"], report["state_after_restart"]), ("pending", "delivered"))
        self.assertEqual(report["network_recoveries"], 1)
        saved = Path(report["recording"]).read_bytes()
        self.assertEqual(hashlib.sha256(saved).hexdigest(), report["sha256"])
        row = SQLiteOutbox(self.profile.notifications).records()[0]
        self.assertEqual(row["recording_id"], report["recording_id"])
        self.assertEqual(row["event_id"], report["event_id"])
        self.assertEqual(row["recording_status"], "saved")

    def test_shutdown_commits_recording_then_enqueues_saved_outcome(self):
        adapters = PlatformFactory(runtime="native").open(self.profile)
        engine = adapters.engine()
        adapters.sensors["demo-sensor"].submit(Detection(Event("capture", "demo-sensor", FIXED, 0)))

        def tick_until(state):
            engine.tick()
            return engine.state is state

        wait_for(lambda: tick_until(State.RECORDING))
        engine.shutdown()

        def closed():
            engine.tick()
            return engine.closed

        wait_for(closed)
        row = SQLiteOutbox(self.profile.notifications).records()[0]
        self.assertEqual(row["recording_status"], "saved")
        inventory = adapters.drivers["storage"].store.recover()
        self.assertEqual(inventory.records[0]["recording_id"], row["recording_id"])

    def test_camera_and_storage_failures_have_distinct_unsaved_outcome(self):
        for failure in ("camera", "storage"):
            with self.subTest(failure=failure):
                outbox_config = replace(self.profile.notifications,
                                        database=self.profile.media.directory / f"{failure}.sqlite3")
                profile = replace(self.profile, notifications=outbox_config)
                adapters = PlatformFactory(runtime="native").open(profile)
                if failure == "camera":
                    adapters.drivers["camera"].start = mock.Mock(return_value=Status.INVALID)
                else:
                    adapters.drivers["storage"].store.quota_bytes = 1
                engine = adapters.engine()
                adapters.sensors["demo-sensor"].submit(Detection(Event("event", "demo-sensor", FIXED, 0)))
                outbox = SQLiteOutbox(outbox_config)

                def finished():
                    engine.tick()
                    return engine.state in (State.ERROR, State.IDLE) and bool(outbox.records())

                wait_for(finished)
                entry = outbox.records()[0]
                self.assertEqual(entry["recording_status"], "failed")
                self.assertIsNone(entry["recording_id"])
                self.assertFalse(adapters.drivers["storage"].store.recover().records)

    def test_permanent_provider_failure_preserves_verified_recording(self):
        saved = capture(self.profile)
        outbox = SQLiteOutbox(self.profile.notifications)
        provider = mock.Mock()
        provider.deliver.return_value = Result(Outcome.PERMANENT, Failure.REJECTED)
        worker = DeliveryService(outbox, self.profile.notifications, {"offline-demo": provider}, MockLink(True))
        self.assertEqual(worker.step(), 1)
        self.assertEqual(outbox.records()[0]["state"], "dead")
        self.assertEqual(hashlib.sha256(Path(saved["recording"]).read_bytes()).hexdigest(), saved["sha256"])

    def test_full_outbox_surfaces_handoff_failure_without_removing_the_recording(self):
        profile = replace(self.profile, notifications=replace(self.profile.notifications, capacity=1))
        SQLiteOutbox(profile.notifications).enqueue(Notice(EVENT), ("offline-demo",), FIXED)
        with self.assertRaisesRegex(RuntimeError, "notification handoff was incomplete"):
            capture(profile)
        self.assertEqual(len(list(profile.media.directory.glob("drone-recordings-v1/event-*/capture.y4m"))), 1)

    def test_durable_profile_requires_verified_storage(self):
        raw = json.loads(Path("config/native.example.json").read_text())
        raw["core"]["notifications_enabled"] = True
        raw["drivers"]["notifier"] = "durable-outbox"
        raw["notifications"] = {"database": "artifacts/outbox.sqlite3", "providers": {"mock": {"kind": "mock"}}}
        with self.assertRaisesRegex(ConfigError, "integrity-checked file-storage"):
            PlatformConfig.parse(raw)
