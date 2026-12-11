"""Desktop simulation drivers with bounded input buffers and no physical I/O."""

from collections import deque

from observation.hal import Status
from observation.mock import MockNotifier
from platform_adapters.sensors import StructuredSensor


class MockEventSource:
    def __init__(self, capacity):
        self.capacity = capacity
        self.pending = deque()
        self.connected = True

    def submit(self, sample):
        if not self.connected:
            return Status.OFFLINE
        if len(self.pending) >= self.capacity:
            return Status.FULL
        self.pending.append(sample)
        return Status.OK

    def poll(self):
        if not self.connected:
            return Status.OFFLINE, None
        if self.pending:
            return Status.OK, self.pending.popleft()
        return Status.IDLE, None


class DesktopSensor(StructuredSensor):
    def __init__(self, sensor_id, capacity):
        super().__init__(MockEventSource(capacity), sensor_id)

    def submit(self, sample):
        return self.source.submit(sample)


class MockPanTilt:
    def __init__(self):
        self.position = None
        self.stopped = False

    def move_to(self, orientation):
        if self.stopped:
            return Status.DISABLED
        self.position = orientation
        return Status.OK

    def emergency_stop(self):
        self.stopped = True
        return Status.OK

    def reset(self):
        self.stopped = False
        return Status.OK


class MockLink:
    def __init__(self, online):
        self.online = online

    def status(self):
        return Status.OK if self.online else Status.OFFLINE


class DesktopNotifier(MockNotifier):
    def __init__(self, link):
        super().__init__()
        self.link = link

    def send(self, event):
        self.online = self.link.status() is Status.OK
        return super().send(event)
