"""Single-owner, cooperative observation controller."""

from __future__ import annotations

import logging
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from uuid import uuid4

from observation.config import IDENTIFIER, Config
from observation.hal import Camera, Event, Notice, Notifier, Orientation, Reading, ResettableMotor, Sensor, Status, Watchdog, Storage
from observation.state import State, can_transition

LOGGER = logging.getLogger(__name__)
MAX_TIMESTAMP = 2**53 - 1


class Clock:
    def monotonic_ms(self):
        return time.monotonic_ns() // 1_000_000

    def utc_ms(self):
        return time.time_ns() // 1_000_000


@dataclass
class SensorHealth:
    last_edge: int | None = None
    last_accepted: int | None = None
    next_poll: int = 0
    available: bool | None = None


@dataclass
class Operation:
    deadline: int | None = None
    retries: int = 0


class Engine:
    def __init__(
        self, config: Config, sensors: dict[str, Sensor], *,
        camera: Camera | None = None, storage: Storage | None = None,
        notifier: Notifier | None = None, motor: ResettableMotor | None = None,
        watchdog: Watchdog | None = None, clock=None, on_detection=None,
    ):
        if sensors.keys() != config.sensor_thresholds.keys():
            raise ValueError("sensor adapters must match the configured sensor IDs")
        self.config = config
        self.clock = clock if clock is not None else Clock()
        self.started = self.clock.monotonic_ms()
        self.sensors = dict(sensors)
        self.sensor_health = {name: SensorHealth() for name in sensors}
        self.adapters = {}
        for name, adapter, flag in (
            ("camera", camera, "camera_enabled"),
            ("storage", storage, "storage_enabled"),
            ("notifier", notifier, "notifications_enabled"),
            ("motor", motor, "motor_enabled"),
            ("watchdog", watchdog, "watchdog_enabled"),
        ):
            if config[flag] and adapter is None:
                raise ValueError(f"enabled {name} requires an adapter")
            self.adapters[name] = adapter if config[flag] else None
        self.available = dict.fromkeys(self.adapters)
        self.state = State.INITIALIZING
        self.queue = deque()
        self.recent_ids = OrderedDict()
        self.errors = deque(maxlen=16)
        self.event = None
        self.recording = None
        self.camera_open = False
        self.operation = None
        self.retry_state = None
        self.retry_at = 0
        self.deadline = 0
        self.notify_at = 0
        self.notice = None
        self.failure_notice = None
        self.failure_deadline = 0
        self.durable_notifications = callable(getattr(self.adapters["notifier"], "enqueue", None))
        self.cleanup = None
        self.cleanup_at = 0
        self.motor_stop_pending = False
        self.motor_stop_failed = False
        self.closing = False
        self.closed = False
        self.shutdown_deadline = 0
        self.dropped = 0
        self.next_sensor = 0
        self.on_detection = on_detection

    def _utc(self):
        value = self.clock.utc_ms()
        return value if type(value) is int and 0 <= value <= MAX_TIMESTAMP else None

    def _log(self, component, code=None, recovery=None, severity="INFO"):
        entry = {
            "timestamp": self._utc(), "severity": severity, "component": component,
            "event_id": (
                self.event.event_id if self.event and component not in ("sensor", "queue", "watchdog") else None
            ),
            "state": self.state.name, "error_code": code, "recovery_status": recovery,
        }
        if code:
            self.errors.append(entry)
        LOGGER.log(getattr(logging, severity), "observation", extra={"observation": entry})

    def _transition(self, target, *, log=True):
        if not can_transition(self.state, target):
            raise ValueError(f"invalid transition {self.state.name} -> {target.name}")
        self.state = target
        if log:
            self._log("engine")

    def _status(self, name, method, *args, pair=False):
        try:
            result = getattr(self.adapters[name], method)(*args)
            status = result[0] if pair else result
            if not isinstance(status, Status) or (pair and len(result) != 2):
                raise ValueError("invalid driver response")
        except Exception:
            # Driver exception messages and arguments can contain secrets.
            status = Status.FAULT
            result = (status, None) if pair else status
        self.available[name] = status in (Status.OK, Status.IDLE, Status.BUSY, Status.FULL)
        return result

    def _poll(self, now):
        names = tuple(self.sensors)
        # Rotate precedence so a continuously active first sensor cannot monopolize the FIFO.
        for offset in range(len(names)):
            name = names[(self.next_sensor + offset) % len(names)]
            health = self.sensor_health[name]
            if now < health.next_poll:
                continue
            try:
                status, sample = self.sensors[name].poll()
            except Exception:
                status, sample = Status.FAULT, None
            if status in (Status.IDLE, Status.BUSY, Status.OK, Status.INVALID):
                if health.available is False:
                    self._log("sensor", recovery="recovered")
                health.available = True
                if status is Status.OK:
                    self._accept(name, sample, now)
                elif status is Status.INVALID:
                    self._log("sensor", "INVALID_SAMPLE", severity="WARNING")
            else:
                if health.available is not False:
                    self._log("sensor", "SENSOR_UNAVAILABLE", "probing", "WARNING")
                health.available = False
                health.next_poll = now + self.config["sensor_probe_ms"]
        self.next_sensor = (self.next_sensor + 1) % len(names)

    def _accept(self, name, sample, now):
        threshold = self.config.sensor_thresholds[name]
        confidence = None
        if isinstance(sample, Reading):
            sample_id = sample.sample_id
            confidence = sample.confidence
            if (
                (sample.level is not None and (type(sample.level) is not int or not -(2**31) <= sample.level < 2**31))
                or (confidence is not None and (type(confidence) not in (int, float) or not 0 <= confidence <= 1))
            ):
                self._log("sensor", "INVALID_SAMPLE", severity="WARNING")
                return
            if threshold is not None and (sample.level is None or sample.level < threshold):
                return
        elif isinstance(sample, Event) and threshold is None:
            sample_id = sample.event_id
        else:
            self._log("sensor", "INVALID_SAMPLE", severity="WARNING")
            return
        if not isinstance(sample_id, str) or not IDENTIFIER.fullmatch(sample_id):
            self._log("sensor", "INVALID_SAMPLE", severity="WARNING")
            return

        key = (name, sample_id)
        while self.recent_ids and next(iter(self.recent_ids.values())) <= now:
            self.recent_ids.popitem(last=False)
        if key in self.recent_ids:
            return
        if len(self.recent_ids) == self.config["dedup_capacity"]:
            self.recent_ids.popitem(last=False)
        self.recent_ids[key] = now + self.config["dedup_ms"]

        health = self.sensor_health[name]
        last_edge, health.last_edge = health.last_edge, now
        if last_edge is not None and now - last_edge < self.config["debounce_ms"]:
            return
        if health.last_accepted is not None and now - health.last_accepted < self.config["sensor_cooldown_ms"]:
            return
        if len(self.queue) >= self.config["queue_capacity"]:
            self.dropped = min(self.dropped + 1, MAX_TIMESTAMP)
            self._log("queue", "QUEUE_FULL", severity="WARNING")
            return
        health.last_accepted = now
        event = Event(uuid4().hex, name, self._utc(), now - self.started)
        self.queue.append(event)
        if self.on_detection is not None:
            try:
                self.on_detection(event, confidence)
            except Exception:
                self._log("history", "DETECTION_HISTORY_UNAVAILABLE", severity="WARNING")

    def _attempt(self, now, component, call):
        if self.operation is None:
            self.operation = Operation()
        operation = self.operation
        if operation.deadline is None:
            operation.deadline = now + self.config["operation_timeout_ms"]
        status = call() if now < operation.deadline else None
        if status is Status.OK:
            if operation.retries:
                self._log(component, recovery="recovered")
            self.operation = None
            return Status.OK
        if status is Status.BUSY:
            return Status.BUSY

        code = f"{component.upper()}_{status.name if status is not None else 'TIMEOUT'}"
        if status in (None, Status.OFFLINE, Status.FAULT) and operation.retries < self.config["retry_limit"]:
            self.retry_at = now + self.config["retry_backoff_ms"] * 2**operation.retries
            operation.retries += 1
            self.retry_state = self.state
            self._log(component, code, "retrying", "WARNING")
            self._transition(State.RECOVERING)
            return Status.BUSY

        self._log(component, code, "exhausted", "ERROR")
        self.operation = None
        return Status.FAULT

    def _finish(self):
        self.operation = None
        self.recording = None
        self.notice = None
        self._transition(State.IDLE)
        self.event = None

    def _notify_or_finish(self, now, *, recording_status="not_requested", recording_id=None):
        failed = recording_status == "failed"
        if self.durable_notifications and (
            not failed or getattr(self.adapters["notifier"], "notify_failures", False)
        ):
            self.notice = Notice(self.event, recording_status, recording_id)
            self._transition(State.NOTIFYING)
        elif not self.durable_notifications and not failed and (
            self.adapters["notifier"] is not None and not self.closing and now >= self.notify_at
        ):
            self._transition(State.NOTIFYING)
        else:
            self._finish()

    def _recording_id(self):
        getter = getattr(self.adapters["storage"], "confirmed_recording_id", None)
        if callable(getter):
            try:
                return getter(self.event)
            except Exception:
                self._log("storage", "STORAGE_RECEIPT_FAILED", severity="ERROR")
        return None

    def _recording_failed(self, now):
        if not self.camera_open:
            self._notify_or_finish(now, recording_status="failed")
            return
        if self.durable_notifications and getattr(self.adapters["notifier"], "notify_failures", False):
            self.failure_notice = Notice(self.event, "failed")
            self.failure_deadline = now + self.config["operation_timeout_ms"]
        self._enter_error()

    def _flush_failure_notice(self, now):
        if self.failure_notice is None:
            return
        status = self._status("notifier", "enqueue", self.failure_notice) if now < self.failure_deadline else None
        if status is Status.BUSY:
            return
        if status is not Status.OK:
            code = status.name if status is not None else "TIMEOUT"
            self._log("notifier", f"FAILURE_NOTICE_{code}", severity="ERROR")
        self.failure_notice = None

    def _stop_camera(self):
        status, data = self._status("camera", "stop", pair=True)
        if status in (Status.OK, Status.IDLE):
            self.camera_open = False
        if status is Status.OK:
            if not isinstance(data, bytes):
                return Status.INVALID
            if len(data) > self.config["max_recording_bytes"]:
                return Status.FULL
            self.recording = data
        return status

    def _advance(self, now):
        if self.state is State.INITIALIZING:
            self._transition(State.IDLE)
        elif self.state is State.IDLE:
            if self.queue:
                self.event = self.queue.popleft()
                self._transition(State.EVENT_DETECTED)
        elif self.state is State.EVENT_DETECTED:
            self.deadline = now + self.config["observation_ms"]
            self._transition(State.OBSERVING)
        elif self.state is State.OBSERVING and now >= self.deadline:
            if self.adapters["camera"] is None:
                self._notify_or_finish(now)
                return
            self.camera_open = True  # A pending or failed start can still require cleanup.
            result = self._attempt(now, "camera_start", lambda: self._status("camera", "start", self.event))
            if result is Status.OK:
                self.deadline = now + self.config["recording_ms"]
                self._transition(State.RECORDING)
            elif result is Status.FAULT:
                self._recording_failed(now)
        elif self.state is State.RECORDING and (self.closing or now >= self.deadline):
            result = self._attempt(now, "camera_stop", self._stop_camera)
            if result is Status.OK:
                self._transition(State.SAVING)
            elif result is Status.FAULT:
                self._recording_failed(now)
        elif self.state is State.SAVING:
            result = self._attempt(
                now, "storage", lambda: self._status("storage", "save", self.event, self.recording)
            )
            if result is Status.OK:
                self.recording = None
                recording_id = self._recording_id() if self.durable_notifications else None
                self._notify_or_finish(
                    now, recording_status="saved" if recording_id is not None else "unverified",
                    recording_id=recording_id,
                )
            elif result is Status.FAULT:
                self._notify_or_finish(now, recording_status="failed")
        elif self.state is State.NOTIFYING:
            method, payload = ("enqueue", self.notice) if self.durable_notifications else ("send", self.event)
            result = self._attempt(now, "notifier", lambda: self._status("notifier", method, payload))
            if result is not Status.BUSY:
                self.notify_at = now + self.config["notification_cooldown_ms"]
                self._finish()
        elif self.state is State.RECOVERING and now >= self.retry_at:
            self.operation.deadline = None
            self._transition(self.retry_state)

    def _enter_error(self):
        self._transition(State.ERROR)
        self.operation = None
        self._begin_cleanup()
        self._stop_motor()

    def _begin_cleanup(self):
        self.event = None
        self.recording = None
        self.cleanup = None
        self.cleanup_at = 0

    def _clean(self, now):
        if not (self.motor_stop_pending or self.camera_open) or now < self.cleanup_at:
            return
        if self.cleanup is None:
            self.cleanup = Operation(now + self.config["operation_timeout_ms"])
        if self.motor_stop_pending:
            component = "motor"
            status = self._status("motor", "emergency_stop") if now < self.cleanup.deadline else None
            if status is Status.OK:
                self.motor_stop_pending = False
                self.motor_stop_failed = False
                self.cleanup = None
                return
        else:
            component = "camera"
            status, _ = self._status("camera", "stop", pair=True) if now < self.cleanup.deadline else (None, None)
            if status in (Status.OK, Status.IDLE):
                self.camera_open = False
                self.cleanup = None
                return
        if status is Status.BUSY:
            return
        if self.cleanup.retries < self.config["retry_limit"]:
            self.cleanup_at = now + self.config["retry_backoff_ms"] * 2**self.cleanup.retries
            self.cleanup.retries += 1
            self.cleanup.deadline = self.cleanup_at + self.config["operation_timeout_ms"]
        else:
            self._log(component, "CLEANUP_FAILED", "exhausted", "ERROR")
            if self.motor_stop_pending:
                self.motor_stop_pending = False
                self.motor_stop_failed = True
                self.cleanup = None
            else:
                # Keep the camera flagged unsafe and prevent normal sessions and reset.
                self.cleanup_at = float("inf")

    def emergency_stop(self):
        if self.closed or self.state is State.EMERGENCY_STOP:
            return
        self._transition(State.EMERGENCY_STOP, log=False)
        self.failure_notice = None
        self.notice = None
        self.operation = None
        self.queue.clear()
        self._begin_cleanup()
        self._stop_motor()
        self._log("engine")

    def _stop_motor(self):
        if self.adapters["motor"] is not None and not self.motor_stop_pending:
            self.motor_stop_pending = True
            self.cleanup = None
            self.cleanup_at = 0
            self._clean(self.clock.monotonic_ms())

    def reset(self):
        if self.closing or self.closed or self.state not in (State.ERROR, State.EMERGENCY_STOP):
            return Status.DISABLED
        if self.camera_open or self.motor_stop_pending or self.motor_stop_failed or self.failure_notice is not None:
            return Status.BUSY
        if self.adapters["motor"] is not None:
            result = self._status("motor", "reset")
            if result is not Status.OK:
                self._log("motor", "RESET_FAILED", severity="ERROR")
                return result
        self._transition(State.INITIALIZING)
        return Status.OK

    def move_camera(self, position_milli, *, tilt_milli=None):
        if self.closing or self.state is not State.IDLE or self.adapters["motor"] is None:
            return Status.DISABLED
        if type(position_milli) is not int or not (
            self.config["motor_min_milli"] <= position_milli <= self.config["motor_max_milli"]
        ):
            return Status.INVALID
        if tilt_milli is None:
            result = self._status("motor", "move", position_milli)
        elif callable(getattr(self.adapters["motor"], "move_to", None)):
            result = self._status("motor", "move_to", Orientation(position_milli, tilt_milli))
        else:
            return Status.DISABLED
        if result is Status.FAULT:
            self.emergency_stop()
        return result

    def shutdown(self):
        if self.closing:
            return
        self.closing = True
        now = self.clock.monotonic_ms()
        attempts = self.config["retry_limit"] + 1
        self.shutdown_deadline = now + 4 * (
            attempts * self.config["operation_timeout_ms"]
            + (2**(attempts - 1) - 1) * self.config["retry_backoff_ms"]
        )
        self.queue.clear()
        self._stop_motor()

    def _tick_shutdown(self, now):
        if now >= self.shutdown_deadline:
            self._log("engine", "SHUTDOWN_TIMEOUT", "exhausted", "ERROR")
            self.closed = True
            return
        if self.motor_stop_pending:
            self._clean(now)
            return
        if self.state in (State.ERROR, State.EMERGENCY_STOP):
            self._clean(now)
            self._flush_failure_notice(now)
            self.closed = not self.camera_open and self.failure_notice is None
        elif self.state in (State.RECORDING, State.SAVING) or (
            self.state is State.RECOVERING and self.retry_state in (State.RECORDING, State.SAVING)
        ) or (self.durable_notifications and (
            self.state is State.NOTIFYING or (self.state is State.RECOVERING and self.retry_state is State.NOTIFYING)
        )):
            self._advance(now)
        elif self.camera_open:
            self._enter_error()
        else:
            self.closed = True

    def tick(self):
        if self.closed:
            return
        now = self.clock.monotonic_ms()
        if self.closing:
            self._tick_shutdown(now)
        elif self.state in (State.ERROR, State.EMERGENCY_STOP):
            self._clean(now)
            self._flush_failure_notice(now)
        else:
            self._poll(now)
            self._advance(now)
        if not self.closed and self.adapters["watchdog"] is not None and not (
            self.motor_stop_failed or (self.camera_open and self.cleanup_at == float("inf"))
        ):
            previous = self.available["watchdog"]
            if self._status("watchdog", "feed") is not Status.OK and previous is not False:
                self._log("watchdog", "WATCHDOG_FEED_FAILED", severity="WARNING")

    def health(self):
        return {
            "state": self.state.name,
            "uptime_ms": self.clock.monotonic_ms() - self.started,
            "closed": self.closed,
            "queue": {"size": len(self.queue), "capacity": self.config["queue_capacity"], "dropped": self.dropped},
            "adapters": {
                **{
                    name: {"enabled": driver is not None, "available": self.available[name]}
                    for name, driver in self.adapters.items()
                },
                "sensors": {name: health.available for name, health in self.sensor_health.items()},
            },
            "recent_errors": [dict(entry) for entry in self.errors],
        }
