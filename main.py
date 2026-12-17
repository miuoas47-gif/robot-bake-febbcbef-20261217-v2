#!/usr/bin/env python3
"""One Image: a tiny earnest kitchen robot, dusted in flour, proudly
hoisting a hilariously lopsided sourdough loaf overhead like a trophy.

Pure standard library: the scene is painted into a supersampled RGB
buffer with span-fill primitives, downsampled 2x for anti-aliased
edges, and encoded as a PNG by hand (zlib + struct, filter 0 rows).
Deterministic: fixed-seed speckle placement, fixed zlib level, so
reruns are byte-identical.
"""

import math
import os
import struct
import zlib

SIZE = 960          # final image is SIZE x SIZE
SS = 2              # supersampling factor
W = SIZE * SS
H = SIZE * SS


# ---------------------------------------------------------------- canvas

class Canvas:
    def __init__(self):
        self.buf = bytearray(W * H * 3)

    def _blend_span(self, y, x0, x1, color, alpha):
        if y < 0 or y >= H:
            return
        x0 = max(0, x0)
        x1 = min(W - 1, x1)
        if x1 < x0:
            return
        r, g, b = color
        base = (y * W + x0) * 3
        n = x1 - x0 + 1
        if alpha >= 1.0:
            self.buf[base:base + n * 3] = bytes((r, g, b)) * n
        else:
            inv = 1.0 - alpha
            buf = self.buf
            for i in range(base, base + n * 3, 3):
                buf[i] = int(buf[i] * inv + r * alpha)
                buf[i + 1] = int(buf[i + 1] * inv + g * alpha)
                buf[i + 2] = int(buf[i + 2] * inv + b * alpha)

    def rect(self, x0, y0, x1, y1, color, alpha=1.0):
        for y in range(int(y0 * SS), int(y1 * SS) + 1):
            self._blend_span(y, int(x0 * SS), int(x1 * SS), color, alpha)

    def ellipse(self, cx, cy, rx, ry, color, alpha=1.0):
        cx, cy, rx, ry = cx * SS, cy * SS, rx * SS, ry * SS
        for y in range(int(cy - ry), int(cy + ry) + 1):
            t = (y - cy) / ry
            if abs(t) > 1.0:
                continue
            dx = rx * math.sqrt(1.0 - t * t)
            self._blend_span(y, int(cx - dx), int(cx + dx), color, alpha)

    def circle(self, cx, cy, r, color, alpha=1.0):
        self.ellipse(cx, cy, r, r, color, alpha)

    def rounded_rect(self, x0, y0, x1, y1, rad, color, alpha=1.0):
        self.rect(x0 + rad, y0, x1 - rad, y1, color, alpha)
        self.rect(x0, y0 + rad, x1, y1 - rad, color, alpha)
        for cx, cy in ((x0 + rad, y0 + rad), (x1 - rad, y0 + rad),
                       (x0 + rad, y1 - rad), (x1 - rad, y1 - rad)):
            self.circle(cx, cy, rad, color, alpha)

    def polygon(self, points, color, alpha=1.0):
        pts = [(x * SS, y * SS) for x, y in points]
        ys = [p[1] for p in pts]
        for y in range(int(min(ys)), int(max(ys)) + 1):
            nodes = []
            for i in range(len(pts)):
                x_a, y_a = pts[i]
                x_b, y_b = pts[(i + 1) % len(pts)]
                if (y_a <= y < y_b) or (y_b <= y < y_a):
                    nodes.append(x_a + (y - y_a) / (y_b - y_a) * (x_b - x_a))
            nodes.sort()
            for i in range(0, len(nodes) - 1, 2):
                self._blend_span(y, int(nodes[i]), int(nodes[i + 1]),
                                 color, alpha)

    def capsule(self, x0, y0, x1, y1, rad, color, alpha=1.0):
        """Thick line segment with round caps (distance test in bbox)."""
        lo_x, hi_x = min(x0, x1) - rad, max(x0, x1) + rad
        lo_y, hi_y = min(y0, y1) - rad, max(y0, y1) + rad
        dx, dy = x1 - x0, y1 - y0
        length2 = dx * dx + dy * dy or 1.0
        for py in range(int(lo_y * SS), int(hi_y * SS) + 1):
            fy = py / SS
            run_start = None
            for px in range(int(lo_x * SS), int(hi_x * SS) + 1):
                fx = px / SS
                t = max(0.0, min(1.0, ((fx - x0) * dx + (fy - y0) * dy)
                                 / length2))
                ex, ey = fx - (x0 + t * dx), fy - (y0 + t * dy)
                inside = ex * ex + ey * ey <= rad * rad
                if inside and run_start is None:
                    run_start = px
                elif not inside and run_start is not None:
                    self._blend_span(py, run_start, px - 1, color, alpha)
                    run_start = None
            if run_start is not None:
                self._blend_span(py, run_start, int(hi_x * SS), color, alpha)

    def arc(self, cx, cy, rx, ry, width, start_deg, end_deg, color,
            alpha=1.0):
        """Elliptical arc stroke; angles in degrees, 0 = +x, 90 = +y."""
        lo_x, hi_x = cx - rx - width, cx + rx + width
        lo_y, hi_y = cy - ry - width, cy + ry + width
        for py in range(int(lo_y * SS), int(hi_y * SS) + 1):
            fy = py / SS
            run_start = None
            for px in range(int(lo_x * SS), int(hi_x * SS) + 1):
                fx = px / SS
                nx, ny = (fx - cx) / rx, (fy - cy) / ry
                dist = abs(math.hypot(nx, ny) - 1.0) * min(rx, ry)
                ang = math.degrees(math.atan2(ny, nx)) % 360.0
                if start_deg <= end_deg:
                    in_ang = start_deg <= ang <= end_deg
                else:
                    in_ang = ang >= start_deg or ang <= end_deg
                inside = dist <= width / 2.0 and in_ang
                if inside and run_start is None:
                    run_start = px
                elif not inside and run_start is not None:
                    self._blend_span(py, run_start, px - 1, color, alpha)
                    run_start = None
            if run_start is not None:
                self._blend_span(py, run_start, int(hi_x * SS), color, alpha)

    def vertical_gradient(self, top, bottom):
        for y in range(H):
            t = y / (H - 1)
            color = tuple(int(top[i] + (bottom[i] - top[i]) * t)
                          for i in range(3))
            self._blend_span(y, 0, W - 1, color, 1.0)


# ---------------------------------------------------------------- palette

CREAM_TOP = (255, 238, 205)
CREAM_BOT = (255, 205, 150)
ARCH = (255, 248, 226)
ARCH_EDGE = (240, 178, 110)
WOOD = (176, 116, 66)
WOOD_DARK = (140, 86, 46)
INK = (43, 52, 69)          # soft navy outline / face screen
SHELL = (246, 249, 248)     # robot enamel
SHELL_SHADE = (205, 220, 222)
TEAL = (45, 168, 160)
TEAL_DARK = (30, 128, 124)
CORAL = (244, 96, 84)
CHEEK = (255, 150, 140)
CRUST = (214, 138, 62)
CRUST_DARK = (176, 102, 40)
CRUST_LIGHT = (240, 178, 96)
CRUMB = (252, 231, 188)
FLOUR = (255, 255, 252)
WHITE = (255, 255, 255)


def blob_points(cx, cy, rx, ry, wobble):
    """Closed lopsided-blob outline: radius modulated per angle.

    wobble is a list of (harmonic, amplitude, phase) terms; a first
    harmonic shifts bulk to one side, which is what makes the loaf
    sag comically to the right.
    """
    points = []
    for i in range(72):
        theta = 2.0 * math.pi * i / 72
        scale = 1.0
        for harmonic, amp, phase in wobble:
            scale += amp * math.cos(harmonic * theta + phase)
        points.append((cx + rx * scale * math.cos(theta),
                       cy + ry * scale * math.sin(theta)))
    return points


class Speckles:
    """Deterministic LCG so flour dust lands identically every run."""

    def __init__(self, seed):
        self.state = seed

    def next(self):
        self.state = (1103515245 * self.state + 12345) % (2 ** 31)
        return self.state / 2 ** 31

    def scatter(self, canvas, cx, cy, rx, ry, count, r_lo, r_hi, alpha):
        for _ in range(count):
            ang = 2.0 * math.pi * self.next()
            dist = math.sqrt(self.next())
            x = cx + rx * dist * math.cos(ang)
            y = cy + ry * dist * math.sin(ang)
            r = r_lo + (r_hi - r_lo) * self.next()
            canvas.circle(x, y, r, FLOUR, alpha)


# ---------------------------------------------------------------- scene

def paint():
    c = Canvas()
    dust = Speckles(20261217)

    # --- kitchen backdrop ---------------------------------------------
    c.vertical_gradient(CREAM_TOP, CREAM_BOT)
    # big arched window glow behind the hero
    c.rounded_rect(150, 60, 810, 900, 300, ARCH_EDGE)
    c.rounded_rect(172, 82, 788, 900, 282, ARCH)
    # hanging kitchen utensils at the edges: ladle left, pan right
    c.capsule(92, 250, 92, 372, 8, WOOD_DARK)
    c.ellipse(92, 404, 34, 40, TEAL_DARK)
    c.ellipse(92, 398, 24, 30, TEAL)
    c.capsule(868, 250, 868, 330, 9, INK)
    c.circle(868, 386, 52, INK)
    c.circle(868, 386, 42, (96, 108, 122))
    c.circle(868, 386, 30, (70, 80, 96))
    # string of warm bulbs across the top corners
    for i, x in enumerate(range(40, 960, 92)):
        sag = 26 * math.sin(math.pi * (x % 460) / 460)
        c.circle(x, 34 + sag, 11, (255, 196, 92))
        c.circle(x - 3, 30 + sag, 4, (255, 240, 200))
    # counter the robot stands behind
    c.rect(0, 852, 960, 960, WOOD)
    c.rect(0, 852, 960, 872, WOOD_DARK)
    for x in range(60, 960, 150):
        c.rect(x, 884, x + 6, 960, WOOD_DARK, 0.45)

    # --- arms (behind loaf and body, raised in triumph) ---------------
    # left arm: shoulder -> elbow out -> hand under loaf
    c.capsule(352, 726, 238, 560, 34, INK)
    c.capsule(238, 560, 262, 372, 34, INK)
    c.capsule(352, 726, 238, 560, 25, TEAL)
    c.capsule(238, 560, 262, 372, 25, TEAL)
    # right arm mirrors, reaching a little higher for the droopy side
    c.capsule(608, 726, 726, 548, 34, INK)
    c.capsule(726, 548, 700, 392, 34, INK)
    c.capsule(608, 726, 726, 548, 25, TEAL)
    c.capsule(726, 548, 700, 392, 25, TEAL)
    # elbow joints
    for ex, ey in ((238, 560), (726, 548)):
        c.circle(ex, ey, 30, INK)
        c.circle(ex, ey, 22, SHELL)
        c.circle(ex, ey, 9, TEAL_DARK)

    # --- body with apron ----------------------------------------------
    c.polygon([(352, 690), (608, 690), (662, 880), (298, 880)], INK)
    c.polygon([(364, 700), (596, 700), (646, 872), (314, 872)], TEAL)
    c.polygon([(412, 712), (548, 712), (578, 872), (382, 872)], WHITE)
    c.rect(412, 712, 548, 736, (238, 238, 232))          # apron bib top
    c.rounded_rect(444, 800, 516, 852, 12, (240, 240, 234))  # pocket
    c.circle(480, 770, 19, CORAL)                        # apron heart
    c.circle(465, 758, 13, CORAL)
    c.circle(495, 758, 13, CORAL)
    c.polygon([(462, 772), (498, 772), (480, 796)], CORAL)

    # --- head ----------------------------------------------------------
    # ear dials
    for ex in (262, 698):
        c.circle(ex, 548, 46, INK)
        c.circle(ex, 548, 37, TEAL)
        c.circle(ex, 548, 16, CORAL)
        c.circle(ex - 5, 542, 5, WHITE, 0.8)
    # shell
    c.ellipse(480, 528, 216, 186, INK)
    c.ellipse(480, 528, 204, 174, SHELL)
    c.ellipse(480, 576, 190, 126, SHELL_SHADE, 0.55)    # lower shading
    c.ellipse(480, 500, 196, 150, SHELL)
    # face screen
    c.rounded_rect(330, 428, 630, 640, 92, INK)
    c.ellipse(420, 472, 120, 34, (88, 104, 130), 0.5)    # glass sheen
    # eyes: big, looking up at the loaf in proud disbelief
    for ex in (416, 544):
        c.ellipse(ex, 516, 44, 54, WHITE)
        c.ellipse(ex, 494, 25, 32, INK)                  # pupil high = up
        c.circle(ex - 9, 482, 10, WHITE)
        c.circle(ex + 11, 508, 5, WHITE, 0.9)
    # raised brows
    c.arc(416, 486, 46, 40, 11, 205, 335, WHITE)
    c.arc(544, 486, 46, 40, 11, 205, 335, WHITE)
    # cheeks + open delighted smile
    c.ellipse(368, 580, 30, 18, CHEEK, 0.85)
    c.ellipse(592, 580, 30, 18, CHEEK, 0.85)
    # open delighted mouth: dark oval, tongue low inside, smile creases
    c.ellipse(480, 592, 34, 27, (24, 30, 44))
    c.ellipse(480, 606, 22, 12, CORAL)
    c.arc(480, 578, 52, 42, 9, 25, 80, WHITE)
    c.arc(480, 578, 52, 42, 9, 100, 155, WHITE)
    # neck ring
    c.rounded_rect(442, 686, 518, 716, 12, TEAL_DARK)

    # antenna escaping sideways, ball bobbing clear of hand and loaf
    c.capsule(652, 472, 764, 424, 7, INK)
    c.circle(778, 418, 22, INK)
    c.circle(778, 418, 16, CORAL)
    c.circle(771, 411, 6, WHITE, 0.9)

    # --- the lopsided loaf, hoisted overhead --------------------------
    # Strong first-harmonic wobble: a proud high dome on the left that
    # sags into a droopy, narrower cheek on the right. Bottom flattened
    # (it sat on a tray) by squashing the lower half of the outline.
    loaf = []
    for i in range(72):
        theta = 2.0 * math.pi * i / 72
        scale = (1.0 + 0.13 * math.cos(theta + 0.9)
                 + 0.08 * math.cos(2 * theta + 2.2)
                 + 0.05 * math.cos(3 * theta + 4.0))
        x = 480 + 292 * scale * math.cos(theta)
        y = 222 + 146 * scale * math.sin(theta)
        if y > 300:                       # flatten the base
            y = 300 + (y - 300) * 0.45
        loaf.append((x, y))
    c.polygon([(x, y + 14) for x, y in loaf], CRUST_DARK)   # underside
    c.polygon(loaf, CRUST)
    # extra proud bulge swelling up on the left, same crust colour
    c.ellipse(336, 150, 150, 92, CRUST)
    c.ellipse(336, 138, 128, 74, CRUST_LIGHT, 0.55)
    # golden crown highlight, shifted toward the proud high side
    crown = blob_points(438, 182, 218, 88,
                        [(1, 0.08, 0.5), (2, 0.06, 2.2)])
    c.polygon(crown, CRUST_LIGHT, 0.6)
    # droopy right cheek of the loaf, slightly darker and lower
    c.ellipse(692, 272, 92, 70, CRUST_DARK, 0.45)
    c.ellipse(706, 300, 62, 40, CRUST_DARK, 0.35)
    # toasted speckles baked into the crust
    toast = Speckles(777)
    for _ in range(130):
        ang = 2.0 * math.pi * toast.next()
        dist = math.sqrt(toast.next())
        x = 480 + 262 * dist * math.cos(ang)
        y = 216 + 118 * dist * math.sin(ang)
        c.circle(x, y, 2 + 4 * toast.next(), CRUST_DARK, 0.35)
    # score marks: three pale curved slashes opening across the crown
    for sx, sy in ((322, 196), (466, 158), (606, 190)):
        c.arc(sx, sy, 74, 34, 21, 195, 345, CRUMB)
        c.arc(sx, sy - 4, 74, 34, 9, 205, 335, WHITE, 0.7)
    # hands gripping the underside (drawn over crust)
    for hx, hy in ((262, 356), (700, 378)):
        c.circle(hx, hy, 40, INK)
        c.circle(hx, hy, 32, SHELL)
        for fx in (-18, 0, 18):                          # stubby fingers
            c.capsule(hx + fx, hy - 6, hx + fx * 1.25, hy - 40, 10, SHELL)
            c.circle(hx + fx * 1.25, hy - 40, 10, SHELL)

    # --- flour: the comedy evidence ------------------------------------
    dust.scatter(c, 480, 150, 250, 70, 90, 2, 7, 0.5)     # on the loaf
    dust.scatter(c, 400, 392, 150, 42, 70, 2, 8, 0.75)   # on the head top
    dust.scatter(c, 480, 790, 120, 70, 60, 2, 7, 0.65)   # on the apron
    dust.scatter(c, 262, 356, 55, 45, 26, 2, 6, 0.8)     # hands
    dust.scatter(c, 700, 378, 55, 45, 26, 2, 6, 0.8)
    dust.scatter(c, 480, 900, 430, 34, 80, 2, 8, 0.55)   # counter
    # one proud flour handprint smudge on the shell
    c.ellipse(316, 452, 26, 34, FLOUR, 0.8)
    for fx, fy in ((292, 414), (312, 404), (334, 410), (348, 428)):
        c.ellipse(fx, fy, 9, 16, FLOUR, 0.8)
    # drifting flour puffs in the air
    for px, py, pr in ((150, 300, 26), (820, 470, 32), (128, 620, 20),
                       (844, 180, 22), (196, 150, 16)):
        c.circle(px, py, pr, FLOUR, 0.5)
        c.circle(px + pr, py + 8, pr * 0.7, FLOUR, 0.45)
        c.circle(px - pr, py + 10, pr * 0.6, FLOUR, 0.4)

    # counter props resting on the surface: flour pile + rolling pin
    c.ellipse(150, 856, 86, 26, FLOUR)
    c.ellipse(150, 840, 46, 24, WHITE)
    c.capsule(742, 838, 884, 838, 19, (222, 178, 122))
    c.capsule(742, 830, 884, 830, 7, (238, 204, 156))
    c.capsule(708, 838, 742, 838, 10, WOOD_DARK)
    c.capsule(884, 838, 918, 838, 10, WOOD_DARK)

    return c


# ---------------------------------------------------------------- output

def downsample(canvas):
    """Average each SSxSS block into one output pixel (anti-aliasing)."""
    rows = []
    buf = canvas.buf
    for y in range(SIZE):
        row = bytearray(SIZE * 3)
        for x in range(SIZE):
            r = g = b = 0
            for dy in range(SS):
                base = ((y * SS + dy) * W + x * SS) * 3
                for dx in range(SS):
                    i = base + dx * 3
                    r += buf[i]
                    g += buf[i + 1]
                    b += buf[i + 2]
            n = SS * SS
            row[x * 3] = r // n
            row[x * 3 + 1] = g // n
            row[x * 3 + 2] = b // n
        rows.append(bytes(row))
    return rows


def png_bytes(rows):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    raw = b"".join(b"\x00" + row for row in rows)  # filter byte 0 per row
    ihdr = struct.pack(">IIBBBBB", SIZE, SIZE, 8, 2, 0, 0, 0)  # RGB8
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


def main():
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR") or "/output"
    os.makedirs(out_dir, exist_ok=True)
    data = png_bytes(downsample(paint()))
    path = os.path.join(out_dir, "entry.png")
    with open(path, "wb") as fh:
        fh.write(data)
    os.chmod(path, 0o644)


if __name__ == "__main__":
    main()
