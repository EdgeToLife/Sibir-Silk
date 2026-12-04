from __future__ import annotations
from dataclasses import dataclass, field, asdict, fields
import base64
from typing import List, Tuple, Dict, Any, Optional

Point = Tuple[float, float]
Path = List[Point]

@dataclass
class PrinterProfile:
    name: str = "Bambu Lab A1 + UMTS"
    bed_width: float = 256.0
    bed_height: float = 256.0
    margin_left: float = 5.0
    margin_right: float = 5.0
    margin_bottom: float = 5.0
    margin_top: float = 5.0
    # Physical tool-tip offset relative to the nozzle:
    # tool_tip = nozzle + offset. Therefore CAM moves the nozzle to
    # desired_tool_point - offset.
    tool_offset_x: float = 0.0
    tool_offset_y: float = 0.0
    tool_offset_version: int = 2
    # Persistent pen calibration. "z" is the first-contact Z (without pressure).
    # The dictionary layout is kept from Sibir Cut so saved LAN profiles load as-is.
    tool_calibrations: Dict[str, Dict[str, Any]] = field(default_factory=lambda: {
        "pen": {"offset_x": 0.0, "offset_y": 0.0, "z": 0.0, "safe_z": 5.0, "xy_calibrated": False, "z_calibrated": False, "calibrated": False},
    })
    work_z: float = 0.0
    safe_z: float = 5.0
    # Z calibration v2: work_z means FIRST CONTACT, not drawing pressure.
    z_calibration_version: int = 2
    # Accessible front-edge parking point used for installing/removing UMTS.
    park_x: float = 230.0
    park_y: float = 10.0
    manual_home_required: bool = True
    # Bambu firmware M400 U1 always parks in its own pause/wiper location.
    # UMTS therefore uses an in-place timed service hold at park_x/park_y.
    service_wait_version: int = 3
    install_wait_seconds: float = 30.0
    remove_wait_seconds: float = 30.0
    max_work_speed: float = 120.0  # mm/s
    max_travel_speed: float = 200.0
    max_accel: float = 3000.0
    min_z: float = 0.0
    max_z: float = 256.0
    calibrated: bool = False
    pause_gcode: str = "M400 S{install_wait_seconds:.0f}"
    start_template: str = (
        "; SIBIR CUT UMTS START V3\n"
        "; IMPORTANT: HOME THE PRINTER MANUALLY WITH UMTS REMOVED BEFORE STARTING THIS JOB\n"
        "; No firmware pause command is used: M400 U1 would move the head to the wiper area.\n"
        "M104 S0\n"
        "M140 S0\n"
        "G90\n"
        "G1 Z{safe_z:.3f} F600\n"
        "; MOVE TO ACCESSIBLE FRONT EDGE FOR UMTS INSTALLATION\n"
        "G1 X{park_x:.3f} Y{park_y:.3f} F6000\n"
        "M400\n"
        "; INSTALL UMTS NOW - HEAD REMAINS HERE DURING THIS TIMED HOLD\n"
        "M400 S{install_wait_seconds:.0f}\n"
        "G90\n"
        "G1 Z{safe_z:.3f} F600\n"
    )
    end_template: str = (
        "G1 Z{safe_z:.3f} F600\n"
        "G1 X{park_x:.3f} Y{park_y:.3f} F6000\n"
        "M400\n"
        "; REMOVE UMTS NOW - HEAD REMAINS HERE DURING THIS TIMED HOLD\n"
        "M400 S{remove_wait_seconds:.0f}\n"
        "; END SIBIR CUT JOB\n"
    )

    def get_tool_calibration(self, key: str = "pen") -> Dict[str, Any]:
        if key != "pen":
            raise ValueError("only the pen tool is supported")
        base ={"offset_x": 0.0, "offset_y": 0.0, "z": 0.0, "safe_z": 5.0, "xy_calibrated": False, "z_calibrated": False, "calibrated": False}
        raw = self.tool_calibrations.get(key, {}) if isinstance(self.tool_calibrations, dict) else {}
        if isinstance(raw, dict):
            base.update(raw)
        for k in ("offset_x", "offset_y", "z", "safe_z"):
            try: base[k] = float(base.get(k, 0.0))
            except Exception: base[k] = 0.0 if k != "safe_z" else 5.0
        if "xy_calibrated" not in raw and base.get("calibrated"): base["xy_calibrated"] = True
        if "z_calibrated" not in raw and base.get("calibrated"): base["z_calibrated"] = True
        base["xy_calibrated"] = bool(base.get("xy_calibrated", False))
        base["z_calibrated"] = bool(base.get("z_calibrated", False))
        base["calibrated"] = bool(base["xy_calibrated"] and base["z_calibrated"])
        return base

    def set_tool_calibration(
        self, key: str, *, offset_x=None, offset_y=None, z=None, safe_z=None,
        xy_calibrated=None, z_calibrated=None, calibrated=None
    ) -> Dict[str, Any]:
        if key != "pen":
            raise ValueError("only the pen tool is supported")
        if not isinstance(self.tool_calibrations, dict):
            self.tool_calibrations = {}
        cur = self.get_tool_calibration(key)
        if offset_x is not None: cur["offset_x"] = float(offset_x)
        if offset_y is not None: cur["offset_y"] = float(offset_y)
        if z is not None: cur["z"] = float(z)
        if safe_z is not None: cur["safe_z"] = float(safe_z)
        if xy_calibrated is not None: cur["xy_calibrated"] = bool(xy_calibrated)
        if z_calibrated is not None: cur["z_calibrated"] = bool(z_calibrated)
        if calibrated is not None:
            cur["xy_calibrated"] = bool(calibrated)
            cur["z_calibrated"] = bool(calibrated)
        cur["calibrated"] = bool(cur.get("xy_calibrated") and cur.get("z_calibrated"))
        self.tool_calibrations[key] = cur
        return dict(cur)

    def apply_tool_calibration(self) -> Dict[str, Any]:
        cur = self.get_tool_calibration("pen")
        self.tool_offset_x = float(cur["offset_x"])
        self.tool_offset_y = float(cur["offset_y"])
        self.work_z = float(cur["z"])
        self.safe_z = float(cur["safe_z"])
        self.calibrated = bool(cur["calibrated"])
        return cur

    @property
    def safe_bounds(self):
        return (
            self.margin_left,
            self.margin_bottom,
            self.bed_width - self.margin_right,
            self.bed_height - self.margin_top,
        )

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]):
        data=dict(d or {})
        had_z_v2=('z_calibration_version' in data and int(data.get('z_calibration_version') or 0)>=2)
        had_offset_v2=('tool_offset_version' in data and int(data.get('tool_offset_version') or 0)>=2)
        had_tool_calibrations=isinstance(data.get('tool_calibrations'),dict)
        had_service_v2=('service_wait_version' in data and int(data.get('service_wait_version') or 0)>=2)
        had_service_v3=('service_wait_version' in data and int(data.get('service_wait_version') or 0)>=3)
        obj=cls(**data)
        if not had_offset_v2:
            # Up to 0.2.15 the generator added tool_offset to XY, although the
            # UI described it as "tool tip relative to nozzle". Negate legacy
            # values so existing physical nozzle trajectories stay unchanged,
            # then use the physically correct convention from v2 onward.
            obj.tool_offset_x = -float(obj.tool_offset_x)
            obj.tool_offset_y = -float(obj.tool_offset_y)
            obj.tool_offset_version = 2
        if not had_tool_calibrations and obj.calibrated:
            legacy = {
                "offset_x": float(obj.tool_offset_x),
                "offset_y": float(obj.tool_offset_y),
                "z": float(obj.work_z),
                "safe_z": float(obj.safe_z),
                "xy_calibrated": True,
                "z_calibrated": True,
                "calibrated": True,
            }
            obj.tool_calibrations = {"pen": dict(legacy)}
        else:
            # Fill missing keys from defaults. Knife calibrations from Sibir Cut
            # profiles are dropped: only the pen is supported.
            merged = cls().tool_calibrations
            if isinstance(obj.tool_calibrations, dict) and isinstance(obj.tool_calibrations.get("pen"), dict):
                merged["pen"].update(obj.tool_calibrations["pen"])
            obj.tool_calibrations = merged
        if not had_z_v2:
            # Previous builds stored work_z as an arbitrary pressed working Z.
            # Keep legacy XY information, but force Z re-calibration so an old
            # pressed Z cannot be mistaken for first-contact Z.
            obj.calibrated=False
            obj.z_calibration_version=2
            cur=obj.get_tool_calibration("pen")
            obj.set_tool_calibration(
                "pen",
                offset_x=cur["offset_x"],offset_y=cur["offset_y"],
                z=cur["z"],safe_z=cur["safe_z"],
                xy_calibrated=cur.get("xy_calibrated",False),
                z_calibrated=False,
            )

        # Migrate the legacy pre-Sibir Cut default profile. Older builds parked at
        # X20/Y240 and executed G28 inside the print job. On A1 this is a poor
        # fit for UMTS because the service/start sequence can occupy the
        # purge/wipe area and delay installation. The old brand signature is
        # encoded only so old project files remain compatible without exposing
        # obsolete branding in current source/UI.
        legacy_brand = base64.b64decode("Tk9WQVRFQ0ggQ1VU").decode("ascii")
        old_default_start = (
            f"; {legacy_brand} SAFE START\n"
            "; UMTS MUST BE REMOVED BEFORE HOMING\n"
            "G90\n"
            "G28\n"
            "G90\n"
            "G1 Z{safe_z:.3f} F600\n"
            "G1 X{park_x:.3f} Y{park_y:.3f} F6000\n"
            "M400\n"
            "; INSTALL UMTS, THEN RESUME\n"
            "M400 U1\n"
            "G90\n"
            "G1 Z{safe_z:.3f} F600\n"
        )
        defaults=cls()
        if obj.start_template == old_default_start:
            obj.start_template=defaults.start_template
            obj.manual_home_required=True
        if not had_service_v2 or 'M400 U1' in obj.start_template or 'M400 U1' in obj.end_template:
            # Firmware pause M400 U1 ignores our XY park and relocates the toolhead
            # to Bambu's pause/wiper area. Migrate old profiles to an in-place timed hold.
            obj.start_template=defaults.start_template
            obj.end_template=defaults.end_template
            obj.pause_gcode=defaults.pause_gcode
            obj.service_wait_version=3
            if float(getattr(obj,'install_wait_seconds',0) or 0)<=0: obj.install_wait_seconds=30.0
            if float(getattr(obj,'remove_wait_seconds',0) or 0)<=0: obj.remove_wait_seconds=30.0
        if not had_service_v3:
            # 0.2.9 shipped with very long default service holds (300/180 s).
            # Shorten only those legacy defaults; preserve any user-custom value.
            if abs(float(getattr(obj,'install_wait_seconds',0) or 0)-300.0)<1e-9: obj.install_wait_seconds=30.0
            if abs(float(getattr(obj,'remove_wait_seconds',0) or 0)-180.0)<1e-9: obj.remove_wait_seconds=30.0
            obj.service_wait_version=3
        # Rebrand only untouched 0.2.10 default templates. Custom user G-code
        # is preserved exactly as entered.
        legacy_brand_start_v3 = (
            f"; {legacy_brand} UMTS START V3\n"
            "; IMPORTANT: HOME THE PRINTER MANUALLY WITH UMTS REMOVED BEFORE STARTING THIS JOB\n"
            "; No firmware pause command is used: M400 U1 would move the head to the wiper area.\n"
            "M104 S0\n"
            "M140 S0\n"
            "G90\n"
            "G1 Z{safe_z:.3f} F600\n"
            "; MOVE TO ACCESSIBLE FRONT EDGE FOR UMTS INSTALLATION\n"
            "G1 X{park_x:.3f} Y{park_y:.3f} F6000\n"
            "M400\n"
            "; INSTALL UMTS NOW - HEAD REMAINS HERE DURING THIS TIMED HOLD\n"
            "M400 S{install_wait_seconds:.0f}\n"
            "G90\n"
            "G1 Z{safe_z:.3f} F600\n"
        )
        legacy_brand_end_v3 = (
            "G1 Z{safe_z:.3f} F600\n"
            "G1 X{park_x:.3f} Y{park_y:.3f} F6000\n"
            "M400\n"
            "; REMOVE UMTS NOW - HEAD REMAINS HERE DURING THIS TIMED HOLD\n"
            "M400 S{remove_wait_seconds:.0f}\n"
            f"; END {legacy_brand} JOB\n"
        )
        if obj.start_template == legacy_brand_start_v3: obj.start_template=defaults.start_template
        if obj.end_template == legacy_brand_end_v3: obj.end_template=defaults.end_template
        if ((abs(obj.park_x-20.0)<1e-9 and abs(obj.park_y-240.0)<1e-9)
                or (abs(obj.park_x-128.0)<1e-9 and abs(obj.park_y-10.0)<1e-9)):
            obj.park_x=230.0
            obj.park_y=10.0
        return obj


@dataclass
class PenSettings:
    """Pen/marker job settings. Drawing Z is derived from calibrated first-contact Z:
    work = contact - press_depth, safe = contact + lift_height."""
    name: str = "Маркер"
    work_speed: float = 30.0
    travel_speed: float = 120.0
    safe_z: float = 5.0
    air_test_delta_z: float = 3.0
    drawing_press_depth: float = 0.05
    drawing_lift_height: float = 5.0
    # Paint-marker helpers (off by default; G4 dwell is not yet verified on A1 firmware).
    dwell_ms: int = 0                 # pause after every pen-down before moving, ms
    prime_strokes: int = 0            # priming strokes on paper before the job (board jobs)
    reprime_every_mm: float = 0.0     # draw one priming stroke after this much drawing, 0 = never

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        # Unknown keys (cutting mode, passes, hatch fill from Sibir Cut projects) are ignored.
        data=dict(d or {})
        allowed=set(cls.__dataclass_fields__.keys())
        return cls(**{k:v for k,v in data.items() if k in allowed})


@dataclass
class SceneObject:
    name: str
    paths: List[Path]
    x: float = 0.0
    y: float = 0.0
    scale: float = 1.0
    rotation_deg: float = 0.0
    mirror_x: bool = False
    mirror_y: bool = False
    source: str = ""

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        return cls(**d)


@dataclass
class BoardSettings:
    """A board opened from Gerber files: what to draw and where it lies on the bed."""
    archive: str = ""            # .zip or folder with the Gerber/Excellon files
    side: str = "top"            # "top" or "bottom" (bottom is drawn mirrored, as seen from below)
    bare: bool = False           # side without copper: only holes are obstacles
    register: str = "holes"      # "holes": crosses under mounting holes; "outline": board contour
    thickness: float = 1.6       # board thickness, mm (board contact Z = paper contact Z + thickness)
    pen_width: float = 0.8       # marker line width, mm
    clearance: Optional[float] = None  # gap from the ink edge to a pad; None: 0.4, or 0.2 with bare
    prime_strokes: int = 3       # priming strokes on paper before each job
    x: Optional[float] = None    # bed position of the board's lower-left corner (None: centred)
    y: Optional[float] = None
    locked: bool = False         # placement fixed once the registration marks are drawn

    def effective_clearance(self) -> float:
        if self.clearance is not None:
            return max(0.0, float(self.clearance))
        return 0.2 if self.bare else 0.4

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        d = d if isinstance(d, dict) else {}
        known = {f.name for f in fields(cls)}
        obj = cls(**{k: v for k, v in d.items() if k in known})
        obj.archive = str(obj.archive or "")
        obj.side = obj.side if obj.side in ("top", "bottom") else "top"
        obj.register = obj.register if obj.register in ("holes", "outline") else "holes"
        obj.bare = bool(obj.bare)
        obj.locked = bool(obj.locked)
        obj.thickness = max(0.0, float(obj.thickness))
        obj.pen_width = max(0.05, float(obj.pen_width))
        obj.clearance = None if obj.clearance is None else max(0.0, float(obj.clearance))
        obj.prime_strokes = max(0, int(obj.prime_strokes))
        obj.x = None if obj.x is None else float(obj.x)
        obj.y = None if obj.y is None else float(obj.y)
        return obj


@dataclass
class Project:
    version: int = 1
    printer: PrinterProfile = field(default_factory=PrinterProfile)
    pen: PenSettings = field(default_factory=PenSettings)
    objects: List[SceneObject] = field(default_factory=list)
    notes: str = ""
    board: Optional[BoardSettings] = None

    def to_dict(self):
        d = {
            "version": self.version,
            "printer": self.printer.to_dict(),
            "pen": self.pen.to_dict(),
            "objects": [o.to_dict() for o in self.objects],
            "notes": self.notes,
        }
        if self.board is not None:
            d["board"] = self.board.to_dict()
        return d

    @classmethod
    def from_dict(cls, d):
        return cls(
            version=d.get("version", 1),
            printer=PrinterProfile.from_dict(d.get("printer", {})),
            # "material" is the Sibir Cut name of the same section.
            pen=PenSettings.from_dict(d.get("pen", d.get("material", {}))),
            objects=[SceneObject.from_dict(o) for o in d.get("objects", [])],
            notes=d.get("notes", ""),
            board=BoardSettings.from_dict(d["board"]) if isinstance(d.get("board"), dict) else None,
        )
