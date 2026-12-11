"""One outstanding recording session. Capture and encoding run on a worker."""

from __future__ import annotations

import io
import tempfile
from dataclasses import dataclass, field
from threading import Event as Signal, Thread
from time import monotonic
from typing import Protocol
from uuid import uuid4

from observation.engine import Clock
from observation.hal import Event, Status
from observation.media.format import InvalidMedia, MediaFull, Y4MEncoder
from observation.media.metadata import CaptureInfo, RecordedBytes, utc


class FrameSource(Protocol):
    """Worker-owned source of packed 8-bit grayscale frames."""

    def open(self) -> None: ...
    def read(self) -> bytes: ...
    def close(self) -> None: ...


class CameraUnavailable(OSError):
    pass


class SyntheticFrames:
    def __init__(self, width, height):
        self.width = width
        self.height = height
        self.index = 0

    def open(self):
        self.index = 0

    def read(self):
        pixels = bytes(
            (column * 4 + row * 2 + self.index * 17) % 256
            for row in range(self.height) for column in range(self.width)
        )
        self.index += 1
        return pixels

    def close(self):
        pass


class OpenCVFrames:
    """Explicitly selected local USB camera. OpenCV is optional and lazily imported."""

    def __init__(self, device_index, width, height, *, library=None):
        self.device_index = device_index
        self.width = width
        self.height = height
        self.library = library
        self.capture = None

    def open(self):
        if self.library is None:
            try:
                import cv2
            except (ImportError, OSError):
                raise CameraUnavailable("OpenCV is unavailable") from None
            self.library = cv2
        self.capture = self.library.VideoCapture(self.device_index)
        if not self.capture.isOpened():
            raise CameraUnavailable("camera failed to open")

    def read(self):
        success, frame = self.capture.read()
        if not success or frame is None:
            raise CameraUnavailable("camera stopped providing frames")
        gray = self.library.cvtColor(frame, self.library.COLOR_BGR2GRAY)
        return self.library.resize(gray, (self.width, self.height)).tobytes()

    def close(self):
        if self.capture is not None:
            try:
                self.capture.release()
            finally:
                self.capture = None


@dataclass
class Session:
    event: Event
    recording_id: str = field(default_factory=lambda: uuid4().hex)
    ready: Signal = field(default_factory=Signal)
    done: Signal = field(default_factory=Signal)
    stop: Signal = field(default_factory=Signal)
    status: Status = Status.BUSY
    payload: RecordedBytes | None = None


class RecordingCamera:
    def __init__(
        self, source: FrameSource, camera_id, *, width, height, fps, duration_ms,
        max_bytes, disk_spool=False, clock=None,
    ):
        self.source = source
        self.camera_id = camera_id
        self.width, self.height, self.fps = width, height, fps
        self.duration_ms = duration_ms
        self.max_bytes = max_bytes
        self.disk_spool = disk_spool
        self.clock = clock if clock is not None else Clock()
        self.session = None
        self.last_status = Status.IDLE

    def start(self, event):
        if self.session is None:
            session = Session(event)
            thread = Thread(target=self._capture, args=(session,), daemon=True, name="observation-capture")
            thread.start()
            self.session = session
        session = self.session
        if session.event != event or session.stop.is_set():
            return Status.BUSY
        if session.done.is_set() and session.status is not Status.OK:
            self.session = None
            self.last_status = session.status
            return session.status
        return Status.OK if session.ready.is_set() else Status.BUSY

    def stop(self):
        session = self.session
        if session is None:
            return Status.IDLE, None
        session.stop.set()
        if not session.done.is_set():
            return Status.BUSY, None
        self.session = None
        self.last_status = session.status
        return session.status, session.payload

    def health(self):
        session = self.session
        if session is None:
            return {"state": "idle", "status": self.last_status.name}
        if session.done.is_set():
            state = "finished"
        elif session.stop.is_set():
            state = "stopping"
        elif session.ready.is_set():
            state = "recording"
        else:
            state = "starting"
        return {"state": state, "event_id": session.event.event_id, "recording_id": session.recording_id,
                "status": session.status.name if state == "finished" else Status.BUSY.name}

    def _capture(self, session):
        try:
            self._record(session)
        except CameraUnavailable:
            session.status = Status.OFFLINE
        except InvalidMedia:
            session.status = Status.INVALID
        except MediaFull:
            session.status = Status.FULL
        except Exception:
            session.status = Status.FAULT
        finally:
            session.done.set()

    def _record(self, session):
        with tempfile.TemporaryFile() if self.disk_spool else io.BytesIO() as stream:
            encoder = Y4MEncoder(stream, self.width, self.height, self.fps, self.max_bytes)
            try:
                self.source.open()
                if session.stop.is_set():
                    session.status = Status.IDLE
                    return
                encoder.append(self.source.read())
                start = utc(self.clock.utc_ms())
                session.ready.set()
                began = monotonic()
                deadline = began + self.duration_ms / 1000
                frame_limit = max(1, (self.duration_ms * self.fps + 999) // 1000)
                for index in range(1, frame_limit):
                    if session.stop.wait(max(0, began + index / self.fps - monotonic())) or monotonic() >= deadline:
                        break
                    encoder.append(self.source.read())
                session.stop.wait(max(0, deadline - monotonic()))
                end = utc(self.clock.utc_ms())
                if start is not None and end is not None and end < start:
                    end = None  # A backward wall-clock adjustment makes the end UTC unreliable.
            finally:
                self.source.close()
            info = CaptureInfo(
                session.event.event_id, session.recording_id, session.event.sensor_id,
                self.camera_id, start, end,
            )
            session.payload = RecordedBytes(encoder.finish(), info)
            session.status = Status.OK
