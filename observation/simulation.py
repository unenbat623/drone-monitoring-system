"""Deterministic desktop simulation runner."""

import argparse
import json
import logging
from dataclasses import asdict

from observation.config import Config, ConfigError
from observation.hal import Event, Status
from observation.state import State
from platform_adapters.configuration import PlatformConfig, load_platform_config
from platform_adapters.registry import AdapterError, PlatformFactory
from platform_adapters.sensors import Detection


class SimulationClock:
    def __init__(self):
        self.now = 0

    def monotonic_ms(self):
        return self.now

    def utc_ms(self):
        return 1760000000000 + self.now


class JsonLog(logging.Formatter):
    def format(self, record):
        return json.dumps(record.observation)


def run(config, *, orientation=None):
    clock = SimulationClock()
    profile = PlatformConfig.desktop(config) if isinstance(config, Config) else config
    config = profile.core
    factory = PlatformFactory(runtime="native")
    adapters = factory.open(profile)
    engine = adapters.engine(clock=clock)
    names = tuple(adapters.sensors)
    storage = adapters.drivers.get("storage")
    notifier = adapters.drivers.get("notifier")
    total = config["simulation_sessions"]
    submitted = 0
    next_sample = 0
    commanded = None
    for _ in range(config["simulation_max_ticks"]):
        if engine.state is State.IDLE and not engine.queue and clock.now >= next_sample:
            if submitted == total:
                engine.shutdown()
            else:
                if submitted == 0 and orientation is not None:
                    pan, tilt = orientation
                    status = engine.move_camera(pan, tilt_milli=tilt)
                    if status is not Status.OK:
                        raise RuntimeError(f"simulation camera move failed with {status.name}")
                    commanded = asdict(adapters.drivers["motor"].orientation)
                name = names[submitted % len(names)]
                level = config.sensor_thresholds[name]
                event = Event(str(submitted), name, clock.utc_ms(), clock.monotonic_ms())
                result = adapters.sensors[name].submit(Detection(event, level=0 if level is None else level))
                if result is not Status.OK:
                    raise RuntimeError(f"simulation sensor submission failed with {result.name}")
                submitted += 1
                next_sample = clock.now + max(config["debounce_ms"], config["sensor_cooldown_ms"])
        engine.tick()
        if engine.closed:
            return {
                "health": engine.health(),
                "recorded": [asdict(event) for event, _ in storage.records.values()] if storage else [],
                "notifications": len(notifier.sent) if notifier else 0,
                "commanded_orientation": commanded,
                "capabilities": factory.capabilities(profile, adapters=adapters, health=engine.health()),
            }
        clock.now += config["simulation_tick_ms"]
    raise RuntimeError("simulation exceeded the configured tick budget")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config/simulation.example.json")
    parser.add_argument("--logs", action="store_true", help="emit JSON logs on stderr")
    parser.add_argument("--orientation", nargs=2, type=int, metavar=("PAN", "TILT"),
                        help="manually move the simulated camera before observing, in milli-units")
    args = parser.parse_args()
    handler = logging.StreamHandler() if args.logs else logging.NullHandler()
    if args.logs:
        handler.setFormatter(JsonLog())
    logger = logging.getLogger("observation.engine")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        print(json.dumps(run(load_platform_config(args.config), orientation=args.orientation)))
    except (ConfigError, AdapterError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")
    finally:
        logger.removeHandler(handler)


if __name__ == "__main__":
    main()
