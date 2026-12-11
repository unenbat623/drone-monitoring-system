"""Bounded SQLite history and an optional non-blocking engine callback."""

import json
import sqlite3
from contextlib import contextmanager
from queue import Empty, Full, Queue
from threading import Event as Signal, Thread

HISTORY_ROWS = 2000


class History:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def _connection(self, write=False):
        if not write and not self.path.is_file():
            yield None
            return
        if write:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.path.touch(mode=0o600, exist_ok=True)
        con = sqlite3.connect(self.path, timeout=0.2)
        try:
            if write:
                con.execute("PRAGMA max_page_count=1024")
                con.execute("""CREATE TABLE IF NOT EXISTS detections (
                    event_id TEXT PRIMARY KEY, sensor_id TEXT NOT NULL, observed_at_utc_ms INTEGER,
                    monotonic_ms INTEGER NOT NULL, confidence REAL)""")
                con.execute("CREATE TABLE IF NOT EXISTS telemetry (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT)")
            with con:
                yield con
        finally:
            con.close()

    def record(self, event, confidence=None):
        with self._connection(write=True) as con:
            con.execute("INSERT OR IGNORE INTO detections VALUES (?, ?, ?, ?, ?)", (
                event.event_id, event.sensor_id, event.observed_at_utc_ms, event.monotonic_ms, confidence,
            ))
            con.execute(
                "DELETE FROM detections WHERE rowid NOT IN (SELECT rowid FROM detections ORDER BY rowid DESC LIMIT ?)",
                (HISTORY_ROWS,),
            )

    def telemetry(self, health, devices):
        value = json.dumps({"health": health, "devices": devices})
        if len(value) > 32768:
            raise ValueError("dashboard telemetry is too large")
        with self._connection(write=True) as con:
            con.execute("INSERT OR REPLACE INTO telemetry VALUES (1, ?)", (value,))

    def read(self):
        with self._connection() as con:
            if con is None:
                return [], {}
            con.row_factory = sqlite3.Row
            detections = [dict(row) for row in con.execute("SELECT * FROM detections LIMIT ?", (HISTORY_ROWS,))]
            telemetry = con.execute("SELECT value FROM telemetry WHERE id=1").fetchone()
            return detections, json.loads(telemetry[0]) if telemetry else {}


class HistorySink:
    """Offer this callable to Engine; it never waits for SQLite."""

    def __init__(self, history, capacity=64):
        self.history = history
        self.queue = Queue(maxsize=capacity)
        self.stop = Signal()
        self.dropped = 0
        self.thread = Thread(target=self._run, daemon=True, name="dashboard-history")
        self.thread.start()

    def __call__(self, event, confidence):
        try:
            self.queue.put_nowait((event, confidence))
        except Full:
            self.dropped += 1

    def close(self, timeout=1):
        self.stop.set()
        self.thread.join(timeout)

    def _run(self):
        while not self.stop.is_set() or not self.queue.empty():
            try:
                event, confidence = self.queue.get(timeout=0.1)
            except Empty:
                continue
            try:
                self.history.record(event, confidence)
            except (OSError, sqlite3.Error):
                self.dropped += 1
