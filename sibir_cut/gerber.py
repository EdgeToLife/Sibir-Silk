"""RS-274X (Gerber) reader for silkscreen and solder-mask layers.

Supported: %FS (leading/trailing zero omission, absolute/incremental), %MO / G70 / G71,
%AD with C, R, O, P and aperture macros (%AM primitives 1, 4, 5, 20, 21, 22; 6 and 7 approximated),
D01/D02/D03, G01/G02/G03 with G74/G75, regions G36/G37, %LP (clear objects are skipped).

The result keeps what a pen plotter and a clearance check need:
- strokes: chained centrelines of D01 draws with the aperture width;
- flashes: pad shapes (Circle/Capsule/Polygon from .shapes) at D03;
- regions: closed contours from G36/G37.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .shapes import Capsule, Circle, Polygon, rect_polygon, regular_polygon, rotate_point

Point = Tuple[float, float]


class GerberError(ValueError):
    pass


@dataclass
class Stroke:
    points: List[Point]
    width: float               # aperture width (circle diameter, smaller side of a rectangle)
    sweep_radius: float = 0.0  # conservative half-width of the swept area (for clearance checks)


@dataclass
class GerberLayer:
    name: str = ""
    strokes: List[Stroke] = field(default_factory=list)
    flashes: List[list] = field(default_factory=list)       # each item: list of shapes of one flash
    flash_points: List[Point] = field(default_factory=list)  # flash centres, same order as flashes
    flash_widths: List[float] = field(default_factory=list)
    regions: List[List[Point]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def pad_shapes(self) -> list:
        """All copper/opening shapes of the layer: flashes, regions and stroked tracks."""
        shapes: list = []
        for group in self.flashes:
            shapes.extend(group)
        for contour in self.regions:
            try:
                shapes.append(Polygon(contour))
            except ValueError:
                pass
        for st in self.strokes:
            r = st.sweep_radius or st.width / 2.0
            pts = st.points
            if len(pts) == 1:
                shapes.append(Circle(pts[0][0], pts[0][1], r))
            for a, b in zip(pts, pts[1:]):
                shapes.append(Capsule(a[0], a[1], b[0], b[1], r))
        return shapes

    def bounds(self):
        xs: List[float] = []
        ys: List[float] = []
        for st in self.strokes:
            for x, y in st.points:
                xs.append(x); ys.append(y)
        for contour in self.regions:
            for x, y in contour:
                xs.append(x); ys.append(y)
        for group in self.flashes:
            for s in group:
                x0, y0, x1, y1 = s.bbox()
                xs += [x0, x1]; ys += [y0, y1]
        if not xs:
            return None
        return (min(xs), min(ys), max(xs), max(ys))


# ----------------------------------------------------------------------------- apertures

_EXPR_OK = re.compile(r"^[0-9.+\-*/() ]+$")


def _eval_expr(expr: str, variables: Dict[int, float]) -> float:
    e = expr.strip().replace("x", "*").replace("X", "*")
    e = re.sub(r"\$(\d+)", lambda m: "(" + repr(float(variables.get(int(m.group(1)), 0.0))) + ")", e)
    if not e:
        return 0.0
    if not _EXPR_OK.match(e):
        raise GerberError(f"Недопустимое выражение в макро-апертуре: {expr!r}")
    try:
        return float(eval(e, {"__builtins__": {}}, {}))  # noqa: S307 - whitelisted arithmetic only
    except Exception as exc:
        raise GerberError(f"Ошибка в выражении макро-апертуры {expr!r}: {exc}") from exc


@dataclass
class Macro:
    name: str
    statements: List[str]


@dataclass
class Aperture:
    code: int
    kind: str            # C, R, O, P or M (macro)
    params: List[float]
    macro: Optional[Macro] = None
    unit: float = 1.0      # mm per file unit, applied to macro geometry

    def stroke_width(self) -> float:
        p = self.params
        if self.kind == "C" and p:
            return p[0]
        if self.kind in ("R", "O") and len(p) >= 2:
            return min(p[0], p[1])
        if self.kind == "P" and p:
            return p[0]
        shapes = self.shapes_at(0.0, 0.0, [])
        if shapes:
            xs = [s.bbox() for s in shapes]
            return min(max(b[2] for b in xs) - min(b[0] for b in xs), max(b[3] for b in xs) - min(b[1] for b in xs))
        return 0.0

    def stroke_radius(self) -> float:
        """Conservative radius of the area swept when this aperture is dragged."""
        p = self.params
        if self.kind == "C" and p:
            return p[0] / 2.0
        if self.kind in ("R", "O") and len(p) >= 2:
            return math.hypot(p[0], p[1]) / 2.0
        if self.kind == "P" and p:
            return p[0] / 2.0
        shapes = self.shapes_at(0.0, 0.0, [])
        best = 0.0
        for s in shapes:
            x0, y0, x1, y1 = s.bbox()
            best = max(best, math.hypot(x0, y0), math.hypot(x1, y1), math.hypot(x0, y1), math.hypot(x1, y0))
        return best

    def shapes_at(self, x: float, y: float, warnings: List[str]) -> list:
        p = self.params
        k = self.kind
        if k == "C":
            return [Circle(x, y, (p[0] if p else 0.0) / 2.0)]
        if k == "R":
            return [rect_polygon(x, y, p[0], p[1])]
        if k == "O":
            w, h = p[0], p[1]
            if abs(w - h) < 1e-9:
                return [Circle(x, y, w / 2.0)]
            if w > h:
                d = (w - h) / 2.0
                return [Capsule(x - d, y, x + d, y, h / 2.0)]
            d = (h - w) / 2.0
            return [Capsule(x, y - d, x, y + d, w / 2.0)]
        if k == "P":
            rot = p[2] if len(p) >= 3 else 0.0
            return [regular_polygon(x, y, p[0], p[1], rot)]
        if k == "M" and self.macro is not None:
            return _macro_shapes(self.macro, p, x, y, warnings, self.unit)
        return []


def _macro_shapes(macro: Macro, params: List[float], x: float, y: float, warnings: List[str], scale: float = 1.0) -> list:
    """Macro geometry is in file units; `scale` converts it to mm."""
    variables: Dict[int, float] = {i + 1: v for i, v in enumerate(params)}
    out: list = []

    def place(px: float, py: float, rot: float) -> Point:
        rx, ry = rotate_point(px, py, rot)
        return (rx * scale + x, ry * scale + y)

    for raw in macro.statements:
        st = raw.strip()
        if not st:
            continue
        if st.startswith("0") and (len(st) == 1 or not st[1].isdigit()) and not st.startswith("0,"):
            continue  # comment primitive
        if st.startswith("$") and "=" in st:
            name, expr = st.split("=", 1)
            variables[int(name.strip()[1:])] = _eval_expr(expr, variables)
            continue
        parts = [s.strip() for s in st.split(",")]
        try:
            code = int(parts[0])
        except ValueError:
            warnings.append(f"Макро {macro.name}: непонятная запись {st[:40]!r} пропущена")
            continue
        a = [_eval_expr(s, variables) for s in parts[1:] if s != ""]
        if code in (6, 7):  # moire / thermal (no exposure parameter): approximated by the outer circle
            cx, cy = place(a[0], a[1], 0.0)
            out.append(Circle(cx, cy, a[2] * scale / 2.0))
            warnings.append(f"Макро {macro.name}: примитив {code} заменён внешней окружностью")
            continue
        exposure = a[0] if a else 1.0
        if exposure == 0:
            warnings.append(f"Макро {macro.name}: примитив с выключенной экспозицией пропущен")
            continue
        if code == 1:  # circle: exp, diameter, cx, cy[, rot]
            rot = a[4] if len(a) > 4 else 0.0
            cx, cy = place(a[2], a[3], rot)
            out.append(Circle(cx, cy, a[1] * scale / 2.0))
        elif code in (2, 20):  # vector line: exp, width, x1, y1, x2, y2, rot
            w, x1, y1, x2, y2 = a[1], a[2], a[3], a[4], a[5]
            rot = a[6] if len(a) > 6 else 0.0
            ln = math.hypot(x2 - x1, y2 - y1)
            if ln < 1e-12:
                continue
            nx, ny = -(y2 - y1) / ln * w / 2.0, (x2 - x1) / ln * w / 2.0
            pts = [(x1 + nx, y1 + ny), (x2 + nx, y2 + ny), (x2 - nx, y2 - ny), (x1 - nx, y1 - ny)]
            out.append(Polygon([place(px, py, rot) for px, py in pts]))
        elif code == 21:  # centre line: exp, width, height, cx, cy, rot
            w, h, cx, cy = a[1], a[2], a[3], a[4]
            rot = a[5] if len(a) > 5 else 0.0
            pts = [(cx - w / 2, cy - h / 2), (cx + w / 2, cy - h / 2), (cx + w / 2, cy + h / 2), (cx - w / 2, cy + h / 2)]
            out.append(Polygon([place(px, py, rot) for px, py in pts]))
        elif code == 22:  # lower-left line (legacy): exp, width, height, x, y, rot
            w, h, lx, ly = a[1], a[2], a[3], a[4]
            rot = a[5] if len(a) > 5 else 0.0
            pts = [(lx, ly), (lx + w, ly), (lx + w, ly + h), (lx, ly + h)]
            out.append(Polygon([place(px, py, rot) for px, py in pts]))
        elif code == 4:  # outline: exp, n, x0, y0, ..., xn, yn, rot
            n = int(round(a[1]))
            coords = a[2:2 + 2 * (n + 1)]
            rot = a[2 + 2 * (n + 1)] if len(a) > 2 + 2 * (n + 1) else 0.0
            pts = [place(coords[i], coords[i + 1], rot) for i in range(0, len(coords) - 1, 2)]
            if len(pts) >= 3:
                out.append(Polygon(pts))
        elif code == 5:  # polygon: exp, vertices, cx, cy, diameter, rot
            rot = a[5] if len(a) > 5 else 0.0
            cx, cy = place(a[2], a[3], rot)
            out.append(regular_polygon(cx, cy, a[4] * scale, a[1], rot))
        else:
            warnings.append(f"Макро {macro.name}: примитив {code} не поддерживается и пропущен")
    return out


# ----------------------------------------------------------------------------- parser

_WORD = re.compile(r"^(?:G(\d+))?(?:X([+-]?[\d.]+))?(?:Y([+-]?[\d.]+))?(?:I([+-]?[\d.]+))?(?:J([+-]?[\d.]+))?(?:D(\d+))?$")


def _arc_points(start: Point, end: Point, center: Point, clockwise: bool, full_circle: bool, max_seg: float = 0.1) -> List[Point]:
    cx, cy = center
    r0 = math.hypot(start[0] - cx, start[1] - cy)
    r1 = math.hypot(end[0] - cx, end[1] - cy)
    a0 = math.atan2(start[1] - cy, start[0] - cx)
    a1 = math.atan2(end[1] - cy, end[0] - cx)
    if full_circle:
        sweep = 2 * math.pi
    elif clockwise:
        sweep = a0 - a1
        if sweep <= 1e-12:
            sweep += 2 * math.pi
    else:
        sweep = a1 - a0
        if sweep <= 1e-12:
            sweep += 2 * math.pi
    r = max(r0, r1)
    n = max(2, int(math.ceil(sweep * max(r, 1e-6) / max_seg)), int(math.ceil(sweep / math.radians(10))))
    pts: List[Point] = []
    for k in range(1, n + 1):
        t = k / n
        a = a0 - sweep * t if clockwise else a0 + sweep * t
        rr = r0 + (r1 - r0) * t
        pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    pts[-1] = end
    return pts


def _single_quadrant_center(start: Point, end: Point, i: float, j: float, clockwise: bool) -> Point:
    best = None
    for si in (1, -1):
        for sj in (1, -1):
            c = (start[0] + si * abs(i), start[1] + sj * abs(j))
            r0 = math.hypot(start[0] - c[0], start[1] - c[1])
            r1 = math.hypot(end[0] - c[0], end[1] - c[1])
            a0 = math.atan2(start[1] - c[1], start[0] - c[0])
            a1 = math.atan2(end[1] - c[1], end[0] - c[0])
            sweep = (a0 - a1) if clockwise else (a1 - a0)
            sweep %= 2 * math.pi
            if sweep > math.pi / 2 + 1e-6:
                continue
            err = abs(r0 - r1)
            if best is None or err < best[0]:
                best = (err, c)
    if best is None:
        return (start[0] + i, start[1] + j)
    return best[1]


def parse_gerber(text: str, name: str = "") -> GerberLayer:
    layer = GerberLayer(name=name)
    warn = layer.warnings
    apertures: Dict[int, Aperture] = {}
    macros: Dict[str, Macro] = {}
    int_d, dec_d, zero_mode, incremental = 4, 6, "L", False
    fs_seen = False
    unit = 1.0  # mm per file unit
    cur_ap: Optional[Aperture] = None
    x = y = 0.0
    interp = 1  # 1 linear, 2 cw, 3 ccw
    quadrant = None  # 74 or 75
    clear = False
    in_region = False
    region_contour: List[Point] = []
    stroke_pts: List[Point] = []
    stroke_ap: Optional[Aperture] = None
    clear_warned = False

    def flush_stroke():
        nonlocal stroke_pts, stroke_ap
        if len(stroke_pts) >= 2 and stroke_ap is not None and not clear:
            layer.strokes.append(Stroke(stroke_pts, stroke_ap.stroke_width(), stroke_ap.stroke_radius()))
        stroke_pts = []
        stroke_ap = None

    def flush_contour():
        nonlocal region_contour
        if len(region_contour) >= 3 and not clear:
            layer.regions.append(region_contour)
        region_contour = []

    def number(s: str) -> float:
        if "." in s:
            v = float(s)
        else:
            sign = -1.0 if s.startswith("-") else 1.0
            digits = s.lstrip("+-")
            if zero_mode == "T":
                digits = digits.ljust(int_d + dec_d, "0")
            v = sign * int(digits or "0") / (10 ** dec_d)
        return v * unit

    def coord(s: Optional[str], prev: float) -> float:
        if s is None:
            return prev
        v = number(s)
        return prev + v if incremental else v

    pos = 0
    n = len(text)
    while pos < n:
        ch = text[pos]
        if ch in " \r\n\t":
            pos += 1
            continue
        if ch == "%":
            end = text.find("%", pos + 1)
            if end < 0:
                raise GerberError("Gerber: незакрытый блок %…%")
            block = text[pos + 1:end]
            pos = end + 1
            body = block.replace("\r", "").replace("\n", "")
            if body.startswith("AM"):
                parts = body[2:].split("*")
                macros[parts[0].strip()] = Macro(parts[0].strip(), [p for p in parts[1:] if p.strip()])
                continue
            for cmd in [c.strip() for c in body.split("*") if c.strip()]:
                if cmd.startswith("FS"):
                    m = re.match(r"FS([LTD]?)([AI]?)(?:N\d+)?(?:G\d+)?X(\d)(\d)Y(\d)(\d)", cmd)
                    if not m:
                        raise GerberError(f"Gerber: не понимаю формат координат {cmd!r}")
                    zero_mode = m.group(1) or "L"
                    if zero_mode == "D":
                        zero_mode = "L"
                    incremental = m.group(2) == "I"
                    int_d, dec_d = int(m.group(3)), int(m.group(4))
                    fs_seen = True
                elif cmd.startswith("MO"):
                    unit = 25.4 if cmd[2:4] == "IN" else 1.0
                elif cmd.startswith("ADD"):
                    m = re.match(r"ADD(\d+)([A-Za-z_.$][\w.$\-]*)(?:,(.*))?$", cmd)
                    if not m:
                        warn.append(f"Апертура {cmd[:30]!r} не распознана")
                        continue
                    code = int(m.group(1))
                    kind_name = m.group(2)
                    raw_params = [p for p in (m.group(3) or "").split("X") if p != ""]
                    params = [float(p) for p in raw_params]
                    if kind_name in ("C", "R", "O", "P"):
                        scaled = [v * unit for v in params]
                        if kind_name == "P" and len(params) >= 2:
                            scaled = [params[0] * unit, params[1]] + params[2:3]
                        apertures[code] = Aperture(code, kind_name, scaled)
                    elif kind_name in macros:
                        apertures[code] = Aperture(code, "M", params, macros[kind_name], unit)
                    else:
                        warn.append(f"Апертура D{code}: неизвестный тип {kind_name}")
                elif cmd.startswith("LP"):
                    clear = cmd[2:3] == "C"
                    if clear and not clear_warned:
                        warn.append("В слое есть объекты с полярностью Clear — они пропущены")
                        clear_warned = True
                elif cmd.startswith("SR"):
                    if cmd not in ("SR", "SRX1Y1I0J0"):
                        warn.append("Step & Repeat (%SR) не поддерживается — повторения не развёрнуты")
                # %IP, %OF, %SF, %IN, %LN, %TF, %TA, %TO, %TD and others do not change geometry here
            continue

        end = text.find("*", pos)
        if end < 0:
            break
        word = text[pos:end].replace("\r", "").replace("\n", "").strip()
        pos = end + 1
        if not word:
            continue
        if word.startswith("G04") or word.startswith("G4 "):
            continue
        if word in ("M02", "M00", "M01"):
            break
        if word.startswith("G54"):
            word = word[3:]
        if word.startswith("G55"):
            word = word[3:]
        m = _WORD.match(word)
        if not m:
            warn.append(f"Непонятная команда {word[:30]!r} пропущена")
            continue
        g, sx, sy, si, sj, d = m.groups()
        if g is not None:
            gi = int(g)
            if gi in (1, 2, 3):
                interp = gi
            elif gi in (74, 75):
                quadrant = gi
            elif gi == 36:
                flush_stroke()
                in_region = True
                region_contour = []
            elif gi == 37:
                flush_contour()
                in_region = False
            elif gi == 70:
                unit = 25.4
            elif gi == 71:
                unit = 1.0
            elif gi == 90:
                incremental = False
            elif gi == 91:
                incremental = True
        if d is not None and int(d) >= 10:
            flush_stroke()
            cur_ap = apertures.get(int(d))
            if cur_ap is None:
                warn.append(f"Выбрана неописанная апертура D{d}")
            continue
        if sx is None and sy is None and d is None:
            continue
        nx = coord(sx, x) if sx is not None else x
        ny = coord(sy, y) if sy is not None else y
        if d is None:
            dcode = 1 if (sx is not None or sy is not None) else None
            if dcode is None:
                continue
        else:
            dcode = int(d)
        if dcode == 2:
            if in_region:
                flush_contour()
                region_contour = [(nx, ny)]
            else:
                flush_stroke()
            x, y = nx, ny
            continue
        if dcode == 3:
            flush_stroke()
            if cur_ap is not None and not clear:
                shapes = cur_ap.shapes_at(nx, ny, warn)
                if shapes:
                    layer.flashes.append(shapes)
                    layer.flash_points.append((nx, ny))
                    layer.flash_widths.append(cur_ap.stroke_width())
            x, y = nx, ny
            continue
        # D01: draw
        if interp == 1:
            seg = [(nx, ny)]
        else:
            i_off = number(si) if si is not None else 0.0
            j_off = number(sj) if sj is not None else 0.0
            clockwise = interp == 2
            if quadrant == 74:
                center = _single_quadrant_center((x, y), (nx, ny), i_off, j_off, clockwise)
                full = False
            else:
                center = (x + i_off, y + j_off)
                full = math.hypot(nx - x, ny - y) < 1e-9
            seg = _arc_points((x, y), (nx, ny), center, clockwise, full)
        if in_region:
            if not region_contour:
                region_contour = [(x, y)]
            region_contour.extend(seg)
        else:
            if cur_ap is None:
                warn.append("Линия без выбранной апертуры пропущена")
            else:
                if stroke_ap is not cur_ap or not stroke_pts:
                    flush_stroke()
                    stroke_ap = cur_ap
                    stroke_pts = [(x, y)]
                stroke_pts.extend(seg)
        x, y = nx, ny
    flush_stroke()
    if in_region:
        flush_contour()
    if not fs_seen:
        warn.append("В файле нет %FS — использован формат по умолчанию 4.6")
    # Deduplicate warnings while keeping order.
    layer.warnings = list(dict.fromkeys(layer.warnings))
    return layer
