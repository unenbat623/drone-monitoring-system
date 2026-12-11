"""Passive sensor input adapters. Device decoding and transport setup are injected."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
from uuid import uuid4

from observation.config import IDENTIFIER
from observation.engine import MAX_TIMESTAMP
from observation.hal import Event, Reading, Status
from platform_adapters.interfaces import SerialTransport


@dataclass(frozen=True)
class Detection:
    event: Event
    event_type: str = "presence"
    level: int | None = None
    confidence: float | None = None


class EventSource(Protocol):
    def poll(self) -> tuple[Status, Detection | None]: ...


class DigitalInput(Protocol):
    def read_level(self) -> tuple[Status, bool | None]: ...


class Decoder(Protocol):
    """One bounded chunk per call. Implementations own bounded framing state."""

    def feed(self, data: bytes) -> tuple[Status, Detection | None]: ...
    def reset(self) -> None: ...


class StructuredSensor:
    def __init__(self, source: EventSource, sensor_id: str, event_types=("presence",)):
        self.source = source
        self.sensor_id = sensor_id
        self.event_types = frozenset(event_types)

    def poll(self):
        try:
            status, sample = self.source.poll()
        except Exception:
            return Status.FAULT, None
        if not isinstance(status, Status):
            return Status.FAULT, None
        if status is not Status.OK:
            return status, None
        if not self._valid(sample):
            return Status.INVALID, None
        if sample.level is None and sample.confidence is None:
            return Status.OK, sample.event
        return Status.OK, Reading(sample.event.event_id, sample.level, sample.confidence)

    def _valid(self, sample):
        if not isinstance(sample, Detection) or not isinstance(sample.event, Event):
            return False
        event = sample.event
        return (
            isinstance(sample.event_type, str)
            and sample.event_type in self.event_types
            and event.sensor_id == self.sensor_id
            and isinstance(event.sensor_id, str)
            and IDENTIFIER.fullmatch(event.sensor_id) is not None
            and isinstance(event.event_id, str)
            and IDENTIFIER.fullmatch(event.event_id) is not None
            and type(event.schema_version) is int
            and event.schema_version == 1
            and _timestamp(event.monotonic_ms)
            and (event.observed_at_utc_ms is None or _timestamp(event.observed_at_utc_ms))
            and (sample.level is None or (type(sample.level) is int and -(2**31) <= sample.level < 2**31))
            and (sample.confidence is None or (type(sample.confidence) in (int, float) and 0 <= sample.confidence <= 1))
        )


def _timestamp(value):
    return type(value) is int and 0 <= value <= MAX_TIMESTAMP


class DigitalEventSource:
    """Emit one presence candidate on an inactive-to-active transition."""

    def __init__(self, source: DigitalInput, sensor_id: str, clock, *, active_level: bool):
        if type(active_level) is not bool:
            raise ValueError("active_level must be explicitly set to a boolean")
        self.source = source
        self.sensor_id = sensor_id
        self.clock = clock
        self.active_level = active_level
        self.was_active = False

    def poll(self):
        status, value = self.source.read_level()
        if status is not Status.OK:
            return status, None
        if type(value) is not bool:
            return Status.INVALID, None
        active = value is self.active_level
        was_active, self.was_active = self.was_active, active
        if not active or was_active:
            return Status.IDLE, None
        event = Event(
            uuid4().hex, self.sensor_id, self.clock.utc_ms(), self.clock.monotonic_ms()
        )
        return Status.OK, Detection(event, level=1)


class SerialEventSource:
    def __init__(self, transport: SerialTransport, decoder: Decoder, *, chunk_bytes=128):
        if type(chunk_bytes) is not int or not 1 <= chunk_bytes <= 4096:
            raise ValueError("serial chunk_bytes must be an integer from 1 to 4096")
        self.transport = transport
        self.decoder = decoder
        self.chunk_bytes = chunk_bytes

    def poll(self):
        try:
            status, data = self.transport.read(self.chunk_bytes)
        except Exception:
            self.decoder.reset()
            return Status.FAULT, None
        if status is Status.IDLE:
            return self.decoder.feed(b"")
        if status is not Status.OK:
            if status is not Status.BUSY:
                self.decoder.reset()
            return status, None
        if type(data) is not bytes or len(data) > self.chunk_bytes:
            self.decoder.reset()
            return Status.INVALID, None
        return self.decoder.feed(data)
