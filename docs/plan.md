# Implementation plan

| Phase | Work | Exit check |
| --- | --- | --- |
| 1 (complete) | Define the HAL and shared event contract. Add mock drivers, a simulation smoke path, and CI. | Run both host test suites and validate a sample event. |
| 2 (complete) | Implement the Python controller, strict runtime configuration, diagnostics and fault recovery. Add fixed-capacity C++ ingress and transition checks. | Exercise offline operation, cancellation, emergency stop, and recovery with a fake clock. |
| 3 (complete) | Add Arduino, ESP32, Raspberry Pi, and desktop profiles, capability reports, driver factories, and transport seams. | Verify desktop and native workflows. Keep unverified physical implementations disabled. |
| 4 (complete for host) | Add bounded video capture workers, versioned metadata, and transactional filesystem storage. | Verify synthetic capture, integrity, quota, retention, and restart recovery. Physical camera and SD support require bench tests. |
| 5 (complete for host) | Add a bounded SQLite outbox, Telegram, HTTPS webhook, MQTT and mock providers, and offline recovery. | Verify durable restart, throttling and failure classification with fake providers and the offline demo. |
| 6 (complete for host) | Add the monitoring dashboard, read-only API, synthetic fixtures, and recording-to-outbox reconciliation. | Verify process-exit recovery, authenticated routes, media integrity, and the production dashboard in Chromium. |
| 7 (host pre-release) | Package and supervise host services, rehearse backup and recovery, and record physical acceptance criteria. | Run software acceptance and retain physical status as unverified until approved bench evidence is available. |

The host pre-release is ready for a controlled trial with mock inputs. Production promotion requires successful deployment and recovery on the intended host plus operator-approved electrical, mechanical, storage, and connectivity evidence.
