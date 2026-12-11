# Hardware onboarding plan

**Physical integration status is UNVERIFIED.** This plan accepts unknown boards and peripherals. A missing model, revision, pin assignment, electrical rating, or capability stays unknown until it is documented and verified for the unit under test. Host simulation results are recorded separately. The installed system is for passive observation only.

## Intake and evidence

Start with a copy of the [hardware manifest](../config/hardware.example.json) and validate it against the [manifest schema](../schemas/hardware-v1.schema.json). Leave unknown facts null and component status `UNVERIFIED`. Record the release commit, date, fixture identifier, operator, and evidence references for the actual units. Record replacement boards and revisions as distinct inventory entries.

| Entry | Evidence to obtain |
| --- | --- |
| Controller and firmware | Board manufacturer, model, revision, markings, MCU or SoC, verified memory configuration, boot environment, exact framework and toolchain versions, and build identifier. A generic family name is insufficient for a board build. |
| Sensor | Exact model and revision, manufacturer document revision, electrical interface, protocol or signal definition, timing, supported observations, and observed disconnect behavior. Do not infer direction, identity, or classification from a presence signal. |
| Camera | Exact camera model and capture API or driver, authorized capture scope, supported formats and frame geometry, measured startup and disconnect behavior, memory and buffer limits, and tested capture duration. |
| Storage | Media and interface model, connector, rated power conditions, filesystem, measured sustained write behavior, and evidence of removal and restart recovery against a disposable fixture. |
| Motor and interlock | Exact motor, driver, supply, mechanical travel, documented ratings, measured idle and approved operating current, physical disconnect, emergency-stop circuit, and reset behavior. Unknown motion hardware stays isolated. |
| Network and provider | Exact interface or module, approved test destination, connectivity and timeout behavior, disabled outbound behavior when offline, actual acknowledgement evidence, and handling of duplicates. Omit secret values. |

Use the manufacturer documentation for the **specific revision** as a starting limit. Record the actual cable, connector labels, board orientation, supply and logic references, and the distinction between board labels and processor pin numbers. Keep diagrams, photographs, measurement readings, and test logs in the controlled evidence record. Do not place credentials or private recordings in the repository.

## Pin and electrical verification

For every connected conductor, record connector and pin labels at both ends, signal direction, intended function, documented voltage and current limits, and whether the pin is reserved, shared, or boot-sensitive. Record the measurement method, instrument identifier, test point, reference ground, and date. Start with power disconnected. Under the approved plan, verify the cable and pin mapping against the connector drawing and by continuity where the circuit permits it. A board marking alone does not establish a peripheral pin.

Before an interface is enabled, capture documented limits and **measured** idle and operating voltage, supply current, and relevant signal levels or timing. Record the scope or meter range, uncertainty where relevant, and the conditions for any observed peak or inrush. A measurement establishes behavior under the observed condition. Manufacturer ratings and the approved design still determine what conditions are permitted. Stop on a mismatch, missing reference, unexpected current, or uncertain pin direction. Do not copy simulated assignments into a hardware profile.

## Bench gates

1. **Approve the plan.** Identify the unit, intended tests, expected safe state, disconnect method, current-limited supply, reviewed wiring diagram, and abort conditions. Record operator approval and the timestamp before applying power. Keep actuator power isolated.
2. **Verify the controller on its own.** After the exact target and toolchain are known, produce a board-specific build and preserve its build log. Under the approved plan, verify boot, clock and watchdog behavior, stable supply, and accessible service diagnostics. A compile result is software evidence.
3. **Add passive peripherals one at a time.** Verify the pin and electrical record before each connection. Exercise sensor idle, accepted detection, malformed input, and disconnect or reconnect using a benign fixture. Verify that an unsupported input remains disabled. Confirm the camera produces the actual declared format and that bounded capture and stop behave as expected.
4. **Validate storage and recovery.** Use expendable test media and synthetic captures. Verify manifests and checksums, a storage-full condition, a controlled interruption, and restart reconciliation. Check that unverified files are preserved and that backup restores into a new directory. Do not run interruption tests on active recordings or production media.
5. **Validate emergency stop with motion isolated.** Under the approved plan, verify that the physical stop signals and latches the expected safe state and that commands remain blocked until an explicit reset. A powered motion or load test requires a separate operator authorization, verified travel bounds, suitable restraint or an exclusion area, and an available physical disconnect. The dashboard and validation command do not energize equipment.
6. **Verify connectivity and delivery.** Use approved network and provider test endpoints, scoped credentials, and synthetic event data. Record disconnect behavior, reconnect, retry timing, acknowledgement, and duplicate handling. Recheck that the system does not perform any active engagement behavior.
7. **Record the decision.** Mark a component `VERIFIED` only when physical mode, operator approval, complete facts, time-ordered observations, and evidence are present. Verify the combined configuration under the intended supply, enclosure, operating conditions, and release build. An unresolved item stays `UNVERIFIED` and blocks physical release promotion when that item is required.

```sh
deploy/start.sh hardware --manifest config/hardware.example.json
```

This command validates the supplied evidence structure and does not test a device. Reopen the relevant evidence when a board revision, wiring, power supply, firmware, capture format, storage medium, or provider configuration changes. Keep the [compatibility matrix](hardware.md), deployment profile, and [acceptance matrix](final-acceptance-matrix.md) aligned with the approved configuration.
