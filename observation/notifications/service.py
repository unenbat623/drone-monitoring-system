"""Durable enqueue adapter and an independently runnable delivery worker."""

from __future__ import annotations

from dataclasses import dataclass, field
from random import random
from threading import Event as Signal, Thread

from observation.engine import Clock
from observation.hal import Notice, Status
from observation.notifications.model import MAX_RETRY_AFTER_MS, Failure, Outcome, Result, valid_notice
from observation.notifications.outbox import Outbox, OutboxBusy, OutboxError, OutboxFull


@dataclass
class EnqueueRequest:
    notice: Notice
    status: Status = Status.BUSY
    done: Signal = field(default_factory=Signal)


class DurableNotifier:
    def __init__(self, outbox: Outbox, settings, *, clock=None, recording_handoff=None):
        self.outbox = outbox
        self.notify_failures = settings.notify_failures
        self.providers = tuple(item.provider_id for item in settings.providers)
        self.clock = clock if clock is not None else Clock()
        self.request = None
        self.recording_handoff = recording_handoff

    def send(self, event):
        return self.enqueue(Notice(event))

    def enqueue(self, notice):
        if not valid_notice(notice):
            return Status.INVALID
        request = self.request
        if request is not None:
            if not request.done.is_set():
                return Status.BUSY
            self.request = None
            if request.notice == notice:
                return request.status
        request = EnqueueRequest(notice)
        Thread(target=self._persist, args=(request,), daemon=True, name="observation-outbox").start()
        self.request = request
        return Status.BUSY

    def _persist(self, request):
        try:
            if request.notice.recording_status == "saved" and self.recording_handoff is not None:
                self.recording_handoff(request.notice)
            else:
                self.outbox.enqueue(request.notice, self.providers, self.clock.utc_ms())
            request.status = Status.OK
        except OutboxFull:
            request.status = Status.FULL
        except OutboxBusy:
            request.status = Status.BUSY
        except OutboxError:
            request.status = Status.OFFLINE
        except Exception:
            request.status = Status.FAULT
        finally:
            request.done.set()


class HostLink:
    """Let delivery evidence determine reachability when a host link has no health probe."""

    def status(self):
        return Status.IDLE


class DeliveryService:
    def __init__(self, outbox: Outbox, settings, providers, link, *, clock=None, jitter=random):
        if set(providers) != {item.provider_id for item in settings.providers}:
            raise ValueError("delivery providers must match configured provider IDs")
        self.outbox = outbox
        self.settings = settings
        self.providers = providers
        self.link = link
        self.clock = clock if clock is not None else Clock()
        self.jitter = jitter
        self.stopping = Signal()
        self.network = "unknown"
        self.last_link = None
        self.recoveries = 0
        self.storage_fault = False

    def stop(self):
        self.stopping.set()

    def _network(self, state):
        if self.network == "offline" and state == "online":
            self.recoveries += 1
        self.network = state

    def _retry_at(self, delivery, now, result):
        delay = min(self.settings.max_backoff_ms, self.settings.base_backoff_ms * 2 ** (delivery.attempts - 1))
        jittered = max(1, int(delay * (0.5 + 0.5 * self.jitter())))
        retry_after = min(MAX_RETRY_AFTER_MS, max(0, result.retry_after_ms))
        return now + max(jittered, retry_after)

    def _attempt(self, delivery):
        # Providers never supply log text or an endpoint back to the application.
        try:
            result = self.providers[delivery.provider].deliver(delivery)
            if (
                isinstance(result, Result) and isinstance(result.outcome, Outcome)
                and type(result.retry_after_ms) is int
                and (result.failure is None if result.outcome is Outcome.DELIVERED
                     else isinstance(result.failure, Failure))
            ):
                return result
        except Exception:
            pass
        return Result(Outcome.TRANSIENT, Failure.BAD_RESPONSE)

    def step(self):
        if self.stopping.is_set():
            return 0
        try:
            link = self.link.status()
        except Exception:
            link = Status.OFFLINE
        previous, self.last_link = self.last_link, link
        if link in (Status.OFFLINE, Status.FAULT, Status.DISABLED):
            self._network("offline")
            return 0
        if link is Status.OK and previous is not Status.OK:
            self._network("online")

        processed = 0
        for provider in self.settings.providers:
            if self.stopping.is_set():
                break
            delivery = self.outbox.claim(provider.provider_id, self.clock.utc_ms(), provider.minimum_interval_ms)
            if delivery is None:
                continue
            result = self._attempt(delivery)
            if result.failure in (Failure.NETWORK, Failure.TIMEOUT):
                self._network("offline")
            elif result.failure is not Failure.CONFIGURATION:
                self._network("online")
            now = self.clock.utc_ms()
            retry_at = self._retry_at(delivery, now, result) if result.outcome is Outcome.TRANSIENT else now
            self.outbox.finish(delivery, now, result, retry_at)
            processed += 1
        return processed

    def run(self, reconcile=None):
        while not self.stopping.is_set():
            try:
                if reconcile is not None:
                    reconcile()
                self.step()
                self.storage_fault = False
            except OutboxError as error:
                self.storage_fault = True
                if not isinstance(error, OutboxBusy):
                    raise
            self.stopping.wait(self.settings.poll_ms / 1000)
