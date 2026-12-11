# Hardware compatibility

| Target | Implemented profile | Verification and input required |
| --- | --- | --- |
| Python desktop | Structured mock detection, synthetic camera, manual pan-tilt, bounded RAM storage, simulated network, notifications and watchdog | Software-only. Python 3.9 or newer |
| PlatformIO native | C++11 HAL, fixed-capacity mock registry, event queue and state checks | Host compiler and PlatformIO native platform |
| Arduino-compatible | Compile-time profile, Arduino framework scaffold, catalog of physical adapter roles | Exact board, MCU, PlatformIO platform version, peripheral specifications, and wiring |
| ESP32 | Separate compile-time profile and Arduino ESP32 framework check | Exact SoC, board revision, module, flash/PSRAM configuration, framework version, peripheral specifications, and wiring |
| Raspberry Pi | Read-only Linux device-tree runtime identification and Python catalog | Exact Pi model, OS/kernel and runtime, peripheral specifications, and wiring |

Run the [example profiles](../config) through the capability CLI. The physical examples are inventories of interface choices for review. They report unverified camera, motor, storage, network, serial, notifier, watchdog, and sensor drivers. All GPIO maps are empty. The desktop backend supplies presence events. Direction, classification, automatic tracking, physical recording, and physical SD access are unavailable.

## Information required for deployment

| Area | Supply before integration |
| --- | --- |
| Controller | Exact manufacturer, board model and revision, MCU/SoC, architecture, RAM/flash/PSRAM sizes, power budget, operating system or Arduino framework version, and PlatformIO board ID where applicable. |
| Sensors | Model, revision, datasheet, output type, event meaning, valid sampling rate, units and thresholds, source clock semantics, supported confidence, and electrical characteristics. For serial, supply the interface standard, baud, data bits, parity, stop bits, framing, checksum, and disconnect behavior. |
| Camera | Model and firmware, connector and bus, driver/API version, supported capture formats and bandwidth, start/stop latency, and buffer ownership. |
| Pan-tilt | Actuator and controller models, power and current limits, axis calibration, safe travel in each direction, homing/feedback, stop latency, hard limit switches, physical emergency-stop circuit, and reset behavior. |
| Storage | Media model and capacity, controller or bus, filesystem, sustained write rate, mount and removal behavior, power-loss requirements, and retention policy. |
| Connectivity | Network interface model and driver, approved network and notification endpoints, and credential provisioning mechanism. |
| Wiring | Board connector/pin numbering, signal direction and pin multiplexing, voltage/current ratings, ground, pull-ups, level shifting, isolation, and power distribution. |
| Integration | Required watchdog behavior, clock synchronization method, expected operating temperature and enclosure, and measurable bench acceptance criteria. |

Record actual wiring, versions, and bench results alongside each compatibility claim. [Adapter project and build template](../platform_adapters/README.md)

## Phase 4 recording backends

| Backend | Verification |
| --- | --- |
| Synthetic and desktop temporary-file capture | Software tested on the host with generated grayscale video. |
| Desktop USB through OpenCV | API adapter tested with a fake OpenCV device. Physical capture and OS camera permissions require a bench test. |
| Raspberry Pi and ESP32 | Frame source interfaces and disabled physical profile entries. Board camera APIs, capture formats, memory bounds, and timing require verification. |
| Local filesystem and SD | Atomic local-file storage tested with host temporary directories. SD remains an interface pending card, bus, filesystem, and power-loss validation. |

For physical recording, confirm stable device identity, observed disconnect behavior, capture format and timing, frame buffer lifetime, storage write throughput, filesystem rename and flush guarantees, and the power-loss recovery procedure. [Recording architecture](architecture.md#recording-and-persistent-storage)

## Phase 5 notification support

| Runtime | Notification support |
| --- | --- |
| Desktop Python | SQLite outbox and mock delivery exercised end to end. HTTPS and TLS MQTT transports tested with injected clients. |
| Raspberry Pi Python | Uses the same host outbox and transport code when the runtime profile matches. Physical networking, clock synchronization and storage durability require deployment verification. |
| Arduino and ESP32 | Existing notifier and networking HALs with a portable outbox contract on the host side. Embedded persistence and physical network providers remain future integration work. |

The delivery host needs persistent local storage with reliable SQLite locking, a synchronized UTC clock, a trusted certificate store, and connectivity to explicitly configured endpoints. Live provider accounts and physical network hardware were outside the test setup.

## Phase 6 dashboard

The host dashboard reads persistent stores and optional host engine health. The browser preview renders the project's grayscale YUV4MPEG2 subset. Other formats remain visible as metadata with playback unavailable. A browser build and host API tests establish software behavior. Physical camera, sensor, SD-card, and network integration still require the exact devices and bench verification.
