"""Run an offline detection, capture, save and integrity verification."""

import argparse
import json
import time
from dataclasses import replace
from pathlib import Path

from observation.config import ConfigError
from observation.engine import Clock
from observation.hal import Event, Status
from observation.media.storage import METADATA, _event_key
from observation.state import State
from platform_adapters.configuration import load_platform_config
from platform_adapters.registry import AdapterError, PlatformFactory
from platform_adapters.sensors import Detection


def run(profile):
    if (
        profile.media is None or profile.drivers.get("camera") not in ("synthetic-camera", "desktop-file-camera")
        or profile.core["notifications_enabled"] or profile.drivers.get("motor") is not None
        or set(profile.sensors.values()) != {"mock-event"}
    ):
        raise ConfigError("the offline demo requires mock sensors, a synthetic camera and file storage")

    return capture_once(profile)


def capture_once(profile):
    """Capture one synthetic fixture using a selected desktop profile."""
    adapters = PlatformFactory(runtime="native").open(profile)
    clock = Clock()
    engine = adapters.engine(clock=clock)
    store = adapters.drivers["storage"].store
    startup = store.recover()
    name = next(iter(adapters.sensors))
    started = clock.monotonic_ms()
    if adapters.sensors[name].submit(Detection(Event("offline-demo", name, clock.utc_ms(), 0), level=0)) is not Status.OK:
        raise RuntimeError("demo sensor rejected its detection")

    event_id = None
    finished = False
    budget = profile.core["recording_ms"] + profile.core["observation_ms"] + 10000
    deadline = started + budget
    try:
        while clock.monotonic_ms() < deadline:
            engine.tick()
            if engine.event is not None:
                event_id = engine.event.event_id
            if event_id is not None and engine.state is State.IDLE:
                finished = True
                break
            if engine.state is State.ERROR:
                break
            time.sleep(0.002)
    finally:
        engine.shutdown()
        # A wedged backend must not indefinitely hold the demo process.
        for _ in range(500):
            if engine.closed:
                break
            engine.tick()
            time.sleep(0.002)

    if not finished or not engine.closed:
        raise RuntimeError("recording session did not finish within the demo deadline")
    inventory = store.recover()
    item = next((record for record in inventory.records if record["event_id"] == event_id), None)
    if item is None:
        raise RuntimeError("recording was not committed and verified")
    directory = store.namespace / f"event-{_event_key(event_id)}"
    return {
        "status": "verified", "recording": str(directory / item["recording_path"]),
        "metadata": str(directory / METADATA), "event_id": event_id,
        "recording_id": item["recording_id"], "sha256": item["sha256"],
        "file_size": item["file_size"], "free_bytes": inventory.free_bytes,
        "recovered_partials": startup.recovered + inventory.recovered,
        "corrupt_entries": inventory.corrupt,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config/recording.example.json")
    parser.add_argument("--directory", type=Path, help="override the recording directory")
    args = parser.parse_args()
    try:
        profile = load_platform_config(args.config)
        if args.directory is not None and profile.media is not None:
            profile = replace(profile, media=replace(profile.media, directory=args.directory))
        print(json.dumps(run(profile), sort_keys=True))
    except (ConfigError, AdapterError, OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"recording demo failed: {error}\n")


if __name__ == "__main__":
    main()
