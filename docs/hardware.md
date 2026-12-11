# Hardware compatibility

| Target | Phase 2 status | Required input for integration |
| --- | --- | --- |
| Python host simulator | Runs in memory with synthetic inputs | Python 3.9 or newer |
| PlatformIO native | Host C++ mock checks | Host C++ compiler and PlatformIO native platform |
| Arduino boards | Hardware adapters and board builds pending | Exact board, framework version, peripherals, and wiring |
| ESP32 boards | Hardware adapters and board builds pending | Exact board and module, framework version, peripherals, and wiring |
| Raspberry Pi | Hardware adapters and deployment pending | Exact Pi model, OS, attached peripherals, and wiring |

Arduino and ESP32 are target families. Board-specific builds and device features require verification on an identified setup. Phase 2 selects only the host mocks. GPIO mappings are empty and there are no device or external notification backends.

For each proposed adapter, obtain the board and peripheral documentation, power and logic-level requirements, wiring map, supported APIs, and any documented movement bounds. Add a target build only after the board is identified. Record build and bench results alongside each compatibility claim. See the [adapter directory](../platform_adapters/README.md) for where implementations will live.
