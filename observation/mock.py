"""In-memory drivers with deterministic inputs and no network or hardware I/O."""

from __future__ import annotations

from collections import deque

from observation.hal import Event, Status


class MockSensor:
    def __init__(self, events: list[Event] | None = None):
        self.events = deque(events or [])
        self.faulted = False

    def poll(self) -> tuple[Status, Event | None]:
        if self.faulted:
            return Status.FAULT, None
        if self.events:
            return Status.OK, self.events.popleft()
        return Status.IDLE, None


class MockCamera:
    def __init__(self):
        self.recording = False

    def start(self, event: Event) -> Status:
        if self.recording:
            return Status.BUSY
        self.recording = True
        return Status.OK

    def stop(self) -> tuple[Status, bytes | None]:
        if not self.recording:
            return Status.IDLE, None
        self.recording = False
        return Status.OK, b"mock recording"


class MockMotor:
    def __init__(self, minimum: int, maximum: int):
        if minimum > maximum:
            raise ValueError("minimum must not exceed maximum")
        self.minimum = minimum
        self.maximum = maximum
        self.position: int | None = None
        self.stopped = False

    def move(self, position_milli: int) -> Status:
        if self.stopped:
            return Status.DISABLED
        if not self.minimum <= position_milli <= self.maximum:
            return Status.INVALID
        self.position = position_milli
        return Status.OK

    def emergency_stop(self) -> Status:
        self.stopped = True
        return Status.OK

    def reset(self) -> Status:
        self.stopped = False
        return Status.OK


class MockStorage:
    def __init__(self, capacity: int, max_records: int = 128):
        if capacity < 0:
            raise ValueError("capacity must be nonnegative")
        if max_records < 1:
            raise ValueError("max_records must be positive")
        self.max_records = max_records
        self.remaining = capacity
        self.records: dict[str, tuple[Event, bytes]] = {}

    def save(self, event: Event, recording: bytes) -> Status:
        if event.event_id in self.records:
            return Status.INVALID
        if len(self.records) >= self.max_records or len(recording) > self.remaining:
            return Status.FULL
        self.records[event.event_id] = (event, recording)
        self.remaining -= len(recording)
        return Status.OK


class MockNotifier:
    def __init__(self, online: bool = False):
        self.online = online
        self.sent: list[Event] = []

    def send(self, event: Event) -> Status:
        if not self.online:
            return Status.OFFLINE
        if len(self.sent) >= 128:
            self.sent.pop(0)
        self.sent.append(event)
        return Status.OK


class MockWatchdog:
    def __init__(self):
        self.feeds = 0

    def feed(self) -> Status:
        self.feeds += 1
        return Status.OK
