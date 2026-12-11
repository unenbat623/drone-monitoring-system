"""Run a packaged host service or an offline operator command."""

import argparse
import json
import os
import sqlite3
from pathlib import Path
from urllib.error import URLError

from observation.config import ConfigError
from observation.notifications.outbox import OutboxError
from observation.notifications.providers import ProviderSetupError
from observation.production.backup import BackupError, backup, restore, verify
from observation.production.config import Deployment
from observation.production.diagnostics import write_state
from observation.production.hardware import inspect_manifest
from observation.production.runtime import healthcheck, notification_worker, release_info, serve, validate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=(
        "version", "validate", "serve", "notify", "health", "backup", "verify-backup", "restore", "hardware",
    ))
    parser.add_argument("--config", default=os.environ.get("OBS_DEPLOYMENT", "config/production.example.json"))
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--manifest", type=Path, default=Path("config/hardware.example.json"))
    parser.add_argument("--ready", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "version":
            result = release_info()
        elif args.command == "hardware":
            result = inspect_manifest(args.manifest)
        elif args.command in ("restore", "verify-backup"):
            if args.snapshot is None or (args.command == "restore" and args.destination is None):
                raise ConfigError("select the backup snapshot and, for restore, a new destination")
            result = restore(args.snapshot, args.destination) if args.command == "restore" else verify(args.snapshot)
        else:
            settings = Deployment.load(args.config)
            if args.command == "serve":
                serve(settings, os.environ)
                return
            if args.command == "notify":
                notification_worker(settings, os.environ)
                return
            if args.command == "health":
                result = healthcheck(settings, os.environ, ready=args.ready)
            elif args.command == "backup":
                if args.destination is None:
                    raise ConfigError("backup requires a new destination")
                result = backup(settings, args.destination, release_info())
                try:
                    write_state(settings.data_dir / "backup-freshness.json",
                                {"last_backup_utc_ms": result["created_at_utc_ms"]})
                except OSError:
                    result["freshness_recorded"] = False
            else:
                profile = validate(settings, os.environ)
                result = {"status": "valid", "platform": profile.platform, **release_info()}
        print(json.dumps(result, sort_keys=True))
    except (ConfigError, BackupError, OutboxError, ProviderSetupError) as error:
        parser.exit(78, f"production validation failed: {error}\n")
    except (OSError, ValueError, URLError, sqlite3.Error):
        parser.exit(1, "production operation failed; preserve existing state and check the operator guide\n")


if __name__ == "__main__":
    main()
