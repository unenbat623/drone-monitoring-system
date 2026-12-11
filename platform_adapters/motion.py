"""Manual two-axis camera positioning with fail-closed safety checks."""

from __future__ import annotations

from observation.hal import Orientation, Status
from platform_adapters.interfaces import PanTiltDriver


class LimitedPanTilt:
    def __init__(self, driver: PanTiltDriver, pan_limits, tilt_limits, *, pan_only_tilt=None):
        self.driver = driver
        self.pan_limits = pan_limits
        self.tilt_limits = tilt_limits
        self.pan_only_tilt = pan_only_tilt
        self._orientation = None
        self._latched = False
        self._stop_confirmed = False

    @property
    def orientation(self):
        return self._orientation

    def move(self, position_milli):
        # The one-axis HAL controls pan while retaining the last commanded tilt.
        tilt = self._orientation.tilt_milli if self._orientation else self.pan_only_tilt
        if tilt is None:
            return Status.DISABLED
        return self.move_to(Orientation(position_milli, tilt))

    def move_to(self, orientation):
        if self._latched:
            return Status.DISABLED
        if not isinstance(orientation, Orientation) or any(
            type(value) is not int or not bounds[0] <= value <= bounds[1]
            for value, bounds in (
                (orientation.pan_milli, self.pan_limits),
                (orientation.tilt_milli, self.tilt_limits),
            )
        ):
            return Status.INVALID
        status = self.driver.move_to(orientation)
        if status is Status.OK:
            self._orientation = orientation
        return status

    def emergency_stop(self):
        self._latched = True
        self._stop_confirmed = False
        status = self.driver.emergency_stop()
        self._stop_confirmed = status is Status.OK
        return status

    def reset(self):
        if not self._latched or not self._stop_confirmed:
            return Status.DISABLED
        status = self.driver.reset()
        if status is Status.OK:
            self._latched = False
            self._stop_confirmed = False
            self._orientation = None
        return status
