import tempfile
import unittest
from collections import deque
from pathlib import Path

from observation.config import Config, ConfigError, load_config
from observation.engine import Clock, Engine
from observation.hal import Event, Reading, Status
from observation.mock import MockCamera, MockMotor, MockNotifier, MockSensor, MockStorage, MockWatchdog
from observation.simulation import SimulationClock, run
from observation.state import State, can_transition


class ScriptedCamera(MockCamera):
    def __init__(self, starts=(), stops=()):
        super().__init__()
        self.starts = deque(starts)
        self.stops = deque(stops)
        self.calls = []

    def start(self, event):
        self.calls.append("start")
        if self.starts:
            return self.starts.popleft()
        return super().start(event)

    def stop(self):
        self.calls.append("stop")
        if self.stops:
            return self.stops.popleft()
        return super().stop()


class ScriptedStorage(MockStorage):
    def __init__(self, *responses):
        super().__init__(200)
        self.responses = deque(responses)
        self.calls = 0

    def save(self, event, recording):
        self.calls += 1
        if self.responses:
            result = self.responses.popleft()
            if result is not Status.OK:
                return result
        return super().save(event, recording)


class ScriptedMotor(MockMotor):
    def __init__(self, *stops):
        super().__init__(-10, 10)
        self.stops = deque(stops)

    def emergency_stop(self):
        if self.stops:
            return self.stops.popleft()
        return super().emergency_stop()


class ConfigTests(unittest.TestCase):
    def test_config_reads_defaults_and_examples(self):
        self.assertEqual(Config.parse({})["queue_capacity"], 16)
        self.assertEqual(load_config("config/simulation.example.json").platform, "mock")
        self.assertEqual(Config.parse({"storage_capacity_bytes": 14})["max_recording_bytes"], 14)

    def test_rejects_invalid_fields_without_echoing_values(self):
        for value, message in (
            ([], "JSON object"),
            ({"platform": "arduino"}, "platform"),
            ({"gpio": {"pin": 1}}, "gpio"),
            ({"secret": "secret value"}, "unknown field"),
            ({"queue_capacity": 0}, "queue_capacity"),
            ({"retry_limit": True}, "retry_limit"),
            ({"motor_enabled": 1}, "motor_enabled"),
            ({"motor_min_milli": 3, "motor_max_milli": 2}, "motor_min_milli"),
            ({"storage_capacity_bytes": 1, "max_recording_bytes": 2}, "max_recording_bytes"),
            ({"camera_enabled": False}, "camera and storage"),
            ({"sensor_thresholds": {}}, "1 to 16"),
            ({"sensor_thresholds": {"bad/id": 2}}, "identifier"),
            ({"sensor_thresholds": {"x": 0.5}}, "32-bit"),
        ):
            with self.subTest(value=value), self.assertRaisesRegex(ConfigError, message):
                Config.parse(value)

    def test_bad_config_files(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            with self.assertRaisesRegex(ConfigError, "could not be read"):
                load_config(path)
            for data, message in (
                ("{", "could not be read"),
                ('{"retry_limit":1,"retry_limit":2}', "duplicate"),
                (" " * 65537, "exceeds"),
            ):
                path.write_text(data)
                with self.assertRaisesRegex(ConfigError, message):
                    load_config(path)


class EngineTests(unittest.TestCase):
    def setUp(self):
        # Capture diagnostics without configuring global logging.
        self.enter_log_capture = self.assertLogs("observation.engine", level="INFO")
        self.logs = self.enter_log_capture.__enter__()
        self.addCleanup(self.enter_log_capture.__exit__, None, None, None)
        self.clock = SimulationClock()

    def make(self, *, camera=None, storage=None, motor=None, notifier=None, watchdog=None, **overrides):
        settings = {
            "recording_ms": 3, "debounce_ms": 0, "sensor_cooldown_ms": 0,
            "retry_backoff_ms": 2, "operation_timeout_ms": 4, "sensor_probe_ms": 3,
            **overrides,
        }
        config = Config.parse(settings)
        self.sensors = {name: MockSensor() for name in config.sensor_thresholds}
        self.camera = camera if camera is not None else MockCamera()
        self.storage = storage if storage is not None else MockStorage(200)
        self.motor = motor if motor is not None else MockMotor(-1000, 1000)
        self.notifier = notifier if notifier is not None else MockNotifier()
        self.watchdog = watchdog if watchdog is not None else MockWatchdog()
        self.engine = Engine(
            config, self.sensors, camera=self.camera, storage=self.storage, motor=self.motor,
            notifier=self.notifier, watchdog=self.watchdog, clock=self.clock,
        )
        self.tick()
        return self.engine

    def tick(self, count=1):
        for _ in range(count):
            self.engine.tick()
            self.clock.now += 1

    def until(self, predicate):
        for _ in range(150):
            if predicate():
                return
            self.tick()
        self.fail(self.engine.health())

    def inject(self, id="one", sensor="mock-sensor", level=1):
        self.sensors[sensor].events.append(Reading(id, level))

    def codes(self):
        return [record["error_code"] for record in self.engine.health()["recent_errors"]]

    def test_transitions_and_adapter_configuration(self):
        engine = self.make()
        self.assertTrue(can_transition(State.RECORDING, State.EMERGENCY_STOP))
        with self.assertRaisesRegex(ValueError, "invalid transition"):
            engine._transition(State.SAVING)
        with self.assertRaisesRegex(ValueError, "sensor adapters"):
            Engine(Config.parse({}), {})
        with self.assertRaisesRegex(ValueError, "requires an adapter"):
            Engine(Config.parse({}), {"mock-sensor": MockSensor()})
        self.assertIsInstance(Clock().utc_ms(), int)
        self.assertIsInstance(Clock().monotonic_ms(), int)

    def test_simultaneous_events_overflow_consecutive_and_unique(self):
        engine = self.make(
            queue_capacity=1, sensor_thresholds={"a": None, "b": None}, observation_ms=2,
        )
        self.inject("same", "a")
        self.inject("same", "b")
        self.tick()
        self.assertEqual(engine.health()["queue"]["dropped"], 1)
        self.inject("another", "a")
        self.tick(25)
        records = [event for event, _ in self.storage.records.values()]
        self.assertEqual(len(records), 2)
        self.assertEqual({event.sensor_id for event in records}, {"a", "b"})
        self.assertNotEqual(records[0].event_id, records[1].event_id)
        self.assertEqual(records[0].observed_at_utc_ms, 1760000000001)
        self.assertEqual(records[0].monotonic_ms, 1)
        self.assertEqual(engine.state, State.IDLE)
        self.assertGreater(self.watchdog.feeds, 0)

    def test_simultaneous_accepted_events_share_timestamp_and_serialize_capture(self):
        camera = ScriptedCamera()
        self.make(camera=camera, sensor_thresholds={"a": None, "b": None}, queue_capacity=2)
        self.inject("same", "a")
        self.inject("same", "b")
        self.tick(25)
        events = [event for event, _ in self.storage.records.values()]
        self.assertEqual(len(events), 2)
        self.assertEqual({event.monotonic_ms for event in events}, {1})
        self.assertEqual(camera.calls, ["start", "stop", "start", "stop"])

    def test_storage_retry_exhaustion_skips_notification_and_next_event_succeeds(self):
        storage = ScriptedStorage(Status.OFFLINE, Status.FAULT)
        engine = self.make(
            storage=storage, retry_limit=1, notifications_enabled=True, notifier=MockNotifier(True),
        )
        self.inject()
        self.tick(20)
        self.assertFalse(self.notifier.sent)
        self.assertEqual(engine.state, State.IDLE)
        self.assertEqual(self.codes(), ["STORAGE_OFFLINE", "STORAGE_FAULT"])
        self.inject("next")
        self.tick(20)
        self.assertEqual(len(storage.records), 1)
        self.assertEqual(len(self.notifier.sent), 1)

    def test_motor_reset_failure_stays_latched(self):
        class BrokenResetMotor(MockMotor):
            def reset(self):
                return Status.FAULT

        motor = BrokenResetMotor(-10, 10)
        engine = self.make(motor=motor, motor_enabled=True)
        engine.emergency_stop()
        self.assertEqual(engine.reset(), Status.FAULT)
        self.assertEqual(engine.state, State.EMERGENCY_STOP)
        self.assertEqual(engine.move_camera(0), Status.DISABLED)
        self.assertIn("RESET_FAILED", self.codes())

    def test_threshold_dedup_debounce_and_cooldown(self):
        engine = self.make(
            sensor_thresholds={"mock-sensor": 5}, debounce_ms=2, sensor_cooldown_ms=5,
            dedup_ms=12, dedup_capacity=2,
        )
        self.inject("low", level=4)
        self.tick()
        self.inject("first", level=5)
        self.tick()
        self.inject("first", level=5)
        self.tick()
        self.inject("cooldown", level=5)
        self.tick()
        self.inject("debounced", level=5)
        self.tick()
        self.tick(2)
        self.inject("second", level=5)
        self.tick(20)
        self.assertEqual(len(self.storage.records), 2)
        self.assertLessEqual(len(engine.recent_ids), 2)
        self.inject("second", level=5)
        self.tick(12)
        self.assertEqual(len(self.storage.records), 3)

    def test_bad_samples_and_unsynchronized_clock(self):
        self.clock.utc_ms = lambda: -1
        self.make()
        self.sensors["mock-sensor"].events.extend(
            [None, Reading("id", True), Reading("bad/id", 1), Event("old", "x", None, 0)]
        )
        self.tick(20)
        self.assertEqual(self.codes(), ["INVALID_SAMPLE"] * 3)
        event, _ = next(iter(self.storage.records.values()))
        self.assertIsNone(event.observed_at_utc_ms)

    def test_sensor_disconnect_recovers_without_disabling_other_sensors(self):
        engine = self.make(sensor_thresholds={"a": None, "b": None})
        self.sensors["a"].faulted = True
        self.inject("a", "a")
        self.inject("b", "b")
        self.tick(2)
        self.assertEqual(engine.health()["adapters"]["sensors"], {"a": False, "b": True})
        self.assertIn("SENSOR_UNAVAILABLE", self.codes())
        self.sensors["a"].faulted = False
        self.tick(20)
        self.assertEqual(len(self.storage.records), 2)
        self.assertTrue(engine.health()["adapters"]["sensors"]["a"])

    def test_camera_retry_and_timeout(self):
        camera = ScriptedCamera(starts=[Status.FAULT, *([Status.BUSY] * 4)])
        engine = self.make(camera=camera)
        self.inject()
        self.tick(35)
        self.assertEqual(len(self.storage.records), 1)
        self.assertEqual(engine.state, State.IDLE)
        self.assertEqual(self.codes(), ["CAMERA_START_FAULT", "CAMERA_START_TIMEOUT"])

    def test_camera_exhausted_and_explicit_error_reset(self):
        camera = ScriptedCamera(starts=[Status.FAULT] * 3)
        engine = self.make(camera=camera, motor_enabled=True)
        self.inject()
        self.until(lambda: engine.state is State.ERROR)
        self.assertEqual(engine.reset(), Status.BUSY)
        self.tick()
        self.assertEqual(engine.reset(), Status.OK)
        self.assertEqual(engine.move_camera(0), Status.DISABLED)
        self.tick()
        self.assertEqual(engine.move_camera(0), Status.OK)
        self.inject("retry")
        self.tick(12)
        self.assertEqual(len(self.storage.records), 1)

    def test_failed_stop_keeps_error_latched_when_cleanup_fails(self):
        camera = ScriptedCamera(stops=[(Status.FAULT, None)] * 8)
        engine = self.make(camera=camera, retry_limit=1, watchdog_enabled=True)
        self.inject()
        self.tick(30)
        self.assertEqual(engine.state, State.ERROR)
        self.assertIn("CLEANUP_FAILED", self.codes())
        feeds = self.watchdog.feeds
        self.tick(10)
        self.assertEqual(self.watchdog.feeds, feeds)
        self.assertEqual(engine.reset(), Status.BUSY)
        engine.shutdown()
        self.until(lambda: engine.closed)
        self.assertIn("SHUTDOWN_TIMEOUT", self.codes())

    def test_bad_and_oversize_recordings(self):
        for payload, code in ((None, "CAMERA_STOP_INVALID"), (b"oversize", "CAMERA_STOP_FULL")):
            camera = ScriptedCamera(stops=[(Status.OK, payload)])
            engine = self.make(camera=camera, max_recording_bytes=2)
            self.inject()
            self.tick(12)
            self.assertIn(code, self.codes())
            self.assertEqual(engine.state, State.IDLE)
            self.assertFalse(self.storage.records)

    def test_storage_retry_recovers_and_full_exits_without_retry(self):
        storage = ScriptedStorage(Status.OFFLINE, Status.OK, Status.FULL)
        self.make(storage=storage, notifications_enabled=True)
        self.inject()
        self.inject("two")
        self.tick(40)
        self.assertEqual(len(storage.records), 1)
        self.assertEqual(storage.calls, 3)
        self.assertIn("STORAGE_OFFLINE", self.codes())
        self.assertIn("STORAGE_FULL", self.codes())
        self.assertIn("NOTIFIER_OFFLINE", self.codes())

    def test_offline_notification_exhaustion_keeps_capture_and_applies_cooldown(self):
        engine = self.make(notifications_enabled=True)
        self.inject()
        self.tick(30)
        self.assertEqual(len(self.storage.records), 1)
        self.assertEqual(self.codes(), ["NOTIFIER_OFFLINE"] * 3)
        self.notifier.online = True
        self.inject("two")
        self.tick(20)
        self.assertEqual(len(self.storage.records), 2)
        self.assertFalse(self.notifier.sent)
        self.assertEqual(engine.state, State.IDLE)

    def test_metadata_only_success_and_watchdog_failure(self):
        class BrokenWatchdog:
            def feed(self):
                raise RuntimeError("secret token")
        self.make(
            camera_enabled=False, storage_enabled=False, notifications_enabled=True,
            notifier=MockNotifier(True), watchdog=BrokenWatchdog(),
        )
        self.inject()
        self.tick(10)
        self.assertEqual(len(self.notifier.sent), 1)
        self.assertEqual(self.codes(), ["WATCHDOG_FEED_FAILED"])
        self.assertFalse(any("secret token" in str(record.__dict__) for record in self.logs.records))

    def test_emergency_stop_prioritizes_motor_and_requires_reset(self):
        motor = ScriptedMotor(Status.BUSY)
        engine = self.make(motor=motor, motor_enabled=True, motor_min_milli=-10, motor_max_milli=10)
        self.assertEqual(engine.move_camera(11), Status.INVALID)
        self.assertEqual(engine.move_camera(10), Status.OK)
        self.assertEqual(engine.reset(), Status.DISABLED)
        self.inject()
        self.until(lambda: engine.state is State.RECORDING)
        self.inject("queued")
        self.tick()
        engine.emergency_stop()
        engine.emergency_stop()
        self.assertEqual(engine.state, State.EMERGENCY_STOP)
        self.assertEqual(engine.health()["queue"]["size"], 0)
        self.assertEqual(engine.move_camera(0), Status.DISABLED)
        self.assertEqual(engine.reset(), Status.BUSY)
        self.tick()
        self.assertTrue(motor.stopped)
        self.assertTrue(self.camera.recording)
        self.tick()
        self.assertFalse(self.camera.recording)
        self.assertEqual(engine.reset(), Status.OK)
        self.tick()
        self.assertEqual(engine.move_camera(0), Status.OK)
        self.assertFalse(self.storage.records)

    def test_motor_stop_exhaustion_fails_closed(self):
        motor = ScriptedMotor(Status.FAULT)
        engine = self.make(motor=motor, motor_enabled=True, retry_limit=0)
        engine.emergency_stop()
        self.assertIn("CLEANUP_FAILED", self.codes())
        self.assertEqual(engine.reset(), Status.BUSY)
        self.assertEqual(engine.move_camera(0), Status.DISABLED)

    def test_shutdown_finalizes_capture_with_storage_backoff(self):
        storage = ScriptedStorage(Status.OFFLINE, Status.OK)
        engine = self.make(storage=storage, motor_enabled=True, notifications_enabled=True, recording_ms=100)
        self.inject()
        self.until(lambda: engine.state is State.RECORDING)
        self.inject("discard")
        self.tick()
        engine.shutdown()
        engine.shutdown()
        self.until(lambda: engine.closed)
        self.assertEqual(len(storage.records), 1)
        self.assertTrue(self.motor.stopped)
        self.assertFalse(self.camera.recording)
        self.assertFalse(self.notifier.sent)
        self.assertEqual(engine.health()["queue"]["size"], 0)
        self.tick()

    def test_shutdown_handles_pending_camera_start(self):
        camera = ScriptedCamera(starts=[Status.BUSY])
        engine = self.make(camera=camera)
        self.inject()
        self.until(lambda: "start" in camera.calls)
        engine.shutdown()
        self.until(lambda: engine.closed)
        self.assertEqual(camera.calls, ["start", "stop"])

    def test_simulation(self):
        result = run(Config.parse({}))
        self.assertTrue(result["health"]["closed"])
        self.assertEqual(len(result["recorded"]), 2)
        with self.assertRaisesRegex(RuntimeError, "tick budget"):
            run(Config.parse({"simulation_max_ticks": 1}))


if __name__ == "__main__":
    unittest.main()
