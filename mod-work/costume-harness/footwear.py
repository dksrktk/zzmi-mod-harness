"""Audit the actual footwear draws against independently retained feet, including hidden skin."""
import math
from pathlib import Path
import re
import sys

import numpy as np

from common import LAB, load, need, number, sha
import mesh_checks

sys.path.insert(0,str(LAB))
try:
    import body_sections
finally:
    sys.path.pop(0)


SHOES = re.compile(r"shoes?|boots?|footwear|sneakers?|pumps?|(?<!w)heels?|sandals?|loafers?|stilettos?|"
                   r"mary.?jane|slippers?|신발|구두|부츠|펌프스|하이힐|힐\b|샌들|메리제인|운동화|로퍼|장화|슬리퍼",re.I)
VIEWS=("front","side","oblique","top")


def required(spec,layout=None):
    if spec["scope"] in ("material","panel"):
        return set()
    parts=set(spec.get("footwear",{}))
    for p in spec["parts"]:
        name=p["id"]
        shape=p.get("construction",{}).get("shape","")
        if SHOES.search(f"{name} {shape}"):
            parts.add(name)
    for draw in (layout or {}).get("draws",[]):
        if SHOES.search(draw["part"]):
            parts.add(draw["part"])
    return parts


def production_parts(spec,src):
    if spec["scope"] not in ("new","refine") or src.get("diagnostic") or src.get("build"):
        return set()
    parts=required(spec,src.get("mesh"))
    if spec["scope"]=="refine":
        parts&={r["part"] for r in spec["refine"]["targets"]}
    return parts


def fitted(job,src,parts):
    """The receipt must describe this candidate and its actual solver outputs."""
    try:
        receipt=load(job/"shoe-fits"/(src["id"]+".json"))
        if receipt["candidate"]!=src["id"] or set(receipt["reports"])!=parts:
            return False
        for part in sorted(parts):
            path=Path(receipt["reports"][part])
            if not path.resolve().is_relative_to(job.resolve()) or sha(path)!=receipt["hashes"][part]:
                return False
            report=load(path)
            if not report["passed"] or report["rule"]["part"]!=part:
                return False
        return report["files"]==src["files"]
    except (OSError,ValueError,TypeError,KeyError):
        return False


def view(camera):
    # Nahida yaw/pitch are radians. A slightly pitched side view is not a top view.
    yaw=abs(math.remainder(number(camera["yaw"]),2*math.pi))
    pitch=number(camera["pitch"])
    if math.radians(65)<=pitch<=1.4:
        return "top"
    if abs(pitch)<=math.radians(18):
        if yaw<=math.radians(15):
            return "front"
        if abs(yaw-math.pi/2)<=math.radians(15):
            return "side"
        if math.radians(25)<=yaw<=math.radians(65):
            return "oblique"


def views(c,parts,shots):
    for part in sorted(parts):
        seen={view(s["camera"]) for s in shots if any(r["part"]==part for r in s["regions"])}
        missing=[v for v in VIEWS if v not in seen]
        c.test("H13","footwear views/"+part,not missing,dict(missing=missing),"incomplete")


def isolate(x,f,mask):
    faces=f[mask[f].all(axis=1)]
    need(len(faces)>0,"missing foot or shoe triangles")
    ids,tri=np.unique(faces,return_inverse=True)
    return x[ids],tri.reshape(-1,3),ids


def rotate(points,pivot,deg):
    a=math.radians(number(deg))
    need(abs(a)<=math.pi/2,"invalid joint rotation")
    cs,sn=math.cos(a),math.sin(a)
    pivot=np.asarray(pivot,dtype=float)
    need(pivot.shape==(3,) and np.isfinite(pivot).all(),"joint pivot in mm required")
    return (points-pivot)@np.array([[1,0,0],[0,cs,sn],[0,-sn,cs]])+pivot


def posed(points,pose,weight):
    # One rigid ankle rotation and an optional weighted toe rotation. No XYZ rescaling.
    if pose is None:
        return points
    need(set(pose)<= {"ankle_mm","ankle_deg","toe_mm","toe_deg"},"only joint rotations are supported")
    if "toe_deg" in pose:
        need(weight is not None and weight.shape==(len(points),) and np.isfinite(weight).all()
             and weight.min()==0 and weight.max()==1,"missing source toe weights")
        bent=rotate(points,pose["toe_mm"],pose["toe_deg"])
        points=points+(bent-points)*weight[:,None]
    return rotate(points,pose["ankle_mm"],pose["ankle_deg"])


def spans(edges,level):
    pieces=body_sections.sections(edges,level)
    if not pieces:
        return None
    section=np.vstack(pieces)
    return np.array([section[:,0].min(),section[:,0].max(),section[:,1].min(),section[:,1].max()])


def compare(c,label,foot,shoe,rule):
    x,f=foot
    y,g=shoe
    skin=body_sections.edge_sets(x,f)
    shell=body_sections.edge_sets(y,g)
    toe,heel=float(x[:,1].min()),float(x[:,1].max())
    length=heel-toe
    need(length>0 and np.ptp(x[:,0])>0 and np.ptp(x[:,2])>0,"invalid foot")
    extra=toe-float(y[:,1].min())
    limit=number(rule["toe_limit_mm"])
    need(limit>=0 and rule["basis"].strip(),"toe allowance needs a reference")
    c.test("H07",label+"/toe extension",extra<=limit+.001,
           dict(extra_mm=round(extra,3),limit_mm=limit,foot_length_mm=round(length,3)))
    # Stations run from toe to heel. Keep the sole test even for open uppers.
    coverage=rule["coverage"]
    roof={"closed":.4,"toe_box":.2,"open":0}
    need(coverage in roof,"specify closed, toe_box or open forefoot")
    rows=[]
    for region,stations in (("toes",(.05,.1,.15,.2)),("ball",(.25,.3,.35,.4)),
                            ("instep",(.45,.5)),("arch",(.55,.6,.65,.7)),("heel",(.8,.85,.9,.95))):
        for t in stations:
            level=toe+t*length
            a=spans(skin,level)
            need(a is not None,"incomplete independent foot at "+region)
            b=spans(shell,level)
            row=dict(region=region,y_mm=round(level,3),foot_mm=a.round(3).tolist())
            if b is None:
                row["missing"]=True
            else:
                row.update(shoe_mm=b.round(3).tolist(),sole_above_foot_mm=round(float(b[2]-a[2]),3),
                           thickness_deficit_mm=round(float((a[3]-a[2])-(b[3]-b[2])),3))
                row["underfoot"]=bool(b[2]<=a[2]+.001 and b[0]<a[1] and b[1]>a[0])
                if t<=roof[coverage]:
                    row["enclosed"]=bool(b[0]<=a[0]+.001 and b[1]>=a[1]-.001 and b[3]>=a[3]-.001)
            rows.append(row)
    bad=[r for r in rows if not r.get("underfoot") or not r.get("enclosed",True)]
    c.test("H07",label+"/sections",not bad,dict(order="xmin,xmax,zmin,zmax",failed=len(bad),samples=rows))
    hits,_,_=mesh_checks.crossings(y,g,x,f)
    c.test("H07",label+"/hidden skin",hits==0,dict(crossing_triangles=hits))


def reference(rule,mod):
    path=Path(rule["reference"])
    need(path.is_absolute() and not path.resolve().is_relative_to(Path(mod).resolve())
         and sha(path)==rule["sha256"],"changed or non-independent foot reference")
    unit=number(rule["scale_mm"])
    need(unit>0,"invalid foot units")
    if "pose" in rule:
        need(set(rule["pose"])=={"-X","+X"},"both foot poses required")
    with np.load(path,allow_pickle=False) as raw:
        x=raw["p"][:,:3].astype(float)*unit
        f=raw["f"].reshape(-1,3)
        weights=raw["toe_weights"] if "toe_weights" in raw else None
    need(x.shape[1]==3 and np.isfinite(x).all() and f.dtype.kind in "iu" and len(f)>0
         and f.min()>=0 and f.max()<len(x),"invalid independent foot mesh")
    return x,f,weights


def foot_for(ref,rule,sign,key):
    x,f,weights=ref
    foot,faces,ids=isolate(x,f,(sign*x[:,0]>0)&(x[:,2]<=number(rule["ankle_z_mm"])))
    pose=rule.get("pose",{}).get(key)
    foot=posed(foot,pose,weights[ids] if weights is not None else None)
    return foot,faces


def audit(c,part,layout,mod,spec):
    rule=spec.get("footwear",{}).get(part)
    need(rule,"footwear/"+part+": missing independent foot reference (spec.footwear)")
    ref=reference(rule,mod)
    scale=number(layout["scale_mm"])
    need(scale>0,"invalid shoe units")
    points,triangles=[],[]
    offset=0
    for draw in layout["draws"]:
        if draw["part"]==part:
            _,v,t=mesh_checks.geometry(mod,draw,scale)
            points.append(v)
            triangles.append(t+offset)
            offset+=len(v)
    need(points,"no output shoe draw for "+part)
    y,g=np.vstack(points),np.vstack(triangles)
    for sign,key in ((-1,"-X"),(1,"+X")):
        label="footwear/"+part+"/"+key
        try:
            foot,faces=foot_for(ref,rule,sign,key)
            shoe,mesh,_=isolate(y,g,sign*y[:,0]>0)
            compare(c,label,(foot,faces),(shoe,mesh),rule)
        except (KeyError,TypeError,ValueError,IndexError) as error:
            c.mark("H07",label,"incomplete",str(error))


def check(c,layout,mod,spec):
    parts=required(spec,layout)
    first=len(c.rows["H07"])
    for part in sorted(parts):
        c.attempt("H07",audit,part,layout,mod,spec)
    return any(r["status"]!="clear" for r in c.rows["H07"][first:])
