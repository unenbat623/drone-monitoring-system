"""Bounded SQLite outbox. All database work runs off the engine tick."""

from __future__ import annotations

import os
import sqlite3
import stat
from contextlib import contextmanager
from typing import Protocol
from uuid import NAMESPACE_URL, uuid4, uuid5

from observation.hal import Event, Notice
from observation.notifications.model import Delivery, Failure, Outcome, Result, valid_notice, valid_timestamp

APPLICATION_ID = 0x4F425831
SCHEMA = """
CREATE TABLE notifications (
    notification_id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    event_id TEXT NOT NULL,
    sensor_id TEXT NOT NULL,
    detected_at_ms INTEGER,
    monotonic_ms INTEGER NOT NULL,
    recording_status TEXT NOT NULL,
    recording_id TEXT,
    created_at_ms INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('pending', 'sending', 'delivered', 'dead')),
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL,
    next_at_ms INTEGER NOT NULL,
    attempted_at_ms INTEGER,
    lease_token TEXT,
    finished_at_ms INTEGER,
    delivered_at_ms INTEGER,
    last_failure TEXT,
    retention_hold INTEGER NOT NULL DEFAULT 0,
    UNIQUE (provider, event_id)
)
"""


class OutboxError(RuntimeError):
    pass


class OutboxFull(OutboxError):
    pass


class OutboxBusy(OutboxError):
    pass


class Outbox(Protocol):
    def enqueue(self, notice: Notice, providers: tuple[str, ...], now: int, *, protect: bool = False) -> None: ...
    def claim(self, provider: str, now: int, minimum_interval_ms: int) -> Delivery | None: ...
    def finish(self, delivery: Delivery, now: int, result: Result, retry_at_ms: int) -> bool: ...


class SQLiteOutbox:
    def __init__(self, settings):
        self.settings = settings

    def _prepare_path(self):
        path = self.settings.database
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            mode = path.lstat().st_mode
            if not stat.S_ISREG(mode) or (os.name == "posix" and mode & 0o077):
                raise OutboxError("outbox must be a private regular file") from None
        else:
            os.close(fd)

    @contextmanager
    def _transaction(self, *, check=False):
        con = None
        try:
            self._prepare_path()
            con = sqlite3.connect(self.settings.database, timeout=0.2, isolation_level=None)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA trusted_schema=OFF")
            con.execute("PRAGMA synchronous=FULL")
            # DELETE journaling keeps temporary transaction storage bounded by database pages.
            if con.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
                raise OutboxError("unsupported outbox journal mode")
            page_size = con.execute("PRAGMA page_size").fetchone()[0]
            pages = self.settings.database_bytes // page_size
            if con.execute("PRAGMA page_count").fetchone()[0] > pages:
                raise OutboxFull("outbox exceeds configured file budget")
            con.execute(f"PRAGMA max_page_count={pages}")
            con.execute("BEGIN IMMEDIATE")
            version = con.execute("PRAGMA user_version").fetchone()[0]
            app = con.execute("PRAGMA application_id").fetchone()[0]
            if version == 0 and app == 0 and not con.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                con.execute(SCHEMA)
                con.execute("CREATE INDEX due ON notifications(provider, state, next_at_ms, created_at_ms)")
                con.execute("CREATE INDEX retention ON notifications(finished_at_ms)")
                con.execute(f"PRAGMA application_id={APPLICATION_ID}")
                con.execute("PRAGMA user_version=2")
            elif app == APPLICATION_ID and version == 1:
                columns = {row[1] for row in con.execute("PRAGMA table_info(notifications)")}
                if "retention_hold" not in columns:
                    con.execute("ALTER TABLE notifications ADD COLUMN retention_hold INTEGER NOT NULL DEFAULT 0")
                con.execute("PRAGMA user_version=2")
            elif app != APPLICATION_ID or version != 2:
                raise OutboxError("unsupported or unrecognized outbox database")
            if check and con.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
                raise OutboxError("outbox integrity check failed")
            yield con
            con.commit()
        except sqlite3.Error as error:
            code = getattr(error, "sqlite_errorcode", 0) & 0xFF
            # Python 3.9 does not expose SQLite's numeric codes on exceptions.
            if code == 13 or str(error) == "database or disk is full":
                raise OutboxFull("outbox file budget exceeded") from None
            if code in (5, 6) or str(error) in ("database is locked", "database table is locked"):
                raise OutboxBusy("outbox is busy") from None
            raise OutboxError("outbox database unavailable or corrupt") from None
        except OSError:
            raise OutboxError("outbox filesystem unavailable") from None
        finally:
            if con is not None:
                con.close()  # Also rolls back uncommitted work on any exception.

    def check(self):
        with self._transaction(check=True):
            pass

    def _prune(self, con, now):
        # Preserve recent delivery attempts long enough to enforce provider cooldowns after restart.
        horizon = max(self.settings.retention_ms, *(item.minimum_interval_ms for item in self.settings.providers))
        con.execute("DELETE FROM notifications WHERE retention_hold=0 AND finished_at_ms <= ? AND next_at_ms <= ?",
                    (now - horizon, now))

    def enqueue(self, notice, providers, now, *, protect=False):
        if not valid_notice(notice) or not valid_timestamp(now):
            raise OutboxError("invalid notification payload or outbox clock")
        known = {item.provider_id for item in self.settings.providers}
        if not providers or len(providers) != len(set(providers)) or not set(providers) <= known:
            raise OutboxError("invalid notification provider selection")
        with self._transaction() as con:
            self._prune(con, now)
            available = self.settings.capacity - con.execute("SELECT count(*) FROM notifications").fetchone()[0]
            inserted = False
            for provider in providers:
                event = notice.event
                existing = con.execute(
                    """SELECT sensor_id, detected_at_ms, monotonic_ms, recording_status, recording_id
                       FROM notifications WHERE provider=? AND event_id=?""", (provider, event.event_id),
                ).fetchone()
                values = (event.sensor_id, event.observed_at_utc_ms, event.monotonic_ms,
                          notice.recording_status, notice.recording_id)
                if existing is not None:
                    if tuple(existing) != values:
                        raise OutboxError("conflicting notification for existing event")
                    continue
                if available <= 0:
                    raise OutboxFull("notification outbox is full")
                notification_id = uuid5(NAMESPACE_URL, f"observation-notifications/{provider}/{event.event_id}").hex
                con.execute(
                    """INSERT INTO notifications (
                        notification_id, provider, event_id, sensor_id, detected_at_ms, monotonic_ms,
                        recording_status, recording_id, created_at_ms, state, max_attempts, next_at_ms, retention_hold
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)""",
                    (notification_id, provider, event.event_id, *values, now, self.settings.max_attempts, now, int(protect)),
                )
                available -= 1
                inserted = True
            if inserted:
                # Leave space for leases, delivery timestamps and last-error text at capacity.
                pages = con.execute("PRAGMA page_count").fetchone()[0]
                free_pages = con.execute("PRAGMA freelist_count").fetchone()[0]
                page_size = con.execute("PRAGMA page_size").fetchone()[0]
                if (pages - free_pages) * page_size > self.settings.database_bytes * 3 // 4:
                    raise OutboxFull("outbox database budget reserved for delivery updates")

    def release_recording(self, event_id, providers):
        with self._transaction() as con:
            con.executemany(
                "UPDATE notifications SET retention_hold=0 WHERE event_id=? AND provider=?",
                [(event_id, name) for name in providers],
            )

    def claim(self, provider, now, minimum_interval_ms):
        with self._transaction() as con:
            self._prune(con, now)
            con.execute(
                """UPDATE notifications SET state='dead', finished_at_ms=?, last_failure=?, lease_token=NULL
                   WHERE provider=? AND state='sending' AND next_at_ms<=? AND attempts>=max_attempts""",
                (now, Failure.INTERRUPTED.value, provider, now),
            )
            last = con.execute(
                "SELECT max(attempted_at_ms) FROM notifications WHERE provider=?", (provider,),
            ).fetchone()[0]
            if last is not None and now < last + minimum_interval_ms:
                return None
            if con.execute(
                "SELECT 1 FROM notifications WHERE provider=? AND last_failure=? AND next_at_ms>? LIMIT 1",
                (provider, Failure.RATE_LIMIT.value, now),
            ).fetchone():
                return None
            row = con.execute(
                """SELECT * FROM notifications
                   WHERE provider=? AND state IN ('pending', 'sending') AND next_at_ms<=? AND attempts<max_attempts
                   AND NOT EXISTS (SELECT 1 FROM notifications
                       WHERE provider=? AND state='sending' AND next_at_ms>?)
                   ORDER BY next_at_ms, created_at_ms, notification_id LIMIT 1""",
                (provider, now, provider, now),
            ).fetchone()
            if row is None:
                return None
            notice = Notice(
                Event(row["event_id"], row["sensor_id"], row["detected_at_ms"], row["monotonic_ms"]),
                row["recording_status"], row["recording_id"],
            )
            if not valid_notice(notice):
                raise OutboxError("outbox row contains an invalid payload")
            attempts = row["attempts"] + 1
            lease = uuid4().hex
            con.execute(
                """UPDATE notifications SET state='sending', attempts=?, attempted_at_ms=?, next_at_ms=?,
                       lease_token=? WHERE notification_id=?""",
                (attempts, now, now + self.settings.lease_ms, lease, row["notification_id"]),
            )
            return Delivery(row["notification_id"], provider, notice, attempts, row["created_at_ms"], lease)

    def finish(self, delivery, now, result, retry_at_ms):
        with self._transaction() as con:
            row = con.execute(
                """SELECT max_attempts FROM notifications
                   WHERE notification_id=? AND state='sending' AND attempts=? AND lease_token=?""",
                (delivery.notification_id, delivery.attempts, delivery.lease_token),
            ).fetchone()
            if row is None:
                return False
            delivered = result.outcome is Outcome.DELIVERED
            transient = result.outcome is Outcome.TRANSIENT
            pending = transient and delivery.attempts < row["max_attempts"]
            state = "delivered" if delivered else "pending" if pending else "dead"
            failure = result.failure.value if result.failure else None
            # Retain the actual last error. The dead state + attempt counter indicate exhaustion.
            con.execute(
                """UPDATE notifications SET state=?, next_at_ms=?, last_failure=?, finished_at_ms=?, delivered_at_ms=?,
                       lease_token=NULL WHERE notification_id=?""",
                (state, retry_at_ms if pending or result.failure is Failure.RATE_LIMIT else now,
                 failure, None if pending else now,
                 now if delivered else None, delivery.notification_id),
            )
            return True

    def records(self):
        with self._transaction() as con:
            return [dict(row) for row in con.execute(
                "SELECT * FROM notifications ORDER BY created_at_ms, notification_id",
            )]
