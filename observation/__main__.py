"""Run one scripted observation with mock drivers."""

import json
from dataclasses import asdict

from observation.hal import Event, Status
from observation.mock import MockCamera, MockSensor, MockStorage


def main() -> None:
    sensor = MockSensor([Event("mock-1", "mock-sensor", 1760000000000, 0)])
    status, event = sensor.poll()
    if status is not Status.OK or event is None:
        raise RuntimeError(f"sensor: {status.name}")
    camera = MockCamera()
    status = camera.start(event)
    if status is not Status.OK:
        raise RuntimeError(f"camera start: {status.name}")
    status, recording = camera.stop()
    if status is not Status.OK or recording is None:
        raise RuntimeError(f"camera stop: {status.name}")
    status = MockStorage(4096).save(event, recording)
    if status is not Status.OK:
        raise RuntimeError(f"storage: {status.name}")
    print(json.dumps(asdict(event)))


if __name__ == "__main__":
    main()
