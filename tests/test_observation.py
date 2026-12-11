import json
from pathlib import Path
import subprocess
import sys
import unittest

from jsonschema import Draft202012Validator

from observation.hal import Event, Status
from observation.mock import (
    MockCamera,
    MockMotor,
    MockNotifier,
    MockSensor,
    MockStorage,
    MockWatchdog,
)

ROOT = Path(__file__).resolve().parents[1]
EVENT = Event("test-1", "sensor-1", None, 12)


class MockTests(unittest.TestCase):
    def test_sensor_recovers_without_losing_event(self):
        sensor = MockSensor([EVENT])
        sensor.faulted = True
        self.assertEqual(sensor.poll(), (Status.FAULT, None))
        sensor.faulted = False
        self.assertEqual(sensor.poll(), (Status.OK, EVENT))
        self.assertEqual(sensor.poll(), (Status.IDLE, None))

    def test_camera_lifecycle(self):
        camera = MockCamera()
        self.assertEqual(camera.stop(), (Status.IDLE, None))
        self.assertEqual(camera.start(EVENT), Status.OK)
        self.assertEqual(camera.start(EVENT), Status.BUSY)
        self.assertEqual(camera.stop(), (Status.OK, b"mock recording"))
        self.assertEqual(camera.stop(), (Status.IDLE, None))

    def test_storage_rejects_duplicates_and_full_writes(self):
        storage = MockStorage(3)
        self.assertEqual(storage.save(EVENT, b"four"), Status.FULL)
        self.assertEqual(storage.remaining, 3)
        self.assertEqual(storage.save(EVENT, b"abc"), Status.OK)
        self.assertEqual(storage.save(EVENT, b"abc"), Status.INVALID)
        self.assertEqual(storage.save(Event("other", "sensor-1", None, 13), b"a"), Status.FULL)
        self.assertEqual(storage.records, {EVENT.event_id: (EVENT, b"abc")})
        self.assertEqual(storage.remaining, 0)

    def test_motor_limits_and_emergency_stop(self):
        motor = MockMotor(-20, 20)
        self.assertEqual(motor.move(-20), Status.OK)
        self.assertEqual(motor.move(-21), Status.INVALID)
        self.assertEqual(motor.position, -20)
        self.assertEqual(motor.emergency_stop(), Status.OK)
        self.assertEqual(motor.move(0), Status.DISABLED)
        self.assertEqual(motor.position, -20)

    def test_offline_notifications_and_mock_watchdog(self):
        notifier = MockNotifier()
        self.assertEqual(notifier.send(EVENT), Status.OFFLINE)
        self.assertEqual(notifier.sent, [])
        notifier.online = True
        self.assertEqual(notifier.send(EVENT), Status.OK)
        self.assertEqual(notifier.sent, [EVENT])
        watchdog = MockWatchdog()
        self.assertEqual(watchdog.feed(), Status.OK)
        self.assertEqual(watchdog.feeds, 1)

    def test_simulation_event_matches_schema(self):
        schema = json.loads((ROOT / "schemas/event-v1.schema.json").read_text())
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema)
        output = subprocess.check_output(
            [sys.executable, "-m", "observation"], cwd=ROOT, text=True
        )
        event = json.loads(output)
        validator.validate(event)
        validator.validate({**event, "observed_at_utc_ms": None})
        for changes in (
            {"schema_version": 2},
            {"event_id": "bad/id"},
            {"sensor_id": "bad\n"},
            {"monotonic_ms": -1},
            {"monotonic_ms": 2**53},
            {"unknown_field": 0},
        ):
            with self.subTest(changes=changes):
                self.assertFalse(validator.is_valid({**event, **changes}))


if __name__ == "__main__":
    unittest.main()
