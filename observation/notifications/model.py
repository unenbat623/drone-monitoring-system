"""Small, versioned messages and explicit provider outcomes."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from observation.config import IDENTIFIER
from observation.hal import Event, Notice

MAX_UTC = 2**53 - 1
MAX_RETRY_AFTER_MS = 7 * 86400000


class Outcome(str, Enum):
    DELIVERED = "delivered"
    TRANSIENT = "transient"
    PERMANENT = "permanent"


class Failure(str, Enum):
    NETWORK = "network"
    TIMEOUT = "timeout"
    RATE_LIMIT = "rate_limit"
    UNAVAILABLE = "unavailable"
    AUTH = "authentication"
    TLS = "tls"
    REJECTED = "rejected"
    BAD_RESPONSE = "bad_response"
    CONFIGURATION = "configuration"
    INTERRUPTED = "interrupted"


@dataclass(frozen=True)
class Result:
    outcome: Outcome
    failure: Failure | None = None
    retry_after_ms: int = 0


DELIVERED = Result(Outcome.DELIVERED)


def valid_id(value):
    return isinstance(value, str) and IDENTIFIER.fullmatch(value) is not None


def valid_timestamp(value):
    return type(value) is int and 0 <= value <= MAX_UTC


def valid_notice(notice):
    if not isinstance(notice, Notice) or not isinstance(notice.event, Event):
        return False
    event = notice.event
    return (
        valid_id(event.event_id)
        and valid_id(event.sensor_id)
        and type(event.schema_version) is int and event.schema_version == 1
        and (event.observed_at_utc_ms is None or valid_timestamp(event.observed_at_utc_ms))
        and valid_timestamp(event.monotonic_ms)
        and notice.recording_status in ("saved", "failed", "not_requested", "unverified")
        and (valid_id(notice.recording_id) if notice.recording_status == "saved" else notice.recording_id is None)
    )


@dataclass(frozen=True)
class Delivery:
    notification_id: str
    provider: str
    notice: Notice
    attempts: int
    created_at_ms: int
    lease_token: str | None = None

    def payload(self):
        return {
            "schema_version": 1,
            "notification_id": self.notification_id,
            "event_id": self.notice.event.event_id,
            "sensor_id": self.notice.event.sensor_id,
            "detected_at_utc_ms": self.notice.event.observed_at_utc_ms,
            "recording_status": self.notice.recording_status,
            "recording_id": self.notice.recording_id,
            "summary": "Passive observation detection",
        }


class Provider(Protocol):
    def deliver(self, delivery: Delivery) -> Result: ...
