"""Draw the title block's contour band, static/img/contours.svg: a hillside with a fresh landslide scar.

The page uses the SVG as a CSS mask (.titleblock::before in static/css/dashboard.css), so only its shape matters:
black strokes and no fade (the fade toward the brand is a CSS gradient). The height field repeats every W px in x,
so the tile repeats across any screen width without a seam.

How it is drawn: marching squares over a synthetic height field, the segments joined into polylines, simplified
(Ramer-Douglas-Peucker) and smoothed (Chaikin). The fresh scar also gets the geomorphological map symbol for a
landslide: the scarp line along its rim, with hachures pointing into the scar.

usage (from dashboard/):  python tools/make_contours.py [out.svg]
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

W, H = 1600, 220  # tile, px. The title block shows the top 70 px (about 190 px on a phone).
STEP = 8  # grid spacing, px
INTERVAL = 4.0  # contour interval, height units
INDEX_EVERY = 5  # every 5th line is an index contour (thicker), as on survey maps
TAU = 2 * math.pi
DEFAULT_OUT = Path(__file__).resolve().parent.parent / "static" / "img" / "contours.svg"

# depth, (cx, cy, rx, ry_up, ry_down), wall steepness. The first is the fresh slide just right of the page tabs:
# its floor sits about 33 px of slope lower than the ground around it, so the contours step up its side walls and
# crowd along the crown. The second is an older, smaller scar further along.
SCARS = [
    (14.0, (640.0, 36.0, 62.0, 26.0, 95.0), 0.12),
    (6.0, (1330.0, 44.0, 40.0, 18.0, 70.0), 0.16),
]


def wrap(dx: float) -> float:
    """Horizontal distance on the repeating tile."""
    return (dx + W / 2) % W - W / 2


def scar(x, y, cx, cy, rx, ry_up, ry_down, edge):
    """A slide scar: ~1 on its floor, ~0 outside, with steep walls (edge sets how steep). It is shorter above its
    centre than below, so the crown is a tight arc and the floor runs out downslope, open like a horseshoe."""
    r = math.hypot(wrap(x - cx) / rx, (y - cy) / (ry_up if y < cy else ry_down))
    return 1 / (1 + math.exp((r - 1) / edge))


def height(x: float, y: float) -> float:
    h = (H - y) * 0.42  # the slope rises toward the top edge
    # Spurs and gullies; whole numbers of waves per tile, so the field repeats exactly.
    h += 4.6 * math.sin(TAU * 3 * x / W + 0.6) + 2.4 * math.sin(TAU * 7 * x / W + y / 90.0) + 1.4 * math.sin(TAU * 19 * x / W - y / 41.0)
    for depth, geometry, edge in SCARS:
        h -= depth * scar(x, y, *geometry, edge)
    return h


def lerp(p, q, vp, vq, level):
    t = (level - vp) / (vq - vp)
    return (p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1]))


def segments(grid, level):
    """Marching squares: the pieces of one contour line, cell by cell."""
    out = []
    for j in range(len(grid) - 1):
        for i in range(len(grid[0]) - 1):
            x0, y0, x1, y1 = i * STEP, j * STEP, (i + 1) * STEP, (j + 1) * STEP
            a, b, c, d = grid[j][i], grid[j][i + 1], grid[j + 1][i + 1], grid[j + 1][i]  # tl, tr, br, bl
            idx = (a >= level) << 3 | (b >= level) << 2 | (c >= level) << 1 | (d >= level)
            if idx in (0, 15):
                continue
            top = lambda: lerp((x0, y0), (x1, y0), a, b, level)
            right = lambda: lerp((x1, y0), (x1, y1), b, c, level)
            bottom = lambda: lerp((x0, y1), (x1, y1), d, c, level)
            left = lambda: lerp((x0, y0), (x0, y1), a, d, level)
            centre_high = (a + b + c + d) / 4 >= level  # resolves the two saddle cases
            table = {
                1: [(left, bottom)], 2: [(bottom, right)], 3: [(left, right)], 4: [(top, right)],
                5: [(left, top), (bottom, right)] if not centre_high else [(left, bottom), (top, right)],
                6: [(top, bottom)], 7: [(left, top)], 8: [(left, top)], 9: [(top, bottom)],
                10: [(top, right), (left, bottom)] if not centre_high else [(left, top), (bottom, right)],
                11: [(top, right)], 12: [(left, right)], 13: [(bottom, right)], 14: [(left, bottom)],
            }
            for p, q in table[idx]:
                out.append((p(), q()))
    return out


def join(segs):
    """Chain the cell segments into polylines."""
    key = lambda p: (round(p[0], 3), round(p[1], 3))
    ends = {}
    for n, (p, q) in enumerate(segs):
        ends.setdefault(key(p), []).append(n)
        ends.setdefault(key(q), []).append(n)
    used = [False] * len(segs)
    lines = []
    for n in range(len(segs)):
        if used[n]:
            continue
        used[n] = True
        line = [segs[n][0], segs[n][1]]
        for forward in (True, False):
            while True:
                tip = line[-1] if forward else line[0]
                nxt = next((m for m in ends.get(key(tip), []) if not used[m]), None)
                if nxt is None:
                    break
                used[nxt] = True
                p, q = segs[nxt]
                other = q if key(p) == key(tip) else p
                if forward:
                    line.append(other)
                else:
                    line.insert(0, other)
        lines.append(line)
    return lines


def simplify(pts, eps=0.7):
    """Ramer-Douglas-Peucker. Endpoints are kept, so lines still meet at the tile edges."""
    if len(pts) < 3:
        return pts
    (x0, y0), (x1, y1) = pts[0], pts[-1]
    dx, dy = x1 - x0, y1 - y0
    norm = math.hypot(dx, dy)
    far, idx = 0.0, 0
    for k in range(1, len(pts) - 1):
        px, py = pts[k]
        dist = abs(dy * px - dx * py + x1 * y0 - y1 * x0) / norm if norm > 1e-9 else math.dist(pts[k], pts[0])
        if dist > far:
            far, idx = dist, k
    if far <= eps:
        return [pts[0], pts[-1]]
    return simplify(pts[: idx + 1], eps)[:-1] + simplify(pts[idx:], eps)


def chaikin(pts, rounds=1):
    """Corner cutting; open lines keep their endpoints (the tile seams)."""
    closed = math.dist(pts[0], pts[-1]) < 1e-6
    for _ in range(rounds):
        out = [] if closed else [pts[0]]
        for p, q in zip(pts, pts[1:]):
            out += [(0.75 * p[0] + 0.25 * q[0], 0.75 * p[1] + 0.25 * q[1]), (0.25 * p[0] + 0.75 * q[0], 0.25 * p[1] + 0.75 * q[1])]
        out.append(out[0] if closed else pts[-1])
        pts = out
    return pts


def scarp(cx, cy, rx, ry_up, ry_down, t0=-0.42, t1=math.pi + 0.42, tick=5.0, every=6.5):
    """The map symbol for a landslide: the scarp along the scar's rim, from one flank over the crown to the other,
    with hachures pointing into the scar."""
    pts = []
    for k in range(241):
        t = t0 + (t1 - t0) * k / 240
        s = math.sin(t)
        pts.append((cx + rx * math.cos(t), cy - (ry_up if s > 0 else ry_down) * s))
    ticks = []
    run = every / 2
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        seg = math.dist((x0, y0), (x1, y1))
        run += seg
        if run < every:
            continue
        run = 0.0
        nx, ny = -(y1 - y0) / seg, (x1 - x0) / seg  # a normal to the rim
        if (cx - x1) * nx + (cy - y1) * ny < 0:  # make it point into the scar
            nx, ny = -nx, -ny
        ticks.append(f"M{x1:.1f} {y1:.1f}l{nx * tick:.1f} {ny * tick:.1f}")
    rim = "M" + "L".join(f"{x:.1f} {y:.1f}" for x, y in simplify(pts, 0.25))
    return f'<path stroke-width="1.8" d="{rim}"/><path stroke-width="1.1" d="{"".join(ticks)}"/>'


def main(out: Path) -> None:
    nx, ny = W // STEP + 1, H // STEP + 1
    grid = [[height(i * STEP, j * STEP) for i in range(nx)] for j in range(ny)]
    # The hillside has to fall all the way down every column: a rise would be a pit, drawn as a closed contour.
    rise = max(grid[j + 1][i] - grid[j][i] for j in range(ny - 1) for i in range(nx))
    if rise >= 0:
        sys.exit(f"the height field has a pit (it rises {rise:.2f} going downslope); make the scars shallower")
    lo = min(min(row) for row in grid)
    hi = max(max(row) for row in grid)

    paths = []
    level = math.ceil(lo / INTERVAL) * INTERVAL
    while level < hi:
        width = 1.6 if round(level / INTERVAL) % INDEX_EVERY == 0 else 0.9
        for line in join(segments(grid, level)):
            # Short scraps are noise, unless they reach a tile edge: then they carry a line across the seam.
            if len(line) < 4 and not any(x <= 0.05 or x >= W - 0.05 for x, _ in line):
                continue
            d = "M" + "L".join(f"{x:.1f} {y:.1f}" for x, y in chaikin(simplify(line)))
            paths.append(f'<path stroke-width="{width}" d="{d}"/>')
        level += INTERVAL

    symbols = scarp(*SCARS[0][1])  # only the fresh slide gets the symbol
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}">'
        '<g fill="none" stroke="#000" stroke-linecap="round" stroke-linejoin="round">' + "".join(paths) + symbols + "</g></svg>\n"
    )
    with open(out, "w", encoding="utf-8", newline="\n") as f:  # the same bytes on Windows and on the Pi
        f.write(svg)
    print(f"{out}: {len(paths)} contour lines, {len(svg) / 1024:.1f} KB")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT)
