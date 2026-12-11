# Platform adapters

The Python factory binds configured drivers to the existing observation engine. Run `python3 -m platform_adapters --config config/native.example.json` for the selected capability profile. This command reads configuration and runtime identity without opening peripherals. The desktop simulator adds observed availability after an actual mock session.

## Adding a driver

1. Implement the existing observation HAL and any applicable transport protocol in [interfaces.py](interfaces.py). Device dependencies belong in a platform-specific module.
2. Register a `DriverSpec` for the role and verified platform. Set `event_types` or `recording` only when the adapter provides them. Constructors should create bindings without arming actuators or starting asynchronous work.
3. Select the driver ID in a profile. The factory verifies all selections and checks the required driver methods before handing the bundle to the engine. It converts initialization errors into a role-specific error without including device library exception detail.
4. Test the driver with a fake transport, then bench-test the exact board and peripheral combination before enabling physical operation.

A structured source returns a `Detection` for the expected sensor ID. A digital source requires an explicit active level and emits a candidate on a rising assertion. A serial source accepts an injected transport and decoder and reads one bounded chunk per poll. The decoder supplies the documented protocol, owns bounded framing state, may return one buffered detection on an empty input, and resets after a disconnect. Neither a pin map nor a device wire format is prescribed.

## Embedded scaffold

The [embedded project](embedded) has its own source directory and profile template. Once a verified PlatformIO board and framework version are available:

1. Copy `platformio.example.ini` to `platformio.local.ini` inside `platform_adapters/embedded`.
2. Fill in the exact PlatformIO platform and board identifiers. Enable the include flag shown in the template and select exactly one macro, `OBSERVATION_ARDUINO` or `OBSERVATION_ESP32`. Both profiles use the Arduino framework.
3. From the repository root, build the project with the command below.

```sh
(cd platform_adapters/embedded && pio run -c platformio.local.ini)
```

The scaffold validates framework selection at compile time and starts with an empty `setup()` and `loop()`. C++ registration uses compile-time types, and the native test binds caller-owned, fixed-capacity mock storage. Physical registry entries are marked unverified. A board build checks compilation. Physical operation requires a separate bench test.
