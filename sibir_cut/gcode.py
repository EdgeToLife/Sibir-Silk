from __future__ import annotations
import math, re
from dataclasses import dataclass
from typing import List, Optional, Sequence
from .models import Path, PrinterProfile, PenSettings
from .geometry import bbox, path_length

@dataclass
class JobStats:
    draw_length_mm: float
    travel_length_mm: float
    estimated_seconds: float
    bounds: tuple
    path_count: int

class GCodeError(ValueError): pass

def _fmt(v): return f"{v:.3f}".rstrip('0').rstrip('.')

def nozzle_xy_for_tool_xy(x: float, y: float, printer: PrinterProfile):
    """Convert desired tool-tip coordinates to nozzle coordinates.

    Calibration stores the physical tool-tip offset from the nozzle:
    tool_tip = nozzle + offset.
    """
    return (float(x)-float(printer.tool_offset_x), float(y)-float(printer.tool_offset_y))

def tool_xy_for_nozzle_xy(x: float, y: float, printer: PrinterProfile):
    return (float(x)+float(printer.tool_offset_x), float(y)+float(printer.tool_offset_y))

def analyze_path_bounds(paths: List[Path], printer: PrinterProfile):
    """Return tool-tip and nozzle bounds and whether either leaves safe space."""
    if not paths:
        return {
            'geometry_bounds': (0.0,0.0,0.0,0.0),
            'tool_bounds': (0.0,0.0,0.0,0.0),
            'outside_safe': False,
            'outside_physical': False,
        }
    gb=bbox(paths)
    # Geometry represents the path that the pen tip must follow.
    tb=gb
    nb=(
        gb[0]-printer.tool_offset_x,
        gb[1]-printer.tool_offset_y,
        gb[2]-printer.tool_offset_x,
        gb[3]-printer.tool_offset_y,
    )
    l,b,r,t=printer.safe_bounds
    tool_outside_safe=tb[0]<l-1e-6 or tb[1]<b-1e-6 or tb[2]>r+1e-6 or tb[3]>t+1e-6
    tool_outside_physical=tb[0]<-1e-6 or tb[1]<-1e-6 or tb[2]>printer.bed_width+1e-6 or tb[3]>printer.bed_height+1e-6
    nozzle_outside_physical=nb[0]<-1e-6 or nb[1]<-1e-6 or nb[2]>printer.bed_width+1e-6 or nb[3]>printer.bed_height+1e-6
    return {
        'geometry_bounds': gb,
        'tool_bounds': tb,
        'nozzle_bounds': nb,
        'outside_safe': tool_outside_safe,
        'outside_physical': tool_outside_physical or nozzle_outside_physical,
        'tool_outside_physical': tool_outside_physical,
        'nozzle_outside_physical': nozzle_outside_physical,
    }

def _bounds_error_message(info, printer):
    x0,y0,x1,y1=info['tool_bounds']
    nx0,ny0,nx1,ny1=info.get('nozzle_bounds',(x0,y0,x1,y1))
    l,b,r,t=printer.safe_bounds
    if info['outside_physical']:
        return (
            "Траектория инструмента или сопла выходит за физические границы стола. "
            f"Кончик пера: X {x0:.2f}…{x1:.2f}, Y {y0:.2f}…{y1:.2f} мм; "
            f"сопло после компенсации Offset: X {nx0:.2f}…{nx1:.2f}, Y {ny0:.2f}…{ny1:.2f} мм; "
            f"стол: X 0…{printer.bed_width:.2f}, Y 0…{printer.bed_height:.2f} мм."
        )
    if info['outside_safe']:
        return (
            "Траектория кончика инструмента выходит за настроенную безопасную область. "
            f"Кончик пера: X {x0:.2f}…{x1:.2f}, Y {y0:.2f}…{y1:.2f} мм; "
            f"безопасная зона: X {l:.2f}…{r:.2f}, Y {b:.2f}…{t:.2f} мм."
        )
    return ""

def generate_gcode(paths: List[Path], printer: PrinterProfile, pen: PenSettings, air_test=False, *,
                  contact_z: Optional[float] = None, prime_paths: Sequence[Path] = (),
                  reprime_paths: Sequence[Path] = (), title: str = "", prime_contact_z: Optional[float] = None):
    """Pen G-code for the A1.

    contact_z overrides the calibrated first-contact Z (e.g. board surface instead of paper).
    prime_paths are drawn first, in the given order. After every pen.reprime_every_mm of drawing
    the next path from reprime_paths is drawn (cycling through the list).
    prime_contact_z is the first-contact Z for prime/reprime strokes when they are drawn on a
    different surface than the job (paper in front of a board); defaults to contact_z.
    """
    if not printer.calibrated:
        raise GCodeError("Профиль принтера не откалиброван. Экспорт заблокирован.")
    prime_paths=[p for p in prime_paths if len(p)>=2]
    reprime_paths=[p for p in reprime_paths if len(p)>=2]
    reprime_every=float(getattr(pen,'reprime_every_mm',0.0) or 0.0)
    all_paths=list(paths)+prime_paths+(reprime_paths if reprime_every>0 else [])
    bound_info=analyze_path_bounds(all_paths,printer)
    if bound_info['outside_physical'] or bound_info['outside_safe']:
        raise GCodeError(_bounds_error_message(bound_info,printer))
    contact_z=float(printer.work_z if contact_z is None else contact_z)
    press=float(pen.drawing_press_depth)
    lift=float(pen.drawing_lift_height)
    dwell=int(getattr(pen,'dwell_ms',0) or 0)
    if not (0.0 <= press <= 0.5):
        raise GCodeError(f"Прижим пера {press:.3f} мм вне безопасного диапазона 0…0.5 мм.")
    if lift < 3.0:
        raise GCodeError(f"Подъём пера {lift:.3f} мм слишком мал. Требуется минимум 3 мм.")
    if not (0 <= dwell <= 2000):
        raise GCodeError(f"Пауза после опускания пера {dwell} мс вне диапазона 0…2000 мс.")
    prime_contact=float(contact_z if prime_contact_z is None else prime_contact_z)
    work_z=contact_z-press
    prime_work_z=prime_contact-press
    safe_z=max(float(printer.safe_z),float(pen.safe_z),contact_z+lift,prime_contact+lift)
    if min(work_z,prime_work_z) < printer.min_z-1e-6 or safe_z > printer.max_z+1e-6:
        raise GCodeError(f"Расчёт Z вне диапазона принтера: рабочая Z={min(work_z,prime_work_z):.3f}, безопасная Z={safe_z:.3f}.")
    if air_test:
        work_z = min(printer.max_z, safe_z + max(1.0, pen.air_test_delta_z))
        prime_work_z = work_z
    work_speed=min(pen.work_speed,printer.max_work_speed)*60
    travel_speed=min(pen.travel_speed,printer.max_travel_speed)*60
    lines=[]
    lines.extend(printer.start_template.format(safe_z=safe_z,park_x=printer.park_x,park_y=printer.park_y,install_wait_seconds=printer.install_wait_seconds,remove_wait_seconds=printer.remove_wait_seconds).splitlines())
    lines.append(f"; MODE: {'AIR TEST' if air_test else 'PEN'}")
    if title:
        lines.append(f"; JOB: {title}")
    lines.append(f"; PEN: {pen.name}")
    lines.append(f"; PEN CONTACT Z: {_fmt(contact_z)}")
    if (prime_paths or reprime_paths) and abs(prime_contact-contact_z) > 1e-9:
        lines.append(f"; PRIME CONTACT Z: {_fmt(prime_contact)}")
    lines.append(f"; PEN PRESS DEPTH: {_fmt(pen.drawing_press_depth)} mm")
    lines.append(f"; PEN LIFT HEIGHT: {_fmt(pen.drawing_lift_height)} mm")
    if dwell:
        lines.append(f"; PEN DOWN DWELL: {dwell} ms")
    sequence=[('prime',p) for p in prime_paths]
    since_prime=0.0;next_reprime=0
    for p in paths:
        if len(p)<2:continue
        if reprime_every>0 and reprime_paths and since_prime>=reprime_every:
            sequence.append(('reprime',reprime_paths[next_reprime%len(reprime_paths)]))
            next_reprime+=1;since_prime=0.0
        sequence.append(('draw',p))
        since_prime+=path_length(p)
    draw_len=0; travel_len=0; cur=(printer.park_x,printer.park_y)
    for pi,(kind,path) in enumerate(sequence,1):
        x0,y0=nozzle_xy_for_tool_xy(path[0][0],path[0][1],printer)
        lines.append(f"G1 Z{_fmt(safe_z)} F600 ; tool up")
        lines.append("M400 ; wait until pen is fully lifted before XY travel")
        label=f"travel path {pi}" if kind=='draw' else f"travel path {pi} ({kind})"
        lines.append(f"G1 X{_fmt(x0)} Y{_fmt(y0)} F{_fmt(travel_speed)} ; {label}")
        travel_len+=math.hypot(x0-cur[0],y0-cur[1]);cur=(x0,y0)
        wz=work_z if kind=='draw' else prime_work_z
        lines.append(f"G1 Z{_fmt(wz)} F300 ; tool down")
        lines.append("M400 ; wait until pen reaches drawing Z")
        if dwell:
            lines.append(f"G4 P{dwell} ; let the ink flow")
        for x,y in path[1:]:
            x,y=nozzle_xy_for_tool_xy(x,y,printer)
            lines.append(f"G1 X{_fmt(x)} Y{_fmt(y)} F{_fmt(work_speed)}")
            draw_len+=math.hypot(x-cur[0],y-cur[1]);cur=(x,y)
        lines.append(f"G1 Z{_fmt(safe_z)} F600 ; tool up")
        lines.append("M400 ; pen fully clear before next move")
    lines.extend(printer.end_template.format(safe_z=safe_z,park_x=printer.park_x,park_y=printer.park_y,install_wait_seconds=printer.install_wait_seconds,remove_wait_seconds=printer.remove_wait_seconds).splitlines())
    gcode='\n'.join(lines)+'\n'
    validate_gcode(gcode, printer, require_pause=True)
    est=(draw_len/max(0.1,work_speed/60))+(travel_len/max(0.1,travel_speed/60))+len(sequence)*(0.6+dwell/1000.0)+4
    b=bound_info['tool_bounds']
    return gcode, JobStats(draw_len,travel_len,est,b,len(sequence))

def validate_gcode(gcode: str, printer: PrinterProfile, require_pause=True):
    errors=[]; absolute=True; pos={'X':0.0,'Y':0.0,'Z':0.0}; module_installed=False; service_wait_count=0
    allowed={'G0','G1','G28','G90','G91','G4','M400','M104','M140'}
    xmin,ymin,xmax,ymax=printer.safe_bounds
    for n,raw in enumerate(gcode.splitlines(),1):
        code=raw.split(';',1)[0].strip()
        if not code:continue
        parts=code.split(); cmd=parts[0].upper()
        if cmd not in allowed: errors.append(f"Строка {n}: неизвестная/неразрешенная команда {cmd}");continue
        if cmd=='G90': absolute=True;continue
        if cmd=='G91': absolute=False;continue
        if cmd=='M400':
            if any(p.upper()=='U1' for p in parts[1:]):
                errors.append(f"Строка {n}: M400 U1 запрещён для UMTS — прошивка A1 уводит головку в зону очистки сопла")
                continue
            wait_s=None
            for p in parts[1:]:
                if p[:1].upper()=='S':
                    try: wait_s=float(p[1:])
                    except ValueError: errors.append(f"Строка {n}: неверный параметр {p}")
            if wait_s is not None and wait_s>=1:
                service_wait_count+=1
                if service_wait_count==1: module_installed=True
                elif service_wait_count>=2: module_installed=False
            continue
        if cmd in ('M104','M140'):
            sval=None
            for p in parts[1:]:
                if p[:1].upper()=='S':
                    try:sval=float(p[1:])
                    except ValueError:errors.append(f"Строка {n}: неверный параметр {p}")
            if sval is None or abs(sval)>1e-9:
                errors.append(f"Строка {n}: нагрев запрещён ({cmd} допускается только с S0)")
            continue
        if cmd=='G28':
            if getattr(printer,'manual_home_required',False):
                errors.append(f"Строка {n}: автоматический homing внутри UMTS-задания запрещён; выполните homing вручную до запуска файла")
            elif module_installed:
                errors.append(f"Строка {n}: homing после установки UMTS запрещен")
            continue
        if cmd in ('G0','G1'):
            vals={}
            for p in parts[1:]:
                if len(p)>1 and p[0].upper() in 'XYZEF':
                    try: vals[p[0].upper()]=float(p[1:])
                    except ValueError: errors.append(f"Строка {n}: неверный параметр {p}")
            if 'E' in vals:errors.append(f"Строка {n}: экструзия E запрещена")
            for ax in 'XYZ':
                if ax in vals:pos[ax]=vals[ax] if absolute else pos[ax]+vals[ax]
            if 'Z' in vals and not (printer.min_z-1e-6 <= pos['Z'] <= printer.max_z+1e-6):
                errors.append(f"Строка {n}: Z вне допустимого диапазона: Z={pos['Z']:.3f}")
            if module_installed and ('X' in vals or 'Y' in vals):
                if not (xmin-1e-6<=pos['X']<=xmax+1e-6 and ymin-1e-6<=pos['Y']<=ymax+1e-6):
                    errors.append(f"Строка {n}: X/Y вне безопасной области: X={pos['X']:.3f}, Y={pos['Y']:.3f}")
    upper=gcode.upper()
    for banned in ('M109','M190','G29','M82','M83'):
        if re.search(rf'(^|\n)\s*{banned}\b',upper):errors.append(f"Запрещенная команда {banned}")
    if require_pause and service_wait_count<2:errors.append("Нет двух обязательных ожиданий установки/снятия UMTS на краю стола")
    if not re.search(r'G1\s+Z[-+\d.]',gcode,re.I):errors.append("Нет управляемого подъема Z")
    if errors: raise GCodeError('\n'.join(dict.fromkeys(errors)))
    return True
