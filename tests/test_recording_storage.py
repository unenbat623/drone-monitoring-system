import errno
import hashlib
import io
import json
import os
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event as Signal
from unittest import mock

from jsonschema import Draft202012Validator

from observation.config import ConfigError
from observation.hal import Event, Status
from observation.media.__main__ import run
from observation.media.camera import CameraUnavailable, OpenCVFrames, RecordingCamera, SyntheticFrames
from observation.media.format import FORMAT, VIDEO, InvalidMedia, Y4MEncoder, inspect_y4m
from observation.media.metadata import CaptureInfo, RecordedBytes
from observation.media.storage import METADATA, FileStorage, RecordingStore
from observation.simulation import SimulationClock
from observation.state import State
from platform_adapters.configuration import PlatformConfig, load_platform_config
from platform_adapters.registry import PlatformFactory
from platform_adapters.sensors import Detection

SCHEMA = json.loads(Path("schemas/recording-v1.schema.json").read_text())
EVENT = Event("CON", "sensor", 1760000000000, 0)


def await_result(operation):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        result = operation()
        status = result[0] if isinstance(result, tuple) else result
        if status is not Status.BUSY:
            return result
        time.sleep(0.001)
    raise AssertionError("worker did not finish")


def wait_for(predicate):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.001)
    raise AssertionError("condition was not met")


def payload(event, recording_id="a" * 32):
    stream = io.BytesIO()
    encoder = Y4MEncoder(stream, 2, 2, 10, 256)
    encoder.append(b"\x00\x01\x02\x03")
    return RecordedBytes(encoder.finish(), CaptureInfo(
        event.event_id, recording_id, event.sensor_id, "test-camera",
        1760000000000, 1760000001000,
    ))


def camera(source=None, **overrides):
    return RecordingCamera(
        source if source is not None else SyntheticFrames(2, 2), "test-camera",
        **{"width": 2, "height": 2, "fps": 30, "duration_ms": 100, "max_bytes": 1024,
           "clock": SimulationClock(), **overrides},
    )


class CameraTests(unittest.TestCase):
    def test_recording_lifecycle_and_timestamp(self):
        clock = SimulationClock()
        driver = camera(clock=clock, disk_spool=True)
        self.assertEqual(driver.stop(), (Status.IDLE, None))
        self.assertEqual(await_result(lambda: driver.start(EVENT)), Status.OK)
        self.assertEqual(driver.health()["state"], "recording")
        self.assertEqual(driver.start(replace(EVENT, event_id="other")), Status.BUSY)
        clock.now = 12
        status, recorded = await_result(driver.stop)
        self.assertEqual(status, Status.OK)
        self.assertEqual(recorded.info.event_id, EVENT.event_id)
        self.assertEqual(recorded.info.started_at_utc_ms, 1760000000000)
        self.assertEqual(recorded.info.ended_at_utc_ms, 1760000000012)
        self.assertEqual(recorded.info.recording_format, FORMAT)
        self.assertEqual(inspect_y4m(io.BytesIO(recorded)), (len(recorded), hashlib.sha256(recorded).hexdigest()))
        self.assertEqual(driver.health(), {"state": "idle", "status": "OK"})
        self.assertEqual(await_result(lambda: driver.start(EVENT)), Status.OK)
        _, second = await_result(driver.stop)
        self.assertNotEqual(recorded.info.recording_id, second.info.recording_id)

    def test_blocking_open_cannot_block_cooperative_start_or_stop(self):
        release = Signal()
        source = mock.Mock()
        source.open.side_effect = lambda: release.wait(3)
        driver = camera(source)
        try:
            self.assertEqual(driver.start(EVENT), Status.BUSY)
            self.assertEqual(driver.health()["state"], "starting")
            self.assertEqual(driver.stop(), (Status.BUSY, None))
            self.assertEqual(driver.health()["state"], "stopping")
        finally:
            release.set()
        self.assertEqual(await_result(driver.stop), (Status.IDLE, None))
        source.close.assert_called_once()

    def test_unavailable_camera_frame_error_and_encoding_limit(self):
        source = mock.Mock()
        source.open.side_effect = CameraUnavailable()
        driver = camera(source)
        self.assertEqual(await_result(lambda: driver.start(EVENT)), Status.OFFLINE)
        source.close.assert_called_once()
        source.reset_mock(side_effect=True)
        source.open.side_effect = None
        source.read.return_value = b"wrong size"
        driver = camera(source)
        self.assertEqual(await_result(lambda: driver.start(EVENT)), Status.INVALID)
        driver = camera(max_bytes=1)
        self.assertEqual(await_result(lambda: driver.start(EVENT)), Status.FULL)
        with self.assertRaises(InvalidMedia):
            inspect_y4m(io.BytesIO(b"not media"))
        with self.assertRaises(InvalidMedia):
            inspect_y4m(io.BytesIO(payload(EVENT)[:-1]))

    def test_disconnect_after_capture_starts(self):
        source = mock.Mock()
        source.read.side_effect = [b"1234", CameraUnavailable()]
        driver = camera(source)
        self.assertEqual(await_result(lambda: driver.start(EVENT)), Status.OK)
        wait_for(lambda: driver.health()["state"] == "finished")
        self.assertEqual(driver.stop(), (Status.OFFLINE, None))
        source.close.assert_called_once()

    def test_usb_adapter_api_and_unavailable_device_with_fake_opencv(self):
        cv = mock.Mock()
        device = cv.VideoCapture.return_value
        device.isOpened.return_value = True
        device.read.return_value = (True, object())
        cv.resize.return_value.tobytes.return_value = b"abcd"
        source = OpenCVFrames(3, 2, 2, library=cv)
        driver = camera(source)
        self.assertEqual(await_result(lambda: driver.start(EVENT)), Status.OK)
        self.assertEqual(await_result(driver.stop)[0], Status.OK)
        cv.VideoCapture.assert_called_once_with(3)
        device.release.assert_called_once()
        device.isOpened.return_value = False
        self.assertEqual(await_result(lambda: driver.start(EVENT)), Status.OFFLINE)


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name) / "space ü" / "capture area"
        self.clock = SimulationClock()

    def store(self, **overrides):
        return RecordingStore(
            self.directory, **{"quota_bytes": 32768, "max_records": 4, "clock": self.clock, **overrides}
        )

    def test_commit_verified_json_and_idempotent_event_mapping(self):
        store = self.store()
        recording = payload(EVENT)
        self.assertEqual(store.save(EVENT, recording), Status.OK)
        self.assertEqual(store.save(EVENT, recording), Status.OK)
        self.assertEqual(store.save(EVENT, payload(EVENT, "b" * 32)), Status.INVALID)
        other = replace(EVENT, event_id="two")
        self.assertEqual(store.save(other, payload(other)), Status.INVALID)
        inventory = self.store().recover()
        self.assertEqual(inventory.corrupt, 0)
        self.assertEqual(len(inventory.records), 1)
        self.assertGreater(inventory.free_bytes, 0)
        metadata = next(store.namespace.glob(f"event-*/{METADATA}"))
        data = json.loads(metadata.read_text())
        Draft202012Validator.check_schema(SCHEMA)
        Draft202012Validator(SCHEMA).validate(data)
        self.assertEqual(data["event_id"], EVENT.event_id)
        self.assertEqual(data["sensor_id"], EVENT.sensor_id)
        self.assertEqual(data["sha256"], hashlib.sha256((metadata.parent / VIDEO).read_bytes()).hexdigest())
        self.assertEqual(data["file_size"], (metadata.parent / VIDEO).stat().st_size)
        self.assertNotIn(EVENT.event_id, metadata.parent.name)

    def test_invalid_format_and_tampering_are_rejected(self):
        store = self.store()
        good = payload(EVENT)
        self.assertEqual(store.save(EVENT, b"not a recording"), Status.INVALID)
        self.assertEqual(store.save(EVENT, RecordedBytes(b"not Y4M", good.info)), Status.INVALID)
        self.assertEqual(store.save(EVENT, RecordedBytes(good, replace(good.info, recording_format="mp4"))), Status.INVALID)
        self.assertEqual(store.save(EVENT, good), Status.OK)
        entry = next(store.namespace.glob("event-*"))
        file = entry / VIDEO
        file.write_bytes(good[:-1] + bytes([good[-1] ^ 1]))
        self.assertEqual(store.recover().corrupt, 1)
        self.assertEqual(store.save(EVENT, good), Status.INVALID)
        file.write_bytes(good[:-1])
        self.assertEqual(store.recover().corrupt, 1)
        file.write_bytes(good)
        (entry / METADATA).write_text('{"schema_version":1,"schema_version":1}')
        self.assertEqual(store.recover().corrupt, 1)
        self.assertTrue(file.exists())

    def test_byte_quota_record_quota_and_minimum_free_space(self):
        store = self.store(quota_bytes=70)
        self.assertEqual(store.save(EVENT, payload(EVENT)), Status.FULL)
        space = mock.Mock(free=4096)
        with mock.patch("observation.media.storage.shutil.disk_usage", return_value=space):
            self.assertEqual(self.store(min_free_bytes=4096).save(EVENT, payload(EVENT)), Status.FULL)
        store = self.store(max_records=1)
        other = replace(EVENT, event_id="two")
        self.assertEqual(store.save(EVENT, payload(EVENT)), Status.OK)
        self.assertEqual(store.save(other, payload(other, "b" * 32)), Status.FULL)
        self.assertEqual(len(store.recover().records), 1)

    def test_retention_and_eviction_preserve_unrelated_files(self):
        store = self.store(retention_ms=100, max_records=1)
        first = payload(EVENT)
        self.assertEqual(store.save(EVENT, first), Status.OK)
        stray = store.namespace / "unrelated.txt"
        stray.write_text("keep")
        pending = store.namespace / f"pending-{'b' * 32}"
        pending.mkdir()
        (pending / "unrelated.txt").write_text("keep")
        self.clock.now = 200
        second = replace(EVENT, event_id="two")
        self.assertEqual(store.save(second, payload(second, "c" * 32)), Status.OK)
        self.assertEqual([entry["event_id"] for entry in store.recover().records], ["two"])
        self.assertEqual(stray.read_text(), "keep")
        # An unrelated file inside a formerly valid entry prevents automated eviction.
        entry = next(store.namespace.glob("event-*"))
        (entry / "do-not-delete.txt").write_text("keep")
        third = replace(EVENT, event_id="three")
        self.assertEqual(self.store(max_records=1, evict_oldest=True).save(third, payload(third, "d" * 32)), Status.FULL)
        self.assertTrue((entry / "do-not-delete.txt").exists())
        self.assertTrue((pending / "unrelated.txt").exists())

    def test_evict_oldest_only_when_enabled(self):
        store = self.store(max_records=1, evict_oldest=True)
        self.assertEqual(store.save(EVENT, payload(EVENT)), Status.OK)
        self.clock.now += 1
        other = replace(EVENT, event_id="two")
        self.assertEqual(store.save(other, payload(other, "b" * 32)), Status.OK)
        self.assertEqual([record["event_id"] for record in store.recover().records], ["two"])

    def test_restart_rolls_back_partial_write_and_preserves_committed_record(self):
        store = self.store()
        self.assertEqual(store.save(EVENT, payload(EVENT)), Status.OK)
        other = replace(EVENT, event_id="two")
        from observation.media.storage import _write

        def interrupt(path, data):
            if path.name == METADATA:
                _write(path, b"{")
                raise OSError(errno.EIO, "interrupted")
            _write(path, data)

        with mock.patch("observation.media.storage._write", side_effect=interrupt):
            self.assertEqual(store.save(other, payload(other, "b" * 32)), Status.OFFLINE)
        new_store = self.store()
        self.assertEqual(len(list(store.namespace.glob("pending-*"))), 1)
        recovery = new_store.recover()
        self.assertEqual(recovery.recovered, 1)
        self.assertEqual([saved["event_id"] for saved in recovery.records], [EVENT.event_id])
        self.assertEqual(new_store.save(other, payload(other, "b" * 32)), Status.OK)
        self.assertEqual(len(new_store.recover().records), 2)

    def test_retry_after_publish_before_confirmation_is_idempotent(self):
        from observation.media.storage import _sync_directory

        store = self.store()
        store.recover()
        recording = payload(EVENT)

        def interrupt(path):
            if path == store.namespace and list(path.glob("event-*")):
                raise OSError(errno.EIO, "confirmation interrupted")
            _sync_directory(path)

        with mock.patch("observation.media.storage._sync_directory", side_effect=interrupt):
            self.assertEqual(store.save(EVENT, recording), Status.OFFLINE)
        self.assertEqual(self.store().save(EVENT, recording), Status.OK)
        self.assertEqual(len(self.store().recover().records), 1)

    def test_concurrent_store_is_locked_without_discarding_active_stage(self):
        store = self.store()
        with store._open():
            self.assertEqual(self.store().save(EVENT, payload(EVENT)), Status.BUSY)
        self.assertEqual(store.save(EVENT, payload(EVENT)), Status.OK)

    def test_unavailable_directory_and_unowned_namespace(self):
        blocker = Path(self.temp.name) / "blocked"
        blocker.write_text("do not touch")
        store = RecordingStore(blocker, quota_bytes=1024, max_records=1)
        self.assertEqual(store.save(EVENT, payload(EVENT)), Status.OFFLINE)
        store = self.store()
        store.namespace.mkdir(parents=True)
        unrelated = store.namespace / "keep"
        unrelated.write_text("keep")
        self.assertEqual(store.save(EVENT, payload(EVENT)), Status.INVALID)
        self.assertEqual(unrelated.read_text(), "keep")

    @unittest.skipUnless(os.name == "posix", "symlink permissions vary across hosts")
    def test_symlink_namespace_is_rejected(self):
        store = self.store()
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        store.namespace.parent.mkdir(parents=True)
        store.namespace.symlink_to(outside, target_is_directory=True)
        self.assertEqual(store.save(EVENT, payload(EVENT)), Status.INVALID)
        self.assertEqual(list(outside.iterdir()), [])

    def test_storage_worker_accepts_only_one_outstanding_request(self):
        release = Signal()
        store = mock.Mock()
        store.save.side_effect = lambda *args: Status.OK if release.wait(3) else Status.FAULT
        adapter = FileStorage(store)
        recording = payload(EVENT)
        try:
            self.assertEqual(adapter.save(EVENT, recording), Status.BUSY)
            self.assertEqual(adapter.save(replace(EVENT, event_id="queued"), recording), Status.BUSY)
            self.assertEqual(adapter.volume_status(), Status.IDLE)
        finally:
            release.set()
        self.assertEqual(await_result(lambda: adapter.save(EVENT, recording)), Status.OK)
        self.assertEqual(adapter.volume_status(), Status.OK)
        store.save.assert_called_once()


class RecordingWorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        config = load_platform_config("config/recording.example.json")
        self.profile = replace(config, media=replace(config.media, directory=Path(temp.name)))

    def test_demo_with_file_backed_capture(self):
        profile = replace(self.profile, drivers={**self.profile.drivers, "camera": "desktop-file-camera"})
        report = run(profile)
        self.assertEqual(report["status"], "verified")
        self.assertTrue(Path(report["recording"]).is_file())
        self.assertTrue(Path(report["metadata"]).is_file())

    def test_simultaneous_detections_commit_separate_entries(self):
        core = self.profile.core
        core = replace(core, values={**core.values, "debounce_ms": 0, "sensor_cooldown_ms": 0})
        adapters = PlatformFactory(runtime="native").open(replace(self.profile, core=core))
        engine = adapters.engine()
        sensor = adapters.sensors["demo-sensor"]
        for name in ("first", "second"):
            event = Event(name, "demo-sensor", 1760000000000, 0)
            sensor.submit(Detection(event))
        self._advance(engine, lambda: engine.state is State.RECORDING)
        self._advance(engine, lambda: engine.state is State.IDLE and not engine.queue)
        store = adapters.drivers["storage"].store
        inventory = store.recover()
        self.assertEqual(len(inventory.records), 2)
        self.assertEqual(len({item["recording_id"] for item in inventory.records}), 2)
        self.assertEqual(len({item["event_id"] for item in inventory.records}), 2)

    def test_graceful_shutdown_finalizes_active_recording(self):
        adapters = PlatformFactory(runtime="native").open(self.profile)
        engine = adapters.engine()
        adapters.sensors["demo-sensor"].submit(Detection(Event("start", "demo-sensor", None, 0)))
        self._advance(engine, lambda: engine.state is State.RECORDING)
        engine.shutdown()
        self._advance(engine, lambda: engine.closed)
        store = adapters.drivers["storage"].store
        self.assertEqual(len(store.recover().records), 1)

    def test_emergency_stop_discards_uncommitted_capture(self):
        adapters = PlatformFactory(runtime="native").open(self.profile)
        engine = adapters.engine()
        adapters.sensors["demo-sensor"].submit(Detection(Event("start", "demo-sensor", None, 0)))
        self._advance(engine, lambda: engine.state is State.RECORDING)
        engine.emergency_stop()
        self._advance(engine, lambda: not engine.camera_open)
        self.assertEqual(engine.state, State.EMERGENCY_STOP)
        self.assertFalse(adapters.drivers["storage"].store.recover().records)

    def _advance(self, engine, condition):
        def tick():
            engine.tick()
            return condition()
        wait_for(tick)

    def test_config_rejects_invalid_paths_bounds_and_camera_selection(self):
        raw = json.loads(Path("config/recording.example.json").read_text())
        for changes in (
            {"media": {**raw["media"], "directory": "invalid\0path"}},
            {"media": {**raw["media"], "width": 10000}},
            {"media": {**raw["media"], "width": 640, "height": 480}},
            {"media": {**raw["media"], "evict_oldest": "yes"}},
            {"media": {**raw["media"], "usb_device_index": 1}},
            {"drivers": {**raw["drivers"], "camera": "usb-camera"}},
            {"drivers": {**raw["drivers"], "storage": "mock-storage"}},
        ):
            with self.subTest(changes=changes), self.assertRaises(ConfigError):
                PlatformConfig.parse({**raw, **changes})
