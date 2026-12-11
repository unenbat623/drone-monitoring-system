"""Replay durable recording intents without reviving expired notifications."""

from dataclasses import asdict, dataclass
from time import monotonic

from observation.engine import Clock
from observation.hal import Event, Notice
from observation.notifications.outbox import OutboxError


@dataclass
class ReconciliationStats:
    passes: int = 0
    examined: int = 0
    reconciled: int = 0
    deferred: int = 0
    last_run_utc_ms: int = 0


class Reconciler:
    def __init__(self, store, outbox, *, clock=None, interval=5):
        self.store = store
        self.outbox = outbox
        self.clock = clock if clock is not None else Clock()
        self.interval = interval
        self.next_run = 0.0
        self.stats = ReconciliationStats()
        self.cursor = None

    def snapshot(self):
        return asdict(self.stats)

    def tick(self):
        now = monotonic()
        if now >= self.next_run:
            self.next_run = now + self.interval
            self.run_once()

    def _enqueue(self, data):
        detection = data["detection"]
        event = Event(data["event_id"], data["sensor_id"], detection["observed_at_utc_ms"], detection["monotonic_ms"])
        self.outbox.enqueue(
            Notice(event, "saved", data["recording_id"]), tuple(data["notification_providers"]),
            self.clock.utc_ms(), protect=True,
        )

    def _release(self, data):
        self.outbox.release_recording(data["event_id"], data["notification_providers"])

    def handoff(self, notice):
        self.store.reconcile_intent(
            notice.event.event_id, self._enqueue, self._release, expected_id=notice.recording_id,
        )

    def run_once(self, limit=16):
        self.stats.passes += 1
        self.stats.last_run_utc_ms = self.clock.utc_ms()
        try:
            candidates = self.store.pending_intents(limit, after=self.cursor)
        except (OSError, ValueError):
            self.stats.deferred += 1
            return
        if candidates:
            self.cursor = candidates[-1]
        for event_id in candidates:
            self.stats.examined += 1
            try:
                if self.store.reconcile_intent(event_id, self._enqueue, self._release):
                    self.stats.reconciled += 1
            except (OSError, OutboxError, ValueError):
                self.stats.deferred += 1
