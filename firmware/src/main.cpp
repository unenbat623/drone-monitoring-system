#include "observation/mock.hpp"

#include <cassert>

using namespace observation;

int main() {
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

    MockNotifier notifier;
    assert(notifier.send(event) == Status::offline);
    notifier.set_online(true);
    assert(notifier.send(event) == Status::ok);
    assert(notifier.sent() == 1);

    MockWatchdog watchdog;
    assert(watchdog.feed() == Status::ok);
    assert(watchdog.feeds() == 1);
}
