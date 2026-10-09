from __future__ import annotations

# make_icon.py - Zeichnet das App-Symbol von "Gold Scalper" als PNG.
#
#   python make_icon.py AppIcon.png            # 1024 x 1024
#   python make_icon.py AppIcon.png 512        # andere Größe
#   python make_icon.py --iconset AppIcon.iconset
#                                              # alle macOS-Größen (16 ... 1024, inkl. @2x)
#   python make_icon.py --icns AppIcon.icns    # fertige .icns (Ersatz, falls iconutil fehlt)
#
# Reines Python (nur zlib/struct), keine Pakete nötig. Das Motiv ist Pixel-Art
# auf einem 64 x 64-Raster: Retro-Monitor (Grafit-Gehäuse, grüner Röhren-
# bildschirm mit Scanlines) mit steigender Kurslinie und einem Goldbarren.
# Vergrößert wird ohne Weichzeichnen (nearest neighbour), damit die Pixel
# knackig bleiben; für 16/32 px wird sauber gemittelt. Ecken sind transparent.

import os
import struct
import sys
import zlib
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

GRID = 64
RGBA = Tuple[int, int, int, int]
Color = Sequence[float]

ICONSET_SIZES = (
    ("icon_16x16.png", 16), ("icon_16x16@2x.png", 32),
    ("icon_32x32.png", 32), ("icon_32x32@2x.png", 64),
    ("icon_128x128.png", 128), ("icon_128x128@2x.png", 256),
    ("icon_256x256.png", 256), ("icon_256x256@2x.png", 512),
    ("icon_512x512.png", 512), ("icon_512x512@2x.png", 1024),
)

# .icns-Einträge mit PNG-Inhalt (ab macOS 10.7)
ICNS_TYPES = (
    (b"icp4", 16), (b"icp5", 32), (b"ic11", 32), (b"ic12", 64), (b"ic07", 128),
    (b"ic13", 256), (b"ic08", 256), (b"ic14", 512), (b"ic09", 512), (b"ic10", 1024),
)

# 3x5-Pixelschrift (nur die benötigten Zeichen)
FONT: Dict[str, Tuple[str, ...]] = {
    "X": ("#.#", "#.#", ".#.", "#.#", "#.#"),
    "A": (".#.", "#.#", "###", "#.#", "#.#"),
    "U": ("#.#", "#.#", "#.#", "#.#", "###"),
}


# =============================================================================
#  Zeichenfläche (64 x 64, RGBA als Gleitkomma 0..255)
# =============================================================================
class Canvas:
    def __init__(self, size: int = GRID) -> None:
        self.size = size
        self.px: List[List[List[float]]] = [[[0.0, 0.0, 0.0, 0.0] for _ in range(size)] for _ in range(size)]

    def inside(self, x: int, y: int) -> bool:
        return 0 <= x < self.size and 0 <= y < self.size

    def get(self, x: int, y: int) -> List[float]:
        return self.px[y][x]

    def put(self, x: int, y: int, color: Color, alpha: float = 1.0) -> None:
        """Farbe mit Deckkraft `alpha` über den vorhandenen Pixel legen."""
        if not self.inside(x, y):
            return
        r, g, b = float(color[0]), float(color[1]), float(color[2])
        a = (color[3] / 255.0 if len(color) > 3 else 1.0) * alpha
        if a <= 0:
            return
        dst = self.px[y][x]
        da = dst[3] / 255.0
        out_a = a + da * (1.0 - a)
        if out_a <= 0:
            return
        for i, c in enumerate((r, g, b)):
            dst[i] = (c * a + dst[i] * da * (1.0 - a)) / out_a
        dst[3] = out_a * 255.0

    def tint(self, x: int, y: int, factor: float) -> None:
        """Pixel abdunkeln/aufhellen (Alpha bleibt)."""
        if not self.inside(x, y):
            return
        p = self.px[y][x]
        for i in range(3):
            p[i] = max(0.0, min(255.0, p[i] * factor))

    def rect(self, x0: int, y0: int, x1: int, y1: int, color: Color, alpha: float = 1.0) -> None:
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                self.put(x, y, color, alpha)


def lerp(a: Color, b: Color, t: float) -> Tuple[float, ...]:
    t = max(0.0, min(1.0, t))
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def in_round_rect(x: int, y: int, x0: int, y0: int, x1: int, y1: int, r: float) -> bool:
    """Liegt die Rasterzelle (x, y) im abgerundeten Rechteck? (Pixel-Treppen-Ecken)"""
    if x < x0 or x > x1 or y < y0 or y > y1:
        return False
    cx = min(max(x, x0 + r), x1 - r)
    cy = min(max(y, y0 + r), y1 - r)
    dx, dy = x - cx, y - cy
    return dx * dx + dy * dy <= (r + 0.15) ** 2


def line_cells(x0: int, y0: int, x1: int, y1: int) -> List[Tuple[int, int]]:
    """Bresenham-Linie als Liste von Zellen."""
    cells = []
    dx, dy = abs(x1 - x0), -abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    x, y = x0, y0
    while True:
        cells.append((x, y))
        if x == x1 and y == y1:
            break
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x += sx
        if e2 <= dx:
            err += dx
            y += sy
    return cells


# =============================================================================
#  Motiv
# =============================================================================
# Geometrie (Rasterzellen, inklusive)
BODY = (6, 6, 57, 57, 10.0)          # Monitor-Gehäuse (Apple-Raster: ~52/64 mit Rand)
RECESS = (9, 9, 54, 47, 6.0)         # Vertiefung um den Bildschirm
SCREEN = (10, 10, 53, 46, 5.0)       # Röhrenbildschirm

# Kurslinie (steigend, mit Rücksetzern) – endet in einem Pfeil nach rechts oben
CHART = [(11, 40), (15, 35), (18, 37), (22, 30), (25, 32), (29, 25), (32, 27), (37, 19), (40, 21), (47, 13)]

OUTLINE = (12, 13, 16)
PHOSPHOR = (70, 255, 130)
PHOSPHOR_GLOW = (22, 120, 58)


def draw_body(cv: Canvas) -> None:
    x0, y0, x1, y1, r = BODY
    # weicher Schlagschatten unten
    for dy, alpha in ((3, 0.10), (2, 0.18), (1, 0.28)):
        for y in range(y0, y1 + dy + 1):
            for x in range(x0, x1 + 1):
                if in_round_rect(x, y - dy, x0, y0, x1, y1, r):
                    cv.put(x, y, (0, 0, 0), alpha)
    top, bottom = (84, 89, 101), (36, 38, 45)
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            if not in_round_rect(x, y, x0, y0, x1, y1, r):
                continue
            edge = not (in_round_rect(x - 1, y, x0, y0, x1, y1, r) and in_round_rect(x + 1, y, x0, y0, x1, y1, r)
                        and in_round_rect(x, y - 1, x0, y0, x1, y1, r)
                        and in_round_rect(x, y + 1, x0, y0, x1, y1, r))
            if edge:
                cv.put(x, y, OUTLINE)
                continue
            col = lerp(top, bottom, (y - y0) / float(y1 - y0))
            # Lichtkante oben/links, Schattenkante unten/rechts (Kunststoff-Fase)
            if not in_round_rect(x, y - 2, x0, y0, x1, y1, r):
                col = lerp(col, (150, 157, 172), 0.65)
            elif not in_round_rect(x - 2, y, x0, y0, x1, y1, r):
                col = lerp(col, (130, 136, 150), 0.35)
            elif not in_round_rect(x, y + 2, x0, y0, x1, y1, r) or not in_round_rect(x + 2, y, x0, y0, x1, y1, r):
                col = lerp(col, (16, 17, 21), 0.45)
            cv.put(x, y, col)


def draw_screen(cv: Canvas, detail: bool = True) -> None:
    rx0, ry0, rx1, ry1, rr = RECESS
    for y in range(ry0, ry1 + 2):
        for x in range(rx0, rx1 + 1):
            if in_round_rect(x, y, rx0, ry0, rx1, ry1, rr):
                cv.put(x, y, (8, 9, 11))
            elif in_round_rect(x, y - 1, rx0, ry0, rx1, ry1, rr):
                cv.put(x, y, (118, 124, 138))          # Lichtkante unter der Vertiefung

    sx0, sy0, sx1, sy1, sr = SCREEN
    cx, cy = (sx0 + sx1) / 2.0, (sy0 + sy1) / 2.0
    for y in range(sy0, sy1 + 1):
        for x in range(sx0, sx1 + 1):
            if not in_round_rect(x, y, sx0, sy0, sx1, sy1, sr):
                continue
            # Röhre: Mitte leicht heller, Ränder dunkler (Vignette)
            d = (((x - cx) / (sx1 - sx0)) ** 2 + ((y - cy) / (sy1 - sy0)) ** 2) ** 0.5
            col = lerp((9, 34, 18), (2, 10, 5), min(1.0, d * 1.7))
            cv.put(x, y, col)

    if not detail:
        return
    # gepunktetes Raster
    for gx in range(sx0 + 5, sx1, 7):
        for y in range(sy0 + 2, sy1 - 1, 2):
            if in_round_rect(gx, y, sx0, sy0, sx1, sy1, sr):
                cv.put(gx, y, (20, 70, 36))
    for gy in range(sy0 + 6, sy1, 7):
        for x in range(sx0 + 2, sx1 - 1, 2):
            if in_round_rect(x, gy, sx0, sy0, sx1, sy1, sr):
                cv.put(x, gy, (20, 70, 36))


def chart_cells() -> List[Tuple[int, int]]:
    cells: List[Tuple[int, int]] = []
    for (ax, ay), (bx, by) in zip(CHART, CHART[1:]):
        for c in line_cells(ax, ay, bx, by):
            if not cells or cells[-1] != c:
                cells.append(c)
    return cells


def draw_chart(cv: Canvas, detail: bool = True) -> None:
    sx0, sy0, sx1, sy1, sr = SCREEN
    cells = chart_cells()
    # Fläche unter der Linie (zum Boden hin ausblendend)
    top_of: Dict[int, int] = {}
    for x, y in cells:
        top_of[x] = min(top_of.get(x, 99), y)
    for x, ytop in top_of.items():
        for y in range(ytop + 2, sy1 + 1):
            if in_round_rect(x, y, sx0, sy0, sx1, sy1, sr):
                t = (y - ytop) / float(max(1, sy1 - ytop))
                cv.put(x, y, (30, 190, 90), 0.30 * (1.0 - t) + 0.05)

    # Pinsel 2x2 + Leuchten
    brush = set()
    for x, y in cells:
        for ox in (0, 1):
            for oy in (0, 1):
                brush.add((x + ox, y + oy))
    # Pfeilspitze nach rechts oben
    ex, ey = CHART[-1]
    for i in range(0, 6):
        brush.add((ex - 4 + i, ey - 1))
        brush.add((ex - 4 + i, ey))
        brush.add((ex + 1, ey - 1 + i))
        brush.add((ex + 2, ey - 1 + i))
    brush = {c for c in brush if in_round_rect(c[0], c[1], sx0, sy0, sx1, sy1, sr)}
    glow = set()
    for x, y in brush:
        for ox, oy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            n = (x + ox, y + oy)
            if n not in brush and in_round_rect(n[0], n[1], sx0, sy0, sx1, sy1, sr):
                glow.add(n)
    for x, y in glow:
        cv.put(x, y, PHOSPHOR_GLOW, 0.85)
    for x, y in brush:
        cv.put(x, y, PHOSPHOR)
    if detail:
        # heller Kern auf der Linie (heißer Phosphor)
        for x, y in cells:
            cv.put(x, y, (140, 255, 175))


def draw_text(cv: Canvas, text: str, x: int, y: int, color: Color, glow: Optional[Color] = None) -> int:
    cells = []
    for ch in text:
        glyph = FONT[ch]
        for gy, row in enumerate(glyph):
            for gx, bit in enumerate(row):
                if bit == "#":
                    cells.append((x + gx, y + gy))
        x += len(glyph[0]) + 1
    if glow is not None:
        lit = set(cells)
        for cx, cy in cells:
            for ox, oy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                if (cx + ox, cy + oy) not in lit:
                    cv.put(cx + ox, cy + oy, glow, 0.45)
    for cx, cy in cells:
        cv.put(cx, cy, color)
    return x


def draw_screen_overlay(cv: Canvas) -> None:
    sx0, sy0, sx1, sy1, sr = SCREEN
    # Beschriftung + Cursor
    end = draw_text(cv, "XAU", 13, 13, (255, 200, 70), glow=(140, 90, 10))
    cv.rect(end, 13, end + 1, 17, PHOSPHOR)
    # Scanlines
    for y in range(sy0, sy1 + 1):
        if (y - sy0) % 2 == 1:
            for x in range(sx0, sx1 + 1):
                if in_round_rect(x, y, sx0, sy0, sx1, sy1, sr):
                    cv.tint(x, y, 0.78)
    # Glas-Reflex (diagonal, oben links)
    for y in range(sy0, sy1 + 1):
        for x in range(sx0, sx1 + 1):
            k = (x - sx0) + (y - sy0)
            if in_round_rect(x, y, sx0, sy0, sx1, sy1, sr) and 22 <= k <= 29:
                cv.put(x, y, (190, 255, 210), 0.035)


def bar_rows() -> List[Tuple[int, int, int, str]]:
    """Goldbarren: (y, x_links, x_rechts, Fläche) von oben nach unten."""
    rows = []
    top_y = 40
    for r in range(4):                 # Oberseite (nach hinten schmaler)
        rows.append((top_y + r, 35 - r, 48 + r, "top"))
    for r in range(8):                 # Vorderseite (nach unten breiter)
        widen = r // 2
        rows.append((top_y + 4 + r, 31 - widen, 52 + widen, "front"))
    return rows


def draw_gold_bar(cv: Canvas, detail: bool = True) -> None:
    rows = bar_rows()
    ys = [r[0] for r in rows]
    y_top, y_bot = min(ys), max(ys)
    span = {y: (l, r) for y, l, r, _ in rows}
    # Schatten auf dem Gehäuse
    sl, sr_ = span[y_bot]
    for x in range(sl + 1, sr_ + 3):
        cv.put(x, y_bot + 1, (0, 0, 0), 0.55)
        cv.put(x, y_bot + 2, (0, 0, 0), 0.25)
    for y in range(y_top, y_bot + 1):
        l, r = span[y]
        cv.put(r + 1, y, (0, 0, 0), 0.30)

    for y, l, r, face in rows:
        for x in range(l, r + 1):
            # Umriss
            above = span.get(y - 1)
            below = span.get(y + 1)
            outline = (x == l or x == r or y == y_top or y == y_bot
                       or above is None or x < above[0] or x > above[1]
                       or below is None or x < below[0] or x > below[1])
            if outline:
                cv.put(x, y, (72, 42, 4))
                continue
            if face == "top":
                t = (y - y_top) / 3.0
                col = lerp((255, 236, 150), (250, 214, 92), t)
                # Glanzstreifen schräg über die Oberseite
                k = (x - 35) + (y - y_top)
                if 2 <= k <= 3 or k == 6:
                    col = lerp(col, (255, 252, 230), 0.8)
            else:
                t = (y - (y_top + 4)) / 7.0
                col = lerp((246, 186, 46), (196, 128, 16), t)
                if y == y_top + 4:
                    col = (255, 226, 120)                       # Lichtkante oben
                elif x <= l + 1:
                    col = lerp(col, (255, 220, 120), 0.45)      # linke Kante heller
                elif x >= r - 1:
                    col = lerp(col, (120, 72, 6), 0.5)          # rechte Kante dunkler
            cv.put(x, y, col)

    if not detail:
        return
    # Prägung "AU" auf der Vorderseite (vertieft: dunkel + helle Unterkante)
    l, r = span[y_top + 6]
    width = 7
    tx = (l + r + 1) // 2 - width // 2
    ty = y_top + 5
    lit = []
    for i, ch in enumerate("AU"):
        for gy, row in enumerate(FONT[ch]):
            for gx, bit in enumerate(row):
                if bit == "#":
                    lit.append((tx + i * 4 + gx, ty + gy))
    lit_set = set(lit)
    for x, y in lit:
        if (x, y + 1) not in lit_set:
            cv.put(x, y + 1, (255, 222, 120), 0.9)
    for x, y in lit:
        cv.put(x, y, (150, 92, 8))

    # Funkeln (4-Zacken-Stern) an der Ecke links oben
    sx, sy = 34, 39
    for ox, oy, a in ((0, 0, 1.0), (1, 0, 0.8), (-1, 0, 0.8), (0, 1, 0.8), (0, -1, 0.8),
                      (2, 0, 0.45), (-2, 0, 0.45), (0, 2, 0.45), (0, -2, 0.45)):
        cv.put(sx + ox, sy + oy, (255, 255, 240), a)


def draw_chin(cv: Canvas, detail: bool = True) -> None:
    # Betriebs-LED + Lüftungsschlitze
    cv.rect(11, 51, 12, 52, (60, 255, 120))
    for x, y in ((10, 51), (10, 52), (13, 51), (13, 52), (11, 50), (12, 50), (11, 53), (12, 53)):
        cv.put(x, y, (60, 255, 120), 0.30)
    cv.put(11, 51, (210, 255, 225))
    if not detail:
        return
    for y in (50, 52, 54):
        for x in range(16, 26):
            cv.put(x, y, (18, 19, 23))
            cv.put(x, y + 1, (88, 93, 106), 0.55)


def render_design(detail: bool = True) -> Canvas:
    """Motiv auf dem 64er-Raster. detail=False lässt Feinheiten (Schrift, Raster,
    Scanlines, Prägung) weg - für 16/32 px, wo sie nur Matsch ergeben würden."""
    cv = Canvas(GRID)
    draw_body(cv)
    draw_screen(cv, detail)
    draw_chart(cv, detail)
    if detail:
        draw_screen_overlay(cv)
    draw_chin(cv, detail)
    draw_gold_bar(cv, detail)
    return cv


# =============================================================================
#  Skalieren + PNG schreiben
# =============================================================================
def _to_rgba(p: Sequence[float]) -> RGBA:
    a = int(round(max(0.0, min(255.0, p[3]))))
    if a == 0:
        return (0, 0, 0, 0)
    return (int(round(max(0.0, min(255.0, p[0])))), int(round(max(0.0, min(255.0, p[1])))),
            int(round(max(0.0, min(255.0, p[2])))), a)


def scaled_rows(cv: Canvas, size: int) -> List[bytes]:
    """Zeilen (RGBA-Bytes) in der Zielgröße."""
    n = cv.size
    if size >= n and size % n == 0:
        f = size // n
        out = []
        for row in cv.px:
            line = b"".join(bytes(_to_rgba(p)) * f for p in row)
            out.extend([line] * f)
        return out
    if size < n and n % size == 0:
        f = n // size
        out = []
        for by in range(size):
            line = bytearray()
            for bx in range(size):
                acc = [0.0, 0.0, 0.0, 0.0]
                for y in range(by * f, by * f + f):
                    for x in range(bx * f, bx * f + f):
                        p = cv.px[y][x]
                        a = p[3] / 255.0
                        acc[0] += p[0] * a
                        acc[1] += p[1] * a
                        acc[2] += p[2] * a
                        acc[3] += a
                cnt = float(f * f)
                a = acc[3] / cnt
                if a <= 0:
                    line += bytes((0, 0, 0, 0))
                else:
                    line += bytes(_to_rgba((acc[0] / acc[3], acc[1] / acc[3], acc[2] / acc[3], a * 255.0)))
            out.append(bytes(line))
        return out
    out = []
    for y in range(size):
        src = cv.px[y * n // size]
        out.append(b"".join(bytes(_to_rgba(src[x * n // size])) for x in range(size)))
    return out


def _chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def encode_png(rows: Iterable[bytes], width: int, height: int) -> bytes:
    raw = b"".join(b"\x00" + row for row in rows)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)   # 8 Bit, RGBA
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, 9))
            + _chunk(b"IEND", b""))


def _design_for(size: int, cache: Optional[Dict[bool, Canvas]] = None) -> Canvas:
    detail = size >= GRID
    if cache is None:
        return render_design(detail)
    if detail not in cache:
        cache[detail] = render_design(detail)
    return cache[detail]


def png_bytes(size: int, cache: Optional[Dict[bool, Canvas]] = None) -> bytes:
    return encode_png(scaled_rows(_design_for(size, cache), size), size, size)


def _write_file(path: str, data: bytes) -> None:
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)


def write_icon(path: str, size: int = 1024, cache: Optional[Dict[bool, Canvas]] = None) -> None:
    _write_file(path, png_bytes(size, cache))


def write_icns(path: str) -> None:
    """Apple-Symboldatei (.icns) direkt schreiben - gleiche Bilder wie das Iconset."""
    cache: Dict[bool, Canvas] = {}
    pngs: Dict[int, bytes] = {}
    body = b""
    for tag, size in ICNS_TYPES:
        if size not in pngs:
            pngs[size] = png_bytes(size, cache)
        body += tag + struct.pack(">I", len(pngs[size]) + 8) + pngs[size]
    _write_file(path, b"icns" + struct.pack(">I", len(body) + 8) + body)


def write_iconset(folder: str) -> List[str]:
    cache: Dict[bool, Canvas] = {}
    written = []
    for name, size in ICONSET_SIZES:
        path = os.path.join(folder, name)
        write_icon(path, size, cache)
        written.append(path)
    return written


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    usage = ("Aufruf:  python make_icon.py ZIEL.png [GRÖSSE]\n"
             "         python make_icon.py --iconset ORDNER.iconset\n"
             "         python make_icon.py --icns ZIEL.icns")
    if not args or args[0] in ("-h", "--help"):
        print(usage)
        return 0 if args else 2
    if args[0] == "--iconset":
        if len(args) != 2:
            print(usage)
            return 2
        files = write_iconset(args[1])
        print(f"{len(files)} Symbol-Größen geschrieben: {args[1]}")
        return 0
    if args[0] == "--icns":
        if len(args) != 2:
            print(usage)
            return 2
        write_icns(args[1])
        print(f"Symboldatei geschrieben: {args[1]}")
        return 0
    out = args[0]
    size = 1024
    if len(args) > 1:
        try:
            size = int(args[1])
        except ValueError:
            print(f"Ungültige Größe: {args[1]}")
            return 2
        if not 16 <= size <= 2048:
            print("Größe muss zwischen 16 und 2048 liegen.")
            return 2
    write_icon(out, size)
    print(f"Symbol geschrieben: {out} ({size}x{size})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
