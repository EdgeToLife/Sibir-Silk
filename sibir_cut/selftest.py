from __future__ import annotations

import tempfile
import traceback
from pathlib import Path

from .geometry import path_length, object_world_center, set_object_transform_about_center
from .gcode import generate_gcode, validate_gcode, analyze_path_bounds, GCodeError
from .lan import lan_self_test
from .discovery import discovery_self_test
from .transfer import transfer_self_test
from .models import Project, SceneObject, PrinterProfile
from .pack3mf import build_gcode_3mf, inspect_gcode_3mf, build_orca_preview_3mf, inspect_orca_preview_3mf
from .pipeline import prepare_paths, import_paths, detect_import_kind
from .board_selftest import run_board_self_test

def _svg_import_regression_test(td: str) -> None:
    d=Path(td)/'Тестовая папка'
    d.mkdir(parents=True,exist_ok=True)
    svg=d/'вектор.svg'
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="40mm" height="30mm" viewBox="0 0 40 30">'
                   '<rect x="2" y="2" width="30" height="20"/><polyline points="5,25 15,25 15,28"/></svg>',encoding='utf-8')
    if detect_import_kind(str(svg))!='svg': raise RuntimeError('SVG content detection failed')
    paths=import_paths(str(svg))
    if len(paths)!=2: raise RuntimeError(f'SVG import returned {len(paths)} paths instead of 2')
    xs=[x for p in paths for x,_ in p]
    if abs(min(xs)-2.0)>1e-6 or abs(max(xs)-32.0)>1e-6: raise RuntimeError('SVG millimetre scale is wrong')
    rect=next(p for p in paths if len(p)==5);line=next(p for p in paths if len(p)==3)
    if not max(y for _,y in line) < min(y for _,y in rect):
        raise RuntimeError('SVG Y axis is not flipped: a shape below in the SVG must be closer to the bed front (smaller Y)')
    renamed=d/'вектор.png'
    renamed.write_bytes(svg.read_bytes())
    if detect_import_kind(str(renamed))!='svg': raise RuntimeError('SVG with a wrong extension was not detected by content')
    png=d/'картинка.svg'
    png.write_bytes(b'\x89PNG\r\n\x1a\n'+b'\x00'*32+b'image/svg+xml<svg width="64" height="64"></svg>')
    try:
        detect_import_kind(str(png))
    except ValueError:
        pass
    else:
        raise RuntimeError('Raster image with embedded SVG metadata must be rejected')

def _outline_only_regression_test() -> None:
    outer=[(0.0,0.0),(40.0,0.0),(40.0,40.0),(0.0,40.0),(0.0,0.0)]
    hole=[(12.0,12.0),(28.0,12.0),(28.0,28.0),(12.0,28.0),(12.0,12.0)]
    line=[(50.0,5.0),(60.0,5.0)]
    prepared=prepare_paths([SceneObject('outline',[outer,hole,line])])
    if len(prepared)!=3:
        raise RuntimeError(f'Pen pipeline must draw outlines only: got {len(prepared)} paths instead of 3')
    if not any(abs(p[0][1]-5.0)<1e-9 and abs(p[-1][1]-5.0)<1e-9 for p in prepared):
        raise RuntimeError('Open path was lost or closed by the pipeline')

def _pen_calibration_regression_test() -> None:
    p=PrinterProfile()
    p.set_tool_calibration('pen',offset_x=-8.0,offset_y=6.0,z=5.1,safe_z=9.0,xy_calibrated=True,z_calibrated=True)
    p.apply_tool_calibration()
    if not p.calibrated or abs(p.tool_offset_x+8.0)>1e-9 or abs(p.work_z-5.1)>1e-9:
        raise RuntimeError('Pen calibration was not auto-applied')
    p2=PrinterProfile()
    p2.set_tool_calibration('pen',offset_x=1.0,offset_y=2.0,xy_calibrated=True)
    p2.apply_tool_calibration()
    if p2.calibrated:
        raise RuntimeError('XY-only calibration must not unlock export before Z is calibrated')
    try:
        p2.set_tool_calibration('knife',z=1.0)
    except ValueError:
        pass
    else:
        raise RuntimeError('Knife calibration must be rejected')

def _legacy_project_regression_test() -> None:
    # A Sibir Cut 0.3.3 project: "material" section with cutting fields and knife calibration.
    legacy=Project().to_dict()
    legacy.pop('pen')
    legacy['material']={'name':'Рисование маркером','mode':'Рисование','passes':2,'work_speed':25.0,'blade_offset':0.25,
                        'drawing_style':'Контур + заливка','fill_spacing':1.8,'drawing_press_depth':0.07,'drawing_lift_height':6.0}
    knife={'offset_x':1.0,'offset_y':1.0,'z':2.0,'safe_z':5.0,'xy_calibrated':True,'z_calibrated':True,'calibrated':True}
    pen={'offset_x':-3.0,'offset_y':4.0,'z':6.0,'safe_z':9.0,'xy_calibrated':True,'z_calibrated':True,'calibrated':True}
    legacy['printer']['tool_calibrations']={'knife':knife,'pen':pen}
    project=Project.from_dict(legacy)
    if abs(project.pen.work_speed-25.0)>1e-9 or abs(project.pen.drawing_press_depth-0.07)>1e-9 or abs(project.pen.drawing_lift_height-6.0)>1e-9:
        raise RuntimeError('Legacy material section was not loaded as pen settings')
    if set(project.printer.tool_calibrations)!={'pen'}:
        raise RuntimeError('Legacy knife calibration must be dropped')
    if abs(project.printer.get_tool_calibration()['offset_x']+3.0)>1e-9:
        raise RuntimeError('Legacy pen calibration was lost')
    again=Project.from_dict(project.to_dict())
    if again.pen!=project.pen:
        raise RuntimeError('Pen settings do not survive a save/load round trip')

def _live_transform_regression_test() -> None:
    obj=SceneObject('live-transform',[[(0.0,0.0),(40.0,0.0),(40.0,20.0),(0.0,20.0),(0.0,0.0)]],x=73.0,y=61.0,scale=1.25,rotation_deg=17.0)
    center0=object_world_center(obj)
    set_object_transform_about_center(obj,center0,rotation_deg=123.4,scale=2.15)
    center1=object_world_center(obj)
    if abs(center1[0]-center0[0])>1e-8 or abs(center1[1]-center0[1])>1e-8:
        raise RuntimeError('Live rotate/scale moved the object center')
    if abs(obj.rotation_deg-123.4)>1e-9 or abs(obj.scale-2.15)>1e-9:
        raise RuntimeError('Live transform did not apply requested rotation/scale')
    obj.mirror_x=True
    center2=object_world_center(obj)
    set_object_transform_about_center(obj,center2,rotation_deg=-41.25,scale=0.75)
    center3=object_world_center(obj)
    if abs(center3[0]-center2[0])>1e-8 or abs(center3[1]-center2[1])>1e-8:
        raise RuntimeError('Live transform moved mirrored object center')

def _bounds_regression_test() -> None:
    project=Project();project.printer.calibrated=True;project.printer.work_z=5.0
    good=[[(10.0,10.0),(40.0,10.0),(40.0,40.0)]]
    info=analyze_path_bounds(good,project.printer)
    if info['outside_safe'] or info['outside_physical']:
        raise RuntimeError('Valid toolpath was incorrectly marked outside the bed')

    # Physical convention: tool_tip = nozzle + offset. A negative X offset
    # shifts the nozzle to the right and may push it beyond the bed.
    project.printer.tool_offset_x=-20.0
    near_edge=[[(240.0,20.0),(250.0,20.0)]]
    info=analyze_path_bounds(near_edge,project.printer)
    if not info['outside_physical']:
        raise RuntimeError('Tool offset overrun was not detected')
    try:
        generate_gcode(near_edge,project.printer,project.pen,air_test=True)
    except GCodeError:
        pass
    else:
        raise RuntimeError('Export did not block a toolpath outside the physical bed')

    project.printer.tool_offset_x=20.0
    probe=[[(100.0,100.0),(110.0,100.0)]]
    g,_=generate_gcode(probe,project.printer,project.pen,air_test=True)
    if 'G1 X80 Y100' not in g:
        raise RuntimeError('Tool offset sign is wrong: nozzle must move to tool_x - offset_x')

def _drawing_z_safety_regression_test() -> None:
    project=Project();project.printer.calibrated=True
    project.printer.work_z=5.0   # first contact, no pressure
    project.printer.safe_z=8.0
    project.pen.drawing_press_depth=0.10
    project.pen.drawing_lift_height=5.0
    paths=[[(20.0,20.0),(40.0,20.0)],[(20.0,30.0),(40.0,30.0)]]
    gcode,_=generate_gcode(paths,project.printer,project.pen,air_test=False)
    upper=gcode.upper()
    if 'G1 Z4.9' not in upper:
        raise RuntimeError('Drawing Z is not derived from first-contact Z minus pen pressure')
    if 'G1 Z10' not in upper:
        raise RuntimeError('Pen safe Z is not derived from contact Z plus lift height')
    lines=[line.split(';',1)[0].strip().upper() for line in gcode.splitlines()]
    # Every drawing travel must have a completed Z lift before XY motion.
    for i,line in enumerate(lines):
        if 'TRAVEL PATH' in gcode.splitlines()[i].upper() if i < len(gcode.splitlines()) else False:
            pass
    raw=gcode.splitlines()
    for i,line in enumerate(raw):
        if '; travel path ' in line.lower():
            prev=[x.split(';',1)[0].strip().upper() for x in raw[max(0,i-3):i]]
            if not any(x=='M400' for x in prev):
                raise RuntimeError('Drawing XY travel is not preceded by M400 after pen lift')
    # Unsafe pressure must be blocked.
    project.pen.drawing_press_depth=0.8
    try:
        generate_gcode(paths,project.printer,project.pen,air_test=False)
    except GCodeError:
        pass
    else:
        raise RuntimeError('Excessive drawing pressure was not blocked')

def _direct_gcode_regression_test() -> None:
    project=Project();project.printer.calibrated=True
    project.printer.work_z=5.0;project.printer.safe_z=8.0
    project.pen.drawing_press_depth=0.05;project.pen.drawing_lift_height=5.0
    paths=[[(20.0,20.0),(40.0,20.0)]]
    gcode,_=generate_gcode(paths,project.printer,project.pen,air_test=True)
    u=gcode.upper()
    if 'M109 ' in u or 'G1 E' in u or 'G28' in u:
        raise RuntimeError('Direct A1 G-code contains a standard print startup command')
    code_only='\n'.join(line.split(';',1)[0].strip().upper() for line in gcode.splitlines())
    if 'M400 U1' in code_only:
        raise RuntimeError('Direct A1 G-code contains firmware pause that relocates the toolhead')
    if u.count('M400 S')<2:
        raise RuntimeError('Direct A1 G-code must hold in place for install and removal')
    if u.count('M400 S30')<2:
        raise RuntimeError('Default UMTS install/remove holds must be 30 seconds')
    park_ok=False
    for line in gcode.splitlines():
        code=line.split(';',1)[0].strip().upper()
        if not code.startswith(('G0 ','G1 ')): continue
        vals={}
        for token in code.split()[1:]:
            if token[:1] in ('X','Y'):
                try: vals[token[0]]=float(token[1:])
                except ValueError: pass
        if abs(vals.get('X',-999)-230.0)<1e-3 and abs(vals.get('Y',-999)-10.0)<1e-3:
            park_ok=True
    if not park_ok:
        raise RuntimeError('Direct A1 G-code does not park away from the nozzle-wiper area')

def _service_wait_migration_test() -> None:
    old=PrinterProfile().to_dict()
    old['service_wait_version']=2
    old['install_wait_seconds']=300.0
    old['remove_wait_seconds']=180.0
    migrated=PrinterProfile.from_dict(old)
    if migrated.install_wait_seconds != 30.0 or migrated.remove_wait_seconds != 30.0:
        raise RuntimeError('0.2.9 default UMTS waits were not migrated to 30 seconds')
    custom=PrinterProfile().to_dict()
    custom['service_wait_version']=2
    custom['install_wait_seconds']=45.0
    custom['remove_wait_seconds']=20.0
    migrated_custom=PrinterProfile.from_dict(custom)
    if migrated_custom.install_wait_seconds != 45.0 or migrated_custom.remove_wait_seconds != 20.0:
        raise RuntimeError('User-custom service waits must be preserved during migration')

def run_self_test() -> None:
    from .lan_checks import run_lan_checks
    run_lan_checks()
    discovery_self_test()
    lan_self_test()
    transfer_self_test()
    _service_wait_migration_test()
    project = Project()
    project.printer.calibrated = True
    project.printer.work_z = 5.0
    square = [(20.0, 20.0), (40.0, 20.0), (40.0, 40.0), (20.0, 40.0), (20.0, 20.0)]
    paths = [square]
    gcode, stats = generate_gcode(paths, project.printer, project.pen, air_test=True)
    validate_gcode(gcode, project.printer, require_pause=True)
    upper = gcode.upper()
    for banned in ("M109", "M190", "G29", "M82", "M83"):
        if banned in upper:
            raise RuntimeError(f"Self-test found forbidden command: {banned}")
    if "G28" in upper:
        raise RuntimeError("UMTS job must not contain automatic homing")
    if "M104 S0" not in upper or "M140 S0" not in upper:
        raise RuntimeError("UMTS job must explicitly disable nozzle and bed heaters")
    code_only='\n'.join(line.split(';',1)[0].strip().upper() for line in gcode.splitlines())
    if "M400 U1" in code_only:
        raise RuntimeError("Firmware pause M400 U1 must not be used because A1 moves to the wiper area")
    if any(line.strip().startswith("G1 E") or " E" in line.split(";",1)[0] for line in upper.splitlines()):
        raise RuntimeError("UMTS job must not extrude filament")
    timed_waits=[i for i,line in enumerate(gcode.splitlines()) if line.strip().upper().startswith("M400 S")]
    if len(timed_waits)<2:
        raise RuntimeError("UMTS install/remove timed holds are missing")
    first_wait_line=timed_waits[0]
    prefix='\n'.join(gcode.splitlines()[:first_wait_line])
    park_ok=False
    for line in prefix.splitlines():
        code=line.split(';',1)[0].strip()
        if not code.upper().startswith(('G0 ','G1 ')):
            continue
        vals={}
        for token in code.split()[1:]:
            if token[:1].upper() in ('X','Y'):
                try:vals[token[0].upper()]=float(token[1:])
                except ValueError:pass
        if 'X' in vals and 'Y' in vals:
            if abs(vals['X']-project.printer.park_x)<1e-3 and abs(vals['Y']-project.printer.park_y)<1e-3:
                park_ok=True
    if not park_ok:
        raise RuntimeError("Toolhead is not parked at the accessible edge before UMTS installation pause")
    if path_length(square) <= 0 or stats.draw_length_mm <= 0:
        raise RuntimeError("Self-test path statistics are invalid")
    with tempfile.TemporaryDirectory(prefix="sibir-silk-selftest-") as td:
        out = Path(td) / "selftest.gcode.3mf"
        build_gcode_3mf(out, gcode, stats, profile_name=project.printer.name)
        if inspect_gcode_3mf(out) is not True:
            raise RuntimeError("Self-test 3MF inspection failed")
        preview=Path(td)/"selftest_ORCA_PREVIEW.3mf"
        build_orca_preview_3mf(preview,paths)
        if inspect_orca_preview_3mf(preview) is not True:
            raise RuntimeError("Orca preview 3MF inspection failed")
        _svg_import_regression_test(td)
        _outline_only_regression_test()
        _legacy_project_regression_test()
        _live_transform_regression_test()
        _bounds_regression_test()
        _pen_calibration_regression_test()
        run_board_self_test()
        _drawing_z_safety_regression_test()
        _direct_gcode_regression_test()

def main() -> int:
    try:
        run_self_test()
    except Exception:
        tb=traceback.format_exc()
        try:
            (Path(tempfile.gettempdir())/'sibir-silk-selftest-error.txt').write_text(tb,encoding='utf-8')
        except Exception:
            pass
        traceback.print_exc()
        return 2
    return 0
