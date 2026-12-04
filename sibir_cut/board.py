"""Printed circuit board model built from a Gerber/Excellon set (EasyEDA, KiCad and similar).

Coordinates stay in Gerber space: millimetres, Y pointing up (EasyEDA exports negative Y, that is fine).
A SideView is what the pen sees on one side: the bottom side is mirrored left-right (view from below).
"""
from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

from .excellon import DrillFile, Hole, parse_excellon
from .gerber import GerberLayer, Stroke, parse_gerber

Point = Tuple[float, float]

LAYER_KINDS = ("silk_top", "silk_bottom", "mask_top", "mask_bottom", "outline")

# Name fragments (lower case) and extensions for layer detection. The first match wins.
_NAME_RULES = [
    ("silk_top", ("topsilkscreen", "f_silkscreen", "f.silkscreen", "silkscreen_top", "top_silk", "topsilk", "f_silks", "f.silks"), (".gto",)),
    ("silk_bottom", ("bottomsilkscreen", "b_silkscreen", "b.silkscreen", "silkscreen_bottom", "bottom_silk", "bottomsilk", "b_silks", "b.silks"), (".gbo",)),
    ("mask_top", ("topsoldermask", "f_mask", "f.mask", "soldermask_top", "top_mask", "topmask"), (".gts",)),
    ("mask_bottom", ("bottomsoldermask", "b_mask", "b.mask", "soldermask_bottom", "bottom_mask", "bottommask"), (".gbs",)),
    ("outline", ("boardoutline", "edge_cuts", "edge.cuts", "outline", "profile"), (".gko", ".gm1", ".gml", ".gm")),
]
_X2_FUNCTIONS = {
    "legend,top": "silk_top", "legend,bot": "silk_bottom",
    "soldermask,top": "mask_top", "soldermask,bot": "mask_bottom",
    "profile": "outline",
}
_DRILL_EXT = (".drl", ".xln", ".txt", ".drd", ".exc")


class BoardError(ValueError):
    pass


@dataclass
class Board:
    name: str = ""
    layers: Dict[str, GerberLayer] = field(default_factory=dict)
    holes: List[Hole] = field(default_factory=list)
    sources: Dict[str, str] = field(default_factory=dict)  # kind -> file name
    warnings: List[str] = field(default_factory=list)

    def layer(self, kind: str) -> GerberLayer:
        return self.layers.get(kind) or GerberLayer(name=kind)

    def bounds(self) -> Tuple[float, float, float, float]:
        for kind in ("outline", "mask_top", "mask_bottom", "silk_top", "silk_bottom"):
            b = self.layers.get(kind).bounds() if kind in self.layers else None
            if b:
                return b
        if self.holes:
            xs = [h.x for h in self.holes]
            ys = [h.y for h in self.holes]
            return (min(xs), min(ys), max(xs), max(ys))
        raise BoardError("Не удалось определить размеры платы: нет контура и других слоёв")

    def outline_paths(self) -> List[List[Point]]:
        layer = self.layers.get("outline")
        if layer is None:
            x0, y0, x1, y1 = self.bounds()
            return [[(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]]
        paths = [s.points for s in layer.strokes]
        paths += [c + [c[0]] for c in layer.regions]
        return paths

    def side(self, side: str) -> "SideView":
        if side not in ("top", "bottom"):
            raise BoardError(f"Сторона должна быть top или bottom, а не {side!r}")
        x0, _, x1, _ = self.bounds()
        mirror = side == "bottom"

        def fn(x: float, y: float) -> Point:
            return ((x0 + x1) - x, y) if mirror else (x, y)

        silk = self.layer("silk_" + side)
        mask = self.layer("mask_" + side)
        strokes = [Stroke([fn(*p) for p in s.points], s.width, s.sweep_radius) for s in silk.strokes]
        # Silk regions are drawn by their outline; silk flashes (dots) become tiny paths.
        regions = [[fn(*p) for p in c] + [fn(*c[0])] for c in silk.regions]
        dots = [(fn(*p), w) for p, w in zip(silk.flash_points, silk.flash_widths)]
        pads = [s.mapped(fn) for s in mask.pad_shapes()]
        holes = [Hole(*fn(h.x, h.y), h.diameter, h.plated) for h in self.holes]
        outline = [[fn(*p) for p in path] for path in self.outline_paths()]
        return SideView(self, side, mirror, strokes, regions, dots, pads, holes, outline, fn)


@dataclass
class SideView:
    board: Board
    side: str
    mirrored: bool
    silk_strokes: List[Stroke]
    silk_regions: List[List[Point]]
    silk_dots: List[Tuple[Point, float]]
    pads: list
    holes: List[Hole]
    outline: List[List[Point]]
    to_view: object  # maps board (Gerber) coordinates to this view

    def to_board(self, x: float, y: float) -> Point:
        """Back to Gerber coordinates (the mirror is its own inverse)."""
        return self.to_view(x, y)

    def bounds(self) -> Tuple[float, float, float, float]:
        return self.board.bounds()


def registration_holes(holes: Sequence[Hole], min_diameter: float = 2.0) -> List[Hole]:
    """Mounting holes suitable for the paper crosses: non-plated first, then any large hole."""
    big = [h for h in holes if h.diameter >= min_diameter]
    npth = [h for h in big if h.plated is False]
    chosen = npth or big
    return sorted(chosen, key=lambda h: (round(-h.y, 3), round(h.x, 3)))


# ----------------------------------------------------------------------------- loading

def _classify(name: str, text: str) -> Optional[str]:
    base = Path(name).name.lower()
    head = text[:4000]
    if "M48" in head[:200] or (base.endswith(_DRILL_EXT) and ("T01" in head or "M48" in head)):
        return "drill"
    if "%FS" not in head and "G04" not in head and "%MO" not in head:
        return None
    low = head.lower().replace(" ", "")
    for key, kind in _X2_FUNCTIONS.items():
        if "%tf.filefunction," + key in low:
            return kind
    flat = base.replace("-", "_").replace(" ", "_")
    for kind, fragments, exts in _NAME_RULES:
        if any(f in flat for f in fragments):
            return kind
    for kind, fragments, exts in _NAME_RULES:
        if base.endswith(exts):
            return kind
    return None


def _decode(data: bytes) -> str:
    for enc in ("utf-8", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def load_board_files(files: Dict[str, bytes], name: str = "") -> Board:
    board = Board(name=name)
    drills: List[DrillFile] = []
    for fname, data in sorted(files.items()):
        text = _decode(data)
        kind = _classify(fname, text)
        if kind is None:
            continue
        if kind == "drill":
            drills.append(parse_excellon(text, Path(fname).name))
            continue
        if kind in board.layers:
            board.warnings.append(f"Слой {kind} встречается дважды, взят {board.sources[kind]}, пропущен {Path(fname).name}")
            continue
        layer = parse_gerber(text, Path(fname).name)
        board.layers[kind] = layer
        board.sources[kind] = Path(fname).name
        board.warnings.extend(f"{Path(fname).name}: {w}" for w in layer.warnings)
    for d in drills:
        board.holes.extend(d.holes)
        board.warnings.extend(d.warnings)
        board.sources.setdefault("drill", d.name)
        if d.name not in board.sources["drill"]:
            board.sources["drill"] += ", " + d.name
    if not board.layers and not board.holes:
        raise BoardError("В архиве не найдено ни одного слоя Gerber или файла сверловки")
    for kind, label in (("silk_top", "шелкография верха"), ("silk_bottom", "шелкография низа"),
                        ("mask_top", "маска верха"), ("mask_bottom", "маска низа"), ("outline", "контур платы")):
        if kind not in board.layers:
            board.warnings.append(f"Не найден слой: {label}")
    if not board.holes:
        board.warnings.append("Не найдены файлы сверловки — реперные отверстия придётся задать вручную")
    return board


def load_board(path: Union[str, Path]) -> Board:
    """Load a Gerber set from a .zip archive or a folder."""
    p = Path(path)
    files: Dict[str, bytes] = {}
    if p.is_dir():
        for f in p.rglob("*"):
            if f.is_file() and f.stat().st_size < 50_000_000:
                files[str(f.relative_to(p))] = f.read_bytes()
    elif p.is_file() and zipfile.is_zipfile(p):
        with zipfile.ZipFile(p) as z:
            for info in z.infolist():
                if not info.is_dir() and info.file_size < 50_000_000:
                    files[info.filename] = z.read(info)
    elif p.is_file():
        files[p.name] = p.read_bytes()
    else:
        raise BoardError(f"Не найден файл или папка: {path}")
    return load_board_files(files, p.stem)


def load_board_bytes(zip_bytes: bytes, name: str = "") -> Board:
    files: Dict[str, bytes] = {}
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        for info in z.infolist():
            if not info.is_dir():
                files[info.filename] = z.read(info)
    return load_board_files(files, name)
