# Implementation plan

| Phase | Work | Exit check |
| --- | --- | --- |
| 1 | Define the HAL and shared event contract. Add mock drivers, a simulation smoke path, and CI. | Run both host test suites and validate a sample event. |
| 2 | Add a bounded event loop, observation state machine, config validation, structured logs, and fault recovery. | Exercise offline operation, cancellation, emergency stop, and recovery with a fake clock. |
| 3 | Add Arduino, ESP32, and Pi adapter scaffolding and capability probes. | Undeclared devices stay disabled. Select build targets only after board identification. |
| 4 | Connect supported camera and storage APIs. | Verify timestamps, interrupted writes, quota enforcement, and retention on declared devices. |
| 5 | Add Telegram, MQTT, and webhook backends with persistent retry and cooldown. | Verify throttling, redelivery, and offline recovery with simulated endpoints. |
| 6 | Build the simulation dashboard and expand fault tests. | Exercise manual controls and failures end to end without hardware. |
| 7 | Document verified wiring, deployment, and maintenance once hardware is supplied. | Run the acceptance checklist on each documented setup. |
