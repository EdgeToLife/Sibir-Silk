"""Two pen jobs for one board side: paper crosses for registration, then the silkscreen.

Both jobs share one placement on the bed, so the board laid onto the crosses lines up with the
silkscreen job regardless of small errors in the pen offset calibration.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

from .board import Board, SideView, registration_holes
from .excellon import Hole
from .gcode import GCodeError, generate_gcode
from .geometry import join_close_endpoints, optimize_order, path_length, remove_duplicate_paths
from .models import PenSettings, PrinterProfile

Point = Tuple[float, float]
Path = List[Point]


@dataclass
class Placement:
    """Bed position of the lower-left corner of the board (as seen from the side being drawn)."""
    x: float
    y: float

    def mapper(self, view: SideView):
        x0, y0, _, _ = view.bounds()

        def fn(x: float, y: float) -> Point:
            return (x - x0 + self.x, y - y0 + self.y)
        return fn


def default_placement(view: SideView, printer: PrinterProfile) -> Placement:
    """Centre the board inside the safe area of the bed."""
    x0, y0, x1, y1 = view.bounds()
    l, b, r, t = printer.safe_bounds
    return Placement(round((l + r) / 2 - (x1 - x0) / 2, 1), round((b + t) / 2 - (y1 - y0) / 2, 1))


def cross_paths(x: float, y: float, diameter: float, ring: bool = True, arm_extra: float = 2.0) -> List[Path]:
    """A cross through the hole centre, arms reaching past the hole edge, plus a ring of the hole size."""
    arm = diameter / 2.0 + arm_extra
    paths: List[Path] = [[(x - arm, y), (x + arm, y)], [(x, y - arm), (x, y + arm)]]
    if ring:
        r = diameter / 2.0
        n = 48
        circle = [(x + r * math.cos(2 * math.pi * k / n), y + r * math.sin(2 * math.pi * k / n)) for k in range(n)]
        paths.append(circle + [circle[0]])
    return paths


@dataclass
class PrimeArea:
    """Short horizontal priming strokes on paper next to the board, one under another."""
    x: float
    y_top: float
    length: float = 12.0
    pitch: float = 1.5

    def stroke(self, k: int) -> Path:
        y = self.y_top - k * self.pitch
        a, b = (self.x, y), (self.x + self.length, y)
        return [a, b] if k % 2 == 0 else [b, a]

    def strokes(self, start: int, count: int) -> List[Path]:
        return [self.stroke(k) for k in range(start, start + max(0, count))]


def default_prime_area(view: SideView, placement: Placement) -> PrimeArea:
    """Priming strokes start 4 mm in front of the board's front-left corner."""
    return PrimeArea(placement.x, placement.y - 4.0)


def dot_path(x: float, y: float, aperture: float, pen_width: float) -> Path:
    """A silkscreen dot: a small circle if the dot is wider than the pen, otherwise a short dab."""
    r = (aperture - pen_width) / 2.0
    if r > 0.05:
        n = 24
        pts = [(x + r * math.cos(2 * math.pi * k / n), y + r * math.sin(2 * math.pi * k / n)) for k in range(n)]
        return pts + [pts[0]]
    return [(x - 0.05, y), (x + 0.05, y)]


def silk_view_paths(view: SideView, pen_width: float) -> List[Path]:
    """Silkscreen centrelines of one side in view (board) coordinates."""
    paths: List[Path] = [list(s.points) for s in view.silk_strokes if len(s.points) >= 2]
    paths += [list(c) for c in view.silk_regions if len(c) >= 3]
    paths += [dot_path(p[0], p[1], w, pen_width) for p, w in view.silk_dots]
    return paths


@dataclass
class BoardJob:
    name: str                    # "crosses" or "silk"
    side: str
    paths: List[Path]            # bed coordinates, in drawing order
    prime_paths: List[Path] = field(default_factory=list)
    reprime_paths: List[Path] = field(default_factory=list)

    @property
    def length(self) -> float:
        return sum(path_length(p) for p in self.paths)


@dataclass
class BoardJobs:
    side: str
    placement: Placement
    holes: List[Hole]            # registration holes, view coordinates
    holes_bed: List[Point]
    crosses: BoardJob
    silk: BoardJob
    prime_area: PrimeArea


def build_jobs(board: Board, side: str, printer: PrinterProfile, pen: PenSettings, pen_width: float = 0.8,
               placement: Optional[Placement] = None, holes: Optional[Sequence[Hole]] = None,
               ring: bool = True, prime_area: Optional[PrimeArea] = None) -> BoardJobs:
    view = board.side(side)
    if placement is None:
        placement = default_placement(view, printer)
    to_bed = placement.mapper(view)
    reg = list(holes) if holes is not None else registration_holes(view.holes)
    if len(reg) < 2:
        raise GCodeError("Для совмещения нужно минимум два крепёжных отверстия (Ø ≥ 2 мм). "
                         "Добавьте их в проект или укажите отверстия вручную.")
    holes_bed = [to_bed(h.x, h.y) for h in reg]
    cross = []
    for h, (bx, by) in zip(reg, holes_bed):
        cross.extend(cross_paths(bx, by, h.diameter, ring))
    if prime_area is None:
        prime_area = default_prime_area(view, placement)
    n_prime = max(0, int(getattr(pen, "prime_strokes", 0) or 0))
    silk = [[to_bed(x, y) for x, y in p] for p in silk_view_paths(view, pen_width)]
    silk = remove_duplicate_paths(silk)
    silk = join_close_endpoints(silk, 0.02)
    silk = optimize_order(silk)
    crosses_job = BoardJob("crosses", side, optimize_order(cross), prime_area.strokes(0, n_prime))
    reprime = prime_area.strokes(2 * n_prime, 6) if float(getattr(pen, "reprime_every_mm", 0) or 0) > 0 else []
    silk_job = BoardJob("silk", side, silk, prime_area.strokes(n_prime, n_prime), reprime)
    return BoardJobs(side, placement, reg, holes_bed, crosses_job, silk_job, prime_area)


def job_gcode(job: BoardJob, printer: PrinterProfile, pen: PenSettings, contact_z: Optional[float] = None,
              air_test: bool = False):
    title = ("кресты на бумаге" if job.name == "crosses" else "шелкография") + f", сторона {job.side}"
    return generate_gcode(job.paths, printer, pen, air_test, contact_z=contact_z,
                          prime_paths=job.prime_paths, reprime_paths=job.reprime_paths, title=title)
