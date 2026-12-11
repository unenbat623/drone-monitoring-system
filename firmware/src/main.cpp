#include "observation/mock.hpp"
#include "observation/core.hpp"
#include "observation/platform.hpp"

#include <cassert>

using namespace observation;

void check_core() {
    EventQueue<2> queue;
    Event first{};
    first.event_id[0] = 'a';
    first.sensor_id[0] = 's';
    first.monotonic_ms = 10;
    Event second = first;
    second.event_id[0] = 'b';
    Event third = second;
    third.event_id[0] = 'c';
    Event actual{};
    assert(queue.pop(actual) == Status::idle);
    assert(queue.push(first) == Status::ok);
    Event duplicate = first;
    duplicate.event_id[2] = 'x';
    assert(queue.push(duplicate) == Status::invalid);
    assert(queue.push(second) == Status::ok);
    assert(queue.push(third) == Status::full);
    assert(queue.pop(actual) == Status::ok && actual.event_id == first.event_id);
    assert(queue.push(third) == Status::ok);
    assert(queue.pop(actual) == Status::ok && actual.event_id == second.event_id);
    assert(queue.pop(actual) == Status::ok && actual.event_id == third.event_id);
    third.utc_known = true;
    third.observed_at_utc_ms = 9007199254740992ULL;
    assert(queue.push(third) == Status::invalid);
    assert(queue.push(first) == Status::ok);
    queue.clear();
    assert(queue.size() == 0 && queue.pop(actual) == Status::idle);
    assert(can_transition(State::initializing, State::idle));
    assert(can_transition(State::recording, State::saving));
    assert(can_transition(State::saving, State::recovering));
    assert(can_transition(State::recovering, State::saving));
    assert(can_transition(State::recording, State::emergency_stop));
    assert(can_transition(State::recording, State::notifying));
    assert(!can_transition(State::recording, State::observing));
    assert(!can_transition(State::emergency_stop, State::idle));
    assert(can_transition(State::emergency_stop, State::initializing));
}

void check_platform() {
    using Native = PlatformRegistry<Platform::native>;
    using Arduino = PlatformRegistry<Platform::arduino>;
    using Esp32 = PlatformRegistry<Platform::esp32>;
    static_assert(Native::support(Driver::mock_sensor) == Support::simulated, "native mock missing");
    static_assert(Arduino::support(Driver::sd_card) == Support::hardware_unverified, "SD must stay disabled");
    static_assert(Esp32::support(Driver::wifi) == Support::hardware_unverified, "Wi-Fi must stay disabled");
    static_assert(Esp32::support(Driver::mock_sensor) == Support::platform_mismatch, "wrong target accepted");
    static_assert(NativeDrivers<4>::storage_capacity_bytes == 4, "capacity must be configured at compile time");

    NativeDrivers<4> drivers(-20, 20);
    Detection detection{};
    detection.event.event_id[0] = 'a';
    detection.event.sensor_id[0] = 's';
    detection.confidence_known = true;
    detection.confidence_milli = 1001;
    assert(!valid_detection(detection));
    detection.confidence_milli = 1000;
    assert(valid_detection(detection));
    assert(drivers.inject(detection.event) == Status::ok);
    Event event{};
    assert(drivers.sensor().poll(event) == Status::ok);
    assert(drivers.camera().start(event) == Status::ok);
    Recording recording{};
    assert(drivers.camera().stop(recording) == Status::ok);
    assert(drivers.storage().save(event, recording) == Status::ok);
    assert(drivers.notifier().send(event) == Status::offline);
    drivers.set_online(true);
    assert(drivers.notifier().send(event) == Status::ok);
    assert(drivers.watchdog().feed() == Status::ok);
    assert(drivers.motor().move(20) == Status::ok);
    assert(drivers.motor().emergency_stop() == Status::ok);
    assert(drivers.motor().move(0) == Status::disabled);
    assert(drivers.motor().reset() == Status::ok);
    assert(drivers.motor().move(0) == Status::ok);
}

int main() {
    check_core();
    check_platform();
    Event injected{};
    injected.event_id[0] = '1';
    injected.sensor_id[0] = 's';

    MockSensor sensor;
    Event event{};
    assert(sensor.poll(event) == Status::idle);
    assert(sensor.inject(injected) == Status::ok);
    assert(sensor.inject(injected) == Status::full);
    sensor.set_faulted(true);
    assert(sensor.poll(event) == Status::fault);
    sensor.set_faulted(false);
    assert(sensor.poll(event) == Status::ok);
    assert(event.event_id == injected.event_id);
    assert(sensor.poll(event) == Status::idle);

    MockCamera camera;
    Recording recording{};
    assert(camera.stop(recording) == Status::idle);
    assert(camera.start(event) == Status::ok);
    assert(camera.start(event) == Status::busy);
    assert(camera.stop(recording) == Status::ok);

    MockStorage<3> undersized;
    assert(undersized.save(event, recording) == Status::full);
    assert(undersized.saved_event() == nullptr);
    MockStorage<4> storage;
    assert(storage.save(event, recording) == Status::ok);
    assert(storage.saved_event()->event_id == event.event_id);
    assert(storage.used_bytes() == 4);
    assert(storage.save(event, recording) == Status::invalid);
    event.event_id[0] = '2';
    assert(storage.save(event, recording) == Status::full);

    MockMotor motor(-10, 10);
    assert(motor.move(10) == Status::ok);
    assert(motor.move(11) == Status::invalid);
    assert(motor.position() == 10);
    assert(motor.emergency_stop() == Status::ok);
    assert(motor.move(0) == Status::disabled);
    assert(motor.reset() == Status::ok);
    assert(motor.move(0) == Status::ok);

    MockNotifier notifier;
    assert(notifier.send(event) == Status::offline);
    notifier.set_online(true);
    assert(notifier.send(event) == Status::ok);
    assert(notifier.sent() == 1);

    MockWatchdog watchdog;
    assert(watchdog.feed() == Status::ok);
    assert(watchdog.feeds() == 1);
}
