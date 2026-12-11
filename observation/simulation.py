"""Deterministic offline Phase 2 runner."""

import argparse
import json
import logging
from dataclasses import asdict

from observation.config import ConfigError, load_config
from observation.engine import Engine
from observation.hal import Reading
from observation.mock import MockCamera, MockMotor, MockNotifier, MockSensor, MockStorage, MockWatchdog
from observation.state import State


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


def run(config):
    clock = SimulationClock()
    sensors = {name: MockSensor() for name in config.sensor_thresholds}
    storage = MockStorage(config["storage_capacity_bytes"], config["storage_max_records"])
    notifier = MockNotifier(config["simulation_online"])
    engine = Engine(
        config, sensors, camera=MockCamera(), storage=storage, notifier=notifier,
        motor=MockMotor(config["motor_min_milli"], config["motor_max_milli"]),
        watchdog=MockWatchdog(), clock=clock,
    )
    names = tuple(sensors)
    total = config["simulation_sessions"]
    submitted = 0
    next_sample = 0
    for _ in range(config["simulation_max_ticks"]):
        if engine.state is State.IDLE and not engine.queue and clock.now >= next_sample:
            if submitted == total:
                engine.shutdown()
            else:
                name = names[submitted % len(names)]
                level = config.sensor_thresholds[name]
                sensors[name].events.append(Reading(str(submitted), 0 if level is None else level))
                submitted += 1
                next_sample = clock.now + max(config["debounce_ms"], config["sensor_cooldown_ms"])
        engine.tick()
        if engine.closed:
            return {
                "health": engine.health(),
                "recorded": [asdict(event) for event, _ in storage.records.values()],
                "notifications": len(notifier.sent),
            }
        clock.now += config["simulation_tick_ms"]
    raise RuntimeError("simulation exceeded the configured tick budget")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config/simulation.example.json")
    parser.add_argument("--logs", action="store_true", help="emit JSON logs on stderr")
    args = parser.parse_args()
    handler = logging.StreamHandler() if args.logs else logging.NullHandler()
    if args.logs:
        handler.setFormatter(JsonLog())
    logger = logging.getLogger("observation.engine")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        print(json.dumps(run(load_config(args.config))))
    except (ConfigError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")
    finally:
        logger.removeHandler(handler)


if __name__ == "__main__":
    main()
