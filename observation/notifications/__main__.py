"""Run the notification worker, inspect the outbox, or demonstrate offline recovery."""

from __future__ import annotations

import argparse
import json
import signal
from collections import Counter
from dataclasses import replace
from pathlib import Path

from observation.config import ConfigError
from observation.media.__main__ import capture_once
from observation.media.storage import RecordingStore
from observation.notifications.outbox import OutboxError, SQLiteOutbox
from observation.notifications.reconcile import Reconciler
from observation.notifications.providers import MockProvider, ProviderSetupError, build_provider
from observation.notifications.service import DeliveryService
from platform_adapters.configuration import load_platform_config
from platform_adapters.desktop import MockLink
from platform_adapters.registry import AdapterError, BuildContext, PlatformFactory, PlatformMismatch


def _settings(profile):
    if profile.notifications is None:
        raise ConfigError("select durable-outbox and configure notifications")
    return profile.notifications


def demo(profile):
    settings = _settings(profile)
    if (
        profile.platform != "native" or profile.media is None
        or profile.drivers.get("camera") not in ("synthetic-camera", "desktop-file-camera")
        or profile.drivers.get("network") != "mock-network"
        or set(profile.sensors.values()) != {"mock-event"}
        or profile.drivers.get("motor") is not None
        or len(settings.providers) != 1 or settings.providers[0].kind != "mock"
    ):
        raise ConfigError("notification demo requires one mock provider, mock network and synthetic recording")

    captured = capture_once(profile)
    event_id = captured["event_id"]
    provider_id = settings.providers[0].provider_id

    def row(outbox):
        return next((item for item in outbox.records() if item["event_id"] == event_id), None)

    offline_link = MockLink(False)
    offline_outbox = SQLiteOutbox(settings)
    offline_provider = MockProvider()
    prior = DeliveryService(offline_outbox, settings, {provider_id: offline_provider}, offline_link)
    prior.step()
    pending = row(offline_outbox)
    if pending is None or pending["state"] != "pending" or pending["attempts"] != 0:
        raise RuntimeError("offline notification was not durably queued")
    prior.stop()

    # Reopen the database with a fresh worker and no carried-over in-memory provider state.
    outbox = SQLiteOutbox(settings)
    outbox.check()
    link = MockLink(False)
    provider = MockProvider()
    worker = DeliveryService(outbox, settings, {provider_id: provider}, link)
    worker.step()
    link.online = True
    for _ in range(settings.capacity):
        if not worker.step():
            break
        current = row(outbox)
        if current is None or current["state"] == "delivered":
            break
    worker.stop()
    delivered = row(outbox)
    if delivered is None or delivered["state"] != "delivered" or delivered["recording_id"] != captured["recording_id"]:
        raise RuntimeError("notification did not recover or match the recording")

    store = RecordingStore(
        profile.media.directory, quota_bytes=profile.core["storage_capacity_bytes"],
        max_records=profile.core["storage_max_records"],
    )
    inventory = store.recover()
    if not any(
        item["event_id"] == event_id and item["sha256"] == captured["sha256"] for item in inventory.records
    ):
        raise RuntimeError("committed recording failed integrity verification after delivery")
    return {
        "status": "verified", "database": str(settings.database), "notification_id": delivered["notification_id"],
        "state_before_restart": pending["state"], "state_after_restart": delivered["state"],
        "delivery_attempts": delivered["attempts"], "network_recoveries": worker.recoveries,
        "event_id": event_id, "recording_id": captured["recording_id"], "recording_status": "saved",
        "recording": captured["recording"], "metadata": captured["metadata"], "sha256": captured["sha256"],
    }


def capture(profile):
    """Commit a local capture and confirm all provider rows without running delivery."""
    settings = _settings(profile)
    if profile.platform != "native" or profile.media is None or set(profile.sensors.values()) != {"mock-event"}:
        raise ConfigError("capture requires desktop media and mock sensor inputs")
    captured = capture_once(profile)
    rows = [
        item for item in SQLiteOutbox(settings).records()
        if item["event_id"] == captured["event_id"]
    ]
    if {item["provider"] for item in rows} != {item.provider_id for item in settings.providers} or not all(
        item["recording_status"] == "saved" and item["recording_id"] == captured["recording_id"]
        for item in rows
    ):
        raise RuntimeError("recording committed but notification handoff was incomplete")
    return {**captured, "notifications": {item["provider"]: item["state"] for item in rows}}


def _work(profile):
    settings = _settings(profile)
    factory = PlatformFactory()
    if profile.platform != factory.runtime:
        raise PlatformMismatch("notification worker profile does not match the runtime")
    network_spec = factory.registry.get("network", profile.drivers["network"])
    link = network_spec.build(BuildContext(profile))
    outbox = SQLiteOutbox(settings)
    outbox.check()
    providers = {item.provider_id: build_provider(item) for item in settings.providers}
    worker = DeliveryService(outbox, settings, providers, link)
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: worker.stop())
    reconcile = None
    if profile.media is not None:
        store = RecordingStore(
            profile.media.directory, quota_bytes=profile.core["storage_capacity_bytes"],
            max_records=profile.core["storage_max_records"],
        )
        reconcile = Reconciler(store, outbox).tick
    worker.run(reconcile)
    return {"status": "stopped", "network": worker.network, "recoveries": worker.recoveries}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("demo", "capture", "work", "status"))
    parser.add_argument("--config", default="config/notifications.example.json")
    parser.add_argument("--directory", type=Path, help="demo-only override for both recording and outbox location")
    args = parser.parse_args()
    try:
        profile = load_platform_config(args.config)
        if args.directory is not None:
            if args.mode != "demo" or profile.media is None:
                raise ConfigError("--directory is only available for the recording demo")
            profile = replace(profile, media=replace(profile.media, directory=args.directory),
                              notifications=replace(_settings(profile), database=args.directory / "outbox.sqlite3"))
        if args.mode == "demo":
            result = demo(profile)
        elif args.mode == "capture":
            result = capture(profile)
        elif args.mode == "work":
            result = _work(profile)
        else:
            outbox = SQLiteOutbox(_settings(profile))
            outbox.check()
            rows = outbox.records()
            result = {
                "states": dict(Counter(row["state"] for row in rows)),
                "last_failures": dict(Counter(row["last_failure"] for row in rows if row["last_failure"])),
            }
        print(json.dumps(result, sort_keys=True))
    except (ConfigError, AdapterError, OutboxError, ProviderSetupError, RuntimeError) as error:
        parser.exit(1, f"notifications failed: {error}\n")


if __name__ == "__main__":
    main()
