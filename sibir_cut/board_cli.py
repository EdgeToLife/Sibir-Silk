"""Command-line check of a Gerber archive: preview, report and (optionally) the two pen jobs.

    python -m sibir_cut.board_cli Gerber.zip
    python -m sibir_cut.board_cli Gerber.zip --side both --pen 0.8 --clearance 0.4 --out result
    python -m sibir_cut.board_cli Gerber.zip --gcode --offset -32.5 4.1 --paper-z 6.20
    python -m sibir_cut.board_cli --demo demo.zip      # write the synthetic test board
"""
from __future__ import annotations

import argparse
import dataclasses
import math
import re
import sys
from pathlib import Path
from typing import List, Optional, Tuple

from .board import BoardError, load_board
from .board_jobs import Placement, build_jobs, job_gcode, silk_job_view_paths, silk_view_paths
from .board_preview import preview_svg, report_text
from .excellon import Hole
from .gcode import GCodeError
from .models import PenSettings, PrinterProfile
from .shapes import Circle
from .silk_check import find_conflicts


def _parse_holes(text: str) -> List[Tuple[float, float]]:
    out = []
    for part in text.split(";"):
        part = part.strip()
        if not part:
            continue
        x, y = (float(v) for v in part.replace(" ", "").split(","))
        out.append((x, y))
    return out


def _saved_calibration() -> Optional[dict]:
    try:
        from .lan import load_lan_config
    except Exception:
        return None
    cfg = load_lan_config()
    store = cfg.get("tool_calibrations") if isinstance(cfg.get("tool_calibrations"), dict) else {}
    serials = [cfg.get("serial")] + list(store.keys())
    for sn in serials:
        per = store.get(sn) if sn else None
        pen = per.get("pen") if isinstance(per, dict) else None
        if isinstance(pen, dict) and pen.get("xy_calibrated") and pen.get("z_calibrated"):
            return pen
    return None


def _send(path: Path) -> int:
    """Upload one file to the saved printer; the job is started from the printer screen."""
    try:
        from .lan import load_lan_config
        from .transfer import upload_file
        cfg = load_lan_config()
        host = str(cfg.get("host", "") or "").strip()
        secret = str(cfg.get("access_code", "") or "").strip()
        if not host or not secret:
            print("  ! Отправка: нет сохранённого IP и access code. Подключитесь к принтеру в программе "
                  "с включённым «Запомнить access code».", file=sys.stderr)
            return 1
        result = upload_file(host, secret, path)
        print(f"  → отправлено на A1: {result.get('remote_path')}")
        return 0
    except Exception as exc:
        print(f"  ! Отправка не удалась: {exc}", file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m sibir_cut.board_cli",
                                description="Проверка шелкографии из Gerber для рисования маркером: превью, отчёт, G-code.")
    p.add_argument("archive", nargs="?", help="ZIP-архив Gerber или папка с файлами")
    p.add_argument("--demo", metavar="ZIP", help="записать искусственную тестовую плату в ZIP и выйти")
    p.add_argument("--side", choices=["top", "bottom", "both"], default="both", help="какую сторону проверять (по умолчанию обе)")
    p.add_argument("--pen", type=float, default=0.8, help="ширина линии маркера, мм (0.8)")
    p.add_argument("--clearance", type=float, default=None,
                   help="запас от края линии до площадки, мм (0.4; с --bare 0.2)")
    p.add_argument("--bare", action="store_true",
                   help="рисуем по стороне без меди: мешают только отверстия, окна маски не учитываются")
    p.add_argument("--out", default=None, help="папка для результатов (по умолчанию рядом с архивом)")
    p.add_argument("--holes", default=None, help="реперные отверстия вручную, координаты Gerber: \"X,Y;X,Y\"")
    p.add_argument("--at", type=float, nargs=2, metavar=("X", "Y"), help="где на столе левый нижний угол платы, мм")
    p.add_argument("--register", choices=["holes", "outline"], default="holes",
                   help="совмещение: holes — кресты под крепёжными отверстиями (по умолчанию), "
                        "outline — контур платы на бумаге, заготовка кладётся в него")
    p.add_argument("--redraw", default=None, metavar="\"X,Y;X,Y\"",
                   help="дорисовать только линии шелкографии, проходящие ближе всего к этим точкам "
                        "(координаты Gerber); создаётся только задание шелкографии")
    p.add_argument("--no-ring", action="store_true", help="рисовать только кресты, без кольца по размеру отверстия")
    g = p.add_argument_group("G-code")
    g.add_argument("--gcode", action="store_true", help="создать G-code двух заданий: кресты и шелкография")
    g.add_argument("--offset", type=float, nargs=2, metavar=("X", "Y"), help="смещение кончика пера от сопла, мм")
    g.add_argument("--paper-z", type=float, help="Z первого касания по бумаге, мм")
    g.add_argument("--board-z", type=float, help="Z первого касания по плате, мм (по умолчанию paper-z + толщина)")
    g.add_argument("--thickness", type=float, default=1.6, help="толщина платы для board-z по умолчанию, мм (1.6)")
    g.add_argument("--speed", type=float, default=15.0, help="скорость рисования, мм/с (15)")
    g.add_argument("--press", type=float, default=0.3, help="прижим ниже Z касания, мм (0.3)")
    g.add_argument("--lift", type=float, default=5.0, help="подъём над Z касания, мм (5)")
    g.add_argument("--prime", type=int, default=3, help="штрихов прокачки перед заданием (3)")
    g.add_argument("--reprime", type=float, default=0.0, help="повторная прокачка каждые N мм линии (0 — нет)")
    g.add_argument("--dwell", type=int, default=0, help="пауза после опускания пера, мс (0)")
    g.add_argument("--wait", type=float, default=30.0,
                   help="пауза на установку и снятие держателя в точке парковки, с (30)")
    g.add_argument("--send", action="store_true",
                   help="отправить G-code на A1 по LAN (IP и access code из настроек программы); запуск — с экрана принтера")
    g.add_argument("--air", action="store_true", help="пробный прогон в воздухе (перо не опускается)")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.demo:
        from .sample_board import sample_zip_bytes
        Path(args.demo).write_bytes(sample_zip_bytes())
        print(f"Тестовая плата записана: {args.demo}")
        if not args.archive:
            return 0
    if not args.archive:
        build_parser().print_help()
        return 2
    try:
        board = load_board(args.archive)
    except (BoardError, OSError, ValueError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    src = Path(args.archive)
    out_dir = Path(args.out) if args.out else (src.parent if src.is_file() else src)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^\w.-]+", "_", board.name)[:60] or "board"

    print(f"Плата: {board.name}")
    x0, y0, x1, y1 = board.bounds()
    print(f"Размер: {x1 - x0:.1f} × {y1 - y0:.1f} мм")
    for kind, fname in board.sources.items():
        print(f"  {kind:12s} {fname}")
    for w in board.warnings:
        print(f"  ! {w}")

    printer = PrinterProfile()
    printer.install_wait_seconds = printer.remove_wait_seconds = max(1.0, float(args.wait))
    pen = PenSettings(name=f"Маркер {args.pen:g} мм", work_speed=args.speed, drawing_press_depth=args.press,
                      drawing_lift_height=args.lift, dwell_ms=args.dwell, prime_strokes=args.prime,
                      reprime_every_mm=args.reprime)
    paper_z = args.paper_z
    if args.gcode:
        cal = None
        if args.offset is None or paper_z is None:
            cal = _saved_calibration()
        ox, oy = args.offset if args.offset else ((cal["offset_x"], cal["offset_y"]) if cal else (None, None))
        if paper_z is None and cal:
            paper_z = float(cal["z"])
        if ox is None or paper_z is None:
            print("Для G-code нужна калибровка пера: --offset X Y и --paper-z Z, "
                  "или сохранённая калибровка из программы.", file=sys.stderr)
            return 1
        printer.set_tool_calibration("pen", offset_x=ox, offset_y=oy, z=paper_z, safe_z=paper_z + 5.0,
                                     xy_calibrated=True, z_calibrated=True)
        printer.apply_tool_calibration()

    if args.clearance is None:
        args.clearance = 0.2 if args.bare else 0.4
    sides = ["top", "bottom"] if args.side == "both" else [args.side]
    report_parts: List[str] = []
    code = 0
    for side in sides:
        view = board.side(side)
        if args.bare:
            view = dataclasses.replace(view, pads=[Circle(h.x, h.y, h.diameter / 2.0) for h in view.holes])
        if not view.silk_strokes and not view.silk_regions and not view.silk_dots:
            msg = f"=== {'ВЕРХ' if side == 'top' else 'НИЗ'} ===\nШелкографии на этой стороне нет.\n"
            print(msg.strip())
            report_parts.append(msg)
            continue
        holes = None
        if args.holes:
            holes = []
            for gx, gy in _parse_holes(args.holes):
                vx, vy = view.to_view(gx, gy)
                near = min(view.holes, key=lambda h: math.hypot(h.x - vx, h.y - vy), default=None)
                d = near.diameter if near is not None and math.hypot(near.x - vx, near.y - vy) < 0.5 else 2.7
                holes.append(Hole(vx, vy, d, None))
        placement = Placement(*args.at) if args.at else None
        only = [view.to_view(gx, gy) for gx, gy in _parse_holes(args.redraw)] if args.redraw else None
        jobs = None
        try:
            jobs = build_jobs(board, side, printer, pen, args.pen, placement, holes, ring=not args.no_ring,
                              register=args.register, only_points=only)
        except GCodeError as exc:
            print(f"  ! {exc}")
            if only is not None:
                return 1
        paths = silk_view_paths(view, args.pen)
        if only is not None:
            paths = silk_job_view_paths(view, args.pen, only)
            print(f"Дорисовка: выбрано линий {len(paths)} по {len(only)} точкам.")
        conflicts = find_conflicts(paths, view.pads, args.pen, args.clearance)
        suffix = "_redraw" if only is not None else ""
        svg_path = out_dir / f"{stem}_{side}{suffix}_preview.svg"
        svg_path.write_text(preview_svg(view, args.pen, conflicts, jobs, paths), encoding="utf-8")
        text = report_text(view, args.pen, conflicts, jobs, speed=args.speed)
        if args.bare:
            text = "Режим --bare: сторона без меди, вместо окон маски проверяются только отверстия.\n" + text
        report_parts.append(text)
        print(text.rstrip())
        print(f"Превью: {svg_path}")
        if args.gcode and jobs is not None:
            board_z = args.board_z if args.board_z is not None else paper_z + args.thickness
            todo = ((1, jobs.crosses, paper_z), (2, jobs.silk, board_z))
            if only is not None:
                todo = todo[1:]
            for n, job, z in todo:
                try:
                    g, stats = job_gcode(job, printer, pen, contact_z=z, air_test=args.air, prime_z=paper_z)
                except GCodeError as exc:
                    print(f"  ! G-code «{job.name}»: {exc}", file=sys.stderr)
                    code = 1
                    continue
                gpath = out_dir / f"{stem}_{side}_{n}_{job.name}{suffix}.gcode"
                gpath.write_text(g, encoding="utf-8")
                print(f"G-code: {gpath}  (Z касания {z:.2f} мм, ≈ {stats.estimated_seconds / 60:.1f} мин)")
                if args.send:
                    code = max(code, _send(gpath))
        print()
    rpath = out_dir / f"{stem}_report.txt"
    rpath.write_text("\n".join(report_parts), encoding="utf-8")
    print(f"Отчёт: {rpath}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
