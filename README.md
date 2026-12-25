# Passive drone observation

A cooperative passive observation controller with configurable host adapters and an offline simulator. The controller accepts detections from multiple sensors and stores synthetic recordings with event metadata in memory. The native C++ suite exercises the HAL, compile-time driver registry, fixed-capacity FIFO, and state transitions.

## Quick start

From the repository root with Python 3.9 or newer:

```sh
python3 -m observation
python3 -m observation.simulation --config config/simulation.example.json --logs
python3 -m observation.simulation --config config/native.example.json --orientation 100 -200
python3 -m platform_adapters --config config/raspberry-pi.example.json
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m coverage run --branch --source=observation,platform_adapters -m unittest discover -s tests -v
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

Copy the example to `config/simulation.local.json` for local overrides. To exercise the offline retry path, set `notifications_enabled` to true and keep `simulation_online` false. To acknowledge notifications using the mock, set both to true. Storage byte and record limits are enforced by the mock. The Arduino, ESP32, and Raspberry Pi profiles describe unverified hardware choices and keep GPIO empty. The capability CLI inspects profiles without opening peripherals. Use [the embedded template](platform_adapters/README.md#embedded-scaffold) once the exact board definition is available. Local configuration overrides, secrets, generated artifacts, and build output are excluded from version control.

## Persistent recording demo

```sh
python3 -m observation.media --config config/recording.example.json --directory artifacts/phase-4-demo
```

The demo submits one synthetic detection through the real controller, saves a monochrome YUV4MPEG2 video and a versioned JSON manifest, verifies the video structure and SHA-256 digest, and prints a JSON report with both paths. It uses only the Python standard library. Use a player or decoder with YUV4MPEG2 support to view `capture.y4m`. [Recording schema](schemas/recording-v1.schema.json)

| Driver ID | Acquisition and encoding |
| --- | --- |
| `synthetic-camera` | Deterministic grayscale frames in memory |
| `desktop-file-camera` | The same synthetic source with an OS temporary file for encoding |
| `usb-camera` | Optional OpenCV capture from an explicitly configured local device, with the same file-backed encoder |
| `platform-camera` | Unverified platform placeholder |

To configure a USB capture adapter, install `opencv-python` in the runtime environment, select `usb-camera` with `file-storage`, and supply the confirmed local camera index in `media.usb_device_index`. Camera permissions, backend behavior, and supported resolutions are device- and OS-dependent. The demo command intentionally selects synthetic capture only. [OpenCV capture APIs](https://opencv.org/reading-and-writing-videos-using-opencv/)

The persistent store writes under `drone-recordings-v1` inside the configured directory. Set the byte and record quotas with `core.storage_capacity_bytes` and `core.storage_max_records`. Set minimum disk free space and optional retention with `media.min_free_bytes`, `media.retention_ms`, and `media.evict_oldest`. Time-based expiration is disabled at zero. Impact on existing committed recordings depends on the configured retention policy. [Persistence and recovery](docs/architecture.md#recording-and-persistent-storage)

## Durable notifications

```sh
python3 -m observation.notifications demo --config config/notifications.example.json --directory artifacts/phase-5-demo
```

The demo saves a synthetic recording, queues a notification while offline, reopens the SQLite outbox with a fresh worker, and delivers after the mock link recovers. It prints JSON with the recording checksum and the notification state before and after restart. [Offline example](config/notifications.example.json)

Use `config/notifications-providers.example.json` as a template for a local profile under `config/*.local.json`. Enable the providers you need, configure their environment variables, and use `host-network` for host delivery. Run acquisition and delivery independently.

```sh
python3 -m observation.notifications capture --config config/notifications.local.json
python3 -m observation.notifications work --config config/notifications.local.json
python3 -m observation.notifications status --config config/notifications.local.json
```

`capture` injects a local detection, commits the selected camera's output, and verifies the notification handoff. `work` drains committed outbox records and handles SIGINT and SIGTERM. `status` shows counts and sanitized failure categories. Desktop and Raspberry Pi delivery use SQLite from the Python standard library. HTTPS providers use the host trust store. MQTT requires the optional `paho-mqtt>=2,<3` package. [Provider template](config/notifications-providers.example.json) · [MQTT client documentation](https://eclipse.dev/paho/clients/python/docs/)

### Telegram setup

1. Create a bot with BotFather and place its token in the secure environment variable named in `token_env`. [BotFather instructions](https://core.telegram.org/bots/features#botfather)
2. Start the private conversation with the bot. Use Telegram's authenticated `getUpdates` flow on a trusted local machine to inspect the private update's `message.chat.id`. Store that positive numeric ID in the variable named in `chat_id_env`. Keep the token out of shared terminals, shell history, and logs. [Telegram getUpdates](https://core.telegram.org/bots/api#getupdates)
3. Optionally configure the plain-text template with `summary`, `detected_at_utc`, `event_id`, `sensor_id`, `recording_status`, and `recording_id`. Telegram receives a short text notification through `sendMessage`. Recordings and local paths stay on the host. [Telegram sendMessage](https://core.telegram.org/bots/api#sendmessage)

### HTTPS webhook and MQTT

Set the webhook's fixed HTTPS endpoint in `url_env`. If configured, the value from `secret_env` generates an HMAC-SHA256 signature over the exact JSON in `X-Observation-Signature`. Verify that signature on the receiver. Use `Idempotency-Key` or the notification ID to deduplicate. The MQTT provider publishes the same JSON to a fixed TLS broker and topic using QoS 1. Supply broker credentials through the referenced environment variables if required. Use the stable event or notification ID for consumer deduplication. [MQTT client documentation](https://eclipse.dev/paho/clients/python/docs/)

Use an OS credential store or a restricted environment file to provision values. A profile contains variable names, while tokens, destination values, passwords, and webhook signing keys are supplied at runtime. Keep the local profile and database on a trusted host. [Outbox architecture](docs/architecture.md#durable-notification-outbox)

## Monitoring dashboard

The Next.js App Router exports a responsive TypeScript and Tailwind frontend. FastAPI serves the export and versioned API from the same origin. The dashboard runs without a physical device or a live provider. [Static export model](https://nextjs.org/docs/app/guides/static-exports)

From the repository root with Python 3.9 or newer and Node 24:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt -r requirements-dashboard.txt
npm --prefix dashboard ci
npm --prefix dashboard run build
python -m observation.dashboard seed --directory artifacts/dashboard-demo
python -m observation.dashboard serve --directory artifacts/dashboard-demo --ui dashboard/out
```

Open `http://127.0.0.1:8765/`. Use an empty demo directory or one already initialized by the seed command. The **SIMULATION** fixture contains 12 detections, eight verified synthetic clips, five delivered and three pending mock notifications, sensor outages, and storage error diagnostics. The dashboard reconciles committed notification intents. The separate notification worker performs delivery.

For frontend development, start the API with the exact loopback development origin and run Next.js from a second terminal:

```sh
python -m observation.dashboard serve --directory artifacts/dashboard-demo --cors-origin http://127.0.0.1:3000
NEXT_PUBLIC_API_BASE=http://127.0.0.1:8765 npm --prefix dashboard run dev
```

Use `--config config/observing.local.json --observe --ui dashboard/out` to supervise the configured host engine and persist new detections. Use a supported profile and its own recording directory. The seeded fixture is a separate snapshot. Without `--observe`, the API reads available telemetry and the persistent stores. [API and architecture](docs/architecture.md#dashboard-api-and-live-status)

### Hosted simulation on Cloudflare

`cloudflare/` publishes the dashboard with a fixed copy of the SIMULATION fixture as the Worker `drone-monitoring`. Every page carries a permanent notice that the data is made up. The Worker has no storage, secrets, live stream or link to a host or device. It is not a way to monitor real sensors; that still needs the host process above.

```sh
npm --prefix dashboard ci
npm --prefix cloudflare ci
npm --prefix cloudflare run dev       # local preview
npm --prefix cloudflare run deploy
```

`python -m cloudflare.export_snapshot` regenerates `cloudflare/snapshot.json` from the fixture.

### Dashboard checks

```sh
python -m unittest discover -s tests -p test_dashboard.py -v
npm --prefix dashboard run lint
npm --prefix dashboard run typecheck
npm --prefix dashboard test
npm --prefix dashboard run build
(cd dashboard && npx playwright install chromium)
DASHBOARD_PYTHON="$PWD/.venv/bin/python" npm --prefix dashboard run test:e2e
```

Serving the export on a network address requires authentication, TLS, and an explicit allowed host. [Security and deployment](docs/security.md)

## Host deployment pre-release

Phase 7 packages the host system as **0.7.0-rc.1**. Physical integration remains **UNVERIFIED**. Install the locked dependencies with Python 3.11 and Node 24, then use the loopback deployment example and private dashboard credentials.

```sh
deploy/install.sh
deploy/start.sh validate --config config/production.example.json
deploy/start.sh serve --config config/production.example.json
```

The [operator handbook](docs/operator-handbook.md) covers Docker, systemd, credentials, service health, upgrades, rollback, backup, and restore. [Release manifest](release.json) · [Changelog](CHANGELOG.md)

To rehearse installation and recovery locally after building the dashboard:

```sh
.venv/bin/python -m observation.production.acceptance --ui dashboard/out --directory artifacts/phase-7-acceptance
```

The acceptance suite uses synthetic recordings and mocked delivery. Its report is labelled **SIMULATION**. Use a new directory for each run. [Testing and release checklist](docs/testing.md)
