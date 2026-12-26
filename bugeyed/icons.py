"""Draws Bug-Eyed's eye icon in pure Python (no image libraries) and writes .ico / .png files.

States: watching (teal iris), game (blue iris + glow), alert (red), paused (grey).
Run `python -m bugeyed.icons` to regenerate bugeyed/static/icons/.
"""
import math
import os
import struct
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ICON_DIR = os.path.join(HERE, "static", "icons")

STATES = {
    # name: (iris rgb, outline rgb, background rgb or None)
    "watching": ((38, 186, 160), (20, 28, 36), None),
    "game": ((64, 140, 255), (20, 28, 36), (90, 200, 255)),
    "alert": ((200, 30, 40), (60, 0, 8), (235, 64, 64)),
    "paused": ((140, 146, 156), (40, 44, 52), None),
}
SIZES = (16, 20, 24, 32, 40, 48, 64, 256)


def _render(size, iris, outline, glow, ss=4):
    """RGBA bytes (top-down rows) of a cartoon bulging eye."""
    n = size * ss
    c = n / 2.0
    # almond: intersection of two circles, plus a round 'bulge' so it reads at 16px
    R = n * 0.62
    off = R - n * 0.30          # vertical offset of the two circle centres
    half_w = math.sqrt(max(R * R - off * off, 1))
    sclera_scale = min(1.0, (n * 0.47) / half_w)
    iris_r = n * 0.205
    pupil_r = n * 0.095
    hl_r = n * 0.045
    stroke = max(n * 0.055, ss * 1.0)
    acc = [[0.0, 0.0, 0.0, 0.0] for _ in range(size * size)]
    for py in range(n):
        y = (py + 0.5 - c)
        for px in range(n):
            x = (px + 0.5 - c)
            xs = x / sclera_scale
            d1 = math.hypot(xs, y - off)
            d2 = math.hypot(xs, y + off)
            inside_outer = d1 <= R and d2 <= R
            col = None
            if glow is not None:
                if math.hypot(x, y) <= n * 0.5:
                    col = glow + (255,)
            if inside_outer:
                inner = d1 <= R - stroke and d2 <= R - stroke
                if not inner:
                    col = outline + (255,)
                else:
                    ri = math.hypot(x, y)
                    if ri <= pupil_r:
                        col = (12, 14, 18, 255)
                    elif ri <= iris_r:
                        k = 0.75 + 0.25 * (ri / iris_r)
                        col = (int(iris[0] * k), int(iris[1] * k), int(iris[2] * k), 255)
                    elif ri <= iris_r + stroke * 0.45:
                        col = outline + (255,)
                    else:
                        col = (246, 248, 250, 255)
                    if math.hypot(x + iris_r * 0.38, y + iris_r * 0.38) <= hl_r:
                        col = (255, 255, 255, 255)
            if col is None:
                continue
            a = acc[(py // ss) * size + (px // ss)]
            w = col[3] / 255.0
            a[0] += col[0] * w
            a[1] += col[1] * w
            a[2] += col[2] * w
            a[3] += w
    out = bytearray()
    k = float(ss * ss)
    for r, g, b, w in acc:
        if w <= 0:
            out += b"\0\0\0\0"
        else:
            out += bytes((min(255, int(r / w)), min(255, int(g / w)), min(255, int(b / w)), min(255, int(w / k * 255 + 0.5))))
    return bytes(out)


def _png(size, rgba):
    raw = b"".join(b"\0" + rgba[y * size * 4:(y + 1) * size * 4] for y in range(size))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def _dib(size, rgba):
    """32-bit BMP icon image (bottom-up BGRA + 1-bit AND mask)."""
    hdr = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    px = bytearray()
    for y in range(size - 1, -1, -1):
        row = rgba[y * size * 4:(y + 1) * size * 4]
        for i in range(0, len(row), 4):
            px += bytes((row[i + 2], row[i + 1], row[i], row[i + 3]))
    mask_row = ((size + 31) // 32) * 4
    mask = bytearray()
    for y in range(size - 1, -1, -1):
        bits = bytearray(mask_row)
        for x in range(size):
            if rgba[(y * size + x) * 4 + 3] == 0:
                bits[x // 8] |= 0x80 >> (x % 8)
        mask += bits
    return hdr + bytes(px) + bytes(mask)


def write_ico(path, state, sizes=SIZES):
    iris, outline, glow = STATES[state]
    imgs = []
    for s in sizes:
        rgba = _render(s, iris, outline, glow, ss=4 if s <= 64 else 2)
        imgs.append((s, _png(s, rgba) if s >= 256 else _dib(s, rgba)))
    head = struct.pack("<HHH", 0, 1, len(imgs))
    offset = 6 + 16 * len(imgs)
    dirs, data = b"", b""
    for s, blob in imgs:
        dirs += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(blob), offset + len(data))
        data += blob
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(head + dirs + data)


def write_png(path, state, size=64):
    iris, outline, glow = STATES[state]
    with open(path, "wb") as f:
        f.write(_png(size, _render(size, iris, outline, glow)))


def icon_path(state):
    return os.path.join(ICON_DIR, "eye_%s.ico" % state)


def ensure_icons(force=False):
    """Create the icon files if they are missing. Returns the icon folder."""
    for st in STATES:
        p = icon_path(st)
        if force or not os.path.exists(p):
            write_ico(p, st, sizes=(16, 20, 24, 32, 40, 48, 64))
    app = os.path.join(ICON_DIR, "bugeyed.ico")
    if force or not os.path.exists(app):
        write_ico(app, "watching")
    fav = os.path.join(ICON_DIR, "eye.png")
    if force or not os.path.exists(fav):
        write_png(fav, "watching", 64)
    return ICON_DIR


if __name__ == "__main__":
    ensure_icons(force=True)
    print("icons written to", ICON_DIR)
