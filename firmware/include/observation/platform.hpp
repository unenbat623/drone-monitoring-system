#pragma once

#include "observation/core.hpp"
#include "observation/mock.hpp"

namespace observation {

// A verified ESP32 camera adapter can implement frame acquisition and keep
// encoding or file output outside its acquisition interface.
struct GrayFrame {
    Recording pixels{};
    std::uint16_t width{};
    std::uint16_t height{};
};

struct FrameSource {
    virtual ~FrameSource() = default;
    virtual Status open() = 0;
    // On success, the frame is borrowed until the next read or close.
    virtual Status read(GrayFrame& frame) = 0;
    virtual Status close() = 0;
};

struct DigitalInput {
    virtual ~DigitalInput() = default;
    virtual Status read_level(bool& level) = 0;
};

struct SerialTransport {
    virtual ~SerialTransport() = default;
    virtual Status read(std::uint8_t* buffer, std::size_t capacity, std::size_t& received) = 0;
    virtual Status write(Recording data, std::size_t& written) = 0;
};

enum class DetectionType { presence };

struct Detection {
    Event event{};
    DetectionType type{DetectionType::presence};
    std::int32_t level{};
    bool level_known{};
    std::uint16_t confidence_milli{};
    bool confidence_known{};
};

struct StructuredInput {
    virtual ~StructuredInput() = default;
    virtual Status poll(Detection& detection) = 0;
};

struct NetworkLink {
    virtual ~NetworkLink() = default;
    virtual Status status() = 0;
};

struct SDStorage : Storage {
    virtual Status media_status() = 0;
};

struct FilesystemStorage : Storage {
    virtual Status volume_status() = 0;
};

struct Orientation {
    std::int32_t pan_milli{};
    std::int32_t tilt_milli{};
};

struct PanTiltControl : ResettableMotor {
    virtual Status move_to(const Orientation& orientation) = 0;
};

enum class Platform { native, arduino, esp32 };
enum class Driver {
    mock_sensor, mock_camera, mock_motor, mock_storage, mock_notifier, mock_watchdog,
    digital_input, serial_events, structured_events, camera, pan_tilt, sd_card,
    wifi, ethernet, serial_port, physical_notifier, physical_watchdog
};

enum class Support { simulated, hardware_unverified, platform_mismatch, unknown_driver };

template <Platform Target>
struct PlatformRegistry {
    static constexpr Support support(Driver driver) {
        return driver >= Driver::mock_sensor && driver <= Driver::mock_watchdog
            ? (Target == Platform::native ? Support::simulated : Support::platform_mismatch)
            : (driver >= Driver::digital_input && driver <= Driver::physical_watchdog
                ? (Target == Platform::native ? Support::platform_mismatch : Support::hardware_unverified)
                : Support::unknown_driver);
    }

    static constexpr bool fixed_capacity = true;

    template <Driver Selected, Driver Expected, typename Interface, typename Implementation>
    static Interface* bind(Implementation& instance) {
        static_assert(Selected == Expected, "driver does not implement the selected role");
        static_assert(support(Selected) == Support::simulated, "no supported implementation for this target");
        return &instance;
    }
};

template <std::size_t Capacity>
class NativeDrivers {
    using Registry = PlatformRegistry<Platform::native>;

public:
    static_assert(Capacity > 0, "mock storage capacity must be positive");
    NativeDrivers(std::int32_t minimum, std::int32_t maximum) : motor_(minimum, maximum) {}

    template <Driver Selected = Driver::mock_sensor>
    Sensor& sensor() {
        return *Registry::bind<Selected, Driver::mock_sensor, Sensor>(sensor_);
    }

    template <Driver Selected = Driver::mock_camera>
    Camera& camera() {
        return *Registry::bind<Selected, Driver::mock_camera, Camera>(camera_);
    }

    template <Driver Selected = Driver::mock_storage>
    Storage& storage() {
        return *Registry::bind<Selected, Driver::mock_storage, Storage>(storage_);
    }

    template <Driver Selected = Driver::mock_motor>
    ResettableMotor& motor() {
        return *Registry::bind<Selected, Driver::mock_motor, ResettableMotor>(motor_);
    }

    template <Driver Selected = Driver::mock_notifier>
    Notifier& notifier() {
        return *Registry::bind<Selected, Driver::mock_notifier, Notifier>(notifier_);
    }

    template <Driver Selected = Driver::mock_watchdog>
    Watchdog& watchdog() {
        return *Registry::bind<Selected, Driver::mock_watchdog, Watchdog>(watchdog_);
    }

    Status inject(const Event& event) { return sensor_.inject(event); }
    void set_online(bool online) { notifier_.set_online(online); }
    static constexpr std::size_t storage_capacity_bytes = Capacity;

private:
    MockSensor sensor_;
    MockCamera camera_;
    MockStorage<Capacity> storage_;
    MockMotor motor_;
    MockNotifier notifier_;
    MockWatchdog watchdog_;
};

inline bool valid_detection(const Detection& detection) {
    return valid_event(detection.event) && detection.type == DetectionType::presence &&
           (!detection.confidence_known || detection.confidence_milli <= 1000);
}

} // namespace observation
