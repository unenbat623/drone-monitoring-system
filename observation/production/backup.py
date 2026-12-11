"""Online snapshots of SQLite and verified recordings, with non-overwriting restore."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from time import monotonic

from observation.config import read_json_config, unique_json_fields
from observation.engine import Clock
from observation.media.storage import ENTRY, MARKER, METADATA, NAMESPACE, OWNER, RECEIPT, VIDEO, RecordingStore, _directory, _read_small, _regular, _sync_directory
from observation.notifications.outbox import APPLICATION_ID
from observation.production import VERSION
from observation.production.config import Deployment
from platform_adapters.configuration import PlatformConfig

FILE_LIMIT = 30000
MANIFEST_LIMIT = 8 * 1024**2
COMPONENT = re.compile(r"[A-Za-z0-9_.-]{1,128}")


class BackupError(RuntimeError):
    pass


def _dump(path, value):
    with path.open("x", encoding="utf-8") as target:
        json.dump(value, target, sort_keys=True, indent=2)
        target.write("\n")
        target.flush()
        os.fsync(target.fileno())


def _sha(path):
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024**2), b""):
            digest.update(chunk)
            size += len(chunk)
    return {"bytes": size, "sha256": digest.hexdigest()}


def _copy(source, target):
    if not _regular(source):
        raise BackupError("snapshot contains a nonregular file")
    target.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    with source.open("rb") as read, target.open("xb") as write:
        shutil.copyfileobj(read, write, length=1024**2)
        write.flush()
        os.fsync(write.fileno())
    os.chmod(target, 0o600)


def _read_db(path):
    if not _regular(path):
        raise BackupError("SQLite snapshot must be a regular file")
    return sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=0.2)


def _check_db(con, kind):
    con.execute("PRAGMA trusted_schema=OFF")
    if con.execute("PRAGMA integrity_check(1)").fetchone()[0] != "ok":
        raise BackupError("SQLite integrity check failed")
    if kind == "outbox" and (
        con.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
        or con.execute("PRAGMA user_version").fetchone()[0] not in (1, 2)
    ):
        raise BackupError("unsupported outbox database")


def _snapshot_db(source, destination, kind, seconds=8):
    deadline = monotonic() + seconds

    def progress(*_):
        if monotonic() >= deadline:
            raise BackupError("online SQLite snapshot timed out")

    with closing(_read_db(source)) as read, closing(sqlite3.connect(destination)) as write:
        read.backup(write, pages=32, progress=progress, sleep=0.05)
        _check_db(write, kind)
        if write.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
            raise BackupError("snapshot journal mode was not sealed")
    os.chmod(destination, 0o600)
    with destination.open("rb") as handle:
        os.fsync(handle.fileno())


def _safe_relative(name):
    if not isinstance(name, str) or len(name) > 1024:
        return False
    path = PurePosixPath(name)
    return (
        not path.is_absolute() and str(path) == name
        and 1 <= len(path.parts) <= 4
        and all(part not in (".", "..") and COMPONENT.fullmatch(part) for part in path.parts)
    )


def _allowed(name):
    if name in ("profile.json", "deployment.json", "release.json", "data/outbox.sqlite3", "data/dashboard-history.sqlite3"):
        return True
    parts = name.split("/")
    if parts[:2] != ["data", NAMESPACE]:
        return False
    if parts[2:] == [".owner"]:
        return True
    return len(parts) == 4 and ENTRY.fullmatch(parts[2]) is not None and parts[3] in (MARKER, METADATA, VIDEO, RECEIPT)


def _files(directory):
    files = {}
    for current, dirs, names in os.walk(directory, followlinks=False):
        root = Path(current)
        if any(not _directory(root / name) for name in dirs):
            raise BackupError("snapshot contains a nonregular directory")
        for name in names:
            file = root / name
            relative = file.relative_to(directory).as_posix()
            if relative == "backup.json":
                continue
            if not _regular(file) or not _safe_relative(relative) or not _allowed(relative) or len(files) >= FILE_LIMIT:
                raise BackupError("snapshot contains unexpected files or exceeds its inventory limit")
            files[relative] = file
    return files


@contextmanager
def _new_root(destination, child):
    target = Path(destination).absolute()
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        target.mkdir(mode=0o700)
    except FileExistsError:
        raise BackupError("destination already exists") from None
    try:
        with TemporaryDirectory(prefix=".observation-stage-", dir=target.parent) as directory:
            stage = Path(directory)
            yield stage
            for root, _, _ in os.walk(stage, topdown=False):
                _sync_directory(Path(root))
            stage.rename(target / child)
            _sync_directory(target)
            _sync_directory(target.parent)
    except BaseException:
        # The owned reservation is removed only if still empty.
        if not any(target.iterdir()):
            target.rmdir()
        raise


def _store(root, profile):
    return RecordingStore(root, quota_bytes=profile.core["storage_capacity_bytes"],
                          max_records=profile.core["storage_max_records"], preserve_partials=True)


def _verify_recordings(root, profile):
    store = _store(root, profile)
    if not os.path.lexists(store.namespace):
        return 0
    if not _directory(store.namespace):
        raise BackupError("invalid recording namespace")
    # A snapshot does not need a live lock. Reading the catalog cannot create extra files.
    if _read_small(store.namespace / ".owner", len(OWNER)) != OWNER:
        raise BackupError("recording namespace ownership is invalid")
    count = 0
    for path in store.namespace.iterdir():
        if path.name == ".owner":
            continue
        if not ENTRY.fullmatch(path.name):
            raise BackupError("snapshot contains an unexpected recording entry")
        try:
            data = store._verify_entry(path)
            store._receipt(path, data)
        except (OSError, ValueError) as error:
            raise BackupError("recording integrity verification failed") from error
        count += 1
    return count


def _configuration(settings, stage, release):
    raw = settings.public_profile()
    _dump(stage / "profile.json", raw)
    _dump(stage / "deployment.json", {
        "schema_version": 1, "profile": "profile.json", "data_dir": "data",
        "shutdown_seconds": settings.shutdown_seconds, "minimum_free_bytes": settings.minimum_free_bytes,
        "backup_max_age_hours": settings.backup_max_age_hours,
        "requests_per_minute": settings.requests_per_minute,
    })
    _dump(stage / "release.json", release)
    return PlatformConfig.parse(raw)


def backup(settings, destination, release):
    settings.prepare_data()
    profile = settings.profile()
    # No snapshot may be stored in the managed source directory.
    root = settings.data_dir.resolve()
    target = Path(destination).absolute()
    resolved_target = target.resolve()
    if resolved_target == root or root in resolved_target.parents:
        raise BackupError("backup destination must be outside the live data directory")
    store = _store(root, profile)
    with _new_root(target, "snapshot") as stage:
        _configuration(settings, stage, release)
        data = stage / "data"
        data.mkdir(mode=0o700)

        def copy_databases():
            for name, kind in (("outbox.sqlite3", "outbox"), ("dashboard-history.sqlite3", "history")):
                if os.path.lexists(root / name):
                    _snapshot_db(root / name, data / name, kind)

        # Reconciliation takes this same lock before it changes either receipts or the outbox.
        with store._open():
            recordings = data / NAMESPACE
            recordings.mkdir(mode=0o700)
            _copy(store.namespace / ".owner", recordings / ".owner")
            for path in sorted(store.namespace.iterdir()):
                if not ENTRY.fullmatch(path.name):
                    continue
                verified = store._verify_entry(path)
                store._receipt(path, verified)
                for name in (MARKER, METADATA, VIDEO, RECEIPT):
                    if os.path.lexists(path / name):
                        _copy(path / name, recordings / path.name / name)
            copy_databases()
        created = Clock().utc_ms()
        entries = {relative: _sha(file) for relative, file in sorted(_files(stage).items())}
        _dump(stage / "backup.json", {"schema_version": 1, "version": VERSION,
                                    "created_at_utc_ms": created, "files": entries})
        result = verify(stage)
    return {"status": "verified", "created_at_utc_ms": created, "recordings": result["recordings"],
            "snapshot": str(target / "snapshot")}


def verify(snapshot):
    snapshot = Path(snapshot)
    manifest_path = snapshot / "backup.json"
    if not _directory(snapshot) or not _regular(manifest_path) or manifest_path.stat().st_size > MANIFEST_LIMIT:
        raise BackupError("missing or oversized backup manifest")
    with manifest_path.open(encoding="utf-8") as source:
        manifest = json.load(source, object_pairs_hook=unique_json_fields)
    if (
        not isinstance(manifest, dict) or set(manifest) != {"schema_version", "version", "created_at_utc_ms", "files"}
        or type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1
        or not isinstance(manifest["version"], str) or len(manifest["version"]) > 32
        or type(manifest["created_at_utc_ms"]) is not int or not 0 <= manifest["created_at_utc_ms"] < 2**53
        or not isinstance(manifest["files"], dict) or len(manifest["files"]) > FILE_LIMIT
    ):
        raise BackupError("invalid backup manifest")
    entries = _files(snapshot)
    if set(entries) != set(manifest["files"]) or not {"profile.json", "deployment.json", "release.json"} <= entries.keys():
        raise BackupError("backup inventory does not match")
    for name, path in entries.items():
        if _sha(path) != manifest["files"][name]:
            raise BackupError("backup checksum or file size mismatch")
    profile = PlatformConfig.parse(read_json_config(snapshot / "profile.json"))
    release = read_json_config(snapshot / "release.json")
    if not isinstance(release, dict) or release.get("version") != manifest["version"]:
        raise BackupError("backup release version does not match")
    deploy = read_json_config(snapshot / "deployment.json")
    keys = {"schema_version", "profile", "data_dir", "shutdown_seconds", "minimum_free_bytes",
            "backup_max_age_hours", "requests_per_minute"}
    if not isinstance(deploy, dict) or deploy.keys() != keys or (
        deploy["schema_version"], deploy["profile"], deploy["data_dir"]
    ) != (1, "profile.json", "data"):
        raise BackupError("backup deployment configuration is not a safe restore template")
    Deployment.load(snapshot / "deployment.json")
    for name, kind in (("outbox.sqlite3", "outbox"), ("dashboard-history.sqlite3", "history")):
        path = snapshot / "data" / name
        if _regular(path):
            with closing(_read_db(path)) as database:
                _check_db(database, kind)
    return {"status": "verified", "version": manifest["version"], "created_at_utc_ms": manifest["created_at_utc_ms"],
            "recordings": _verify_recordings(snapshot / "data", profile), "files": len(entries)}


def restore(snapshot, destination):
    snapshot = Path(snapshot).absolute()
    verify(snapshot)
    target = Path(destination).absolute()
    if snapshot.resolve() in target.resolve().parents:
        raise BackupError("restore destination must be outside the backup snapshot")
    with _new_root(target, "state") as stage:
        for name, source in _files(snapshot).items():
            _copy(source, stage / name)
        _copy(snapshot / "backup.json", stage / "backup.json")
        result = verify(stage)
        data = stage / "data"
        data.mkdir(mode=0o700, exist_ok=True)
        _dump(data / "backup-freshness.json", {"last_backup_utc_ms": result["created_at_utc_ms"]})
    return {**result, "state": str(target / "state"), "deployment": str(target / "state" / "deployment.json")}
