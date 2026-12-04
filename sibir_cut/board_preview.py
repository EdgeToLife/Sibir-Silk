"""SVG preview and text report for one board side."""
from __future__ import annotations

import math
from typing import Iterable, List, Optional, Sequence, Tuple

from .board import SideView
from .board_jobs import BoardJobs
from .silk_check import ConflictReport
from .shapes import Capsule, Circle, Polygon

Point = Tuple[float, float]


def _pts(path: Iterable[Point]) -> str:
    return " ".join(f"{x:.3f},{y:.3f}" for x, y in path)


def _closed(path: Sequence[Point]) -> bool:
    return len(path) > 2 and math.hypot(path[0][0] - path[-1][0], path[0][1] - path[-1][1]) < 1e-6


def preview_svg(view: SideView, pen_width: float, conflicts: ConflictReport,
                jobs: Optional[BoardJobs] = None, silk_paths: Optional[List[List[Point]]] = None) -> str:
    """Board as seen from the side being drawn: mask openings, marker ink, conflicts in red, crosses."""
    x0, y0, x1, y1 = view.bounds()
    m = 4.0
    w, h = x1 - x0 + 2 * m, y1 - y0 + 2 * m
    side_name = "верх" if view.side == "top" else "низ (вид снизу, зеркально)"
    gap = conflicts.worst_ink_gap()
    gap_txt = "—" if math.isinf(gap) else f"{gap:+.2f} мм"
    legend = [
        f"Сторона: {side_name}. Перо {pen_width:.2f} мм, запас до площадок {conflicts.clearance:.2f} мм.",
        f"Красное — линия заходит на площадку или ближе запаса: мест {len(conflicts.conflicts)}, {conflicts.total_length:.0f} мм.",
        f"Худший край линии до площадки: {gap_txt}.",
        "Белое — линия маркера, жёлтое — окна маски (площадки),",
        "чёрное — отверстия, голубое — кресты совмещения на бумаге.",
    ]
    font = max(1.0, min(2.4, w / 46.0))
    legend_h = 2.0 + font * 1.35 * len(legend)
    px_per_mm = 8
    out: List[str] = []
    out.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{w * px_per_mm:.0f}" height="{(h + legend_h) * px_per_mm:.0f}" '
               f'viewBox="{x0 - m:.3f} {-(y1 + m):.3f} {w:.3f} {h + legend_h:.3f}">')
    out.append(f'<rect x="{x0 - m:.3f}" y="{-(y1 + m):.3f}" width="{w:.3f}" height="{h + legend_h:.3f}" fill="#f8fafc"/>')
    out.append('<g transform="scale(1,-1)">')
    # Board body.
    for path in view.outline:
        if _closed(path):
            out.append(f'<polygon points="{_pts(path)}" fill="#14532d" stroke="#94a3b8" stroke-width="0.2"/>')
        else:
            out.append(f'<polyline points="{_pts(path)}" fill="none" stroke="#94a3b8" stroke-width="0.2"/>')
    # Solder-mask openings (pads).
    out.append('<g fill="#d4a72c" stroke="none">')
    for s in view.pads:
        if isinstance(s, Circle):
            out.append(f'<circle cx="{s.cx:.3f}" cy="{s.cy:.3f}" r="{s.r:.3f}"/>')
        elif isinstance(s, Capsule):
            out.append(f'<line x1="{s.ax:.3f}" y1="{s.ay:.3f}" x2="{s.bx:.3f}" y2="{s.by:.3f}" stroke="#d4a72c" '
                       f'stroke-width="{2 * s.r:.3f}" stroke-linecap="round"/>')
        elif isinstance(s, Polygon):
            out.append(f'<polygon points="{_pts(s.points)}"/>')
    out.append('</g>')
    # Holes.
    out.append('<g fill="#0f172a">')
    for hole in view.holes:
        out.append(f'<circle cx="{hole.x:.3f}" cy="{hole.y:.3f}" r="{hole.diameter / 2:.3f}"/>')
    out.append('</g>')
    # Marker ink.
    if silk_paths is None:
        silk_paths = [s.points for s in view.silk_strokes] + view.silk_regions
    out.append(f'<g fill="none" stroke="#ffffff" stroke-opacity="0.9" stroke-width="{pen_width:.3f}" '
               f'stroke-linecap="round" stroke-linejoin="round">')
    for path in silk_paths:
        if len(path) >= 2:
            out.append(f'<polyline points="{_pts(path)}"/>')
    out.append('</g>')
    # Conflicts.
    out.append(f'<g fill="none" stroke="#e11d48" stroke-opacity="0.95" stroke-width="{pen_width:.3f}" '
               f'stroke-linecap="round" stroke-linejoin="round">')
    for c in conflicts.conflicts:
        out.append(f'<polyline points="{_pts(c.points)}"/>')
    out.append('</g>')
    # Registration crosses (drawn on paper under the holes).
    if jobs is not None:
        out.append('<g fill="none" stroke="#22d3ee" stroke-width="0.25" stroke-linecap="round">')
        for hole in jobs.holes:
            arm = hole.diameter / 2 + 2.0
            out.append(f'<line x1="{hole.x - arm:.3f}" y1="{hole.y:.3f}" x2="{hole.x + arm:.3f}" y2="{hole.y:.3f}"/>')
            out.append(f'<line x1="{hole.x:.3f}" y1="{hole.y - arm:.3f}" x2="{hole.x:.3f}" y2="{hole.y + arm:.3f}"/>')
            out.append(f'<circle cx="{hole.x:.3f}" cy="{hole.y:.3f}" r="{hole.diameter / 2:.3f}"/>')
        for p in jobs.frame:
            out.append(f'<polyline points="{_pts(p)}"/>')
        out.append('</g>')
    out.append('</g>')
    # Legend (outside the flipped group so the text is readable).
    ty = -(y0 - m) + 1.0 + font
    for i, text in enumerate(legend):
        out.append(f'<text x="{x0 - m + 1:.3f}" y="{ty + i * font * 1.35:.3f}" font-family="Arial, sans-serif" '
                   f'font-size="{font:.2f}" fill="#0f172a">{_esc(text)}</text>')
    out.append('</svg>')
    return "\n".join(out) + "\n"


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def report_text(view: SideView, pen_width: float, conflicts: ConflictReport, jobs: Optional[BoardJobs] = None,
                speed: Optional[float] = None, max_items: int = 40) -> str:
    side_name = "ВЕРХ" if view.side == "top" else "НИЗ"
    lines: List[str] = [f"=== {side_name} ==="]
    lines.append(f"Линий шелкографии: {len(view.silk_strokes)}, областей: {len(view.silk_regions)}, точек: {len(view.silk_dots)}; "
                 f"длина {conflicts.checked_length:.0f} мм.")
    if speed:
        lines.append(f"Время рисования примерно {conflicts.checked_length / speed / 60:.1f} мин при {speed:.0f} мм/с (без переездов).")
    lines.append(f"Площадок (окон маски): {len(view.pads)}. Отверстий: {len(view.holes)}.")
    th = conflicts.threshold
    lines.append(f"Перо {pen_width:.2f} мм + запас {conflicts.clearance:.2f} мм: ось линии не должна подходить к площадке ближе {th:.2f} мм.")
    if not conflicts.conflicts:
        lines.append("Конфликтов с площадками нет.")
    else:
        gap = conflicts.worst_ink_gap()
        lines.append(f"Конфликтов: {len(conflicts.conflicts)}, общая длина {conflicts.total_length:.0f} мм. "
                     f"Худший случай: край линии {'заходит на площадку на' if gap < 0 else 'в'} {abs(gap):.2f} мм"
                     f"{'' if gap < 0 else ' от площадки'}.")
        lines.append(f"Самые близкие к площадкам (координаты Gerber, как в EasyEDA до зеркала), до {max_items}:")
        worst = sorted(conflicts.conflicts, key=lambda c: c.min_distance)[:max_items]
        for c in worst:
            cx, cy = view.to_board(*c.center)
            lines.append(f"  X {cx:8.2f}  Y {cy:8.2f}   длина {c.length:5.1f} мм   ось до площадки {c.min_distance:.2f} мм")
    if jobs is not None:
        lines.append("")
        lines.append(f"Размещение на столе: левый нижний угол платы X {jobs.placement.x:.1f}, Y {jobs.placement.y:.1f} мм.")
        if jobs.register == "outline":
            lines.append(f"Совмещение по контуру: задание 1 рисует контур платы снаружи (внутренний край линии = край платы), "
                         f"линий {len(jobs.frame)}.")
        else:
            lines.append("Реперные отверстия (Gerber → стол):")
            for hole, (bx, by) in zip(jobs.holes, jobs.holes_bed):
                gx, gy = view.to_board(hole.x, hole.y)
                lines.append(f"  Ø{hole.diameter:.2f}  X {gx:8.3f}  Y {gy:8.3f}  →  стол X {bx:7.2f}  Y {by:7.2f}")
        lines.append(f"Задание 1 ({'контур' if jobs.register == 'outline' else 'кресты'}): линий {len(jobs.crosses.paths)}, штрихов прокачки {len(jobs.crosses.prime_paths)}.")
        lines.append(f"Задание 2 (шелкография): линий {len(jobs.silk.paths)}, {jobs.silk.length:.0f} мм, штрихов прокачки {len(jobs.silk.prime_paths)}.")
    return "\n".join(lines) + "\n"
