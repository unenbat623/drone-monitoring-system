"""Allowed transitions for the cooperative observation controller."""

from enum import Enum, auto


class State(Enum):
    INITIALIZING = auto()
    IDLE = auto()
    EVENT_DETECTED = auto()
    OBSERVING = auto()
    RECORDING = auto()
    SAVING = auto()
    NOTIFYING = auto()
    RECOVERING = auto()
    ERROR = auto()
    EMERGENCY_STOP = auto()


TRANSITIONS = {
    State.INITIALIZING: {State.IDLE, State.ERROR},
    State.IDLE: {State.EVENT_DETECTED, State.ERROR},
    State.EVENT_DETECTED: {State.OBSERVING, State.IDLE},
    State.OBSERVING: {State.RECORDING, State.NOTIFYING, State.RECOVERING, State.IDLE, State.ERROR},
    State.RECORDING: {State.SAVING, State.NOTIFYING, State.RECOVERING, State.ERROR, State.IDLE},
    State.SAVING: {State.NOTIFYING, State.IDLE, State.RECOVERING, State.ERROR},
    State.NOTIFYING: {State.IDLE, State.RECOVERING},
    State.RECOVERING: {
        State.OBSERVING, State.RECORDING, State.SAVING, State.NOTIFYING, State.ERROR, State.IDLE
    },
    State.ERROR: {State.INITIALIZING},
    State.EMERGENCY_STOP: {State.INITIALIZING},
}


def can_transition(source, target):
    return target in TRANSITIONS[source] or (
        target is State.EMERGENCY_STOP and source is not State.EMERGENCY_STOP
    )
