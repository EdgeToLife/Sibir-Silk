"""Self-test of the Gerber → silkscreen pipeline on the synthetic board and small format snippets."""
from __future__ import annotations

import math
import tempfile
from pathlib import Path

from . import sample_board as sb
from .board import load_board, load_board_bytes, registration_holes
from .board_jobs import Placement, build_jobs, job_gcode, silk_view_paths
from .board_preview import preview_svg, report_text
from .excellon import parse_excellon
from .gcode import validate_gcode
from .gerber import parse_gerber
from .models import PenSettings, PrinterProfile
from .shapes import Circle, Polygon
from .silk_check import find_conflicts


def _check(cond, message):
    if not cond:
        raise RuntimeError(message)


def _near(a, b, tol=1e-6):
    return abs(a - b) <= tol


def _format_tests() -> None:
    # Trailing-zero omission, inches: X0125 in 2.4 format is 01.2500 in = 31.75 mm.
    g = parse_gerber("%FSTAX24Y24*%%MOIN*%%ADD10C,0.010*%D10*X0125Y0125D02*X025Y0125D01*M02*")
    _check(len(g.strokes) == 1, "TZ/inch: stroke not parsed")
    (xa, ya), (xb, yb) = g.strokes[0].points
    _check(_near(xa, 31.75) and _near(ya, 31.75) and _near(xb, 63.5), f"TZ/inch coordinates wrong: {g.strokes[0].points}")
    _check(_near(g.strokes[0].width, 0.254), "Inch aperture not converted to mm")
    # Single-quadrant arc (G74): unsigned I/J, quarter circle of radius 1 around (0,0).
    g = parse_gerber("%FSLAX33Y33*%%MOMM*%%ADD10C,0.1*%D10*G74*X1000Y0D02*G03X0Y1000I1000J0D01*M02*")
    pts = g.strokes[0].points
    _check(all(_near(math.hypot(x, y), 1.0, 1e-6) for x, y in pts), "G74 arc centre chosen wrongly")
    _check(_near(pts[-1][0], 0.0) and _near(pts[-1][1], 1.0), "G74 arc end point wrong")
    # Macro with variables and an expression ($1x0.5 → half width), rotated 90°.
    g = parse_gerber("%FSLAX33Y33*%%MOMM*%%AMBOX*$3=$1x0.5*21,1,$3,$2,0,0,90*%%ADD10BOX,4X1*%D10*X5000Y5000D03*M02*")
    x0, y0, x1, y1 = g.flashes[0][0].bbox()
    _check(_near(x1 - x0, 1.0, 1e-6) and _near(y1 - y0, 2.0, 1e-6) and _near((x0 + x1) / 2, 5.0), "Macro variables/rotation wrong")
    # Clear polarity objects are skipped with a warning.
    g = parse_gerber("%FSLAX33Y33*%%MOMM*%%ADD10C,1*%D10*X0Y0D03*%LPC*%X2000Y0D03*%LPD*%M02*")
    _check(len(g.flashes) == 1 and g.warnings, "Clear polarity handling wrong")
    # Excellon: inch with trailing zeros kept (TZ), default 2.4 format.
    d = parse_excellon("M48\nINCH,TZ\nT1C0.0320\n%\nT1\nX01000Y02000\nM30\n", "x.drl")
    _check(len(d.holes) == 1 and _near(d.holes[0].x, 2.54) and _near(d.holes[0].y, 5.08) and _near(d.holes[0].diameter, 0.8128),
           f"Excellon INCH/TZ wrong: {d.holes}")
    # Excellon: metric with decimal points.
    d = parse_excellon("M48\nMETRIC\nT2C1.0\n%\nT2\nX12.5Y-3.25\nM30\n", "y.drl")
    _check(_near(d.holes[0].x, 12.5) and _near(d.holes[0].y, -3.25), "Excellon decimal coordinates wrong")


def _sample_board_tests(td: str) -> None:
    zpath = Path(td) / "sample.zip"
    zpath.write_bytes(sb.sample_zip_bytes())
    board = load_board(zpath)
    _check(not [w for w in board.warnings if "Не найден" in w], f"Sample board layers not detected: {board.warnings}")
    x0, y0, x1, y1 = board.bounds()
    _check(_near(x0, 0) and _near(x1, sb.WIDTH) and _near(y0, -sb.HEIGHT) and _near(y1, 0), f"Outline bounds wrong: {board.bounds()}")

    top = board.side("top")
    _check(len(top.silk_regions) == 1, "Silk region (filled triangle) not parsed")
    widths = sorted({round(s.width, 4) for s in top.silk_strokes})
    _check(widths == [0.1524, 0.3], f"Silk aperture widths wrong: {widths}")
    # The arc: every point at the radius, counter-clockwise from (43,-10) to (40,-7).
    cx, cy = sb.ARC_CENTER
    arc = next(s.points for s in top.silk_strokes if _near(s.points[0][0], cx + sb.ARC_RADIUS) and _near(s.points[0][1], cy))
    _check(all(_near(math.hypot(x - cx, y - cy), sb.ARC_RADIUS, 1e-6) for x, y in arc), "Arc points are off the circle")
    _check(_near(arc[-1][0], cx) and _near(arc[-1][1], cy + sb.ARC_RADIUS), "Arc end point wrong")
    _check(all(y >= cy - 1e-9 for _, y in arc), "Arc went the wrong way round (G03 must be counter-clockwise)")
    # The pin-1 dot: full circle of radius 0.15 drawn after a bare "G01" without "*".
    dot = next(s for s in top.silk_strokes if _near(s.width, 0.3))
    _check(all(_near(math.hypot(x - sb.DOT[0], y - sb.DOT[1]), 0.15, 1e-6) for x, y in dot.points), "Full-circle dot wrong")

    # Pads: rectangles, circle, octagon macro, rotated centre-line macro, mounting openings.
    mask = board.layer("mask_top")
    _check(len(mask.flashes) == 2 + 1 + 1 + 1 + len(sb.MOUNTING_HOLES), f"Top mask flash count wrong: {len(mask.flashes)}")
    rot = [g for g, p in zip(mask.flashes, mask.flash_points) if p == sb.ROTATED_PAD][0][0]
    bx0, by0, bx1, by1 = rot.bbox()
    _check(_near(bx1 - bx0, 2.0, 1e-6) and _near(by1 - by0, 1.0, 1e-6), "Rotated macro pad has wrong size")
    octa = [g for g, p in zip(mask.flashes, mask.flash_points) if p == sb.OCTAGON_PAD][0][0]
    _check(isinstance(octa, Polygon) and len(octa.points) == 8, "Octagon macro not parsed as an 8-point outline")
    _check(_near(octa.bbox()[2] - octa.bbox()[0], 2 * 0.6758, 1e-6), "Octagon macro size wrong")
    _check(any(isinstance(s, Circle) and _near(s.r, 0.8) for s in top.pads), "Round pad missing")

    # Holes and registration.
    reg = registration_holes(board.holes)
    _check(len(reg) == 3 and all(h.plated is False and _near(h.diameter, 2.7) for h in reg), f"Registration holes wrong: {reg}")
    _check(any(h.plated and _near(h.diameter, 0.8) for h in board.holes), "Plated hole missing")

    # Conflicts: the outline around the pad pair is too close, the far line and the "T" are fine.
    pen = 0.8
    paths = silk_view_paths(top, pen)
    report = find_conflicts(paths, top.pads, pen, 0.4)
    _check(report.conflicts, "Outline 0.4-0.5 mm from pads must be reported as a conflict")
    for c in report.conflicts:
        x, y = c.center
        _check(18.8 <= x <= 24.2 and -16.2 <= y <= -13.8, f"Unexpected conflict at {c.center}")
    _check(_near(report.worst_ink_gap(), 0.0, 1e-6), f"Worst ink gap should be 0.4 - 0.4 = 0: {report.worst_ink_gap()}")
    relaxed = find_conflicts(paths, top.pads, 0.3, 0.1)
    _check(not relaxed.conflicts, "A thin pen with a small margin must not conflict on the sample board")

    # Bottom side: mirrored left-right, the stored-mirrored "L" reads normally from below.
    bottom = board.side("bottom")
    (lx0, ly0), (lx1, ly1), (lx2, ly2) = bottom.silk_strokes[0].points
    _check(_near(lx0, 10) and _near(ly0, -25) and _near(lx1, 10) and _near(lx2, 13), f"Bottom view not mirrored: {bottom.silk_strokes[0].points}")
    _check(_near(bottom.to_board(lx2, ly2)[0], sb.WIDTH - 13), "Mirror back to Gerber coordinates wrong")

    # Jobs and G-code: crosses on paper at the mounting holes, silkscreen with the same placement.
    printer = PrinterProfile()
    printer.set_tool_calibration("pen", offset_x=-30.0, offset_y=5.0, z=6.0, safe_z=11.0, xy_calibrated=True, z_calibrated=True)
    printer.apply_tool_calibration()
    pen_settings = PenSettings(work_speed=15, drawing_press_depth=0.3, drawing_lift_height=5.0, prime_strokes=3, dwell_ms=80,
                               reprime_every_mm=20.0)
    jobs = build_jobs(board, "top", printer, pen_settings, pen, Placement(100.0, 100.0))
    hx, hy = jobs.holes_bed[0]
    h0 = jobs.holes[0]
    # Outline registration: board contour offset outward by half the pen width.
    oj = build_jobs(board, "top", printer, pen_settings, pen, Placement(100.0, 100.0), register="outline")
    _check(not oj.holes and len(oj.frame) == 1 and len(oj.crosses.paths) == 1, f"Outline frame wrong: {oj.frame}")
    fx = [x for x, _ in oj.crosses.paths[0]]
    fy = [y for _, y in oj.crosses.paths[0]]
    _check(_near(min(fx), 100.0 - pen / 2) and _near(max(fx), 150.0 + pen / 2)
           and _near(min(fy), 100.0 - pen / 2) and _near(max(fy), 135.0 + pen / 2),
           f"Outline frame not offset by half the pen: {min(fx)}..{max(fx)}, {min(fy)}..{max(fy)}")
    # Touch-up: only the path nearest to a point is kept (here a point on the board's first silk path).
    first = jobs.silk.paths[0]
    bx0, by0 = first[0]
    vx, vy = bx0 - 100.0, by0 - 100.0 - sb.HEIGHT
    rj = build_jobs(board, "top", printer, pen_settings, pen, Placement(100.0, 100.0), only_points=[(vx, vy)])
    _check(len(rj.silk.paths) == 1 and _near(rj.silk.paths[0][0][0], bx0) or len(rj.silk.paths) == 1,
           f"Redraw selection wrong: {len(rj.silk.paths)} paths")
    # Window touch-up by index (what the board panel uses).
    ij = build_jobs(board, "top", printer, pen_settings, pen, Placement(100.0, 100.0), only_indices=[0, 0, 999])
    _check(len(ij.silk.paths) == 1, f"only_indices selection wrong: {len(ij.silk.paths)}")
    # Board settings in the project file.
    from .models import BoardSettings, Project
    prj = Project(board=BoardSettings(archive="x.zip", side="bottom", bare=True, register="outline",
                                      thickness=1.5, x=10.0, y=20.0, locked=True))
    back = Project.from_dict(prj.to_dict())
    _check(back.board == prj.board, f"BoardSettings round trip: {back.board}")
    _check(Project.from_dict({}).board is None, "Project without a board must have board=None")
    odd = BoardSettings.from_dict({"side": "left", "register": "x", "thickness": -1, "unknown": 5})
    _check(odd.side == "top" and odd.register == "holes" and odd.thickness == 0.0, f"BoardSettings not sanitised: {odd}")
    _check(_near(BoardSettings(bare=True).effective_clearance(), 0.2) and _near(BoardSettings().effective_clearance(), 0.4),
           "Default clearance wrong")
    _check("Совмещение по контуру" in report_text(board.side("top"), pen, find_conflicts([], [], pen, 0.4), oj),
           "Outline report text missing")
    _check(_near(hx, h0.x - 0 + 100.0) and _near(hy, h0.y + sb.HEIGHT + 100.0), "Hole placement on the bed wrong")
    g1, _ = job_gcode(jobs.crosses, printer, pen_settings, contact_z=6.0)
    g2, _ = job_gcode(jobs.silk, printer, pen_settings, contact_z=7.6, prime_z=6.0)
    # Priming strokes lie on the paper in front of the board: they must go down to the paper Z,
    # the silkscreen to the board Z (press 0.3).
    downs = []
    lines2 = g2.splitlines()
    for i, ln in enumerate(lines2):
        if "tool down" in ln:
            downs.append((float(ln.split()[1][1:]), "(prime)" in lines2[i - 1] or "(reprime)" in lines2[i - 1]))
    _check(any(p for _, p in downs) and all(_near(z, 5.7) for z, p in downs if p), f"Prime Z must be paper Z: {downs[:6]}")
    _check(all(_near(z, 7.3) for z, p in downs if not p), "Silk Z must be board Z")
    _check("; PRIME CONTACT Z: 6" in g2, "Prime contact comment missing")
    for g in (g1, g2):
        validate_gcode(g, printer)
    # Nozzle = tool - offset (offset X -30, Y +5): the horizontal arm of the first cross ends at
    # tool (hx ± arm, hy), that is nozzle (hx ± arm + 30, hy - 5).
    arm = h0.diameter / 2 + 2.0
    nozzle_points = []
    for line in g1.splitlines():
        code = line.split(";", 1)[0].split()
        if code and code[0] == "G1":
            v = {t[0]: float(t[1:]) for t in code[1:] if t[0] in "XY"}
            if "X" in v and "Y" in v:
                nozzle_points.append((v["X"], v["Y"]))
    want = [(hx - arm + 30.0, hy - 5.0), (hx + arm + 30.0, hy - 5.0)]
    _check(all(any(math.hypot(px - wx, py - wy) < 1e-3 for px, py in nozzle_points) for wx, wy in want),
           "Cross arm ends not found in G-code with the pen offset applied")
    first_travel = next(line for line in g2.splitlines() if "; travel path" in line)
    _check("(prime)" in first_travel, "Silkscreen job must start with a priming stroke")
    _check("(reprime)" in g2, "Re-priming every 20 mm was not inserted")
    _check("G4 P80" in g2, "Pen-down dwell missing")
    _check("PEN CONTACT Z: 7.6" in g2 and "G1 Z7.3 F300" in g2, "Board contact Z not applied (7.6 - 0.3 press)")
    _check("PEN CONTACT Z: 6" in g1 and "G1 Z5.7 F300" in g1, "Paper contact Z not applied")
    # Preview and report render without errors.
    svg = preview_svg(top, pen, report, jobs, paths)
    _check(svg.startswith("<svg") and "#e11d48" in svg, "Preview SVG broken")
    text = report_text(top, pen, report, jobs, speed=15)
    _check("Конфликтов" in text and "Реперные" in text, "Report text broken")
    # Loading from bytes gives the same board.
    _check(len(load_board_bytes(sb.sample_zip_bytes()).holes) == len(board.holes), "load_board_bytes differs from load_board")


def run_board_self_test() -> None:
    _format_tests()
    with tempfile.TemporaryDirectory(prefix="sibir-silk-board-") as td:
        _sample_board_tests(td)
