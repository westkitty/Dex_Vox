"""Make the Dock icon with only the macOS system Python standard library."""
import math
import struct
import sys
import zlib
from pathlib import Path


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def segment(x, y, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0, min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / (dx * dx + dy * dy)))
    return math.hypot(x - a[0] - dx * t, y - a[1] - dy * t)


def pixel(x, y):
    outer = math.hypot(max(0, abs(x - .5) - .31), max(0, abs(y - .5) - .31)) - .127
    if outer > .002:
        return (0, 0, 0, 0)
    coverage = round(255 * max(0, min(1, .5 - outer * 500)))
    # A navy obsidian tile, fine brass rim, and the Chamber's turquoise waveform.
    if abs(outer + .024) < .004:
        return (172, 132, 78, coverage)
    stops = [(.22,.5),(.32,.5),(.38,.36),(.46,.65),(.52,.25),(.59,.59),(.65,.43),(.71,.5),(.78,.5)]
    line = min(segment(x,y,a,b) for a,b in zip(stops,stops[1:]))
    if line < .011:
        return (118, 244, 236, coverage)
    g = max(0, 1 - (line - .011) / .056) ** 2
    h = max(0, 1 - math.hypot(x - .38, y - .24) * 1.35)
    return (int(9+h*13+g*13), int(17+h*18+g*79), int(27+h*25+g*80), coverage)


def main():
    n = 512
    rows = [b"\0" + bytes(c for x in range(n) for c in pixel((x+.5)/n,(y+.5)/n)) for y in range(n)]
    data = b"\x89PNG\r\n\x1a\n"
    data += chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0))
    data += chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b"")
    Path(sys.argv[1]).write_bytes(data)


if __name__ == "__main__":
    main()
