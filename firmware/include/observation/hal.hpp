#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

namespace observation {

enum class Status { ok, idle, busy, disabled, invalid, full, offline, fault };

struct Event {
    std::array<char, 33> event_id{};
    std::array<char, 33> sensor_id{};
    std::uint64_t observed_at_utc_ms{};
    std::uint64_t monotonic_ms{};
    bool utc_known{}; // Serializers map an unknown UTC timestamp to JSON null.
    static constexpr unsigned schema_version = 1;
};

struct Recording {
    const std::uint8_t* data{};
    std::size_t size{};
};

struct Sensor {
    virtual ~Sensor() = default;
    virtual Status poll(Event& event) = 0;
};

struct Camera {
    virtual ~Camera() = default;
    virtual Status start(const Event& event) = 0;
    // On success, the recording view remains valid until the next camera call.
    virtual Status stop(Recording& recording) = 0;
};

struct Motor {
    virtual ~Motor() = default;
    virtual Status move(std::int32_t position_milli) = 0;
    virtual Status emergency_stop() = 0;
};

struct ResettableMotor : Motor {
    virtual Status reset() = 0;
};

struct Storage {
    virtual ~Storage() = default;
    // Implementations consume or copy the view before returning.
    virtual Status save(const Event& event, Recording recording) = 0;
};

struct Notifier {
    virtual ~Notifier() = default;
    virtual Status send(const Event& event) = 0;
};

struct Watchdog {
    virtual ~Watchdog() = default;
    virtual Status feed() = 0;
};

} // namespace observation
