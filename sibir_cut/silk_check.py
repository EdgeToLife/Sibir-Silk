"""Where would a wide marker line run onto a pad?

A silkscreen centreline is in conflict where it comes closer to a solder-mask opening (pad) than
pen_width / 2 + clearance: half of the marker line plus a margin for registration error.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List, Sequence, Tuple

from .shapes import GridIndex

Point = Tuple[float, float]


@dataclass
class Conflict:
    points: List[Point]        # part of a silk centreline that is too close to a pad
    min_distance: float        # smallest centreline-to-pad distance on this part, mm
    pad_index: int             # nearest pad (index in the pad list)

    @property
    def length(self) -> float:
        return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(self.points, self.points[1:]))

    @property
    def center(self) -> Point:
        return self.points[len(self.points) // 2]


@dataclass
class ConflictReport:
    pen_width: float
    clearance: float
    conflicts: List[Conflict] = field(default_factory=list)
    checked_length: float = 0.0

    @property
    def threshold(self) -> float:
        return self.pen_width / 2.0 + self.clearance

    @property
    def total_length(self) -> float:
        return sum(c.length for c in self.conflicts)

    def worst_ink_gap(self) -> float:
        """Smallest distance from the ink edge to a pad (negative: ink lies on the pad)."""
        if not self.conflicts:
            return math.inf
        return min(c.min_distance for c in self.conflicts) - self.pen_width / 2.0


def _sample(a: Point, b: Point, step: float) -> List[Point]:
    ln = math.hypot(b[0] - a[0], b[1] - a[1])
    n = max(1, int(math.ceil(ln / step)))
    return [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(n + 1)]


def find_conflicts(paths: Sequence[Sequence[Point]], pads: Sequence, pen_width: float = 0.8,
                   clearance: float = 0.4, step: float = 0.05) -> ConflictReport:
    report = ConflictReport(pen_width=float(pen_width), clearance=float(clearance))
    threshold = report.threshold
    index = GridIndex(pads, margin=threshold, cell=max(1.0, threshold * 2.0))
    for path in paths:
        if len(path) < 2:
            continue
        run: List[Point] = []
        run_min = math.inf
        run_pad = -1
        for i, (a, b) in enumerate(zip(path, path[1:])):
            report.checked_length += math.hypot(b[0] - a[0], b[1] - a[1])
            samples = _sample(a, b, step)
            if i > 0:
                samples = samples[1:]  # the first point repeats the end of the previous segment
            for p in samples:
                d, pad = index.nearest(p[0], p[1])
                if d < threshold:
                    run.append(p)
                    if d < run_min:
                        run_min, run_pad = d, pad
                elif run:
                    report.conflicts.append(Conflict(run if len(run) > 1 else run * 2, run_min, run_pad))
                    run, run_min, run_pad = [], math.inf, -1
        if run:
            report.conflicts.append(Conflict(run if len(run) > 1 else run * 2, run_min, run_pad))
    return report
