"""Platform seams. Implementations called by the engine must return promptly."""

from __future__ import annotations

from typing import Protocol

from observation.hal import Orientation, Status, Storage


class SerialTransport(Protocol):
    def read(self, max_bytes: int) -> tuple[Status, bytes]: ...
    def write(self, data: bytes) -> tuple[Status, int]: ...


class NetworkLink(Protocol):
    """A Wi-Fi, Ethernet or simulated link. Querying must not initiate a connection."""

    def status(self) -> Status: ...


class SDStorage(Storage, Protocol):
    def media_status(self) -> Status: ...


class FilesystemStorage(Storage, Protocol):
    def volume_status(self) -> Status: ...


class PanTiltDriver(Protocol):
    def move_to(self, orientation: Orientation) -> Status: ...
    def emergency_stop(self) -> Status: ...
    def reset(self) -> Status: ...
