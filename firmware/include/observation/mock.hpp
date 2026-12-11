#pragma once

#include "observation/hal.hpp"

#include <algorithm>

namespace observation {

class MockSensor final : public Sensor {
public:
    Status inject(const Event& event) {
        if (pending_) {
            return Status::full;
        }
        event_ = event;
        pending_ = true;
        return Status::ok;
    }

    void set_faulted(bool faulted) { faulted_ = faulted; }

    Status poll(Event& event) override {
        if (faulted_) {
            return Status::fault;
        }
        if (!pending_) {
            return Status::idle;
        }
        event = event_;
        pending_ = false;
        return Status::ok;
    }

private:
    Event event_{};
    bool pending_{};
    bool faulted_{};
};

class MockCamera final : public Camera {
public:
    Status start(const Event&) override {
        if (recording_) {
            return Status::busy;
        }
        recording_ = true;
        return Status::ok;
    }

    Status stop(Recording& recording) override {
        recording = {};
        if (!recording_) {
            return Status::idle;
        }
        recording_ = false;
        recording.data = payload_.data();
        recording.size = payload_.size();
        return Status::ok;
    }

private:
    const std::array<std::uint8_t, 4> payload_{{'m', 'o', 'c', 'k'}};
    bool recording_{};
};

class MockMotor final : public ResettableMotor {
public:
    MockMotor(std::int32_t minimum, std::int32_t maximum)
        : minimum_(minimum), maximum_(maximum) {}

    Status move(std::int32_t position_milli) override {
        if (stopped_) {
            return Status::disabled;
        }
        if (position_milli < minimum_ || position_milli > maximum_) {
            return Status::invalid;
        }
        position_ = position_milli;
        return Status::ok;
    }

    Status emergency_stop() override {
        stopped_ = true;
        return Status::ok;
    }

    Status reset() override {
        stopped_ = false;
        return Status::ok;
    }

    std::int32_t position() const { return position_; }

private:
    std::int32_t minimum_;
    std::int32_t maximum_;
    std::int32_t position_{};
    bool stopped_{};
};

template <std::size_t Capacity>
class MockStorage final : public Storage {
public:
    Status save(const Event& event, Recording recording) override {
        if (occupied_ && event_.event_id == event.event_id) {
            return Status::invalid;
        }
        if (occupied_ || recording.size > Capacity) {
            return Status::full;
        }
        if (recording.size != 0) {
            if (recording.data == nullptr) {
                return Status::invalid;
            }
            std::copy_n(recording.data, recording.size, bytes_.begin());
        }
        event_ = event;
        used_ = recording.size;
        occupied_ = true;
        return Status::ok;
    }

    const Event* saved_event() const { return occupied_ ? &event_ : nullptr; }
    std::size_t used_bytes() const { return used_; }

private:
    std::array<std::uint8_t, Capacity> bytes_{};
    Event event_{};
    std::size_t used_{};
    bool occupied_{};
};

class MockNotifier final : public Notifier {
public:
    void set_online(bool online) { online_ = online; }

    Status send(const Event&) override {
        if (!online_) {
            return Status::offline;
        }
        ++sent_;
        return Status::ok;
    }

    unsigned sent() const { return sent_; }

private:
    bool online_{};
    unsigned sent_{};
};

class MockWatchdog final : public Watchdog {
public:
    Status feed() override {
        ++feeds_;
        return Status::ok;
    }

    unsigned feeds() const { return feeds_; }

private:
    unsigned feeds_{};
};

} // namespace observation
