import json
import subprocess
import sys
import unittest
from dataclasses import replace
from unittest import mock

from observation.config import Config, ConfigError
from observation.hal import Event, Orientation, Reading, Status
from observation.mock import MockStorage
from observation.simulation import SimulationClock, run
from observation.state import State
from platform_adapters.configuration import PlatformConfig, load_platform_config
from platform_adapters.desktop import DesktopSensor, MockPanTilt
from platform_adapters.motion import LimitedPanTilt
from platform_adapters.raspberry_pi import detect_runtime
from platform_adapters.registry import (
    DriverRegistry, DriverSpec, InitializationError, PlatformFactory, PlatformMismatch,
    UnsupportedAdapter, default_registry,
)
from platform_adapters.sensors import Detection, DigitalEventSource, SerialEventSource, StructuredSensor


def profile(**changes):
    return PlatformConfig.desktop(Config.parse({
        "sensor_thresholds": {"sensor": None}, "recording_ms": 2, "retry_limit": 0,
        "sensor_probe_ms": 2, "notifications_enabled": True, "motor_enabled": True,
        "debounce_ms": 0, "sensor_cooldown_ms": 0, **changes,
    }))


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.factory = PlatformFactory(runtime="native")

    def test_discovery_and_static_capabilities(self):
        registry = default_registry()
        native = registry.discover("native")
        self.assertTrue(native and all(spec.build is not None for spec in native))
        self.assertTrue(all(spec.build is None for spec in registry.discover("esp32")))
        self.assertGreater(len(registry.discover()), len(native))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            registry.register(native[0])
        info = self.factory.capabilities(profile())
        self.assertTrue(info["compatible_runtime"])
        self.assertEqual(info["sensors"]["sensor"]["event_types"], ["presence"])
        self.assertIsNone(info["sensors"]["sensor"]["available"])
        self.assertTrue(info["camera"]["recording_supported"])
        self.assertFalse(info["camera"]["tracking_supported"])
        self.assertEqual(info["motor"]["pan_limits_milli"], [-1000, 1000])
        self.assertEqual(info["storage"]["capacity_bytes"], 4096)
        self.assertIsNone(info["network"]["connected"])
        self.assertEqual(info["memory"]["event_queue_capacity"], 16)
        self.assertEqual(info, json.loads(json.dumps(info)))

    def test_configuration_selects_drivers_and_keeps_legacy_core(self):
        config = load_platform_config("config/native.example.json")
        drivers = self.factory.open(config)
        self.assertIsInstance(drivers.sensors["mock-secondary"], DesktopSensor)
        self.assertIsInstance(drivers.drivers["motor"], LimitedPanTilt)
        self.assertNotIn("notifier", drivers.drivers)
        self.assertEqual(config.core["max_recording_bytes"], 1024)
        self.assertEqual(load_platform_config("config/simulation.example.json").platform, "native")
        for value in (
            None, {"platform": "unknown"},
            {"platform": "native", "gpio": {"input": 1}},
            {"platform": "native", "drivers": {"sensors": {}}},
            {"platform": "native", "drivers": {"sensors": {"mock-sensor": "!invalid!"}}},
            {"platform": "native", "drivers": {"sensors": {"mock-sensor": "mock-event"}}},
        ):
            with self.subTest(value=value), self.assertRaises(ConfigError):
                PlatformConfig.parse(value)

    def test_unverified_profiles_are_reported_but_cannot_open(self):
        for target in ("esp32", "arduino", "raspberry-pi"):
            config = load_platform_config(f"config/{target}.example.json")
            with self.subTest(target=target):
                report = self.factory.capabilities(config)
                self.assertFalse(report["compatible_runtime"])
                self.assertEqual(report["storage"]["status"], "unverified_hardware")
                self.assertFalse(report["camera"]["recording_supported"])
                self.assertFalse(report["sensors"]["sensor"]["available"])
                self.assertIsNone(report["memory"]["ram_bytes"])
                with self.assertRaises(PlatformMismatch):
                    self.factory.open(config)
        with self.assertRaisesRegex(UnsupportedAdapter, "unverified_hardware"):
            PlatformFactory(runtime="raspberry-pi").open(config)

    def test_non_pi_runtime_detection(self):
        with mock.patch("platform_adapters.raspberry_pi.sys.platform", "darwin"):
            self.assertEqual(detect_runtime(), "native")
        with mock.patch("platform_adapters.raspberry_pi.sys.platform", "linux"):
            with mock.patch("pathlib.Path.open", side_effect=OSError):
                self.assertEqual(detect_runtime(), "native")
            for content, target in (
                (b"raspberrypi,model\x00other,chip\x00", "raspberry-pi"),
                (b"vendor,unrelated\x00", "native"),
            ):
                with mock.patch("pathlib.Path.open", mock.mock_open(read_data=content)):
                    self.assertEqual(detect_runtime(), target)

    def test_missing_camera_and_unsupported_storage_fail_before_construction(self):
        builder = mock.Mock(return_value=DesktopSensor("sensor", 1))
        registry = DriverRegistry([DriverSpec("sensor", "mock-event", ("native",), builder)])
        factory = PlatformFactory(registry, runtime="native")
        config = profile()
        with self.assertRaisesRegex(UnsupportedAdapter, "camera.*unknown_driver"):
            factory.open(config)
        self.assertEqual(factory.capabilities(config)["camera"]["status"], "unknown_driver")
        registry.register(default_registry().get("camera", "mock-camera"))
        invalid = replace(config, drivers={**config.drivers, "storage": "sd-card"})
        registry.register(default_registry().get("storage", "sd-card"))
        with self.assertRaisesRegex(UnsupportedAdapter, "storage.*incompatible_driver"):
            factory.open(invalid)
        builder.assert_not_called()

    def test_driver_initialization_failure_does_not_expose_exception(self):
        factory = default_registry()
        bad = mock.Mock(side_effect=OSError("private initialization detail"))
        factory.register(DriverSpec("camera", "broken", ("native",), bad))
        factory.register(DriverSpec("camera", "wrong-type", ("native",), lambda context: object()))
        for driver in ("broken", "wrong-type"):
            config = profile()
            config = replace(config, drivers={**config.drivers, "camera": driver})
            with self.assertRaisesRegex(InitializationError, "failed to initialize") as error:
                PlatformFactory(factory, runtime="native").open(config)
            self.assertNotIn("private initialization detail", str(error.exception))

    def test_notifier_requires_network_selection(self):
        config = profile()
        drivers = {role: name for role, name in config.drivers.items() if role != "network"}
        with self.assertRaisesRegex(UnsupportedAdapter, "requires a configured network"):
            self.factory.open(replace(config, drivers=drivers))

    def test_capability_cli(self):
        output = subprocess.check_output(
            [sys.executable, "-m", "platform_adapters", "--config", "config/esp32.example.json"],
            text=True,
        )
        self.assertEqual(json.loads(output)["storage"]["status"], "unverified_hardware")


class SensorTests(unittest.TestCase):
    def setUp(self):
        self.event = Event("event-1", "sensor", None, 0)

    def test_validate_structured_fields_and_source_health(self):
        driver = DesktopSensor("sensor", 1)
        good = Detection(self.event, level=10, confidence=0.7)
        self.assertIs(driver.submit(good), Status.OK)
        self.assertIs(driver.submit(good), Status.FULL)
        driver.source.connected = False
        self.assertEqual(driver.poll(), (Status.OFFLINE, None))
        self.assertEqual(driver.submit(good), Status.OFFLINE)
        driver.source.connected = True
        self.assertEqual(driver.poll(), (Status.OK, Reading("event-1", 10, 0.7)))
        self.assertEqual(driver.poll(), (Status.IDLE, None))
        driver.submit(Detection(self.event))
        self.assertEqual(driver.poll(), (Status.OK, self.event))
        for bad_sample in (
            Detection(replace(self.event, event_id="path/name")),
            Detection(replace(self.event, sensor_id="other")),
            Detection(replace(self.event, monotonic_ms=-1)),
            Detection(replace(self.event, observed_at_utc_ms=2**53)),
            Detection(replace(self.event, schema_version=True)),
            replace(good, event_type="direction"),
            replace(good, confidence=float("nan")),
            replace(good, confidence=1.5),
            replace(good, level=True),
        ):
            with self.subTest(sample=bad_sample):
                driver.submit(bad_sample)
                self.assertEqual(driver.poll(), (Status.INVALID, None))

    def test_digital_edges_and_status_propagation(self):
        digital = mock.Mock()
        digital.read_level.side_effect = [
            (Status.OK, True), (Status.OK, False), (Status.OK, False), (Status.OFFLINE, None),
            (Status.OK, 0), (Status.OK, True), (Status.OK, False),
        ]
        clock = SimulationClock()
        source = DigitalEventSource(digital, "sensor", clock, active_level=False)
        sensor = StructuredSensor(source, "sensor")
        self.assertEqual(sensor.poll(), (Status.IDLE, None))
        status, first = sensor.poll()
        self.assertIs(status, Status.OK)
        self.assertEqual(first.level, 1)
        self.assertEqual(sensor.poll(), (Status.IDLE, None))
        self.assertEqual(sensor.poll(), (Status.OFFLINE, None))
        self.assertEqual(sensor.poll(), (Status.INVALID, None))
        self.assertEqual(sensor.poll(), (Status.IDLE, None))
        self.assertNotEqual(sensor.poll()[1].sample_id, first.sample_id)

    def test_serial_is_bounded_with_injected_decoder_and_reset(self):
        transport = mock.Mock()
        transport.read.side_effect = [
            (Status.OK, b"\x01"), (Status.OK, b"too long"), (Status.IDLE, b""),
            (Status.OFFLINE, b""), OSError("disconnected"),
        ]
        decoder = mock.Mock()
        decoder.feed.side_effect = [(Status.OK, Detection(self.event)), (Status.IDLE, None)]
        sensor = StructuredSensor(SerialEventSource(transport, decoder, chunk_bytes=2), "sensor")
        self.assertEqual(sensor.poll(), (Status.OK, self.event))
        self.assertEqual(sensor.poll(), (Status.INVALID, None))
        self.assertEqual(sensor.poll(), (Status.IDLE, None))
        self.assertEqual(sensor.poll(), (Status.OFFLINE, None))
        self.assertEqual(sensor.poll(), (Status.FAULT, None))
        self.assertEqual(transport.read.call_args_list, [mock.call(2)] * 5)
        self.assertEqual(decoder.feed.call_args_list, [mock.call(b"\x01"), mock.call(b"")])
        self.assertEqual(decoder.reset.call_count, 3)


class AdapterIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.clock = SimulationClock()
        self.factory = PlatformFactory(runtime="native")

    def advance(self, engine, ticks):
        for _ in range(ticks):
            engine.tick()
            self.clock.now += 1

    def test_end_to_end_disconnection_recovery_record_and_notify(self):
        config = profile(simulation_online=True)
        adapters = self.factory.open(config)
        engine = adapters.engine(clock=self.clock)
        sensor = adapters.sensors["sensor"]
        sensor.source.connected = False
        self.advance(engine, 2)
        report = self.factory.capabilities(config, adapters=adapters, health=engine.health())
        self.assertFalse(report["sensors"]["sensor"]["available"])
        self.assertTrue(report["network"]["connected"])
        sensor.source.connected = True
        sensor.submit(Detection(Event("sample", "sensor", self.clock.utc_ms(), self.clock.now)))
        self.advance(engine, 15)
        self.assertEqual(len(adapters.drivers["storage"].records), 1)
        self.assertEqual(len(adapters.drivers["notifier"].sent), 1)
        report = self.factory.capabilities(config, adapters=adapters, health=engine.health())
        self.assertTrue(report["camera"]["available"])
        self.assertTrue(report["sensors"]["sensor"]["available"])

    def test_unavailable_storage_does_not_notify_and_offline_link_is_reported(self):
        class OfflineStorage(MockStorage):
            def save(self, event, recording):
                return Status.OFFLINE

        registry = default_registry()
        registry.register(DriverSpec("storage", "offline-test", ("native",), lambda ctx: OfflineStorage(128)))
        factory = PlatformFactory(registry, runtime="native")
        config = profile()
        config = replace(config, drivers={**config.drivers, "storage": "offline-test"})
        adapters = factory.open(config)
        engine = adapters.engine(clock=self.clock)
        adapters.sensors["sensor"].submit(Detection(Event("sample", "sensor", None, 0)))
        self.advance(engine, 15)
        health = engine.health()
        report = factory.capabilities(config, adapters=adapters, health=health)
        self.assertFalse(report["storage"]["available"])
        self.assertFalse(report["network"]["connected"])
        self.assertEqual(health["recent_errors"][-1]["error_code"], "STORAGE_OFFLINE")
        self.assertFalse(adapters.drivers["notifier"].sent)

    def test_motion_is_independent_and_emergency_stop_reaches_both_axes(self):
        config = profile(camera_enabled=False, storage_enabled=False)
        adapters = self.factory.open(config)
        engine = adapters.engine(clock=self.clock)
        motor = adapters.drivers["motor"]
        self.advance(engine, 1)
        self.assertEqual(engine.move_camera(1, tilt_milli=1001), Status.INVALID)
        self.assertEqual(engine.move_camera(12, tilt_milli=-30), Status.OK)
        self.assertEqual(motor.orientation, Orientation(12, -30))
        self.assertEqual(engine.move_camera(20), Status.OK)
        self.assertEqual(motor.orientation, Orientation(20, -30))
        engine.emergency_stop()
        self.assertEqual(engine.state, State.EMERGENCY_STOP)
        self.assertTrue(motor.driver.stopped)
        self.assertEqual(motor.move_to(Orientation(0, 0)), Status.DISABLED)
        self.assertEqual(engine.move_camera(0, tilt_milli=0), Status.DISABLED)
        self.assertEqual(engine.reset(), Status.OK)
        self.advance(engine, 1)
        self.assertEqual(engine.move_camera(0, tilt_milli=0), Status.OK)

    def test_motion_reset_remains_locked_until_stop_confirmation(self):
        backend = mock.Mock(wraps=MockPanTilt())
        backend.emergency_stop.side_effect = (Status.BUSY, Status.OK)
        motor = LimitedPanTilt(backend, (-1, 1), (-1, 1))
        self.assertEqual(motor.move(1), Status.DISABLED)
        self.assertEqual(motor.emergency_stop(), Status.BUSY)
        self.assertEqual(motor.reset(), Status.DISABLED)
        self.assertEqual(motor.move_to(Orientation(0, 0)), Status.DISABLED)
        self.assertEqual(motor.emergency_stop(), Status.OK)
        self.assertEqual(motor.reset(), Status.OK)

    def test_desktop_demo_moves_manually_and_observes(self):
        config = load_platform_config("config/native.example.json")
        result = run(config, orientation=(30, -50))
        self.assertEqual(result["commanded_orientation"], {"pan_milli": 30, "tilt_milli": -50})
        self.assertEqual(len(result["recorded"]), 3)
        self.assertTrue(result["health"]["closed"])
        self.assertFalse(result["capabilities"]["camera"]["tracking_supported"])
