"""Platform-neutral interfaces. Each operation must return promptly."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto
from typing import Protocol


class Status(Enum):
    OK = auto()
    IDLE = auto()
    BUSY = auto()
    DISABLED = auto()
    INVALID = auto()
    FULL = auto()
    OFFLINE = auto()
    FAULT = auto()


@dataclass(frozen=True)
class Event:
    event_id: str
    sensor_id: str
    observed_at_utc_ms: int | None
    monotonic_ms: int
    schema_version: int = 1


class Sensor(Protocol):
    def poll(self) -> tuple[Status, Event | Reading | None]: ...


class Camera(Protocol):
    def start(self, event: Event) -> Status: ...
    def stop(self) -> tuple[Status, bytes | None]: ...


class Motor(Protocol):
    def move(self, position_milli: int) -> Status: ...
    def emergency_stop(self) -> Status: ...


class Storage(Protocol):
    def save(self, event: Event, recording: bytes) -> Status: ...


class Notifier(Protocol):
    def send(self, event: Event) -> Status: ...


class Watchdog(Protocol):
    def feed(self) -> Status: ...


@dataclass(frozen=True)
class Reading:
    """Optional threshold-aware sample. sample_id identifies adapter redeliveries."""

    sample_id: str
    level: int | None
    confidence: float | None = None


class ResettableMotor(Motor, Protocol):
    def reset(self) -> Status: ...



@dataclass(frozen=True)
class Orientation:
    pan_milli: int
    tilt_milli: int


class PanTiltControl(ResettableMotor, Protocol):
    def move_to(self, orientation: Orientation) -> Status: ...


@dataclass(frozen=True)
class Notice:
    """Local recording outcome accompanying a notification handoff."""

    event: Event
    recording_status: str = "not_requested"
    recording_id: str | None = None
