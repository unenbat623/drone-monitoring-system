# Architecture

Detection producers implement the sensor HAL. The observation controller will consume events from those producers and use the camera HAL to record. Storage receives recording bytes and the original detection metadata. Notification backends consume event metadata independently of the observation path so connectivity failures cannot prevent local recording.

Python protocols and C++ abstract classes expose matching operations for sensors, cameras, movement, storage, notifications, and watchdogs. The C++ mock path uses fixed-size storage and requires no dynamic allocation. The Python mock storage tracks recording payload bytes. It keeps metadata in memory and releases all records when the process exits. The C++ mock stores one record within a compile-time byte capacity.

## Event contract

Both HALs represent the detection event in [event schema v1](../schemas/event-v1.schema.json). Event IDs identify records and should be unique within a deployment. Sensor IDs identify the detection source. Both IDs are restricted to 1–32 ASCII letters, digits, underscores, or hyphens. C++ ID buffers reserve one extra byte for the terminator. An unknown wall clock is represented by null in JSON and by a cleared `utc_known` flag in C++. Monotonic time is measured in milliseconds since a local boot or process origin and is meaningful only within that clock session. The wire format caps both integer timestamps at the highest exactly representable integer in common JSON consumers. Python emits event JSON in Phase 1. C++ provides the corresponding in-memory representation.

## Driver semantics

Calls must return promptly. `OK` reports success, `IDLE` reports no work, and `BUSY` reports an operation in progress or temporary device contention. `DISABLED`, `INVALID`, `FULL`, `OFFLINE`, and `FAULT` distinguish unavailable features, rejected inputs, exhausted storage, unavailable connectivity, and driver failures. A failed mock save leaves storage unchanged. The camera starts and stops through explicit commands. The C++ camera returns a borrowed byte view valid until the next camera call. Motor coordinates use integer thousandths of a platform-defined unit. The mocks reject out-of-range commands and latch emergency stop for the lifetime of the driver instance.

## Phase 2 controller design

The controller will step through idle, recording, finalizing, fault, and emergency-stopped states. Detection and manual commands will enter through a bounded queue. A monotonic clock will drive recording deadlines and recovery delays. Emergency stop will take priority over queued movement. Structured logs will record state changes and driver failures. The watchdog will be serviced only when the controller is making progress. This controller, GPIO and runtime configuration loading, persistence, and external notification delivery are planned for subsequent phases.
