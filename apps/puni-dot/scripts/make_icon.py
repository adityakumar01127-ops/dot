"""Generates apps/puni-dot/src-tauri/icons/source.png (1024x1024) with no third-party deps."""
import struct
import sys
import zlib
from pathlib import Path

N = 1024
CARBON = (0x11, 0x13, 0x15)
COBALT = (0x1D, 0x4E, 0xD8)
c = N / 2


def px(x: int, y: int) -> bytes:
    d = ((x + 0.5 - c) ** 2 + (y + 0.5 - c) ** 2) ** 0.5
    if d <= 300:
        return bytes((*CARBON, 255))
    if d <= 330:
        return bytes((0x3A, 0x3F, 0x45, 255))
    if 380 <= d <= 440:
        return bytes((*COBALT, 255))
    return b"\x00\x00\x00\x00"


rows = b"".join(b"\x00" + b"".join(px(x, y) for x in range(N)) for y in range(N))


def chunk(t: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + t + data + struct.pack(">I", zlib.crc32(t + data) & 0xFFFFFFFF)


png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", N, N, 8, 6, 0, 0, 0)) \
    + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b"")
out = Path(sys.argv[1])
out.parent.mkdir(parents=True, exist_ok=True)
out.write_bytes(png)
print("wrote", out)
