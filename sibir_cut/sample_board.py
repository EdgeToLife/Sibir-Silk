"""A small synthetic board in EasyEDA-like Gerber/Excellon format, for tests and demos.

50 x 35 mm, Y negative like EasyEDA exports. Top side: a "T", a component outline drawn too close to
a pad pair (deliberate conflict), a far line, an arc, a filled triangle, a 0.3 mm dot; pads include
rectangles, a circle, an EasyEDA-style octagon macro and a rotated centre-line macro. Bottom side: an
"L" stored mirrored, as EasyEDA does. Three non-plated mounting holes 2.7 mm, placed asymmetrically.
"""
from __future__ import annotations

import io
import zipfile
from typing import Dict

WIDTH = 50.0
HEIGHT = 35.0
MOUNTING_HOLES = [(3.0, -3.0), (47.0, -4.0), (4.0, -32.0)]
PAD_PAIR = [(20.0, -15.0), (23.0, -15.0)]          # R 1.2 x 1.4
ROUND_PAD = (10.0, -10.0)                          # C 1.6, plated hole 0.8
OCTAGON_PAD = (30.0, -20.0)                        # macro, ~1.35 x 1.1
ROTATED_PAD = (36.0, -20.0)                        # macro 21: 1.0 x 2.0 rotated 90 -> 2.0 wide, 1.0 tall
ARC_CENTER = (40.0, -10.0)
ARC_RADIUS = 3.0
DOT = (30.0, -30.0)


def _c(v: float) -> str:
    return str(int(round(v * 100000)))


def _xy(x: float, y: float) -> str:
    return f"X{_c(x)}Y{_c(y)}"


_HEADER = (
    "G04 Layer: {layer}*\n"
    "G04 Sibir Silk synthetic test board*\n"
    "G04 Dimensions in millimeters *\n"
    "%FSLAX45Y45*%\n"
    "%MOMM*%\n\n"
)


def _outline() -> str:
    pts = [(0, 0), (WIDTH, 0), (WIDTH, -HEIGHT), (0, -HEIGHT), (0, 0)]
    body = "%ADD10C,0.2540*%\nD10*\n" + f"{_xy(*pts[0])}D02*\nG01*\n"
    body += "".join(f"{_xy(*p)}D01*\n" for p in pts[1:])
    return _HEADER.format(layer="BoardOutlineLayer") + body + "%LPD*%\nM02*\n"


def _top_silk() -> str:
    b = ["%ADD10C,0.1524*%", "%ADD11C,0.3000*%", "", "%LPD*%", "D10*"]
    # "T"
    b += [f"{_xy(5, -5)}D02*", "G01*", f"{_xy(9, -5)}D01*", f"{_xy(7, -5)}D02*", f"{_xy(7, -10)}D01*"]
    # Component outline around the pad pair, 0.5 mm from the pad edges in X and 0.4 mm in Y.
    rect = [(18.9, -13.9), (24.1, -13.9), (24.1, -16.1), (18.9, -16.1), (18.9, -13.9)]
    b += [f"{_xy(*rect[0])}D02*"] + [f"{_xy(*p)}D01*" for p in rect[1:]]
    # Far line, no pads around.
    b += [f"{_xy(35, -28)}D02*", f"{_xy(45, -28)}D01*"]
    # Quarter arc, counter-clockwise from (43,-10) to (40,-7), EasyEDA writes G75 after the arc.
    cx, cy = ARC_CENTER
    b += [f"{_xy(cx + ARC_RADIUS, cy)}D02*", "G03*", f"{_xy(cx, cy + ARC_RADIUS)}I{_c(-ARC_RADIUS)}J0D01*", "G75*", "G01*"]
    # Filled triangle (region).
    b += ["G36*", f"{_xy(10, -25)}D02*", "G01*", f"{_xy(13, -25)}D01*", f"{_xy(11.5, -22)}D01*", f"{_xy(10, -25)}D01*", "G37*"]
    # Pin-1 style dot: full circle of radius 0.15 drawn with a 0.3 mm aperture.
    b += ["D11*", "G75*", "G01", f"{_xy(DOT[0] + 0.15, DOT[1])}D02*", f"G03{_xy(DOT[0] + 0.15, DOT[1])}I{_c(-0.15)}J0D01*"]
    return _HEADER.format(layer="TopSilkscreenLayer") + "\n".join(b) + "\nM02*\n"


def _bottom_silk() -> str:
    # Stored mirrored, as EasyEDA does, so the "L" reads normally when the board is seen from below.
    b = ["%ADD10C,0.1524*%", "", "%LPD*%", "D10*",
         f"{_xy(WIDTH - 10, -25)}D02*", "G01*", f"{_xy(WIDTH - 10, -30)}D01*", f"{_xy(WIDTH - 13, -30)}D01*"]
    return _HEADER.format(layer="BottomSilkscreenLayer") + "\n".join(b) + "\nM02*\n"


_OCTAGON = ("%AMMACRO1*4,1,8,-0.646,-0.5508,-0.6758,-0.521,-0.6758,0.5211,-0.646,0.5508,0.646,0.5508,"
            "0.6758,0.5211,0.6758,-0.521,0.646,-0.5508,-0.646,-0.5508,0*%")


def _top_mask() -> str:
    b = [_OCTAGON, "%AMMACRO2*21,1,$1,$2,0,0,$3*%",
         "%ADD10R,1.2000X1.4000*%", "%ADD11C,1.6000*%", "%ADD12MACRO1*%", "%ADD13MACRO2,1.0X2.0X90.0*%", "%ADD14C,3.2000*%",
         "", "%LPD*%", "D10*"]
    b += [f"{_xy(*p)}D03*" for p in PAD_PAIR]
    b += ["D11*", f"{_xy(*ROUND_PAD)}D03*", "D12*", f"{_xy(*OCTAGON_PAD)}D03*", "D13*", f"{_xy(*ROTATED_PAD)}D03*", "D14*"]
    b += [f"{_xy(*p)}D03*" for p in MOUNTING_HOLES]
    return _HEADER.format(layer="TopSolderMaskLayer") + "\n".join(b) + "\nM02*\n"


def _bottom_mask() -> str:
    b = ["%ADD10C,1.6000*%", "%ADD11C,3.2000*%", "", "%LPD*%", "D10*", f"{_xy(*ROUND_PAD)}D03*", "D11*"]
    b += [f"{_xy(*p)}D03*" for p in MOUNTING_HOLES]
    return _HEADER.format(layer="BottomSolderMaskLayer") + "\n".join(b) + "\nM02*\n"


def _drill(holes, diameter: float, plated: bool) -> str:
    layer = "PTH_Through" if plated else "NPTH_Through"
    lines = ["M48", "METRIC,LZ,000.000", ";FILE_FORMAT=3:3", f";TYPE={'PLATED' if plated else 'NON_PLATED'}",
             f";Layer: {layer}", f"T01C{diameter:.3f}", "%", "G05", "G90", "T01"]
    for x, y in holes:
        sx = f"{'-' if x < 0 else ''}{abs(int(round(x * 1000))):06d}"
        sy = f"{'-' if y < 0 else ''}{abs(int(round(y * 1000))):06d}"
        lines.append(f"X{sx}Y{sy}")
    lines.append("M30")
    return "\n".join(lines) + "\n"


def sample_files() -> Dict[str, str]:
    return {
        "Gerber_BoardOutlineLayer.GKO": _outline(),
        "Gerber_TopSilkscreenLayer.GTO": _top_silk(),
        "Gerber_BottomSilkscreenLayer.GBO": _bottom_silk(),
        "Gerber_TopSolderMaskLayer.GTS": _top_mask(),
        "Gerber_BottomSolderMaskLayer.GBS": _bottom_mask(),
        "Drill_NPTH_Through.DRL": _drill(MOUNTING_HOLES, 2.7, False),
        "Drill_PTH_Through.DRL": _drill([ROUND_PAD], 0.8, True),
    }


def sample_zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in sample_files().items():
            z.writestr(name, text)
    return buf.getvalue()
