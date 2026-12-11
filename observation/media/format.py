"""Bounded monochrome YUV4MPEG2 encoding and structural verification."""

import hashlib
import re

FORMAT = "yuv4mpeg2"
VIDEO = "capture.y4m"
FRAME = b"FRAME\n"
HEADER = re.compile(
    rb"YUV4MPEG2 W([1-9][0-9]{0,3}) H([1-9][0-9]{0,3}) F([1-9][0-9]?):1 Ip A1:1 Cmono\n"
)


class InvalidMedia(ValueError):
    pass


class MediaFull(ValueError):
    pass


class Y4MEncoder:
    def __init__(self, stream, width, height, fps, max_bytes):
        self.stream = stream
        self.frame_bytes = width * height
        self.max_bytes = max_bytes
        self.header = f"YUV4MPEG2 W{width} H{height} F{fps}:1 Ip A1:1 Cmono\n".encode("ascii")
        if not HEADER.fullmatch(self.header):
            raise InvalidMedia("invalid Y4M dimensions or frame rate")
        self.size = len(self.header)
        if self.size + len(FRAME) + self.frame_bytes > max_bytes:
            raise MediaFull("capture budget cannot hold one frame")
        self.stream.write(self.header)

    def append(self, pixels):
        if type(pixels) is not bytes or len(pixels) != self.frame_bytes:
            raise InvalidMedia("invalid grayscale frame")
        size = self.size + len(FRAME) + len(pixels)
        if size > self.max_bytes:
            raise MediaFull("capture exceeds its byte budget")
        self.stream.write(FRAME)
        self.stream.write(pixels)
        self.size = size

    def finish(self):
        self.stream.seek(0)
        return self.stream.read(self.size)


def inspect_y4m(stream):
    """Validate the supported Y4M subset and hash exactly the bytes on disk."""
    header = stream.readline(128)
    match = HEADER.fullmatch(header)
    if match is None:
        raise InvalidMedia("invalid Y4M header")
    frame_size = int(match[1]) * int(match[2])
    digest = hashlib.sha256(header)
    size = len(header)
    count = 0
    while True:
        marker = stream.read(len(FRAME))
        if not marker:
            break
        if marker != FRAME:
            raise InvalidMedia("invalid Y4M frame marker")
        remaining = frame_size
        digest.update(marker)
        while remaining:
            chunk = stream.read(min(remaining, 65536))
            if not chunk:
                raise InvalidMedia("truncated Y4M frame")
            digest.update(chunk)
            remaining -= len(chunk)
        size += len(marker) + frame_size
        count += 1
    if not count:
        raise InvalidMedia("Y4M contains no frames")
    return size, digest.hexdigest()
