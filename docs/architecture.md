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

## Recording and persistent storage

The Phase 4 camera implements the existing start/stop HAL with one outstanding capture session. A worker owns the source and encoder, assigns an independent recording ID, records UTC at the first and last captured interval, and returns a byte payload carrying immutable session metadata. The direct simulator uses an in-memory encoding stream. The desktop file camera and USB adapter encode into an OS temporary stream on the worker. The configured duration, frame geometry, frame count, and byte budget bound the work and final payload. The engine still serializes events through its bounded FIFO. This format is progressive 8-bit monochrome YUV4MPEG2 with a fixed frame rate. [Format reference](https://ffmpeg.org/doxygen/trunk/yuv4mpeg_8c_source.html)

A separate single-slot storage worker returns BUSY until its result is available. Source, encoding, and filesystem calls never run in an engine tick. A cooperative timeout cannot cancel a native call already wedged inside a worker. The slot stays occupied until the call returns. The engine can time out or shut down, and an already-started write can still commit atomically later. A shutdown during active capture normally stops and saves the available frames. Emergency stop discards uncommitted capture data outside an already-running storage operation.

The store uses a dedicated owned namespace, a per-store OS file lock, and a same-directory transaction. Each managed item consists of a transaction marker, `capture.y4m`, and `metadata.json`. A SHA-256 hash of the validated event ID is used as the portable directory name. Media and metadata are flushed in a staging directory, then published together by directory rename. Parent directory flushes are used on supported filesystems. Save success follows publication and the applicable flush. Exact duplicate retries verify the committed contents before returning success. A conflicting payload or metadata for an existing event is rejected. The manifest uses UTC millisecond fields and a file path relative to the manifest. UTC is null when the clock is unavailable. [Metadata schema](../schemas/recording-v1.schema.json)

Recovery rolls back marked, unpublished files and finishes interrupted retirement of managed recordings. It verifies published entries using manifest structure, file size, media framing, and SHA-256. Corrupt committed entries are reported and preserved for investigation. Quotas account for media, metadata, and transaction markers. Cleanup runs before new writes and removes only verified managed recordings under the applicable expiration or eviction policy. Unknown timestamps and unexpected files prevent automatic removal. Reserve checks use the filesystem's reported free space before writing. Use a trusted local directory and a filesystem with reliable locking and atomic same-filesystem directory rename. Durability after power loss depends on filesystem and OS flush support.

Raspberry Pi capture can implement the Python frame source with a verified acquisition API. ESP32 capture can implement the C++ grayscale frame source with explicit borrowed-buffer lifetime. The SD interface from Phase 3 remains the integration point for card storage. Board capture, power-loss behavior, and SD media need their own verification.

## Durable notification outbox

The existing notifier HAL still supports immediate mock delivery. The durable adapter receives a validated event outcome after the engine's capture and storage sequence. Successful recording notices require a matching acknowledgement from the file store after it verifies the on-disk manifest, media structure, and SHA-256. Failed capture or storage can enqueue an explicit failure notice when enabled. With camera and storage disabled, metadata-only notices report `not_requested`. The engine bypasses legacy notification cooldown for durable handoff. The delivery scheduler enforces each provider's own limit. Notifications have no path to modify recording files.

Enqueue uses one bounded local worker slot and acknowledges only SQLite commit. Fanout to configured providers is one transaction. A separate worker process claims notices and handles network I/O. The platform-neutral `Outbox` and `Provider` protocols define the embedded extension points. The Python adapter uses SQLite with full synchronous commits, rollback journaling, a row cap, and a page cap with reserved headroom for delivery updates. A rollback journal may temporarily use additional space comparable to the bounded database. On POSIX, the SQLite file is created with owner-only permissions. Use an operator-controlled local filesystem. An unrecognized or corrupt database is preserved and diagnosed. [Outbox implementation](../observation/notifications/outbox.py)

### Outbox v1 fields

| Group | Contents |
| --- | --- |
| Identity | Stable notification ID, provider ID, event ID, sensor ID, optional recording ID and outcome |
| Event and creation times | Nullable detected UTC, monotonic event time, creation UTC milliseconds |
| Scheduling | State, attempts, attempt limit, next due UTC, most recent attempt UTC, opaque lease token |
| Outcome | Last failure category, terminal timestamp and delivery acknowledgement UTC timestamp |

The unique key is provider plus event ID. Duplicate enqueues with matching data preserve prior state. Conflicting payloads are rejected. A claim records the attempt and a finite lease atomically. On restart, an expired claim is eligible for replay within its remaining attempt budget. A stale worker cannot acknowledge a newer lease. Terminal records become eligible for retention cleanup after their retention and rate-limit windows. Pending items stay durable while offline. A full queue rejects additional work without deleting pending items.

The scheduler stops claiming work while the link reports offline. Host configurations without a link probe infer reachability from delivery outcomes. Transient failures use bounded exponential backoff with jitter. Retry-after extends that delay within a seven-day bound. Rate-limit responses pause the provider across its queued items and the pause survives restart. Authentication, endpoint rejection, and certificate failures are terminal. SIGTERM or SIGINT stops new claims and allows the active attempt to finish. If a process ends first, the persisted lease is used on restart. Provider IDs should stay stable while they have pending rows.

Delivery is at least once for accepted rows within their retry budget and availability limits. A remote service can accept a message just before its local acknowledgement is lost, so a replay can produce duplicates. Telegram has no receiver-side idempotency key in this flow. Webhooks receive the event ID in the idempotency header, and both the webhook and MQTT payload carry the event and notification IDs. The filesystem and SQLite remain separate stores. A recording-owned intent and durable handoff receipt bridge their commit boundary. A queue rejection leaves the verified recording and its intent intact for retry.

All destinations come from trusted profile or environment configuration. Transport responses are reduced to fixed result and failure codes. Credentials, remote response bodies, and local recording paths are excluded from notification payloads and diagnostics. HTTPS uses certificate and hostname verification and disables redirects. MQTT requires TLS with certificate and hostname verification. Webhook signatures authenticate payloads when configured.

## Recording-to-outbox reconciliation

A new recording manifest contains the original detection UTC and monotonic time, plus the provider IDs selected at capture. These fields are committed in the same directory rename as the verified file. The recording store protects outstanding intents from storage eviction. Older manifests without an intent remain readable and are outside automatic replay.

1. Reconciliation locates pending intents and verifies each matching committed file and manifest before reconstruction. It enqueues the original event and exact configured provider IDs in a single SQLite transaction. New rows carry a retention hold.
2. The store publishes an atomic recording-side receipt after SQLite succeeds. Once the receipt exists, later attempts release the hold without re-enqueuing the event.
3. After releasing the SQLite hold, the store finalizes the receipt. Terminal rows can expire on schedule, and the associated recording again follows storage retention. A crash during any step leaves either an outstanding verified intent or a receipt that resumes release.

The reconciler runs in the dashboard backend and the durable delivery worker. A store lock serializes concurrent attempts. Outbox v2 adds retention holds via a transactional migration from v1. Counts for examined, repaired, and deferred intents are included in status. Keep capture-time provider IDs available until their intents drain. Older manifests lack the original notification intent and require operator review if an outbox entry is missing.

## Dashboard API and live status

FastAPI serves the exported Next.js App Router pages and `/api/v1` together. Optional Python dashboard dependencies are separate from the core. The API combines the recording catalog, bounded local detection history, and sanitized SQLite notification rows. A host runner can persist accepted detections and confidence via an asynchronous history sink. Recordings and notifications from earlier phases still appear through their stored metadata. The host runner exposes engine health while keeping scans and SQLite work away from the cooperative event tick.

| Read-only endpoint | Response |
| --- | --- |
| `/health`, `/status` | Service availability, engine health, counts, recent errors, storage quota and reconciliation |
| `/detections`, `/detections/{id}` | Paginated detection history, optional confidence, and recording association |
| `/recordings`, `/recordings/{id}` | Paginated recording metadata |
| `/recordings/{id}/verify`, `/recordings/{id}/preview` | Verified checksum or corrupt state, and a bounded grayscale clip when playable |
| `/notifications` | Paginated outbox state, provider type, retry count, and sanitized diagnostic category |
| `/devices`, `/config` | Redacted capabilities and runtime settings |
| `/stream` | Read-only SSE status snapshots |

Each route in the table is relative to `/api/v1`. Page size is capped at 100. Preview uses the verified recording identity and converts at most 20 frames into bounded grayscale data for a browser canvas. It never serves the recording directory or a user-selected filename. Live preferences are browser-local. [Deployment and security](security.md)

## Host deployment and recovery

The pre-release host package uses Python 3.11 with a hash-pinned package lock and a Node 24 dashboard builder using the committed npm lock. The optional multi-stage image runs the exported dashboard and FastAPI as an unprivileged user. The launcher separates the dashboard and notification worker, each with a file lock and service-manager restart limits. The same versioned deployment settings apply to local, container, and systemd operation. Physical devices stay outside the packaged mock deployment.

Operational diagnostics aggregate sanitized engine, disk, and SQLite state with system and process CPU/RAM measurements. The dashboard exposes recent snapshots only after authentication. The latest 120 samples are retained locally across restart, and notification state changes have a separate bounded history. A stale backup is surfaced in diagnostics. Unavailable stores, disk pressure, and adapter errors distinguish degraded service from an unavailable API.

Backup takes the recording lock across media and SQLite acquisition so receipts and the recording-to-outbox boundary are consistent. The SQLite online backup API captures committed pages and the archive tracks checksums for every included file. Restore validates file inventory, hashes, configuration, SQLite integrity, and recording structure before publishing a new data tree. Existing service state stays in place. [Operator handbook](operator-handbook.md#backup-restore-and-rollback) · [SQLite backup mechanism](https://docs.python.org/3.11/library/sqlite3.html#sqlite3.Connection.backup)
