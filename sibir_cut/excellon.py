"""Excellon drill file reader (holes only; routed slots are reported as warnings)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class Hole:
    x: float
    y: float
    diameter: float
    plated: Optional[bool] = None  # None when the file does not say


@dataclass
class DrillFile:
    name: str = ""
    holes: List[Hole] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


def parse_excellon(text: str, name: str = "") -> DrillFile:
    out = DrillFile(name=name)
    unit = 1.0            # mm per file unit
    metric = True
    zeros = "LZ"          # LZ: leading zeros kept (trailing may be omitted); TZ: trailing kept
    int_d: Optional[int] = None
    dec_d: Optional[int] = None
    plated: Optional[bool] = None
    lname = name.lower()
    if "npth" in lname or "non_plated" in lname or "non-plated" in lname:
        plated = False
    tools: Dict[str, float] = {}
    tool: Optional[str] = None
    x = y = 0.0
    in_header = False
    slot_warned = route_warned = False

    def fmt_digits():
        if int_d is not None and dec_d is not None:
            return int_d, dec_d
        return (3, 3) if metric else (2, 4)

    def number(s: str) -> float:
        if "." in s:
            return float(s) * unit
        sign = -1.0 if s.startswith("-") else 1.0
        digits = s.lstrip("+-")
        i_d, d_d = fmt_digits()
        if zeros == "LZ":
            digits = digits.ljust(i_d + d_d, "0")
        return sign * int(digits or "0") / (10 ** d_d) * unit

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith(";"):
            low = line.lower()
            m = re.search(r"file_format\s*=\s*(\d+)\s*:\s*(\d+)", low)
            if m:
                int_d, dec_d = int(m.group(1)), int(m.group(2))
            if "type=non_plated" in low.replace(" ", ""):
                plated = False
            elif "type=plated" in low.replace(" ", ""):
                plated = True
            continue
        up = line.upper()
        if up == "M48":
            in_header = True
            continue
        if up in ("%", "M95"):
            in_header = False
            continue
        if up.startswith("METRIC") or up.startswith("INCH"):
            metric = up.startswith("METRIC")
            unit = 1.0 if metric else 25.4
            parts = up.split(",")
            for p in parts[1:]:
                if p in ("LZ", "TZ"):
                    zeros = p
                elif re.fullmatch(r"0+\.0+", p):
                    a, b = p.split(".")
                    if int_d is None:
                        int_d, dec_d = len(a), len(b)
            continue
        if up in ("M71",):
            metric, unit = True, 1.0
            continue
        if up in ("M72",):
            metric, unit = False, 25.4
            continue
        m = re.match(r"^T(\d+)(?:F[\d.]+)?(?:S[\d.]+)?C([\d.]+)", up)
        if m:
            tools[str(int(m.group(1)))] = float(m.group(2)) * unit
            continue
        m = re.match(r"^T(\d+)$", up)
        if m and not in_header:
            tool = str(int(m.group(1)))
            if tool == "0":
                tool = None
            continue
        if up.startswith(("G00", "G01", "G02", "G03", "M15", "M16", "M17")):
            if not route_warned:
                out.warnings.append(f"{name}: фрезеровка (G00/G01/M15) пропущена")
                route_warned = True
            continue
        m = re.match(r"^(?:X([+-]?[\d.]+))?(?:Y([+-]?[\d.]+))?(G85)?(?:X([+-]?[\d.]+))?(?:Y([+-]?[\d.]+))?$", up)
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                x = number(m.group(1))
            if m.group(2):
                y = number(m.group(2))
            d = tools.get(tool or "", 0.0)
            if m.group(3):
                if not slot_warned:
                    out.warnings.append(f"{name}: пазы (G85) учтены только начальной точкой")
                    slot_warned = True
            if tool is None or d <= 0:
                out.warnings.append(f"{name}: отверстие без выбранного инструмента пропущено")
                continue
            out.holes.append(Hole(x, y, d, plated))
            continue
        # G05, G90, M30, ICI, VER, FMAT and other commands do not change hole geometry here.
    out.warnings = list(dict.fromkeys(out.warnings))
    return out
