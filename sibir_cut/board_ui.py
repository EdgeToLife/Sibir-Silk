"""Board (Gerber) mode of the main window.

When a Gerber archive is open, the bed canvas shows the board with the silkscreen at pen width,
conflicts with pads, the registration marks and the priming strokes, and the right-hand panel
switches to the board settings and the two jobs (marks on paper, silkscreen on the board) plus
touch-up of single lines. app.py routes events here while a board is open.
"""
from __future__ import annotations

import copy
import dataclasses
import re
import threading
from pathlib import Path
from typing import List, Optional, Set, Tuple

import tkinter as tk
from tkinter import messagebox, ttk

from .board import Board, SideView, load_board, registration_holes
from .board_jobs import (Placement, build_jobs, cross_paths, default_placement, default_prime_area, job_gcode,
                         outline_frame, path_distance, silk_job_view_paths)
from .gcode import GCodeError, analyze_path_bounds
from .geometry import join_close_endpoints, path_length
from .models import BoardSettings
from .modern_ui import RoundedButton
from .shapes import Circle
from .silk_check import ConflictReport, find_conflicts

INK = "#f8fafc"
INK_SELECTED = "#f97316"
CONFLICT = "#e11d48"
MARKS = "#0891b2"
PRIME = "#94a3b8"
BOARD_FILL = "#166534"
BOARD_EDGE = "#64748b"
PAD = "#d4a72c"
HOLE = "#0f172a"

JOB_NAMES = {"marks": "1_marks", "silk": "2_silk", "redraw": "3_redraw"}


@dataclasses.dataclass
class Analysis:
    """Everything derived from the Gerber files for one set of settings."""
    key: tuple
    view: SideView                # side as drawn (bottom mirrored)
    obstacles: list               # pads used for the conflict check (holes only in bare mode)
    paths: List[list]             # silkscreen as the pen draws it, view coordinates
    conflicts: ConflictReport
    reg_holes: list               # mounting holes usable for the crosses
    outline: List[list]           # board contour loops, view coordinates
    length: float


def sides_with_silk(board: Board) -> List[str]:
    out = []
    for side in ("top", "bottom"):
        v = board.side(side)
        if v.silk_strokes or v.silk_regions or v.silk_dots:
            out.append(side)
    return out


def analyse(board: Board, s: BoardSettings, key: tuple) -> Analysis:
    view = board.side(s.side)
    obstacles = [Circle(h.x, h.y, h.diameter / 2.0) for h in view.holes] if s.bare else view.pads
    paths = silk_job_view_paths(view, s.pen_width)
    conflicts = find_conflicts(paths, obstacles, s.pen_width, s.effective_clearance())
    outline = join_close_endpoints([list(p) for p in view.outline if len(p) >= 2], 0.05)
    return Analysis(key, view, obstacles, paths, conflicts, registration_holes(view.holes), outline,
                    sum(path_length(p) for p in paths))


def safe_file_stem(name: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9_+-]+", "_", Path(name).stem).strip("_")
    return stem[:60] or "board"


class BoardController:
    def __init__(self, app):
        self.app = app
        self.board: Optional[Board] = None
        self.board_path: str = ""
        self.analysis: Optional[Analysis] = None
        self.selected: Set[int] = set()
        self.error: str = ""
        self._task_id = 0
        self._running: Optional[tuple] = None
        self._failed: Optional[tuple] = None
        self._busy_text = ""
        self._drag: Optional[dict] = None
        self.panel: Optional[tk.Widget] = None

    # ----- state -------------------------------------------------------------------------------
    @property
    def settings(self) -> Optional[BoardSettings]:
        return getattr(self.app.project, "board", None)

    @property
    def active(self) -> bool:
        return self.settings is not None

    def settings_key(self, s: BoardSettings) -> tuple:
        return (s.archive, s.side, s.bare, round(s.pen_width, 4), round(s.effective_clearance(), 4))

    def placement(self) -> Optional[Placement]:
        s = self.settings
        if s is None or s.x is None or s.y is None:
            return None
        return Placement(float(s.x), float(s.y))

    def mapper(self):
        a = self.analysis
        pl = self.placement()
        if a is None or pl is None:
            return None
        return pl.mapper(a.view)

    def list_label(self) -> str:
        s = self.settings
        name = Path(s.archive).name if s else ""
        if self.analysis is None:
            return f"Плата: {name}"
        w, h = self.size()
        return f"Плата: {name} ({w:.0f}×{h:.0f} мм)"

    def size(self) -> Tuple[float, float]:
        if self.analysis is None:
            return (0.0, 0.0)
        x0, y0, x1, y1 = self.analysis.view.bounds()
        return (x1 - x0, y1 - y0)

    # ----- background work ---------------------------------------------------------------------
    def _start(self, target: tuple, text: str, fn, done):
        """Run fn in a thread; done(result) on the Tk thread. Newer tasks make older results stale."""
        self._task_id += 1
        task = self._task_id
        self._running = target
        self._busy_text = text
        box = {}

        def worker():
            try:
                box["result"] = fn()
            except Exception as exc:  # reported in the panel and on the bed
                box["error"] = exc

        def poll():
            if task != self._task_id:
                return
            if not box:
                self.app.after(60, poll)
                return
            self._running = None
            self._busy_text = ""
            if "error" in box:
                self._failed = target
                self.error = str(box["error"])
                if target[0] == "load":
                    self.board = None
                self.analysis = None
                self.app.refresh_all()
                return
            self._failed = None
            done(box["result"])

        threading.Thread(target=worker, daemon=True).start()
        self.app.after(60, poll)
        self.update_panel()

    def _target(self) -> Optional[tuple]:
        s = self.settings
        if s is None:
            return None
        if self.board is None or self.board_path != s.archive:
            return ("load", s.archive)
        key = self.settings_key(s)
        if self.analysis is not None and self.analysis.key == key:
            return None
        return ("analyse", key)

    def sync(self):
        """Bring the computed state in line with project.board (after open, undo, settings change)."""
        s = self.settings
        if s is None:
            if self.board is not None or self.analysis is not None or self.error:
                self._task_id += 1
                self.board = None
                self.board_path = ""
                self.analysis = None
                self.selected.clear()
                self.error = ""
                self._running = self._failed = None
                self._busy_text = ""
            return
        target = self._target()
        if target is None or target == self._running or target == self._failed:
            return
        self.error = ""
        self._failed = None
        if target[0] == "load":
            self.analysis = None
            self.selected.clear()
            path = s.archive

            def loaded(board):
                self.board = board
                self.board_path = path
                self._after_load()

            self._start(target, "Чтение Gerber…", lambda: load_board(path), loaded)
            return
        board = self.board
        snapshot = copy.deepcopy(s)
        key = target[1]

        def analysed(a):
            if self.analysis is None or len(self.analysis.paths) != len(a.paths):
                self.selected.clear()
            self.analysis = a
            self._place_default()
            self.app.refresh_all()

        self._start(target, "Расчёт…", lambda: analyse(board, snapshot, key), analysed)

    def load_sync(self):
        """Load and analyse in the calling thread (self-test; no Tk event loop needed)."""
        s = self.settings
        self.board = load_board(s.archive)
        self.board_path = s.archive
        sides = sides_with_silk(self.board)
        if sides and s.side not in sides:
            s.side = sides[0]
        if s.register == "holes" and len(registration_holes(self.board.side(s.side).holes)) < 2:
            s.register = "outline"
        self.analysis = analyse(self.board, s, self.settings_key(s))
        self._place_default()

    def _place_default(self):
        cur = self.settings
        if cur is not None and self.analysis is not None and (cur.x is None or cur.y is None):
            pl = default_placement(self.analysis.view, self.app.project.printer)
            cur.x, cur.y = pl.x, pl.y

    def _after_load(self):
        s = self.settings
        if s is None or self.board is None:
            return
        sides = sides_with_silk(self.board)
        if not sides:
            self.error = "В архиве нет шелкографии ни на одной стороне."
            self._failed = ("analyse", self.settings_key(s))
            self.app.refresh_all()
            return
        if s.side not in sides:
            s.side = sides[0]
        if s.register == "holes" and len(registration_holes(self.board.side(s.side).holes)) < 2:
            s.register = "outline"
        self.app.refresh_all()

    # ----- opening and closing -----------------------------------------------------------------
    def open_archive(self, path: str):
        app = self.app
        if app.project.objects:
            if not messagebox.askyesno("Плата из Gerber",
                                       "На столе есть SVG-объекты. Убрать их и открыть плату?", parent=app):
                return
        app.checkpoint()
        app.project.objects = []
        app.project.board = BoardSettings(archive=str(path))
        self.board = None
        self.board_path = ""
        self._failed = None
        app.refresh_all()

    def close(self, ask: bool = True) -> bool:
        if not self.active:
            return True
        if ask and not messagebox.askyesno("Плата", "Закрыть плату?", parent=self.app):
            return False
        self.app.checkpoint()
        self.app.project.board = None
        self.app.refresh_all()
        return True

    # ----- placement ---------------------------------------------------------------------------
    def _extent(self) -> Tuple[float, float, float, float]:
        """Bed area used by the jobs, relative to the board's lower-left corner."""
        s = self.settings
        w, h = self.size()
        margin = s.pen_width + 0.5 if s else 1.0
        prime = default_prime_area(self.analysis.view, Placement(0.0, 0.0)) if self.analysis else None
        n = max(1, 3 * (s.prime_strokes if s else 3))
        bottom = min(-margin, (prime.y_top - n * prime.pitch) if prime else -margin)
        right = max(w + margin, (prime.x + prime.length) if prime else 0.0)
        return (-margin, bottom, right, h + margin)

    def clamp(self, x: float, y: float) -> Tuple[float, float]:
        p = self.app.project.printer
        l, b, r, t = p.safe_bounds
        xl = max(l, float(p.tool_offset_x)); xr = min(r, float(p.bed_width) + float(p.tool_offset_x))
        yb = max(b, float(p.tool_offset_y)); yt = min(t, float(p.bed_height) + float(p.tool_offset_y))
        e0, e1, e2, e3 = self._extent()
        lo_x, hi_x = xl - e0, xr - e2
        lo_y, hi_y = yb - e1, yt - e3
        if lo_x <= hi_x:
            x = min(max(x, lo_x), hi_x)
        if lo_y <= hi_y:
            y = min(max(y, lo_y), hi_y)
        return (round(x, 2), round(y, 2))

    def set_position(self, x: float, y: float, checkpoint: bool = True) -> bool:
        s = self.settings
        if s is None:
            return False
        if s.locked:
            messagebox.showinfo("Плата", "Положение закреплено: метки уже нарисованы по нему. "
                                         "Снимите галочку «Положение закреплено», если начинаете заново.",
                                parent=self.app)
            return False
        if checkpoint:
            self.app.checkpoint()
        s.x, s.y = self.clamp(x, y)
        return True

    def center(self):
        if self.analysis is None or self.settings is None:
            return
        pl = default_placement(self.analysis.view, self.app.project.printer)
        if self.set_position(pl.x, pl.y):
            self.app.refresh_all()

    def to_left(self):
        if self.analysis is None or self.settings is None:
            return
        l = self.app.project.printer.safe_bounds[0]
        if self.set_position(l - self._extent()[0], self.settings.y):
            self.app.refresh_all()

    # ----- drawing -----------------------------------------------------------------------------
    def draw(self, c, pt, z: float):
        s = self.settings
        a = self.analysis
        m = self.mapper()
        if a is None or m is None or s is None:
            c.create_text(*pt(128, 128), text=self.message(), fill="#b91c1c" if self.error else "#334155",
                          font=("Segoe UI", 12, "bold"), width=500)
            return

        def flat(path):
            xy = []
            for x, y in path:
                xy.extend(pt(*m(x, y)))
            return xy

        tags = ("board",)
        # Priming strokes (paper in front of the board).
        prime = default_prime_area(a.view, self.placement())
        n = max(0, s.prime_strokes)
        for k in range(min(3 * n, 60)):
            a0, b0 = prime.stroke(k)
            c.create_line(*pt(*a0), *pt(*b0), fill=PRIME, width=max(1, s.pen_width * z * 0.6), tags=tags)
        # Board body.
        for loop in a.outline:
            xy = flat(loop)
            if len(xy) < 6:
                continue
            closed = len(loop) > 3 and abs(loop[0][0] - loop[-1][0]) < 0.05 and abs(loop[0][1] - loop[-1][1]) < 0.05
            if closed:
                c.create_polygon(*xy, fill=BOARD_FILL, outline=BOARD_EDGE, width=1, tags=tags)
            else:
                c.create_line(*xy, fill=BOARD_EDGE, width=1, tags=tags)
        # Pads / holes that the ink must avoid.
        for shape in a.obstacles:
            try:
                pts = shape.outline()
            except Exception:
                continue
            xy = flat(pts)
            if len(xy) >= 6:
                c.create_polygon(*xy, fill=PAD, outline="", tags=tags)
        for h in a.view.holes:
            cx, cy = pt(*m(h.x, h.y))
            r = max(1.0, h.diameter / 2.0 * z)
            c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=HOLE, outline="", tags=tags)
        # Silkscreen at pen width; lines picked for touch-up in orange.
        w = max(1.0, s.pen_width * z)
        for i, path in enumerate(a.paths):
            xy = flat(path)
            if len(xy) >= 4:
                c.create_line(*xy, fill=INK_SELECTED if i in self.selected else INK, width=w,
                              capstyle="round", joinstyle="round", tags=tags)
        for cf in a.conflicts.conflicts:
            xy = flat(cf.points)
            if len(xy) >= 4:
                c.create_line(*xy, fill=CONFLICT, width=w, capstyle="round", joinstyle="round", tags=tags)
        # Registration marks drawn by job 1 on paper.
        if s.register == "outline":
            for loop in outline_frame(a.view, s.pen_width):
                xy = flat(loop)
                if len(xy) >= 4:
                    c.create_line(*xy, fill=MARKS, width=max(1.5, w * 0.5), tags=tags)
        else:
            for hole in a.reg_holes:
                bx, by = m(hole.x, hole.y)
                for path in cross_paths(bx, by, hole.diameter):
                    xy = []
                    for x, y in path:
                        xy.extend(pt(x, y))
                    c.create_line(*xy, fill=MARKS, width=1.5, tags=tags)
        x0, y0, x1, y1 = a.view.bounds()
        lx, ly = pt(*m(x0, y1))
        label = f"{Path(s.archive).name} • {'верх' if s.side == 'top' else 'низ (вид снизу)'}"
        if s.locked:
            label += " • положение закреплено"
        c.create_text(lx, ly - 6, text=label, anchor="sw", fill="#0f172a", font=("Segoe UI", 9, "bold"), tags=tags)

    def message(self) -> str:
        if self.error:
            return self.error
        return self._busy_text or "Плата"

    def steps_text(self) -> str:
        s = self.settings
        place = "отверстиями на кресты" if s is None or s.register == "holes" else "в контур"
        return ("Порядок: бумага на стол, держатель снят → Home → «1. Метки» → держатель не снимать, Home не делать →\n"
                f"плату {place}, прижать вне рисунка → «2. Шелкография».  "
                "Повторный Home — только без платы: сопло касается центра стола.")

    def help_text(self) -> str:
        s = self.settings
        if s is not None and s.locked:
            return "Положение закреплено  •  клик по линии: выбрать для дорисовки"
        return "ЛКМ: двигать плату  •  клик по линии: выбрать для дорисовки"

    # ----- mouse -------------------------------------------------------------------------------
    def _bed_to_view(self, bx: float, by: float) -> Tuple[float, float]:
        s = self.settings
        x0, y0, _, _ = self.analysis.view.bounds()
        return (bx - float(s.x) + x0, by - float(s.y) + y0)

    def _inside(self, bx: float, by: float) -> bool:
        if self.analysis is None or self.placement() is None:
            return False
        w, h = self.size()
        s = self.settings
        return s.x - 1 <= bx <= s.x + w + 1 and s.y - 1 <= by <= s.y + h + 1

    def nearest_path(self, bx: float, by: float, tolerance: float) -> Optional[int]:
        a = self.analysis
        if a is None or self.placement() is None:
            return None
        vx, vy = self._bed_to_view(bx, by)
        best, best_d = None, tolerance
        for i, p in enumerate(a.paths):
            d = path_distance(p, vx, vy)
            if d <= best_d:
                best, best_d = i, d
        return best

    def toggle(self, index: int):
        if index in self.selected:
            self.selected.discard(index)
        else:
            self.selected.add(index)

    def on_press(self, event):
        app = self.app
        bx, by = app._canvas_to_bed(event.x, event.y)
        self._drag = None
        if self.analysis is None or not self._inside(bx, by):
            return
        s = self.settings
        self._drag = {"pointer": (event.x, event.y), "bed": (bx, by), "start": (float(s.x), float(s.y)),
                      "moved": False, "last": (float(s.x), float(s.y)), "checkpoint": False}

    def on_drag(self, event):
        d = self._drag
        s = self.settings
        if not d or s is None or s.locked:
            return
        if not d["moved"] and abs(event.x - d["pointer"][0]) + abs(event.y - d["pointer"][1]) < 4:
            return
        if not d["checkpoint"]:
            self.app.checkpoint()
            d["checkpoint"] = True
        d["moved"] = True
        bx, by = self.app._canvas_to_bed(event.x, event.y)
        nx, ny = self.clamp(d["start"][0] + bx - d["bed"][0], d["start"][1] + by - d["bed"][1])
        lx, ly = d["last"]
        z = self.app.zoom
        self.app.canvas.move("board", (nx - lx) * z, -(ny - ly) * z)
        d["last"] = (nx, ny)
        s.x, s.y = nx, ny
        try:
            self.app.vars["x"].set(nx)
            self.app.vars["y"].set(ny)
        except Exception:
            pass

    def on_release(self, event):
        d = self._drag
        self._drag = None
        if not d:
            return
        if not d["moved"]:
            bx, by = self.app._canvas_to_bed(event.x, event.y)
            tol = max(0.4, 6.0 / max(0.1, self.app.zoom))
            i = self.nearest_path(bx, by, tol)
            if i is not None:
                self.toggle(i)
                self.app.draw()
                self.update_panel()
            return
        self.app.refresh_all()

    def cursor(self, event) -> str:
        bx, by = self.app._canvas_to_bed(event.x, event.y)
        if not self._inside(bx, by):
            return ""
        s = self.settings
        return "crosshair" if s.locked else "fleur"

    # ----- status ------------------------------------------------------------------------------
    def job_bed_paths(self) -> List[list]:
        """Rectangle covering everything the jobs draw, in bed coordinates (for the bounds check)."""
        if self.placement() is None or self.analysis is None:
            return []
        e0, e1, e2, e3 = self._extent()
        s = self.settings
        return [[(s.x + e0, s.y + e1), (s.x + e2, s.y + e1), (s.x + e2, s.y + e3), (s.x + e0, s.y + e3)]]

    def status_text(self) -> Tuple[str, str]:
        s = self.settings
        a = self.analysis
        if a is None or s is None:
            return (self.message(), "")
        w, h = self.size()
        text = (f"Плата {w:.1f} × {h:.1f} мм   Линий {len(a.paths)}, {a.length:.0f} мм   "
                f"Левый нижний угол: X {s.x:.1f}, Y {s.y:.1f} мм")
        warn = ""
        try:
            info = analyze_path_bounds(self.job_bed_paths(), self.app.project.printer)
            if info["outside_physical"]:
                warn = "⛔ Плата выходит за физические границы стола"
            elif info["outside_safe"]:
                warn = "⚠ Плата или прокачка выходит за безопасную область"
        except Exception:
            pass
        return text, warn

    # ----- right-hand panel --------------------------------------------------------------------
    def build_panel(self, parent) -> tk.Frame:
        f = tk.Frame(parent, bg="#ffffff")
        self.panel = f
        self.v_side = tk.StringVar(value="top")
        self.v_bare = tk.BooleanVar(value=False)
        self.v_register = tk.StringVar(value="holes")
        self.v_thickness = tk.StringVar(value="1.6")
        self.v_pen = tk.StringVar(value="0.8")
        self.v_air = tk.BooleanVar(value=False)
        self.v_locked = tk.BooleanVar(value=False)

        self.title_label = tk.Label(f, text="Плата", bg="#ffffff", fg="#0f172a", font=("Segoe UI", 11, "bold"),
                                    anchor="w", justify="left", wraplength=285)
        self.title_label.pack(fill="x")
        row = tk.Frame(f, bg="#ffffff"); row.pack(fill="x", pady=(4, 0))
        self.rb_top = ttk.Radiobutton(row, text="Верх", value="top", variable=self.v_side, command=self.apply_vars)
        self.rb_top.pack(side="left")
        self.rb_bottom = ttk.Radiobutton(row, text="Низ (зеркально)", value="bottom", variable=self.v_side,
                                         command=self.apply_vars)
        self.rb_bottom.pack(side="left", padx=(10, 0))
        ttk.Checkbutton(f, text="Сторона без меди (мешают только отверстия)", variable=self.v_bare,
                        command=self.apply_vars).pack(anchor="w", pady=(2, 0))
        row = tk.Frame(f, bg="#ffffff"); row.pack(fill="x", pady=(4, 0))
        tk.Label(row, text="Совмещение:", bg="#ffffff", fg="#475569", font=("Segoe UI", 9)).pack(side="left")
        self.rb_holes = ttk.Radiobutton(row, text="кресты", value="holes", variable=self.v_register,
                                        command=self.apply_vars)
        self.rb_holes.pack(side="left", padx=(6, 0))
        ttk.Radiobutton(row, text="контур", value="outline", variable=self.v_register,
                        command=self.apply_vars).pack(side="left", padx=(6, 0))
        grid = tk.Frame(f, bg="#ffffff"); grid.pack(fill="x", pady=(4, 0))
        for r, (label, var) in enumerate((("Толщина платы, мм", self.v_thickness), ("Ширина линии пера, мм", self.v_pen))):
            tk.Label(grid, text=label, bg="#ffffff", fg="#475569", font=("Segoe UI", 9)).grid(row=r, column=0, sticky="w")
            e = ttk.Entry(grid, textvariable=var, width=8)
            e.grid(row=r, column=1, sticky="e", pady=1)
            e.bind("<Return>", lambda ev: self.apply_vars())
            e.bind("<FocusOut>", lambda ev: self.apply_vars())
        grid.columnconfigure(0, weight=1)
        self.summary = tk.Label(f, text="", bg="#ffffff", fg="#475569", font=("Segoe UI", 9), justify="left",
                                anchor="w", wraplength=285)
        self.summary.pack(fill="x", pady=(6, 6))

        self.marks_btn = RoundedButton(f, "1. МЕТКИ НА БУМАГЕ", lambda: self.make_job("marks"), width=285, height=40,
                                       radius=13, bg="#0f766e", fg="white", hover="#115e59", parent_bg="#ffffff",
                                       font=("Segoe UI", 10, "bold"))
        self.marks_btn.pack(fill="x", pady=(0, 6))
        self.silk_btn = RoundedButton(f, "2. ШЕЛКОГРАФИЯ НА ПЛАТЕ", lambda: self.make_job("silk"), width=285, height=44,
                                      radius=13, bg="#f97316", fg="white", hover="#ea580c", parent_bg="#ffffff",
                                      font=("Segoe UI", 10, "bold"))
        self.silk_btn.pack(fill="x", pady=(0, 6))
        row = tk.Frame(f, bg="#ffffff"); row.pack(fill="x")
        self.redraw_btn = ttk.Button(row, text="Дорисовать выбранные", command=lambda: self.make_job("redraw"))
        self.redraw_btn.pack(side="left", expand=True, fill="x", padx=(0, 2))
        ttk.Button(row, text="Сбросить", command=self.clear_selection).pack(side="left", padx=(2, 0))
        row = tk.Frame(f, bg="#ffffff"); row.pack(fill="x", pady=(6, 0))
        ttk.Checkbutton(row, text="В воздухе", variable=self.v_air).pack(side="left")
        ttk.Checkbutton(row, text="Положение закреплено", variable=self.v_locked,
                        command=self.apply_lock).pack(side="left", padx=(10, 0))
        return f

    def update_panel(self):
        if self.panel is None:
            return
        s = self.settings
        if s is None:
            return
        self.v_side.set(s.side)
        self.v_bare.set(s.bare)
        self.v_register.set(s.register)
        self.v_thickness.set(f"{s.thickness:g}")
        self.v_pen.set(f"{s.pen_width:g}")
        self.v_locked.set(s.locked)
        sides = sides_with_silk(self.board) if self.board is not None else ["top", "bottom"]
        try:
            self.rb_top.state(["!disabled"] if "top" in sides else ["disabled"])
            self.rb_bottom.state(["!disabled"] if "bottom" in sides else ["disabled"])
        except Exception:
            pass
        a = self.analysis
        name = Path(s.archive).name or "Плата"
        if a is None:
            self.title_label.config(text=name)
            self.summary.config(text=self.message(), fg="#b91c1c" if self.error else "#475569")
        else:
            w, h = self.size()
            self.title_label.config(text=f"{name}\n{w:.1f} × {h:.1f} мм")
            try:
                self.rb_holes.state(["!disabled"] if len(a.reg_holes) >= 2 else ["disabled"])
            except Exception:
                pass
            minutes = a.length / max(0.1, float(self.app.project.pen.work_speed)) / 60.0
            lines = [f"Линий {len(a.paths)}, {a.length:.0f} мм, рисование ≈ {minutes:.1f} мин"]
            cf = a.conflicts
            if cf.conflicts:
                what = "отверстиям" if s.bare else "площадкам"
                lines.append(f"Конфликтов: {len(cf.conflicts)}, {cf.total_length:.0f} мм — красное, "
                             f"линия ближе {cf.threshold:.2f} мм к {what}")
                color = "#b91c1c"
            else:
                lines.append(f"Конфликтов нет (запас {s.effective_clearance():.1f} мм)")
                color = "#15803d"
            if s.register == "holes":
                lines.append(f"Метки: кресты на {len(a.reg_holes)} отверстиях")
            else:
                lines.append("Метки: контур платы, заготовка кладётся в него")
            self.summary.config(text="\n".join(lines), fg=color)
        n = len(self.selected)
        self.redraw_btn.config(text=f"Дорисовать выбранные ({n})" if n else "Дорисовать выбранные")

    def apply_vars(self):
        s = self.settings
        if s is None:
            return
        try:
            thickness = max(0.0, float(str(self.v_thickness.get()).replace(",", ".")))
            pen = max(0.05, float(str(self.v_pen.get()).replace(",", ".")))
        except ValueError:
            messagebox.showerror("Плата", "Толщина и ширина линии — числа в миллиметрах.", parent=self.app)
            self.update_panel()
            return
        new = (self.v_side.get(), bool(self.v_bare.get()), self.v_register.get(), thickness, pen)
        old = (s.side, s.bare, s.register, s.thickness, s.pen_width)
        if new == old:
            return
        if s.locked and (new[0] != old[0] or new[2] != old[2] or new[4] != old[4]):
            if not messagebox.askyesno("Плата", "Метки уже нарисованы для текущих настроек. Изменить сторону, "
                                                "совмещение или ширину линии и начать заново?", parent=self.app):
                self.update_panel()
                return
            s.locked = False
        self.app.checkpoint()
        side_changed = new[0] != old[0]
        s.side, s.bare, s.register, s.thickness, s.pen_width = new
        if side_changed:
            self.selected.clear()
        self.app.refresh_all()

    def apply_lock(self):
        s = self.settings
        if s is None:
            return
        s.locked = bool(self.v_locked.get())
        self.app.draw()
        self.update_panel()

    def clear_selection(self):
        self.selected.clear()
        self.app.draw()
        self.update_panel()

    # ----- jobs --------------------------------------------------------------------------------
    def output_path(self, kind: str, air: bool) -> Path:
        s = self.settings
        base = Path(self.app.current_file).parent if getattr(self.app, "current_file", None) else Path(s.archive).parent
        stem = safe_file_stem(s.archive)
        folder = base / f"{stem}_silk"
        return folder / f"{stem}_{s.side}_{JOB_NAMES[kind]}{'_air' if air else ''}.gcode"

    def build_gcode(self, kind: str, air: bool):
        """G-code text and stats of one job with the current settings (also used by the self-test)."""
        s = copy.deepcopy(self.settings)
        if s is None or self.board is None or self.analysis is None:
            raise GCodeError("Плата ещё не загружена.")
        printer = copy.deepcopy(self.app.project.printer)
        if not printer.calibrated:
            raise GCodeError("Перо не откалибровано: пройдите «Калибровка», затем создавайте задания.")
        pen = copy.deepcopy(self.app.project.pen)
        pen.prime_strokes = s.prime_strokes
        pen.reprime_every_mm = 0.0
        paper_z = float(printer.work_z)
        board_z = paper_z + float(s.thickness)
        only = sorted(self.selected) if kind == "redraw" else None
        if kind == "redraw" and not only:
            raise GCodeError("Выберите линии для дорисовки: кликните по ним на столе.")
        jobs = build_jobs(self.board, s.side, printer, pen, s.pen_width, Placement(float(s.x), float(s.y)),
                          register=s.register, only_indices=only)
        job, z = (jobs.crosses, paper_z) if kind == "marks" else (jobs.silk, board_z)
        g, stats = job_gcode(job, printer, pen, contact_z=z, air_test=air, prime_z=paper_z)
        return g, stats, z

    def make_job(self, kind: str):
        app = self.app
        s = self.settings
        if s is None or self.analysis is None:
            messagebox.showinfo("Плата", "Плата ещё загружается.", parent=app)
            return
        try:
            app.sync_pen()
            app.apply_active_tool_calibration()
        except Exception as exc:
            messagebox.showerror("Плата", str(exc), parent=app)
            return
        if kind == "redraw" and not self.selected:
            messagebox.showinfo("Дорисовка", "Кликните по линиям на столе, которые нужно дорисовать: они станут "
                                             "оранжевыми. Потом нажмите «Дорисовать выбранные».", parent=app)
            return
        if kind in ("silk", "redraw") and self.analysis.conflicts.conflicts:
            if not messagebox.askyesno("Конфликты", f"{len(self.analysis.conflicts.conflicts)} мест, где линия "
                                                    "подходит к площадкам ближе запаса (красное на столе). "
                                                    "Всё равно создать задание?", parent=app):
                return
        air = bool(self.v_air.get()) if hasattr(self, "v_air") else False
        out = self.output_path(kind, air)

        def work():
            g, stats, z = self.build_gcode(kind, air)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(g, encoding="utf-8")
            return out, stats, z

        def done(result):
            path, stats, z = result
            if kind == "marks" and not air and self.settings is not None:
                self.settings.locked = True
            self.update_panel()
            app.draw()
            self.send(path, kind, air, stats, z)

        app._run_background("Создание G-code…", work, done)

    def send(self, path: Path, kind: str, air: bool, stats, z: float):
        app = self.app
        what = {"marks": "Метки на бумаге", "silk": "Шелкография", "redraw": "Дорисовка"}[kind]
        info = f"{what}{' (в воздухе)' if air else ''}: Z касания {z:.2f} мм, ≈ {stats.estimated_seconds / 60:.1f} мин.\n{path}"
        try:
            from .lan import load_lan_config
            cfg = load_lan_config()
        except Exception:
            cfg = {}
        if not str(cfg.get("host", "") or "").strip() or not str(cfg.get("access_code", "") or "").strip():
            messagebox.showinfo("Файл готов", info + "\n\nПринтер не подключён по LAN: скопируйте файл на карту "
                                              "памяти и запустите с экрана A1.", parent=app)
            return
        from .lan_gui import upload_path_via_lan
        upload_path_via_lan(app, str(path), parent=app)
