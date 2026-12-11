"""Local recording transactions and a one-slot non-blocking storage HAL adapter."""

from __future__ import annotations

import errno
import hashlib
import io
import json
import os
import re
import shutil
import stat
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event as Signal, Thread

from observation.config import unique_json_fields
from observation.engine import Clock
from observation.hal import Event, Status
from observation.media.format import InvalidMedia, VIDEO, inspect_y4m
from observation.media.metadata import RecordedBytes, manifest, utc, valid_capture, valid_manifest

NAMESPACE = "drone-recordings-v1"
OWNER = b"observation recording store v1\n"
MARKER = ".transaction"
METADATA = "metadata.json"
RECEIPT = ".notification-receipt"
RECEIPT_TEMP = ".notification-receipt.tmp"
CORE_FILES = {MARKER, VIDEO, METADATA}
ENTRY_FILES = CORE_FILES | {RECEIPT, RECEIPT_TEMP}
ENTRY = re.compile(r"event-([0-9a-f]{64})")
STAGING = re.compile(r"(pending|retired)-([0-9a-f]{32})")
TOKEN = re.compile(rb"observation-v1 ([0-9a-f]{64}) ([0-9a-f]{32})\n")


class InvalidEntry(ValueError):
    pass


def _read_small(path, budget):
    if not _regular(path):
        raise InvalidEntry("expected a regular file")
    with path.open("rb") as stream:
        result = stream.read(budget + 1)
    if len(result) > budget:
        raise InvalidEntry("recording control file exceeds its size limit")
    return result


def _regular(path):
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except FileNotFoundError:
        return False


def _directory(path):
    try:
        return stat.S_ISDIR(path.lstat().st_mode)
    except FileNotFoundError:
        return False


def _write(path, data):
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _sync_directory(path):
    if os.name == "nt":
        return
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        try:
            os.fsync(descriptor)
        except OSError as error:
            if error.errno not in (errno.EINVAL, errno.ENOTSUP):
                raise
    finally:
        os.close(descriptor)


@contextmanager
def _locked(stream):
    if os.name == "nt":
        import msvcrt
        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            if error.errno == errno.EACCES:
                raise BlockingIOError(errno.EAGAIN, "recording store is busy") from None
            raise
        try:
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _event_key(event_id):
    return hashlib.sha256(event_id.encode("ascii")).hexdigest()


@dataclass
class Inventory:
    records: list[dict] = field(default_factory=list)
    corrupt: int = 0
    recovered: int = 0
    partial: int = 0
    occupied_bytes: int = 0
    occupied_records: int = 0
    free_bytes: int | None = None


class RecordingStore:
    """Synchronous local filesystem operations for workers and offline maintenance."""

    def __init__(
        self, directory, *, quota_bytes, max_records, min_free_bytes=0,
        retention_ms=0, evict_oldest=False, clock=None, notification_providers=(), preserve_partials=False,
    ):
        self.namespace = Path(directory) / NAMESPACE
        self.quota_bytes = quota_bytes
        self.max_records = max_records
        self.min_free_bytes = min_free_bytes
        self.retention_ms = retention_ms
        self.evict_oldest = evict_oldest
        self.clock = clock if clock is not None else Clock()
        self.notification_providers = tuple(sorted(notification_providers))
        self.preserve_partials = preserve_partials

    @contextmanager
    def _open(self):
        self.namespace.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.namespace.mkdir(mode=0o700)
        except FileExistsError:
            pass
        else:
            _write(self.namespace / ".owner", OWNER)
            _sync_directory(self.namespace)
            _sync_directory(self.namespace.parent)
        if not _directory(self.namespace) or _read_small(self.namespace / ".owner", len(OWNER)) != OWNER:
            raise InvalidEntry("recording namespace is not owned by this store")
        lock = self.namespace / ".lock"
        try:
            _write(lock, b"\0")
        except FileExistsError:
            if not _regular(lock):
                raise InvalidEntry("invalid recording store lock")
        with lock.open("r+b") as stream, _locked(stream):
            yield

    @staticmethod
    def _token(path):
        if not _directory(path):
            raise InvalidEntry("recording entry is not a directory")
        match = TOKEN.fullmatch(_read_small(path / MARKER, 128))
        if match is None:
            raise InvalidEntry("unknown transaction owner")
        return match[1].decode("ascii"), match[2].decode("ascii")

    @staticmethod
    def _safe_files(path, allowed):
        files = set()
        for child in path.iterdir():
            if child.name not in allowed or not _regular(child):
                raise InvalidEntry("unexpected files in recording entry")
            files.add(child.name)
        return files

    def _remove_staging(self, path, recording_id):
        _, actual_id = self._token(path)
        if actual_id != recording_id:
            raise InvalidEntry("staging ID does not match")
        files = self._safe_files(path, ENTRY_FILES)
        for name in (VIDEO, METADATA, RECEIPT, RECEIPT_TEMP, MARKER):
            if name in files:
                (path / name).unlink()
        path.rmdir()
        _sync_directory(self.namespace)

    def _verify_entry(self, path):
        metadata = self._index_entry(path)
        with (path / VIDEO).open("rb") as stream:
            size, digest = inspect_y4m(stream)
        if metadata["file_size"] != size or metadata["sha256"] != digest:
            raise InvalidEntry("recording integrity check failed")
        return metadata

    def _scan(self, *, verify=True, recover_staging=True):
        inventory = Inventory()
        for path in self.namespace.iterdir():
            staging = STAGING.fullmatch(path.name)
            if staging:
                if not recover_staging or self.preserve_partials:
                    inventory.partial += 1
                    if self.preserve_partials and _directory(path):
                        inventory.occupied_records += 1
                        for name in ENTRY_FILES:
                            if _regular(path / name):
                                inventory.occupied_bytes += (path / name).stat().st_size
                    continue
                try:
                    self._remove_staging(path, staging[2])
                    inventory.recovered += 1
                except (OSError, ValueError):
                    inventory.corrupt += 1
                continue
            if not ENTRY.fullmatch(path.name):
                continue
            inventory.occupied_records += 1
            if _directory(path):
                for name in (VIDEO, METADATA, RECEIPT, RECEIPT_TEMP, MARKER):
                    if _regular(path / name):
                        inventory.occupied_bytes += (path / name).stat().st_size
            try:
                if verify:
                    data = self._verify_entry(path)
                else:
                    data = self._index_entry(path)
                inventory.records.append(data)
            except (OSError, ValueError, RecursionError):
                inventory.corrupt += 1
        return inventory

    def _index_entry(self, path):
        """Read bounded metadata for accounting. Verify contents before any eviction."""
        key, recording_id = self._token(path)
        if path.name != f"event-{key}":
            raise InvalidEntry("unexpected event key")
        if not CORE_FILES <= self._safe_files(path, ENTRY_FILES):
            raise InvalidEntry("incomplete recording")
        data = json.loads(_read_small(path / METADATA, 4096), object_pairs_hook=unique_json_fields)
        if (
            not valid_manifest(data) or _event_key(data["event_id"]) != key or data["recording_id"] != recording_id
            or data["file_size"] != (path / VIDEO).stat().st_size
        ):
            raise InvalidEntry("recording metadata does not match")
        return data

    def recover(self):
        """Recover managed partials and verify committed entries. Run outside the engine."""
        with self._open():
            inventory = self._scan()
            inventory.free_bytes = shutil.disk_usage(self.namespace).free
            return inventory

    def catalog(self):
        if not os.path.lexists(self.namespace):
            return Inventory()
        with self._open():
            result = self._scan(verify=False, recover_staging=False)
            result.free_bytes = shutil.disk_usage(self.namespace).free
            return result

    def verified(self, event_id, read=None, *, recording_id=None):
        path = self.namespace / f"event-{_event_key(event_id)}"
        with self._open():
            data = self._verify_entry(path)
            if recording_id is not None and data["recording_id"] != recording_id:
                raise InvalidEntry("recording ID changed")
            if read is None:
                return data
            with (path / VIDEO).open("rb") as stream:
                return read(stream)

    @staticmethod
    def _receipt(path, data):
        receipt = path / RECEIPT
        if not os.path.lexists(receipt):
            return None
        value = _read_small(receipt, 256).decode("ascii")
        for state in ("enqueued", "released"):
            if value == f"{data['recording_id']} {state}\n":
                return state
        raise InvalidEntry("invalid notification receipt")

    def _write_receipt(self, path, data, state):
        temporary = path / RECEIPT_TEMP
        if _regular(temporary):
            temporary.unlink()
        _write(temporary, f"{data['recording_id']} {state}\n".encode("ascii"))
        temporary.replace(path / RECEIPT)
        _sync_directory(path)

    def pending_intents(self, limit, *, after=None):
        if not os.path.lexists(self.namespace):
            return []
        result = []
        with self._open():
            entries = sorted(path for path in self.namespace.iterdir() if ENTRY.fullmatch(path.name))
            cursor = f"event-{_event_key(after)}" if after else ""
            for path in sorted(entries, key=lambda entry: entry.name <= cursor):
                try:
                    data = self._index_entry(path)
                    if data.get("notification_providers") and self._receipt(path, data) != "released":
                        result.append(data["event_id"])
                        if len(result) >= limit:
                            break
                except (OSError, ValueError, RecursionError):
                    continue
        return result

    def reconcile_intent(self, event_id, enqueue, release, *, expected_id=None):
        path = self.namespace / f"event-{_event_key(event_id)}"
        with self._open():
            data = self._index_entry(path)
            if expected_id is not None and (
                expected_id != data["recording_id"] or not data.get("notification_providers")
            ):
                raise InvalidEntry("recording receipt does not match a committed intent")
            if not data.get("notification_providers"):
                return False
            state = self._receipt(path, data)
            if state == "released":
                return False
            if state is None:
                self._verify_entry(path)
                enqueue(data)
                self._write_receipt(path, data, "enqueued")
            release(data)
            self._write_receipt(path, data, "released")
            return True

    def _expire(self, data, inventory):
        directory = self.namespace / f"event-{_event_key(data['event_id'])}"
        try:
            if self._verify_entry(directory) != data:
                return
        except (OSError, ValueError, RecursionError):
            return
        if data.get("notification_providers"):
            try:
                if self._receipt(directory, data) != "released":
                    return
            except (OSError, ValueError):
                return
        size = sum((directory / name).stat().st_size for name in ENTRY_FILES if _regular(directory / name))
        retired = self.namespace / f"retired-{data['recording_id']}"
        if os.path.lexists(retired):
            return
        directory.rename(retired)
        _sync_directory(self.namespace)
        self._remove_staging(retired, data["recording_id"])
        inventory.occupied_bytes -= size
        inventory.occupied_records -= 1

    def _has_room(self, inventory, size):
        return (
            inventory.occupied_bytes + size <= self.quota_bytes
            and inventory.occupied_records < self.max_records
            and shutil.disk_usage(self.namespace).free >= self.min_free_bytes + size
        )

    def _make_room(self, inventory, size, now):
        if size > self.quota_bytes:
            return False
        dated = sorted(
            (item for item in inventory.records if item["saved_at_utc_ms"] is not None),
            key=lambda item: (item["saved_at_utc_ms"], item["recording_id"]),
        )
        expired = []
        keep = []
        for data in dated:
            if self.retention_ms and now is not None and now - data["saved_at_utc_ms"] >= self.retention_ms:
                expired.append(data)
            else:
                keep.append(data)
        for data in expired:
            self._expire(data, inventory)
        if self.evict_oldest:
            for data in keep:
                if self._has_room(inventory, size):
                    break
                self._expire(data, inventory)
        return self._has_room(inventory, size)

    def save(self, event, recording):
        if not isinstance(recording, RecordedBytes):
            return Status.INVALID
        info = recording.info
        if not valid_capture(info) or (info.event_id, info.sensor_id) != (event.event_id, event.sensor_id):
            return Status.INVALID
        if len(recording) > self.quota_bytes:
            return Status.FULL
        try:
            size, digest = inspect_y4m(io.BytesIO(recording))
            with self._open():
                return self._commit(event, info, recording, size, digest)
        except (InvalidEntry, InvalidMedia, ValueError, RecursionError):
            return Status.INVALID
        except OSError as error:
            if error.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)):
                return Status.FULL
            if error.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                return Status.BUSY
            return Status.OFFLINE

    def _commit(self, event, info, recording, size, digest):
        detection = {"observed_at_utc_ms": event.observed_at_utc_ms, "monotonic_ms": event.monotonic_ms}

        def expected(saved_at):
            return manifest(info, size, digest, saved_at, detection=detection, providers=self.notification_providers)

        key = _event_key(info.event_id)
        destination = self.namespace / f"event-{key}"
        if os.path.lexists(destination):
            old = self._verify_entry(destination)
            base = manifest(info, size, digest, old["saved_at_utc_ms"])
            # A retry may reopen a pre-upgrade recording or use a changed provider profile.
            claimed = {key: old[key] for key in base}
            if claimed != base or old.get("detection", detection) != detection:
                return Status.INVALID
            _sync_directory(self.namespace)
            return Status.OK
        now = utc(self.clock.utc_ms())
        data = json.dumps(expected(now), sort_keys=True).encode("utf-8") + b"\n"
        marker = f"observation-v1 {key} {info.recording_id}\n".encode("ascii")
        inventory = self._scan(verify=False)
        if any(record["recording_id"] == info.recording_id for record in inventory.records):
            return Status.INVALID
        if not self._make_room(inventory, size + len(data) + len(marker), now):
            return Status.FULL
        stage = self.namespace / f"pending-{info.recording_id}"
        stage.mkdir(mode=0o700)
        _write(stage / MARKER, marker)
        _write(stage / VIDEO, recording)
        _write(stage / METADATA, data)
        _sync_directory(stage)
        stage.rename(destination)
        _sync_directory(self.namespace)
        if self._verify_entry(destination) != expected(now):
            return Status.INVALID
        return Status.OK


@dataclass
class WriteRequest:
    event: Event
    recording: bytes
    result: Status = Status.BUSY
    done: Signal = field(default_factory=Signal)


class FileStorage:
    """A fixed one-request worker slot. Calls never wait for disk or a lock."""

    def __init__(self, store):
        self.store = store
        self.request = None
        self.last_status = Status.IDLE
        self.last_receipt = None

    def confirmed_recording_id(self, event):
        if self.last_receipt is not None and self.last_receipt[0] == event:
            return self.last_receipt[1]
        return None

    def volume_status(self):
        return self.last_status

    def save(self, event, recording):
        request = self.request
        if request is not None:
            if not request.done.is_set():
                return Status.BUSY
            self.request = None
            self.last_status = request.result
            if request.event == event and request.recording is recording:
                if request.result is Status.OK and isinstance(recording, RecordedBytes):
                    self.last_receipt = (event, recording.info.recording_id)
                return self.last_status
        request = WriteRequest(event, recording)
        Thread(target=self._write, args=(request,), daemon=True, name="observation-storage").start()
        self.request = request
        return Status.BUSY

    def _write(self, request):
        try:
            request.result = self.store.save(request.event, request.recording)
        except Exception:
            request.result = Status.FAULT
        finally:
            request.done.set()
