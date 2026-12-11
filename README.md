# Passive drone observation

Phase 2 provides a cooperative passive observation controller and offline simulator. It accepts detections from multiple sensors, schedules bounded capture sessions, stores synthetic recordings with event metadata in memory, and exercises safety and recovery paths. The native C++ build checks the portable HAL, compile-time FIFO, and state transition rules.

## Quick start

From the repository root with Python 3.9 or newer:

```sh
python3 -m observation
python3 -m observation.simulation --config config/simulation.example.json --logs
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m coverage run --branch --source=observation -m unittest discover -s tests -v
python -m coverage report --include='*/config.py,*/engine.py,*/state.py' --fail-under=90
pio run -e native
.pio/build/native/program
```

The C++ smoke checks are silent on success. For a host compiler check without PlatformIO:

```sh
mkdir -p build
c++ -std=c++11 -Wall -Wextra -Werror -pedantic -UNDEBUG -Ifirmware/include firmware/src/main.cpp -o build/mock-checks
./build/mock-checks
```

Initial dependency and PlatformIO platform installation require package access. Once installed, the mock runs work offline.

## Project map

- [Implementation plan](docs/plan.md)
- [Architecture, driver semantics, and state machine plan](docs/architecture.md)
- [Hardware compatibility and adapter prerequisites](docs/hardware.md)
- [Testing checklist and troubleshooting](docs/testing.md)
- [Versioned event schema](schemas/event-v1.schema.json)
- [Example simulation configuration](config/simulation.example.json)

The first command runs the original single-event smoke check. The simulator command runs configured sessions with a synthetic clock. Its JSON summary goes to stdout, and optional structured logs go to stderr.

Copy the example to `config/simulation.local.json` for local overrides. To exercise the offline retry path, set `notifications_enabled` to true and keep `simulation_online` false. To acknowledge notifications using the mock, set both to true. Storage byte and record limits are enforced by the mock. Real hardware platforms and GPIO values are rejected until adapter integration. Local configuration overrides, secrets, generated artifacts, and build output are excluded from version control.
