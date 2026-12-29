"""Cross-check a frozen, pre-export draw list against saved buffers and actual INI branches."""
import contextlib
import itertools
import math
from pathlib import Path
import re
import sys
import numpy as np

from common import ROOT, child, need, number, sha
import draw_range_audit
import fit_intent_audit
import panel


def assignment(lines,key):
    values = [line.partition("=")[2].strip() for line in lines if line.partition("=")[0].strip()==key]
    need(len(values)==1,"expected one "+key+" assignment")
    return values[0]


def from_reference(root, spec):
    """Read simple ZZMI ResourceXXXIB / ResourceXXXPosition exports before integration."""
    root=Path(root).resolve()
    table=panel.sections(child(root,spec["ini"]))
    result=[]
    for section,guards,line in panel.draw_lines(table):
        if not line.startswith("drawindexed"):
            continue
        ib=assignment(table[section],"ib")
        need(ib.endswith("ib"),"supply --mesh for custom resources")
        vb=ib[:-2]+"position"
        part="skin"
        if guards:
            match=re.fullmatch(r"if \$(\w+)(?:\s*==\s*1)?",guards[0])
            need(len(guards)==1 and match,"supply --mesh for custom conditions")
            part=match[1]
            need(part in {p["id"] for p in spec["parts"]},"unknown part "+part)
        count,first,base=map(int,line.split("=")[1].split(","))
        result.append(dict(section=section,part=part,ib=assignment(table[ib],"filename"),
                           vb=assignment(table[vb],"filename"),stride=int(assignment(table[vb],"stride")),
                           format=assignment(table[ib],"format").upper().removeprefix("DXGI_FORMAT_"),
                           count=count,first=first,base=base))
    return dict(root=str(root),scale_mm=spec.get("scale_mm",1000),draws=result)


def fingerprint(layout, mod):
    base = Path(layout["root"])
    need(base.is_absolute() and layout["draws"], "pre-export buffer root and draws required")
    files = {}
    for draw in layout["draws"]:
        for key in ("ib","vb"):
            name = draw[key]
            ref = child(base,name)
            need(not ref.samefile(child(mod,name)), "use independent pre-export geometry")
            if name not in files:
                files[name] = sha(ref)
    return files


def geometry(folder, draw, scale):
    ib,vb = (child(folder,draw[k]) for k in ("ib","vb"))
    args = {k:draw[k] for k in ("format","stride","count","first","base")}
    audit = draw_range_audit.audit(ib,vb=vb,**args)
    need(audit["status"]=="RANGE_CHECKS_PASSED",str(audit["issues"]))
    dtype = {"R32_UINT":"<u4","R16_UINT":"<u2"}[draw["format"]]
    faces = np.fromfile(ib,dtype,count=draw["count"],offset=draw["first"]*np.dtype(dtype).itemsize)
    faces = faces.astype(np.int64).reshape(-1,3)+draw["base"]
    stride = draw["stride"]
    need(stride>=12 and stride%4==0 and len(faces)>0,"expected XYZ float stream")
    points = np.memmap(vb,"<f4",mode="r").reshape(-1,stride//4)
    ids,tri = np.unique(faces,return_inverse=True)
    xyz = points[ids,:3].astype(float)*scale
    need(np.isfinite(xyz).all(),"invalid position")
    return ids,xyz,tri.reshape(-1,3)


def inspect_mesh(c, layout, mod, spec):
    scale = number(layout["scale_mm"])
    need(scale>0,"invalid model units")
    required = {p["id"] for p in spec["parts"]}
    actual = {d["part"] for d in layout["draws"]}
    need(required<=actual,"unmapped parts: "+str(sorted(required-actual)))
    for d in layout["draws"]:
        label = f'{d["part"]}/{d["ib"]}/{d["first"]}'
        ref,x,f = geometry(layout["root"],d,scale)
        ids,y,g = geometry(mod,d,scale)
        # Match real faces independent of export ordering, preserving winding.
        def canonical(tris):
            return tris[np.arange(len(tris))[:,None],(tris.argmin(1)[:,None]+np.arange(3))%3]
        def ordered(tris):
            return tris[np.lexsort(tris.T[::-1])]
        expected = ordered(canonical(ref[f]))
        found = ordered(canonical(ids[g]))
        same = np.array_equal(expected,found)
        c.test("H05",label+"/faces",same,{"expected":len(f),"actual":len(g)})
        if not same:
            continue
        # UV-split vertices that coincide in the reference must stay welded in space.
        _,first,groups = np.unique(x,axis=0,return_index=True,return_inverse=True)
        drift = np.linalg.norm(y-y[first[groups.ravel()]],axis=1)
        c.test("H05",label+"/seams",bool(drift.max()<=.001),{"max_mm":float(drift.max())})
        def normals(points):
            a,b,e = points[np.searchsorted(ids,found)].transpose(1,0,2)
            return np.cross(b-a,e-a)
        inverted = int(((normals(x)*normals(y)).sum(1)<=0).sum())
        c.test("H05",label+"/orientation",inverted==0,inverted)
        _,weld = np.unique(y,axis=0,return_inverse=True)
        # Opposite winding is allowed for a paired lining.
        repeats = len(g)-len(np.unique(canonical(weld.ravel()[g]),axis=0))
        c.test("H05",label+"/duplicates",repeats==0,repeats)


def accelerator():
    sys.path.insert(0,str(ROOT.parent/"lucia-azure-r4"))
    try:
        with contextlib.redirect_stdout(sys.stderr):
            import accelerate as ac
    finally:
        sys.path.pop(0)
    return ac


def crossings(x,f,y,g):
    ac=accelerator()
    wp=ac.wp
    with contextlib.redirect_stdout(sys.stderr):
        mesh=ac.tree(ac.vec(y),g)
        verts=ac.vec(x)
        counts=wp.empty(len(f),dtype=int)
        wp.launch(ac.overlap,len(f),inputs=[mesh.id,verts,wp.array(f,dtype=wp.vec3i),counts])
        return int(np.count_nonzero(counts.numpy())),mesh,verts


def fit(c, layout, mod, spec):
    """Recompute static crossings and surface distances; never infer gaps from two diameters."""
    scale = number(layout["scale_mm"])
    need(scale>0,"invalid scale")
    def surface(part, region=None):
        rows = [d for d in layout["draws"] if d["part"]==part]
        if region:
            rows = [d for d in rows if all(d[k]==region[k] for k in ("first","count","base","stride","format"))
                    and all(Path(d[k])==Path(region[k]) for k in ("ib","vb"))]
        need(rows,"no surface draws for "+part)
        verts,faces,offset = [],[],0
        for d in rows:
            _,v,f = geometry(mod,d,scale)
            verts.append(v)
            faces.append(f+offset)
            offset+=len(v)
        return np.vstack(verts),np.vstack(faces)
    for name,rule in spec["regions"].items():
        part = rule.get("part",name)
        target = rule.get("surface","skin")
        need(part!=target,"self comparison")
        x,f = surface(part,rule.get("draw"))
        y,g = surface(target)
        hits,mesh,verts=crossings(x,f,y,g)
        with contextlib.redirect_stdout(sys.stderr):
            _,face,uv = accelerator().nearest(mesh,verts)
        c.test("H07",name+"/measured crossings",hits==0,{"triangles":len(f),"hits":hits})
        need((face>=0).all(),"unresolved surface query")
        a,b,e = y[g[face]].transpose(1,0,2)
        near = e + (a-e)*uv[:,0:1]+(b-e)*uv[:,1:2]
        gaps = np.linalg.norm(x-near,axis=1)
        if rule["role"]!="FREE":
            result = fit_intent_audit.gap_report(dict(rule,name=name,units="mm",
                distance_kind="unsigned_nearest_distance",distances=gaps.tolist()),"mm")
            result.update(peak_position_mm=x[gaps.argmax()].tolist(),surface=target,part=part)
            c.mark("H07",name+"/measured gap",{"SAMPLES_WITHIN_BOUNDS":"clear",
                   "CHECK_FAILURES":"failed"}.get(result["status"],"incomplete"),result)


def draw_key(draw):
    return (draw["section"].lower(),draw["count"],draw["first"],draw["base"])


def visible_draws(table, sections, env):
    result = set()
    for name in sections:
        state = dict(env)
        stack,active = [],True
        for line in table[name]:
            op,_,arg=line.partition(" ")
            if op=="if":
                stack.append((active,False))
                active=active and bool(panel.expression(arg,state))
            elif op in ("else","elif"):
                parent,taken=stack[-1]
                stack[-1]=parent,taken or active
                active=parent and not (taken or active) and (op=="else" or bool(panel.expression(arg,state)))
            elif op=="endif":
                active=stack.pop()[0]
            elif active:
                lhs,_,value=map(str.strip,line.partition("="))
                if lhs.startswith("$") and "\\" not in lhs:
                    state[lhs.replace("$","v_")]=panel.expression(value,state)
                elif lhs=="drawindexed":
                    key=(name,*map(int,value.split(",")))
                    need(len(key)==4 and key not in result,"duplicate or dynamic draw")
                    result.add(key)
                elif lhs=="run" and value.startswith("commandlist") and "\\" not in value:
                    raise ValueError("indirect draw requires an explicit trace: "+value)
        need(not stack,"incomplete draw condition")
    return result


def transitions(c, layout, ini, spec):
    """Enumerate actual key transitions and compare all affected draw ranges, including liners."""
    table=panel.sections(ini)
    draws={draw_key(d):d for d in layout["draws"]}
    need(len(draws)==len(layout["draws"]),"duplicate draw mapping")
    sections={name for name,lines in table.items() if any(re.match(r"drawindexed\s*=",x) for x in lines)}
    need(sections=={key[0] for key in draws},"unmapped indexed draw section")
    for key,d in draws.items():
        ib=assignment(table[key[0]],"ib")
        need(Path(assignment(table[ib],"filename"))==Path(d["ib"]),"different IB "+key[0])
        vb=d.get("position_resource",ib[:-2]+"position").lower()
        need(Path(assignment(table[vb],"filename"))==Path(d["vb"]) and
             int(assignment(table[vb],"stride"))==d["stride"],"different XYZ stream "+key[0])
    toggles=spec["toggles"]
    keys=[t["var"].lower().replace("$","v_") for t in toggles]
    values=[t["values"] for t in toggles]
    need(len(set(keys))==len(keys) and math.prod(map(len,values))<=4096,"split or resolve toggle coverage")
    active=spec["active"].lower().replace("$","v_")
    initial={k.replace("$","v_"):v for k,v in layout.get("constants",{}).items()}
    initial[active]=1
    universe=set()
    for combo in itertools.product(*values):
        env={**initial,**dict(zip(keys,combo))}
        now=visible_draws(table,sections,env)
        universe.update(now)
        expected={d["part"] for d in draws.values()}
        for t,v in zip(toggles,combo):
            controlled=set().union(*t["visible"].values())
            expected-=controlled-set(t["visible"][str(v)])
        for t,v in zip(toggles,combo):
            restored=set(t["restored"][str(v)])
            need(restored<={draws[k]["part"] for k in now},"missing underlying surface "+str(restored))
        wanted={k for k,d in draws.items() if d["part"] in expected}
        if now!=wanted:
            c.mark("H11","draw visibility","failed",dict(state=combo,difference=sorted(now^wanted)))
            return
        for i,t in enumerate(toggles):
            name=t["binding"].lower()
            key=keys[i]
            next_value=values[i][(values[i].index(combo[i])+1)%len(values[i])]
            for on in (0,1):
                trial={**env,active:on}
                if "type = cycle" in table[name]:
                    conditions=[line.split("=",1)[1].strip() for line in table[name] if line.startswith("condition")]
                    assignments=[line for line in table[name] if line.startswith("$")]
                    need(len(assignments)==1,"ambiguous cycle")
                    var,seq=map(str.strip,assignments[0].split("=",1))
                    seq=list(map(int,seq.split(",")))
                    if all(panel.expression(x,trial) for x in conditions):
                        trial[var.replace("$","v_")]=seq[(seq.index(combo[i])+1)%len(seq)]
                else:
                    panel.execute(table,name,trial)
                expected_state=list(combo)
                if on:
                    expected_state[i]=next_value
                if [trial[k] for k in keys]!=expected_state:
                    c.mark("H11","key transition","failed",dict(key=name,state=combo,active=on))
                    return
    c.test("H11","all indexed states",set(draws)==universe,dict(states=math.prod(map(len,values)),draws=len(universe)))
