#pragma once

#include "observation/hal.hpp"

namespace observation {

// Compact state and event ingress shared by future cooperative board runners.
enum class State {
    initializing, idle, event_detected, observing, recording, saving,
    notifying, recovering, error, emergency_stop
};

inline bool can_transition(State source, State target) {
    if (target == State::emergency_stop) {
        return source != State::emergency_stop;
    }
    switch (source) {
    case State::initializing:
        return target == State::idle || target == State::error;
    case State::idle:
        return target == State::event_detected || target == State::error;
    case State::event_detected:
        return target == State::observing || target == State::idle;
    case State::observing:
        return target == State::recording || target == State::notifying ||
               target == State::recovering || target == State::idle || target == State::error;
    case State::recording:
        return target == State::saving || target == State::notifying || target == State::recovering ||
               target == State::error || target == State::idle;
    case State::saving:
        return target == State::notifying || target == State::idle ||
               target == State::recovering || target == State::error;
    case State::notifying:
        return target == State::idle || target == State::recovering;
    case State::recovering:
        return target == State::observing || target == State::recording ||
               target == State::saving || target == State::notifying ||
               target == State::error || target == State::idle;
    case State::error:
    case State::emergency_stop:
        return target == State::initializing;
    }
    return false;
}

inline bool valid_identifier(const std::array<char, 33>& id) {
    for (std::size_t index = 0; index < id.size(); ++index) {
        const char value = id[index];
        if (value == '\0') {
            return index != 0;
        }
        if (!((value >= 'A' && value <= 'Z') || (value >= 'a' && value <= 'z') ||
              (value >= '0' && value <= '9') || value == '_' || value == '-')) {
            return false;
        }
    }
    return false;
}

inline bool same_identifier(const std::array<char, 33>& first, const std::array<char, 33>& second) {
    for (std::size_t index = 0; index < first.size(); ++index) {
        if (first[index] != second[index]) {
            return false;
        }
        if (first[index] == '\0') {
            return true;
        }
    }
    return true;
}

inline bool valid_event(const Event& event) {
    constexpr std::uint64_t max_timestamp = 9007199254740991ULL;
    return valid_identifier(event.event_id) && valid_identifier(event.sensor_id) &&
           event.monotonic_ms <= max_timestamp &&
           (!event.utc_known || event.observed_at_utc_ms <= max_timestamp);
}

template <std::size_t Capacity>
class EventQueue {
    static_assert(Capacity > 0, "queue must have a slot");
public:
    Status push(const Event& event) {
        if (!valid_event(event)) {
            return Status::invalid;
        }
        for (std::size_t offset = 0; offset < size_; ++offset) {
            if (same_identifier(entries_[(head_ + offset) % Capacity].event_id, event.event_id)) {
                return Status::invalid;
            }
        }
        if (size_ == Capacity) {
            return Status::full;
        }
        entries_[(head_ + size_) % Capacity] = event;
        ++size_;
        return Status::ok;
    }

    Status pop(Event& event) {
        if (size_ == 0) {
            return Status::idle;
        }
        event = entries_[head_];
        head_ = (head_ + 1) % Capacity;
        --size_;
        return Status::ok;
    }

    void clear() { size_ = 0; }
    std::size_t size() const { return size_; }

private:
    std::array<Event, Capacity> entries_{};
    std::size_t head_{};
    std::size_t size_{};
};

} // namespace observation
