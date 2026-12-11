"""Bounded, sanitized service diagnostics and backup freshness."""

from __future__ import annotations

import json
import os
import shutil
from collections import deque
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic

from observation.engine import Clock
from observation.media.storage import _regular, _sync_directory

HISTORY = 120
MAX_SAMPLE_FILE = 262144


def read_state(path, limit=MAX_SAMPLE_FILE):
    try:
        if not _regular(path):
            return None
        with path.open("rb") as handle:
            raw = handle.read(limit + 1)
        return json.loads(raw) if len(raw) <= limit else None
    except (OSError, ValueError, RecursionError):
        return None


def write_state(path, state):
    name = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".ops-", delete=False) as handle:
            name = handle.name
            handle.write(json.dumps(state, separators=(",", ":"), allow_nan=False).encode())
            handle.flush()
            os.fsync(handle.fileno())
        Path(name).replace(path)
        _sync_directory(path.parent)
    finally:
        if name is not None:
            Path(name).unlink(missing_ok=True)


def _metric(value):
    return value if type(value) in (int, float) and 0 <= value < 2**53 else None


ISSUES = {
    "DISK_LOW", "DISK_UNAVAILABLE", "RECORDING_INTEGRITY", "PARTIAL_RECORDINGS", "OUTBOX_DEGRADED",
    "CATALOG_UNAVAILABLE", "HISTORY_UNAVAILABLE", "ADAPTERS_UNAVAILABLE", "SHUTDOWN_TIMEOUT",
    "DIAGNOSTICS_WRITE_FAILED", "BACKUP_STALE", "CAMERA_UNAVAILABLE", "SENSOR_UNAVAILABLE",
    "WATCHDOG_UNAVAILABLE", "STORAGE_WRITE_FAILURES", "NOTIFICATION_FAILURES",
}


def _sample_fields(row):
    """Filter even persisted history through the same public field allowlist."""
    if not isinstance(row, dict):
        return None
    values = {
        key: _metric(row.get(key)) for key in (
            "utc_ms", "uptime_ms", "host_cpu_percent", "process_cpu_percent", "host_ram_used_bytes",
            "host_ram_total_bytes", "process_rss_bytes", "disk_total_bytes", "disk_used_bytes", "disk_free_bytes",
            "storage_failures", "sensors_online", "sensors_total", "queue_size", "queue_capacity",
            "notifications_failed", "notifications_pending", "reconciled", "reconciliation_deferred",
            "backup_utc_ms", "backup_age_seconds",
        )
    }
    values.update({
        key: row[key] if type(row.get(key)) is bool else None
        for key in ("camera_available", "watchdog_available", "backup_fresh")
    })
    issues = row.get("issues")
    values["issues"] = [code for code in issues if isinstance(code, str) and code in ISSUES] if isinstance(issues, list) else []
    return values


class Diagnostics:
    def __init__(self, settings, data, *, ps=None, clock=None, runtime_issue=None):
        self.settings = settings
        self.data = data
        self.clock = clock if clock is not None else Clock()
        self.started = monotonic()
        self.runtime_issue = runtime_issue
        self.path = settings.data_dir / "diagnostics.json"
        prior = read_state(self.path)
        entries = prior if isinstance(prior, list) else []
        self.history = deque(filter(None, (_sample_fields(item) for item in entries[-HISTORY:])), maxlen=HISTORY)
        if ps is None:
            import psutil
            ps = psutil
        self.ps = ps
        self.process = ps.Process()
        self.current = _sample_fields({})
        self._public = {"current": self.current, "history": [], "simulation": data.simulation}

    def snapshot(self):
        return self._public

    def sample(self):
        status = self.data.snapshot.status
        health = self.data.health_provider() if self.data.health_provider else self.data.telemetry.get("health", {})
        issues = {self.runtime_issue} if self.runtime_issue else set()
        error_codes = {item.error_code for item in status.recent_errors}
        if status.storage.corrupt_records:
            issues.add("RECORDING_INTEGRITY")
        if self.data.inventory.partial:
            issues.add("PARTIAL_RECORDINGS")
        for source, code in (
            ("OUTBOX_UNAVAILABLE", "OUTBOX_DEGRADED"),
            ("RECORDING_CATALOG_UNAVAILABLE", "CATALOG_UNAVAILABLE"),
            ("HISTORY_UNAVAILABLE", "HISTORY_UNAVAILABLE"),
        ):
            if source in error_codes:
                issues.add(code)
        if status.camera_available is False:
            issues.add("CAMERA_UNAVAILABLE")
        if any(item.available is False and item.role == "sensor" for item in self.data.snapshot.devices):
            issues.add("SENSOR_UNAVAILABLE")
        if health.get("adapters", {}).get("watchdog", {}).get("available") is False:
            issues.add("WATCHDOG_UNAVAILABLE")
        storage_failures = sum(error.component == "storage" and error.severity in ("WARNING", "ERROR")
                               for error in status.recent_errors)
        if storage_failures:
            issues.add("STORAGE_WRITE_FAILURES")
        if status.notification_counts["dead"]:
            issues.add("NOTIFICATION_FAILURES")
        worker = read_state(self.settings.data_dir / "notification-health.json", 8192)
        if isinstance(worker, dict) and worker.get("state") == "degraded":
            issues.add("OUTBOX_DEGRADED")
        try:
            disk = shutil.disk_usage(self.settings.data_dir)
            if disk.free < self.settings.minimum_free_bytes or status.storage.used_bytes >= status.storage.quota_bytes:
                issues.add("DISK_LOW")
        except OSError:
            disk = None
            issues.add("DISK_UNAVAILABLE")
        try:
            ram, rss = self.ps.virtual_memory(), self.process.memory_info().rss
            cpu, process_cpu = self.ps.cpu_percent(), self.process.cpu_percent()
        except (OSError, self.ps.Error):
            ram = rss = cpu = process_cpu = None
        now = self.clock.utc_ms()
        backup = read_state(self.settings.data_dir / "backup-freshness.json", 1024)
        last_backup = _metric(backup.get("last_backup_utc_ms")) if isinstance(backup, dict) else None
        age = max(0, (now - last_backup) // 1000) if last_backup is not None else None
        fresh = age is not None and age <= self.settings.backup_max_age_hours * 3600
        if not fresh:
            issues.add("BACKUP_STALE")
        queue = health.get("queue", {})
        watchdog = health.get("adapters", {}).get("watchdog", {})
        item = _sample_fields({
            "utc_ms": now, "uptime_ms": int((monotonic() - self.started) * 1000),
            "host_cpu_percent": cpu, "process_cpu_percent": process_cpu,
            "host_ram_total_bytes": ram.total if ram else None, "host_ram_used_bytes": ram.used if ram else None,
            "process_rss_bytes": rss, "disk_total_bytes": disk.total if disk else None,
            "disk_used_bytes": disk.used if disk else None, "disk_free_bytes": disk.free if disk else None,
            "storage_failures": storage_failures,
            "camera_available": status.camera_available, "watchdog_available": watchdog.get("available"),
            "sensors_online": status.sensors_online, "sensors_total": status.sensors_total,
            "queue_size": queue.get("size"), "queue_capacity": queue.get("capacity"),
            "notifications_failed": status.notification_counts["dead"],
            "notifications_pending": status.notification_counts["pending"] + status.notification_counts["sending"],
            "reconciled": status.reconciliation.reconciled, "reconciliation_deferred": status.reconciliation.deferred,
            "backup_utc_ms": last_backup, "backup_age_seconds": age, "backup_fresh": fresh, "issues": sorted(issues),
        })
        self.history.append(item)
        try:
            write_state(self.path, list(self.history))
        except OSError:
            item["issues"].append("DIAGNOSTICS_WRITE_FAILED")
        self.current = item
        self._public = {"current": item, "history": list(self.history)[-30:], "simulation": self.data.simulation}



def write_worker_state(path, state, network="unknown"):
    prior = read_state(path, 8192)
    entries = prior.get("history", []) if isinstance(prior, dict) else []
    states = {"running", "stopped", "degraded"}
    networks = {"online", "offline", "unknown"}
    history = [
        {"state": entry["state"], "network": entry["network"], "utc_ms": _metric(entry.get("utc_ms"))}
        for entry in entries[-31:] if isinstance(entry, dict)
        and isinstance(entry.get("state"), str) and entry["state"] in states
        and isinstance(entry.get("network"), str) and entry["network"] in networks
    ] if isinstance(entries, list) else []
    item = {"state": state, "network": network, "utc_ms": Clock().utc_ms()}
    write_state(path, {**item, "history": [*history, item]})
