# Implementation plan

| Phase | Work | Exit check |
| --- | --- | --- |
| 1 (complete) | Define the HAL and shared event contract. Add mock drivers, a simulation smoke path, and CI. | Run both host test suites and validate a sample event. |
| 2 (complete) | Implement the Python controller, strict runtime configuration, diagnostics and fault recovery. Add fixed-capacity C++ ingress and transition checks. | Exercise offline operation, cancellation, emergency stop, and recovery with a fake clock. |
| 3 (complete) | Add Arduino, ESP32, Raspberry Pi, and desktop profiles, capability reports, driver factories, and transport seams. | Verify desktop and native workflows. Keep unverified physical implementations disabled. |
| 4 (complete for host) | Add bounded video capture workers, versioned metadata, and transactional filesystem storage. | Verify synthetic capture, integrity, quota, retention, and restart recovery. Physical camera and SD support require bench tests. |
| 5 | Add Telegram, MQTT, and webhook backends with persistent retry and cooldown. | Verify throttling, redelivery, and offline recovery with simulated endpoints. |
| 6 | Build the simulation dashboard and expand fault tests. | Exercise manual controls and failures end to end without hardware. |
| 7 | Document verified wiring, deployment, and maintenance once hardware is supplied. | Run the acceptance checklist on each documented setup. |

Phase 5 can use the existing save-before-notify transition and committed event IDs to build a persistent notification outbox. Real providers still require explicit endpoint configuration, credential provisioning, and delivery tests.
