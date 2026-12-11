# Testing checklist

- Run the Python suite with branch coverage and enforce the 90% core gate described in the README.
- Run both simulation commands and verify the Phase 1 event and the Phase 2 session summary.
- Exercise threshold filtering, debounce, cooldown, duplicate input, rotated sensor priority, and FIFO overflow under a deterministic clock.
- Inject recoverable driver failures, BUSY timeouts, and exhausted retries. Verify cleanup and explicit reset.
- Verify shutdown drains active capture and storage while discarding queued work. Verify emergency stop takes priority and blocks motor commands.
- Keep simulated notifications offline and verify captured recordings remain available.
- Run the native profile simulator with `--orientation 100 -200`. Verify the commanded axes, three recorded events, and clean shutdown.
- Inspect each physical example with `python3 -m platform_adapters --config <profile>`. Check for the unverified status on all selected physical drivers.
- Exercise capability discovery, driver mismatch, initialization failures, disconnected sensors, missing camera, unavailable storage, and pan-tilt emergency stop through the factory.
- Build the PlatformIO native environment and run the resulting executable.
- Verify the mocked detector can recover from a fault while preserving its pending event.
- Verify camera start contention, stop behavior, capacity rejection, duplicate event rejection, and offline notification behavior.
- Verify legal mock movement, rejection beyond the configured bounds, and movement rejection after emergency stop.
- When hardware is available, verify device discovery, wiring, camera APIs, storage recovery, and movement limits on the exact board before recording compatibility.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Python cannot import `jsonschema` | Activate the virtual environment and install the development requirements. The smoke CLI itself uses only the standard library. |
| `pio` is missing | Activate the environment used to install the development requirements or invoke its `pio` executable directly. |
| PlatformIO cannot install its native platform | Check package access. The README includes a direct host compiler command for offline verification of the C++ code. |
| The C++ check prints nothing | A successful run exits silently with status zero. |
| The simulation prints metadata but creates no video file | The mocks store synthetic recording bytes in memory. Camera APIs and durable storage are scheduled for Phase 4. |
| Configuration fails to load | Check the JSON fields and types against the example. Use a legacy mock configuration or a platform profile. GPIO must be empty, and each configured sensor must have a matching adapter. |
| Controller remains in EMERGENCY_STOP or ERROR | Check recent errors and adapter availability in the health snapshot. Reset is allowed only after safety cleanup succeeds. |
| Sessions run without an outbound notification | Check notification enablement, simulation connectivity, cooldown and recent error codes. |
| A physical driver is marked unverified | Obtain the exact hardware details and add a verified driver registration. |
| Platform mismatch | Inspect the selected profile and runtime in the capability report. Use the native profile for desktop simulation and the separate PlatformIO scaffold for firmware. |

## Phase 4 recording checks

- Run `python3 -m observation.media --config config/recording.example.json --directory artifacts/phase-4-demo`. Check that the report is verified and both reported files exist.
- Validate `metadata.json` against the recording schema, independently compute the media SHA-256, and decode `capture.y4m` with a compatible player or decoder.
- Inject a write interruption before publication, reopen the store, and confirm that it rolls back staging while retaining committed recordings.
- Test quotas, minimum free space, corrupt metadata and video, duplicate retries, retention, and preservation of unrelated files.
- Exercise camera open failure, disconnect, malformed frame, concurrent detections, graceful shutdown, and emergency stop.
- On supported physical setups, bench-test local camera disconnects and actual filesystem or SD removal and power-loss recovery.

## Notification checks

- Run the offline demo and verify that its report shows `pending` before restart, `delivered` after recovery, and the same recording ID and SHA-256 throughout.
- Verify atomic fanout, duplicate suppression, claim expiry, stale acknowledgement rejection, and pending-row preservation across an offline restart.
- Exercise permanent failures, transient backoff and jitter, retry exhaustion, provider-wide Retry-After, rate limits, and the configured row and file limits.
- Use fake HTTPS and MQTT clients for provider classification, TLS configuration, timeout responses, and credential redaction. CI uses the mock provider and makes no live provider calls.
- Test engine shutdown during capture and worker shutdown during delivery separately. Verify the saved recording survives an unavailable outbox or a provider error.

| Symptom | Check |
| --- | --- |
| Pending rows remain offline | Verify that the worker is running with the same profile and database as acquisition. Check link state, provider ID, lease expiry, and retry timing. |
| Telegram returns an authentication or rejection category | Verify the bot token and private chat ID in the worker's environment. Confirm the conversation was started. |
| Webhook verification fails | Compute HMAC-SHA256 over the exact received UTF-8 request bytes using the configured secret. Check the TLS hostname and trust chain. |
| MQTT rejects connection or times out | Verify the TLS endpoint, broker credentials and permissions, protocol support, and allowed topic. Install the optional Paho 2.x client. |
| The outbox reports full or corrupt | Inspect counts with the status command. Preserve the database for repair or backup. Capacity depends on pending work and terminal retention. |

## Dashboard and reconciliation checks

- Install `requirements-dashboard.txt` alongside the developer requirements. Run `python -m unittest discover -s tests -p test_dashboard.py -v`.
- Verify network-bind guards, HTTP Basic authentication, Host and CORS restrictions, bounded pagination, streaming, corrupt-file handling, and opaque recording IDs.
- Kill a child process after its recording commit and before enqueue. Verify that a fresh worker reconstructs exactly one outbox entry and terminal retention cannot recreate a delivered notice.
- In `dashboard`, run `npm ci`, `npm run lint`, `npm run typecheck`, `npm test`, and `npm run build`.
- Install Chromium with `npx playwright install chromium` and run `npm run test:e2e`. Set `DASHBOARD_PYTHON` to the absolute path of the virtual environment's Python executable.
- Browser checks use a temporary seeded dataset and verify keyboard navigation, responsive sizing, filters, pagination, recording verification, preview playback, and browser preferences. Set `DASHBOARD_SCREENSHOTS=1` to retain an overview image.

## Release checklist

- Confirm the pre-release version and build metadata, verify hash-pinned Python installation and the locked frontend build, and review Python and npm audit results.
- Run the complete Python suite with branch measurement, strict C++11 and PlatformIO native checks, and the frontend lint, type, component, production build, and Chromium checks.
- Run the offline acceptance command in a fresh directory. Verify authentication, checksum, process restart, outbox reconciliation, recovery after an offline interval, a new-directory restore, disk pressure, and the mock emergency stop.
- On Linux, validate Compose and the example systemd units, build the image, and run `deploy/container-smoke.sh`. Verify the mounted certificate and trusted root for any network-facing setup.
- Record platform and architecture, image digest, backup rehearsal, operational blockers, and verification evidence before promotion. Acceptance output marked **SIMULATION** is host software evidence.
- Keep the release at pre-release status until the intended deployment and the physical bench checklist have both been verified.
