from __future__ import annotations
import math, re
from typing import List
from xml.etree import ElementTree as ET
from .models import Point, Path, SceneObject

EPS = 1e-6

def dist(a: Point, b: Point) -> float:
    return math.hypot(a[0]-b[0], a[1]-b[1])

def path_length(path: Path) -> float:
    return sum(dist(a,b) for a,b in zip(path, path[1:]))

def is_closed(path: Path, tol: float=1e-4) -> bool:
    return len(path) > 2 and dist(path[0], path[-1]) <= tol

def bbox(paths: List[Path]):
    pts=[p for path in paths for p in path]
    if not pts: return (0,0,0,0)
    xs=[p[0] for p in pts]; ys=[p[1] for p in pts]
    return min(xs),min(ys),max(xs),max(ys)

def transform_path(path: Path, x=0, y=0, scale=1.0, rotation_deg=0.0, mirror_x=False, mirror_y=False):
    a=math.radians(rotation_deg); ca,sa=math.cos(a),math.sin(a)
    out=[]
    for px,py in path:
        px*= -1 if mirror_x else 1
        py*= -1 if mirror_y else 1
        px*=scale; py*=scale
        rx=px*ca-py*sa; ry=px*sa+py*ca
        out.append((rx+x, ry+y))
    return out

def transformed_paths(obj: SceneObject):
    return [transform_path(p,obj.x,obj.y,obj.scale,obj.rotation_deg,obj.mirror_x,obj.mirror_y) for p in obj.paths]

def object_local_center(obj: SceneObject):
    """Center of the untransformed source geometry."""
    x0,y0,x1,y1=bbox(obj.paths)
    return ((x0+x1)/2.0,(y0+y1)/2.0)

def object_world_center(obj: SceneObject):
    """World-space center of an object after mirror/scale/rotation/translation."""
    cx,cy=object_local_center(obj)
    if obj.mirror_x: cx=-cx
    if obj.mirror_y: cy=-cy
    s=float(obj.scale)
    cx*=s;cy*=s
    a=math.radians(float(obj.rotation_deg));ca,sa=math.cos(a),math.sin(a)
    return (cx*ca-cy*sa+float(obj.x),cx*sa+cy*ca+float(obj.y))

def set_object_transform_about_center(
    obj: SceneObject,
    world_center,
    *,
    scale=None,
    rotation_deg=None,
):
    """Change scale/rotation while keeping the visual geometry center fixed."""
    if scale is not None: obj.scale=max(0.001,float(scale))
    if rotation_deg is not None: obj.rotation_deg=float(rotation_deg)
    cx,cy=object_local_center(obj)
    if obj.mirror_x: cx=-cx
    if obj.mirror_y: cy=-cy
    cx*=float(obj.scale);cy*=float(obj.scale)
    a=math.radians(float(obj.rotation_deg));ca,sa=math.cos(a),math.sin(a)
    rx=cx*ca-cy*sa;ry=cx*sa+cy*ca
    obj.x=float(world_center[0])-rx
    obj.y=float(world_center[1])-ry
    return obj

def _bezier3(p0,p1,p2,p3,t):
    u=1-t
    return (u**3*p0[0]+3*u*u*t*p1[0]+3*u*t*t*p2[0]+t**3*p3[0],
            u**3*p0[1]+3*u*u*t*p1[1]+3*u*t*t*p2[1]+t**3*p3[1])

def _bezier2(p0,p1,p2,t):
    u=1-t
    return (u*u*p0[0]+2*u*t*p1[0]+t*t*p2[0],u*u*p0[1]+2*u*t*p1[1]+t*t*p2[1])

def _svg_arc_points(p0, rx, ry, phi_deg, large_arc, sweep, p1, steps_hint=12):
    if rx == 0 or ry == 0 or dist(p0,p1) < EPS:
        return [p1]
    rx,ry=abs(rx),abs(ry);phi=math.radians(phi_deg%360);cp,sp=math.cos(phi),math.sin(phi)
    dx=(p0[0]-p1[0])/2;dy=(p0[1]-p1[1])/2
    xp=cp*dx+sp*dy;yp=-sp*dx+cp*dy
    lam=xp*xp/(rx*rx)+yp*yp/(ry*ry)
    if lam>1:
        k=math.sqrt(lam);rx*=k;ry*=k
    num=max(0.0,rx*rx*ry*ry-rx*rx*yp*yp-ry*ry*xp*xp)
    den=max(EPS,rx*rx*yp*yp+ry*ry*xp*xp)
    coef=math.sqrt(num/den)
    if bool(large_arc)==bool(sweep):coef=-coef
    cxp=coef*(rx*yp/ry);cyp=coef*(-ry*xp/rx)
    cx=cp*cxp-sp*cyp+(p0[0]+p1[0])/2;cy=sp*cxp+cp*cyp+(p0[1]+p1[1])/2
    def vang(ux,uy,vx,vy):
        dot=max(-1,min(1,ux*vx+uy*vy));a=math.acos(dot)
        return -a if ux*vy-uy*vx<0 else a
    ux=(xp-cxp)/rx;uy=(yp-cyp)/ry;vx=(-xp-cxp)/rx;vy=(-yp-cyp)/ry
    a0=vang(1,0,ux,uy);da=vang(ux,uy,vx,vy)
    if not sweep and da>0:da-=2*math.pi
    if sweep and da<0:da+=2*math.pi
    n=max(steps_hint,int(abs(da)*max(rx,ry)/0.75))
    out=[]
    for i in range(1,n+1):
        a=a0+da*i/n
        x=cx+cp*rx*math.cos(a)-sp*ry*math.sin(a);y=cy+sp*rx*math.cos(a)+cp*ry*math.sin(a)
        out.append((x,y))
    return out

def parse_svg_path(d: str, curve_steps: int=16) -> List[Path]:
    tokens=re.findall(r'[A-Za-z]|[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?', d.replace(',', ' '))
    i=0; cmd=None; cur=(0.0,0.0); start=None; paths=[]; path=[]; last_cubic=None; last_quad=None
    def num():
        nonlocal i
        if i>=len(tokens) or re.match(r'[A-Za-z]',tokens[i]):raise ValueError('Недостаточно параметров SVG path')
        v=float(tokens[i]); i+=1; return v
    while i<len(tokens):
        if re.match(r'[A-Za-z]',tokens[i]): cmd=tokens[i]; i+=1
        if cmd is None: raise ValueError('SVG path без команды')
        rel=cmd.islower(); C=cmd.upper()
        if C=='M':
            x,y=num(),num(); x+=cur[0] if rel else 0; y+=cur[1] if rel else 0
            if path: paths.append(path)
            cur=(x,y); start=cur; path=[cur]; cmd='l' if rel else 'L';last_cubic=last_quad=None
        elif C=='L':
            x,y=num(),num(); x+=cur[0] if rel else 0; y+=cur[1] if rel else 0; cur=(x,y); path.append(cur);last_cubic=last_quad=None
        elif C=='H':
            x=num(); x+=cur[0] if rel else 0; cur=(x,cur[1]); path.append(cur);last_cubic=last_quad=None
        elif C=='V':
            y=num(); y+=cur[1] if rel else 0; cur=(cur[0],y); path.append(cur);last_cubic=last_quad=None
        elif C=='C':
            x1,y1,x2,y2,x,y=[num() for _ in range(6)]
            if rel:
                x1+=cur[0];y1+=cur[1];x2+=cur[0];y2+=cur[1];x+=cur[0];y+=cur[1]
            p0=cur
            for st in range(1,curve_steps+1): path.append(_bezier3(p0,(x1,y1),(x2,y2),(x,y),st/curve_steps))
            cur=(x,y);last_cubic=(x2,y2);last_quad=None
        elif C=='S':
            x2,y2,x,y=[num() for _ in range(4)]
            if rel:x2+=cur[0];y2+=cur[1];x+=cur[0];y+=cur[1]
            x1,y1=(2*cur[0]-last_cubic[0],2*cur[1]-last_cubic[1]) if last_cubic else cur
            p0=cur
            for st in range(1,curve_steps+1):path.append(_bezier3(p0,(x1,y1),(x2,y2),(x,y),st/curve_steps))
            cur=(x,y);last_cubic=(x2,y2);last_quad=None
        elif C=='Q':
            x1,y1,x,y=[num() for _ in range(4)]
            if rel: x1+=cur[0];y1+=cur[1];x+=cur[0];y+=cur[1]
            p0=cur
            for st in range(1,curve_steps+1): path.append(_bezier2(p0,(x1,y1),(x,y),st/curve_steps))
            cur=(x,y);last_quad=(x1,y1);last_cubic=None
        elif C=='T':
            x,y=num(),num()
            if rel:x+=cur[0];y+=cur[1]
            x1,y1=(2*cur[0]-last_quad[0],2*cur[1]-last_quad[1]) if last_quad else cur
            p0=cur
            for st in range(1,curve_steps+1):path.append(_bezier2(p0,(x1,y1),(x,y),st/curve_steps))
            cur=(x,y);last_quad=(x1,y1);last_cubic=None
        elif C=='A':
            rx,ry,rot,large,sweep,x,y=[num() for _ in range(7)]
            if rel:x+=cur[0];y+=cur[1]
            path.extend(_svg_arc_points(cur,rx,ry,rot,int(large)!=0,int(sweep)!=0,(x,y),curve_steps));cur=(x,y);last_cubic=last_quad=None
        elif C=='Z':
            if start and (not path or dist(path[-1],start)>EPS): path.append(start)
            cur=start or cur; cmd=None;last_cubic=last_quad=None
            if path: paths.append(path); path=[]
        else:
            raise ValueError(f'Неподдерживаемая SVG-команда: {cmd}')
    if path: paths.append(path)
    return [p for p in paths if len(p)>=2]

def _svg_points(s):
    nums=[float(x) for x in re.findall(r'[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?',s)]
    return list(zip(nums[0::2], nums[1::2]))

def _matmul(a,b):
    A,B,C,D,E,F=a;g,h,i,j,k,l=b
    return (A*g+C*h, B*g+D*h, A*i+C*j, B*i+D*j, A*k+C*l+E, B*k+D*l+F)

def _parse_transform(text):
    m=(1,0,0,1,0,0)
    for name,args in re.findall(r'([A-Za-z]+)\s*\(([^)]*)\)',text or ''):
        v=[float(x) for x in re.findall(r'[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?',args)];name=name.lower();t=(1,0,0,1,0,0)
        if name=='matrix' and len(v)>=6:t=tuple(v[:6])
        elif name=='translate' and v:t=(1,0,0,1,v[0],v[1] if len(v)>1 else 0)
        elif name=='scale' and v:t=(v[0],0,0,v[1] if len(v)>1 else v[0],0,0)
        elif name=='rotate' and v:
            a=math.radians(v[0]);ca,sa=math.cos(a),math.sin(a);r=(ca,sa,-sa,ca,0,0)
            if len(v)>=3:t=_matmul(_matmul((1,0,0,1,v[1],v[2]),r),(1,0,0,1,-v[1],-v[2]))
            else:t=r
        elif name=='skewx' and v:t=(1,0,math.tan(math.radians(v[0])),1,0,0)
        elif name=='skewy' and v:t=(1,math.tan(math.radians(v[0])),0,1,0,0)
        m=_matmul(m,t)
    return m

def _apply_mat(p,m):
    a,b,c,d,e,f=m;x,y=p;return (a*x+c*y+e,b*x+d*y+f)

def load_svg(filename: str) -> List[Path]:
    root=ET.parse(filename).getroot(); out=[]
    ns=lambda tag: tag.split('}')[-1]
    vb=root.attrib.get('viewBox','').replace(',',' ').split(); sx=sy=25.4/96.0;vx=vy=0.0
    def unit_mm(v):
        mt=re.match(r'\s*([-+\d.eE]+)\s*(mm|cm|in|px)?',v or '')
        if not mt:return None
        n=float(mt.group(1));u=mt.group(2) or 'px';return n*({'mm':1,'cm':10,'in':25.4,'px':25.4/96}[u])
    if len(vb)==4:
        vx,vy,vw,vh=map(float,vb);w=unit_mm(root.attrib.get('width'));h=unit_mm(root.attrib.get('height'))
        if w and h and vw and vh:sx=w/vw;sy=h/vh
    root_map=(sx,0,0,sy,-vx*sx,-vy*sy)
    def walk(e,parent=(1,0,0,1,0,0)):
        local=_matmul(parent,_parse_transform(e.attrib.get('transform','')));t=ns(e.tag);ps=[]
        try:
            if t=='path' and e.attrib.get('d'):ps=parse_svg_path(e.attrib['d'])
            elif t in ('polyline','polygon'):
                q=_svg_points(e.attrib.get('points',''))
                if t=='polygon' and q and q[0]!=q[-1]:q.append(q[0])
                ps=[q] if len(q)>=2 else []
            elif t=='line':ps=[[(float(e.attrib.get('x1',0)),float(e.attrib.get('y1',0))),(float(e.attrib.get('x2',0)),float(e.attrib.get('y2',0)))]]
            elif t=='rect':
                x=float(e.attrib.get('x',0));y=float(e.attrib.get('y',0));w=float(e.attrib.get('width',0));h=float(e.attrib.get('height',0));ps=[[(x,y),(x+w,y),(x+w,y+h),(x,y+h),(x,y)]]
            elif t=='circle':
                cx=float(e.attrib.get('cx',0));cy=float(e.attrib.get('cy',0));r=float(e.attrib.get('r',0));n=72;q=[(cx+r*math.cos(2*math.pi*k/n),cy+r*math.sin(2*math.pi*k/n)) for k in range(n)];q.append(q[0]);ps=[q]
            elif t=='ellipse':
                cx=float(e.attrib.get('cx',0));cy=float(e.attrib.get('cy',0));rx=float(e.attrib.get('rx',0));ry=float(e.attrib.get('ry',0));n=72;q=[(cx+rx*math.cos(2*math.pi*k/n),cy+ry*math.sin(2*math.pi*k/n)) for k in range(n)];q.append(q[0]);ps=[q]
        except (ValueError,KeyError):raise
        for q in ps:out.append([_apply_mat(_apply_mat(pt,local),root_map) for pt in q])
        for child in list(e):walk(child,local)
    walk(root)
    # SVG Y points down, the A1 bed Y points away from the viewer (up on screen).
    # Flip Y so the drawing reads the same on the bed as in an SVG viewer.
    return [[(x,-y) for x,y in path] for path in out]

def remove_duplicate_paths(paths: List[Path], tol=0.02) -> List[Path]:
    seen=set();out=[]
    for p in paths:
        if len(p)<2:continue
        key=tuple((round(x/tol),round(y/tol)) for x,y in p)
        rkey=tuple(reversed(key))
        k=min(key,rkey)
        if k not in seen:seen.add(k);out.append(p)
    return out

def join_close_endpoints(paths: List[Path], tol=0.05) -> List[Path]:
    paths=[list(p) for p in paths if len(p)>=2]
    if len(paths)<2 or tol<=0:
        return paths

    # Closed raster contours do not need endpoint joining. This avoids the old
    # O(n^2) scan when an image contains thousands of islands.
    closed=[p for p in paths if is_closed(p,tol)]
    open_paths=[p for p in paths if not is_closed(p,tol)]
    if len(open_paths)<2:
        return closed+open_paths

    # For modest vector drawings keep the exact greedy behaviour.
    if len(open_paths)<=350:
        changed=True
        while changed:
            changed=False
            for i in range(len(open_paths)):
                if changed:break
                for j in range(i+1,len(open_paths)):
                    a,b=open_paths[i],open_paths[j]
                    variants=[(a[-1],b[0],a+b[1:]),(a[-1],b[-1],a+list(reversed(b[:-1]))),(a[0],b[-1],b+a[1:]),(a[0],b[0],list(reversed(b))+a[1:])]
                    for p1,p2,merged in variants:
                        if dist(p1,p2)<=tol:
                            open_paths[i]=merged;open_paths.pop(j);changed=True;break
                    if changed:break
        return closed+open_paths

    # Large centerline jobs: spatial hash gives near O(n) endpoint matching.
    cell=max(tol,1e-6)
    buckets={}
    alive={i:list(p) for i,p in enumerate(open_paths)}
    def key(pt):return (int(math.floor(pt[0]/cell)),int(math.floor(pt[1]/cell)))
    def add_endpoint(i,side,pt):buckets.setdefault(key(pt),set()).add((i,side))
    def remove_endpoint(i,side,pt):
        k=key(pt);s=buckets.get(k)
        if s:
            s.discard((i,side))
            if not s:buckets.pop(k,None)
    for i,p in alive.items():
        add_endpoint(i,0,p[0]);add_endpoint(i,1,p[-1])

    def nearest(pt,exclude):
        kx,ky=key(pt);best=None
        for dx in (-1,0,1):
            for dy in (-1,0,1):
                for j,side in buckets.get((kx+dx,ky+dy),()):
                    if j==exclude or j not in alive:continue
                    q=alive[j][0] if side==0 else alive[j][-1]
                    d=dist(pt,q)
                    if d<=tol and (best is None or d<best[0]):best=(d,j,side)
        return best

    for i in list(alive):
        if i not in alive:continue
        while True:
            p=alive[i]
            hit=nearest(p[-1],i)
            if hit is None:break
            _,j,side=hit;q=alive[j]
            remove_endpoint(i,0,p[0]);remove_endpoint(i,1,p[-1]);remove_endpoint(j,0,q[0]);remove_endpoint(j,1,q[-1])
            if side==1:q=list(reversed(q))
            alive[i]=p+q[1:]
            del alive[j]
            add_endpoint(i,0,alive[i][0]);add_endpoint(i,1,alive[i][-1])
    return closed+list(alive.values())

def simplify_path(path: Path, tolerance=0.03) -> Path:
    if len(path)<=2:return path
    try:
        from shapely.geometry import LineString
        g=LineString(path).simplify(tolerance,preserve_topology=True)
        return [(float(x),float(y)) for x,y in g.coords]
    except Exception:return path


def optimize_order(paths: List[Path]) -> List[Path]:
    if not paths:return []
    closed=[p for p in paths if is_closed(p)]
    openp=[p for p in paths if not is_closed(p)]
    def area(p):
        return abs(sum(p[i][0]*p[i+1][1]-p[i+1][0]*p[i][1] for i in range(len(p)-1))/2)
    # Small enclosed contours before large outer contours.
    closed.sort(key=area)
    ordered=closed[:]
    cur=ordered[-1][-1] if ordered else (0.0,0.0)

    # Exact greedy nearest-neighbour is O(n^2); keep it only where cheap.
    if len(openp)<=500:
        remaining=openp[:]
        while remaining:
            best=None
            for idx,p in enumerate(remaining):
                d1=dist(cur,p[0]);d2=dist(cur,p[-1])
                cand=(min(d1,d2),idx,d2<d1)
                if best is None or cand<best:best=cand
            _,idx,rev=best
            p=remaining.pop(idx)
            p=list(reversed(p)) if rev else p
            ordered.append(p);cur=p[-1]
        return ordered

    # Large centerline sets: deterministic sweep order, then orient each path
    # toward the current tool position. Complexity O(n log n).
    openp.sort(key=lambda p:(min(p[0][1],p[-1][1]),min(p[0][0],p[-1][0])))
    for p in openp:
        if dist(cur,p[-1])<dist(cur,p[0]):p=list(reversed(p))
        ordered.append(p);cur=p[-1]
    return ordered
