# Testing checklist

- Run the Python test suite and check the emitted detection against event schema v1.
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
| The simulation prints metadata but creates no video file | The Phase 1 mocks store synthetic recording bytes in memory. Camera APIs and durable storage are scheduled for Phase 4. |
