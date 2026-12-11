"""Raspberry Pi runtime identification without opening any peripherals."""

import sys
from pathlib import Path


def detect_runtime():
    if sys.platform.startswith("linux"):
        try:
            with Path("/proc/device-tree/compatible").open("rb") as source:
                data = source.read(4097)
            if len(data) <= 4096 and any(
                entry.startswith(b"raspberrypi,") for entry in data.split(b"\0")[:-1]
            ):
                return "raspberry-pi"
        except OSError:
            pass
    return "native"
