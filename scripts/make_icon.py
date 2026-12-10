"""Generate a dependency-free source icon for the Tauri icon command."""

import struct
import zlib
from pathlib import Path

SIZE = 512
rows = []
for y in range(SIZE):
    row = bytearray([0])
    for x in range(SIZE):
        inset = 28
        radius = 108
        cx = min(max(x, inset + radius), SIZE - inset - radius)
        cy = min(max(y, inset + radius), SIZE - inset - radius)
        inside = inset <= x < SIZE - inset and inset <= y < SIZE - inset and (x - cx) ** 2 + (y - cy) ** 2 <= radius ** 2
        if not inside:
            row.extend((0, 0, 0, 0))
            continue
        shade = int(18 + 22 * y / SIZE)
        color = [14, shade + 18, shade + 28, 255]
        left_ring = (x - 210) ** 2 + (y - 256) ** 2
        right_ring = (x - 302) ** 2 + (y - 256) ** 2
        if 82**2 <= left_ring <= 124**2:
            color = [64, 210, 190, 255]
        if 82**2 <= right_ring <= 124**2:
            color = [255, 194, 75, 255]
        if 236 <= x <= 276 and 228 <= y <= 284:
            color = [238, 245, 246, 255]
        row.extend(color)
    rows.append(bytes(row))


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


png = b"\x89PNG\r\n\x1a\n"
png += chunk(b"IHDR", struct.pack(">IIBBBBB", SIZE, SIZE, 8, 6, 0, 0, 0))
png += chunk(b"IDAT", zlib.compress(b"".join(rows), 9))
png += chunk(b"IEND", b"")
target = Path(__file__).resolve().parent.parent / "src-tauri" / "icons" / "icon-source.png"
target.parent.mkdir(parents=True, exist_ok=True)
target.write_bytes(png)
print(target)
