# Passive drone observation

Phase 1 provides replaceable hardware contracts and host-only mock drivers for a passive detection and camera observation workflow. The Python smoke run emits one versioned JSON detection after saving simulated recording bytes and event metadata in memory. It requires no devices, credentials, or network access.

## Quick start

From the repository root with Python 3.9 or newer:

```sh
python3 -m observation
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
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

The example configuration documents planned settings. The Phase 1 smoke run uses fixed synthetic inputs. Local configuration overrides, secrets, generated artifacts, and build output are excluded from version control.
