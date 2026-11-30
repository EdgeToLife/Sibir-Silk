"""Simple 2D shapes for clearance checks: circles, capsules (stroked segments) and polygons.

Pure Python on purpose: no extra dependencies, and the checks only need point-to-shape distances.
Distances are signed in the sense that a point inside a shape has distance 0.
"""
from __future__ import annotations

import math
from typing import Callable, Dict, Iterable, List, Sequence, Tuple

Point = Tuple[float, float]
PointMap = Callable[[float, float], Point]


def point_segment_distance(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx = bx - ax
    dy = by - ay
    ll = dx * dx + dy * dy
    if ll <= 1e-18:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / ll
    if t < 0.0:
        t = 0.0
    elif t > 1.0:
        t = 1.0
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


class Circle:
    kind = "circle"

    def __init__(self, cx: float, cy: float, r: float):
        self.cx = float(cx)
        self.cy = float(cy)
        self.r = abs(float(r))

    def bbox(self):
        return (self.cx - self.r, self.cy - self.r, self.cx + self.r, self.cy + self.r)

    def distance(self, px: float, py: float) -> float:
        return max(0.0, math.hypot(px - self.cx, py - self.cy) - self.r)

    def mapped(self, fn: PointMap) -> "Circle":
        x, y = fn(self.cx, self.cy)
        return Circle(x, y, self.r)

    def outline(self, segments: int = 48) -> List[Point]:
        pts = [(self.cx + self.r * math.cos(2 * math.pi * k / segments), self.cy + self.r * math.sin(2 * math.pi * k / segments)) for k in range(segments)]
        return pts + [pts[0]]


class Capsule:
    """A segment swept by a circle of radius r (a stroke drawn with a round aperture)."""
    kind = "capsule"

    def __init__(self, ax: float, ay: float, bx: float, by: float, r: float):
        self.ax, self.ay, self.bx, self.by = float(ax), float(ay), float(bx), float(by)
        self.r = abs(float(r))

    def bbox(self):
        return (min(self.ax, self.bx) - self.r, min(self.ay, self.by) - self.r, max(self.ax, self.bx) + self.r, max(self.ay, self.by) + self.r)

    def distance(self, px: float, py: float) -> float:
        return max(0.0, point_segment_distance(px, py, self.ax, self.ay, self.bx, self.by) - self.r)

    def mapped(self, fn: PointMap) -> "Capsule":
        ax, ay = fn(self.ax, self.ay)
        bx, by = fn(self.bx, self.by)
        return Capsule(ax, ay, bx, by, self.r)

    def outline(self, segments: int = 24) -> List[Point]:
        ang = math.atan2(self.by - self.ay, self.bx - self.ax)
        pts: List[Point] = []
        for cx, cy, start in ((self.bx, self.by, ang - math.pi / 2), (self.ax, self.ay, ang + math.pi / 2)):
            for k in range(segments + 1):
                a = start + math.pi * k / segments
                pts.append((cx + self.r * math.cos(a), cy + self.r * math.sin(a)))
        return pts + [pts[0]]


class Polygon:
    kind = "polygon"

    def __init__(self, points: Sequence[Point]):
        pts = [(float(x), float(y)) for x, y in points]
        if len(pts) >= 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-9:
            pts = pts[:-1]
        if len(pts) < 3:
            raise ValueError("polygon needs at least 3 points")
        self.points = pts
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        self._bbox = (min(xs), min(ys), max(xs), max(ys))

    def bbox(self):
        return self._bbox

    def contains(self, px: float, py: float) -> bool:
        inside = False
        pts = self.points
        j = len(pts) - 1
        for i in range(len(pts)):
            xi, yi = pts[i]
            xj, yj = pts[j]
            if (yi > py) != (yj > py):
                x_cross = xi + (py - yi) * (xj - xi) / (yj - yi)
                if px < x_cross:
                    inside = not inside
            j = i
        return inside

    def distance(self, px: float, py: float) -> float:
        x0, y0, x1, y1 = self._bbox
        if x0 <= px <= x1 and y0 <= py <= y1 and self.contains(px, py):
            return 0.0
        pts = self.points
        best = math.inf
        j = len(pts) - 1
        for i in range(len(pts)):
            d = point_segment_distance(px, py, pts[j][0], pts[j][1], pts[i][0], pts[i][1])
            if d < best:
                best = d
            j = i
        return best

    def mapped(self, fn: PointMap) -> "Polygon":
        return Polygon([fn(x, y) for x, y in self.points])

    def outline(self) -> List[Point]:
        return self.points + [self.points[0]]


def rect_polygon(cx: float, cy: float, w: float, h: float, rot_deg: float = 0.0) -> Polygon:
    hw, hh = w / 2.0, h / 2.0
    pts = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    return Polygon([_rot(x, y, rot_deg, cx, cy) for x, y in pts])


def regular_polygon(cx: float, cy: float, diameter: float, vertices: int, rot_deg: float = 0.0) -> Polygon:
    n = max(3, int(round(vertices)))
    r = diameter / 2.0
    pts = [(r * math.cos(2 * math.pi * k / n), r * math.sin(2 * math.pi * k / n)) for k in range(n)]
    return Polygon([_rot(x, y, rot_deg, cx, cy) for x, y in pts])


def _rot(x: float, y: float, deg: float, ox: float = 0.0, oy: float = 0.0) -> Point:
    if deg:
        a = math.radians(deg)
        c, s = math.cos(a), math.sin(a)
        x, y = x * c - y * s, x * s + y * c
    return (x + ox, y + oy)


def rotate_point(x: float, y: float, deg: float) -> Point:
    return _rot(x, y, deg)


class GridIndex:
    """Uniform grid over shape bounding boxes (grown by margin) for fast neighbour queries."""

    def __init__(self, shapes: Iterable, margin: float, cell: float = 2.0):
        self.cell = max(0.25, float(cell))
        self.margin = float(margin)
        self.shapes = list(shapes)
        self.grid: Dict[Tuple[int, int], List[int]] = {}
        for i, s in enumerate(self.shapes):
            x0, y0, x1, y1 = s.bbox()
            for gx in range(self._k(x0 - margin), self._k(x1 + margin) + 1):
                for gy in range(self._k(y0 - margin), self._k(y1 + margin) + 1):
                    self.grid.setdefault((gx, gy), []).append(i)

    def _k(self, v: float) -> int:
        return int(math.floor(v / self.cell))

    def nearest(self, px: float, py: float):
        """Return (distance, shape index) of the nearest shape within margin, or (inf, -1)."""
        best = math.inf
        best_i = -1
        for i in self.grid.get((self._k(px), self._k(py)), ()):
            d = self.shapes[i].distance(px, py)
            if d < best:
                best = d
                best_i = i
        return best, best_i
