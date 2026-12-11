# Architecture

The Python controller owns the bounded FIFO and one active observation session. Sensor adapters supply detections, the camera produces recording bytes, and storage receives those bytes with the original accepted event. Notification runs after a successful save when recording is enabled. The firmware keeps its C++11 HAL and supplies allocation-free event ingress and the same transition rules. The complete observation controller currently runs in Python.

## Event contract

Both HALs represent [event schema v1](../schemas/event-v1.schema.json). The Python controller assigns each accepted detection a UUID represented by 32 hexadecimal characters. It stamps UTC milliseconds at acceptance and monotonic milliseconds relative to engine creation. An unsynchronized clock can return null for UTC. C++ carries the equivalent timestamp with a separate `utc_known` flag. Monotonic timestamps apply within one clock session. IDs are 1–32 ASCII letters, digits, underscores, or hyphens. The wire format supports timestamps through 2⁵³ − 1.

An existing `Event` from a sensor supplies a legacy trigger ID. A threshold-aware adapter supplies a `Reading` with a stable source ID and signed integer level. Threshold units belong to the verified adapter. The core checks level eligibility, deduplicates source IDs per sensor within a time window and cache bound, applies a quiet time between distinct eligible edges, then applies a cooldown from the previous accepted event. Polling rotates precedence across up to 16 configured sensors. A full queue drops the incoming detection and records the overflow. Older dedup entries may expire or be evicted as capacity is reached.

## Session state machine

| State | Behavior and exits |
| --- | --- |
| INITIALIZING | Validate adapter bindings at construction, then enter IDLE on tick. |
| IDLE | Dequeue the oldest accepted event. Manual camera position commands are accepted here when the motor is enabled. |
| EVENT_DETECTED | Start the configured observation delay. |
| OBSERVING | Wait for the delay and start capture. In metadata-only mode, proceed to notification or IDLE. |
| RECORDING | Wait for the configured duration or a shutdown request, then stop capture. A closed capture with unusable output ends the session. |
| SAVING | Store the recording before notification. On terminal storage failure, discard the unsaved payload, log the error, and return to IDLE. |
| NOTIFYING | Send event metadata. Apply the global cooldown after success or exhaustion. Events during cooldown skip notification. |
| RECOVERING | Wait for exponential backoff, then return to the failed operation with a fresh per-attempt timeout. |
| ERROR | Stop the motor, attempt camera cleanup, and suspend new sessions. A successful cleanup permits explicit reset. |
| EMERGENCY_STOP | Immediately latch the controller, prioritize motor stop, clear pending detections, and clean up the camera. In-flight unsaved work is abandoned. Explicit reset requires confirmed cleanup and a successful motor reset when enabled. |

Emergency stop can preempt every state. The controller services an emergency stop synchronously when called, before subsequent sensor or session work. Drive movement is always manual, within configured limits. A successful reset enters INITIALIZING before movement can resume. Exhausted safety cleanup holds the controller latched and suppresses watchdog feeds. Physical motors will require a verified hardware fail-safe.

## Driver and scheduling contract

A single owner calls `tick()`, `move_camera()`, `emergency_stop()`, `reset()`, and `shutdown()` serially. Host applications determine tick cadence and must call it promptly relative to configured deadlines. A tick polls each eligible sensor at most once and advances the current session by one step. Scheduling uses monotonic time. Driver methods and log handlers must return promptly. Cooperative timeouts limit repeated calls and waiting for BUSY. They cannot interrupt an adapter that blocks inside a call.

Drivers report temporary contention with BUSY and return OFFLINE or FAULT for recoverable failures. Repeated calls for the same pending action must continue it safely. The camera stop operation also cleans up partially started sessions. Storage retries use the same event ID. Future persistent storage drivers must define atomic commit and retry semantics for ambiguous failures. Sensor failures switch that adapter to timed probes while healthy sensors keep polling. Full storage and invalid responses terminate the affected operation without retry. One bounded recording buffer is retained while saving. Camera adapters must also bound allocations before returning a payload. Keep host log sinks and adapter buffers bounded in deployments.

Graceful shutdown rejects new detections and movement, stops the motor, and attempts to finalize and save an active recording within a finite deadline. Shutdown skips notifications. Emergency stop takes priority over graceful completion. The C++ camera still returns a borrowed recording view valid until its next call. The firmware queue supports compile-time capacity and rejects duplicate IDs already in the queue.

## Diagnostics and configuration

Diagnostics include UTC milliseconds, severity, component, event ID, current state, error code, and recovery status. The controller logs only its own fields and status codes. Driver exception messages and raw configuration are excluded. A snapshot reports uptime, queue occupancy and overflow count, adapter availability, and the last 16 errors. Unknown or disabled adapter availability is null.

The strict JSON parser accepts only mock platform selection and an empty GPIO object. It validates enabled adapters, sensor settings, timeouts, retries, storage bounds, recording and observation duration, motor limits, and simulator limits. The mock storage implements a payload byte quota and record count cap. Test recordings and pending events exist only in memory. Durable storage and notification delivery are reserved for later phases.

## Platform composition

Phase 3 separates the platform profile from the engine settings. The profile selects a sensor driver per configured ID and independent camera, motor, storage, network, serial, watchdog, and notifier roles. The factory resolves and checks every selection before calling driver constructors. Python registry entries for physical devices carry no constructors. C++ uses compile-time selection and caller-owned fixed-capacity objects. Firmware profiles keep real peripherals uninitialized pending board verification.

A versioned JSON capability report distinguishes registered drivers, disabled features, unsupported declarations, runtime mismatch, and observed availability. Availability remains null for registered services until probed or exercised. A reachable adapter may still report an offline link. The report gives configured mock storage and axis limits and leaves physical capacities and RAM unknown. Camera recording and tracking are separate capabilities.

Structured input validates the event schema version, source identity, identifiers, timestamps, optional signed level, and optional confidence in the range 0–1. The serial adapter delegates framing to a supplied decoder. The digital adapter turns a configured active transition into a presence event. The engine keeps its existing acceptance-time event semantics. Additional source fields are validated at ingress and stay outside the version 1 recording metadata.

Pan-tilt movement is a separate manual operation. The engine permits it only while idle, and the adapter enforces independent axis limits. A pan-only command preserves the last commanded tilt. The simulator supplies a configured-range default before the first movement. The safety wrapper locks both axes as soon as emergency stop is requested, and reset is available after the motor confirms stopping. The reported simulated orientation is a command, with no physical position feedback.
