"""Bounded visual corrections for isolated ZZMI draws. Never supplies H14 or release evidence."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time
from tempfile import mkdtemp
import numpy as np

from common import ROOT, child, digest, load, need, read, save, sha, tree
import cloth_jobs
import convergence
import direction as d
import harness as h
import mesh_checks
import recapture
import release
import run_limits

NUMBER={"type":"number"}
VEC=d.obj(x=NUMBER,y=NUMBER,z=NUMBER)
SCHEMA=d.obj(action=d.choice("revise","match","hold"),progress=d.choice("initial","better","same","worse","unclear"),
             observations=d.rows(view=d.TEXT,finding=d.TEXT),reason=d.TEXT,preserve=d.TEXT,
             hanging=d.choice("free","fixed","unclear"),
             pivot=VEC,rotate=VEC,shift=VEC,scale=VEC,radius=NUMBER)
PROMPT="""너는 의상 조형 제작자이자 반복 검수자다. 참고 사진과 나히다 뷰어에서 촬영한 동일 시점의 초기·직전·현재
후보를 매번 직접 대조한다. 지정 파츠만 평가한다. 얼굴 폭 대비 실루엣, 비례와 방향, 장식과 부착 상태를
시점별로 구체적으로 기술한다. 원근·포즈 차이를 감안한다. 직전보다 나빠진 수정, 머리 관통, 이탈을 숨기지 않는다.
실제 차이가 남고 안전하게 줄일 수 있으면 revise, 목표에 충분히 가까우면 match, 자료 부족 또는 허용 연산으로
해결 불가능하면 hold. 현 후보 기준으로 한 차례의 3D 조형 수치를 직접 결정한다. 미세한 차이에 과보정하지 않는다.
모델 좌표는 mm 단위, +Z 위, -Y 캐릭터 앞, +X 정면 화면 왼쪽이다. pivot은 부착점 또는 국소 브러시 중심이다.
rotate는 오른손 XYZ 오일러 각도(도), +X 회전은 앞쪽(-Y)을 내린다. shift는 이동량 mm, scale은 축별 배율.
각 축 회전 ±8도, 평행이동 ±10mm, 배율 0.92~1.08. radius 0은 파츠 전체에 적용하고 20~800mm는
중심에서 반경까지 감쇠한다. 금속 장식과 천의 연결을 유지하고 파츠가 몸에서 떨어지지 않게 한다.
시점마다 새로 판단한다. 이전 조형 방향을 계속 밀지 말고 기준 인체 비율과 원근 오차 이내인 차이는 남은 결함으로
확정하지 않는다. 특히 매달린 끈, 추, 장식이 중력과 어긋나거나 몸을 통과하지 않는지 확인한다.
verticalGroups는 메시에서 따로 분리된 가느다란 수직 부품 후보이다. 자유롭게 매달린 장식이면 hanging=free,
고정된 구조물이거나 해당 부품이 없으면 fixed, 불분명하면 unclear. free는 연결점만 옮기고 수직 방향을 유지한다.
match/hold는 단위배율, 나머지 0."""


def groups(tri,size):
    parent=np.arange(size)
    while True:
        roots=parent[tri]
        low=roots.min(axis=1)
        if np.all(roots==low[:,None]):
            break
        np.minimum.at(parent,roots,low[:,None])
        parent=parent[parent]
    order=parent.argsort()
    return np.split(order,np.flatnonzero(np.diff(parent[order]))+1)


def pendants(xyz,tri):
    """Find disconnected vertical cords with a supported top and free lower end."""
    parts=groups(tri,len(xyz))
    need(len(parts)<30000,"excessive component count")
    large=np.concatenate([g for g in parts if np.linalg.norm(np.ptp(xyz[g],axis=0))>
                          np.linalg.norm(np.ptp(xyz,axis=0))*.38] or [np.array([],int)])
    if not len(large):
        return []
    small=[g for g in parts if np.linalg.norm(np.ptp(xyz[g],axis=0))<=45]
    claimed=set()
    found=[]
    for g in parts:
        v=xyz[g]
        span=np.ptp(v,axis=0)
        if span[2]<50 or np.linalg.norm(span[:2])>.2*span[2] or np.isin(g,large).any():
            continue
        top=v[v[:,2]>=v[:,2].max()-1].mean(0)
        foot=v[v[:,2]<=v[:,2].min()+1].mean(0)
        surface=xyz[large]
        if np.linalg.norm(surface-top,axis=1).min()>8 or np.linalg.norm(surface-foot,axis=1).min()<10:
            continue
        attached=[g]
        for piece in small:
            center=xyz[piece].mean(0)
            if (center[2]<top[2]-5 and int(piece[0]) not in claimed
                    and np.linalg.norm(v-center,axis=1).min()<=5):
                attached.append(piece)
                claimed.add(int(piece[0]))
        found.append(dict(anchor=top.tolist(),length=float(span[2]),ids=np.concatenate(attached).tolist()))
    return found


def operation(answer,xyz):
    op={key:[answer[key][axis] for axis in "xyz"] for key in ("pivot","rotate","shift","scale")}
    op["radius"]=answer["radius"]
    need(all(abs(x)<=8 for x in op["rotate"]) and all(abs(x)<=10 for x in op["shift"])
         and all(.92<=x<=1.08 for x in op["scale"]) and (op["radius"]==0 or 20<=op["radius"]<=800),
         "brush exceeds per-step limits")
    need(np.all((xyz.min(0)-50<=op["pivot"]) & (op["pivot"]<=xyz.max(0)+50)),"pivot outside draw")
    return op


def geometry(src,part):
    layout=src["mesh"]
    need(layout and layout.get("scale_mm")==1000,"sculpt requires meter-space mesh")
    targets=[r for r in layout["draws"] if r["part"]==part]
    need(len(targets)==1 and part.lower() not in ("skin","body","face","feet"),"select one independent garment draw")
    draw=targets[0]
    need(draw["stride"] in (12,40),"expected float3 position or float3 position/normal/tangent + sign")
    mod=Path(src["mod"])
    ids,xyz,tri=mesh_checks.geometry(mod,draw,1000)
    for other in layout["draws"]:
        if other is not draw and other["vb"].casefold()==draw["vb"].casefold():
            other_ids,_,_=mesh_checks.geometry(mod,other,1000)
            need(not np.intersect1d(ids,other_ids).size,"shared vertex with another draw")
    vb=child(mod,draw["vb"])
    raw=np.fromfile(vb,"<f4").reshape(-1,draw["stride"]//4)
    need(np.isfinite(raw[ids]).all(),"invalid vertex")
    return draw,ids,xyz,tri,raw


def allowed(spec,config,draw):
    part=config["part"]
    need(part in {p["id"] for p in spec["parts"]},"unplanned sculpt target")
    if spec["scope"]=="refine":
        need(any(t["part"]==part and draw["vb"] in t["files"] for t in spec["refine"]["targets"]),
             "outside refinement targets")


def enqueue(job,src,folder,stop,record):
    command=[sys.executable,"-B","-X","utf8",str(cloth_jobs.QUEUE),"enqueue",
             "--script",str(ROOT/"blender_sculpt.py"),"--job",str(job),"--candidate",src["id"],
             "--estimate","12","--timeout","180","--input",str(folder/"input.npz"),
             "--input",str(folder/"brush.json"),"--args",str(folder)]
    need(not stop(),"paused before queue")
    ticket=json.loads(subprocess.check_output(command,encoding="utf8",timeout=25))
    save(folder/"ticket.json",ticket)
    record("sculpting",queue=ticket["id"])
    last_start=0
    with closing(sqlite3.connect(cloth_jobs.DATABASE.as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
        while not stop():
            state,output=db.execute("SELECT state,output FROM jobs WHERE id=?",(ticket["id"],)).fetchone()
            if state=="succeeded":
                return ticket["id"]
            need(state in ("running","queued"),f"Blender {ticket['id']} {state} {str(output)[-600:]}")
            if state=="queued" and time.monotonic()-last_start>8:
                cloth_jobs.start_pending(job,{"sculpt":dict(state=state,id=ticket["id"])})
                last_start=time.monotonic()
            time.sleep(1)
    with closing(sqlite3.connect(cloth_jobs.DATABASE,timeout=5)) as db,db:
        db.execute("UPDATE jobs SET state='held_stale' WHERE id=? AND state='queued' AND id IN "
                   "(SELECT job_id FROM job_policy WHERE owner=? AND candidate=?)",
                   (ticket["id"],str(job.resolve()),src["id"]))
    raise ValueError("stopped while waiting for Blender")


def check_vertices(old,new,tri,original):
    need(old.shape==new.shape and new.dtype==old.dtype and np.isfinite(new).all(),"invalid export")
    def faces(data):
        a,b,c=data[tri,:3].astype(float).transpose(1,0,2)
        return np.cross(b-a,c-a)
    a,b=faces(old),faces(new)
    ok=np.linalg.norm(a,axis=1)>1e-12
    need(ok.any() and np.all((a[ok]*b[ok]).sum(1)>0),"inverted or collapsed triangle")
    distance=np.linalg.norm(new[:,:3]-old[:,:3],axis=1)*1000
    total=np.linalg.norm(new[:,:3]-original[:,:3],axis=1)*1000
    need(.05<float(distance.max())<=95 and float(total.max())<=180,"negligible or excessive displacement")
    if old.shape[1]==10:
        need(np.array_equal(old[:,9],new[:,9]),"tangent handedness changed")
        moved=distance>0
        n=new[moved,3:6]
        t=new[moved,6:9]
        need(all(np.allclose(np.linalg.norm(v,axis=1),1,atol=.002) for v in (n,t))
             and np.max(abs((n*t).sum(1)))<.002,"bad normals/tangents")
    return dict(moved=int((distance>0).sum()),max_mm=float(distance.max()),total_mm=float(total.max()),
                faces=int(ok.sum()),degenerate_before=int((~ok).sum()))


def export(job,src,folder,draw,ids,tri,raw,original,op,stop,record):
    save(folder/"brush.json",dict(candidate=src["id"],op=op,draw=draw))
    np.savez(folder/"input.npz",vertices=raw[ids],triangles=tri)
    ticket=enqueue(job,src,folder,stop,record)
    edited=np.load(folder/"edited.npy",allow_pickle=False)
    stats=check_vertices(raw[ids],edited,tri,original)
    for pendant in op["pendants"]:
        group=pendant["ids"]
        delta=edited[group,:3]-raw[ids[group],:3]
        need(np.ptp(delta,axis=0).max()<1e-6,"pendant rotation or stretching")
    stats["free_groups"]=len(op["pendants"])
    need(not stop() and tree(src["mod"])==src["files"],"stale queue result")
    dest=folder/"mod"
    shutil.copytree(src["mod"],dest,symlinks=True)
    need(tree(dest)==src["files"],"copy mismatch")
    raw[ids]=edited
    raw.tofile(child(dest,draw["vb"]))
    checked=tree(dest)
    expected=dict(src["files"])
    expected[draw["vb"]]=sha(child(dest,draw["vb"]))
    need(checked==expected and checked!=src["files"],"unexpected file changes")
    indices,points,faces=mesh_checks.geometry(dest,draw,1000)
    need(np.array_equal(indices,ids) and np.array_equal(faces,tri) and
         np.allclose(points,edited[:,:3].astype(float)*1000),"draw changed at export")
    evidence=dict(stats,queue=ticket,blender=load(folder/"blender.json"),sha=checked[draw["vb"]])
    save(folder/"export.json",evidence)
    return dest,checked,evidence

def review(job,frozen,src,config,xyz,shots,history,end,stop,pendants):
    pictures=[]
    def add(path,expected):
        path=Path(path)
        need(sha(path)==expected,"changed image")
        if path not in pictures:
            pictures.append(path)
        return pictures.index(path)+1
    spec=frozen["spec"]
    import wear
    wear_record=load(job/"wear.json") if (job/"wear.json").exists() else None
    refs=[]
    for name in config["references"]:
        row=wear_record["images"].get(name) if wear_record else None
        if wear_record:
            need(wear.eligible(wear_record,config["part"],name),"reference has wrong wearing state")
        path=wear.image(job,spec["source"],name,wear_record)
        refs.append(add(path,row["sha"] if row else sha(path)))
    need(h.garment.catalog(spec["source"])==frozen["media"],"changed source catalog")
    need(refs,"no reference images")
    def views(frames):
        need(frames.keys()==shots.keys(),"incomplete view set")
        for k,row in frames.items():
            need(row["camera"]==shots[k]["camera"] and row["triangles"]==shots[k]["triangles"]
                 and row["meshes"]==shots[k]["meshes"],"camera or topology changed")
        return {k:add(v["image"],v["image_sha"]) for k,v in frames.items()}
    old=views(history[0]["shots"]) if history else {}
    previous=views(history[-1]["shots"]) if history else {}
    current=views(shots)
    if history:
        need(current!=previous,"geometry not visible in captured views")
    feedback=job/"direction-feedback.txt"
    inputs=dict(goal=spec["goal"],part=config["part"],feedback=read(feedback) if feedback.exists() else "",
                references=refs,initial=old,previous=previous,current=current,
                min_mm=xyz.min(0).round(2).tolist(),max_mm=xyz.max(0).round(2).tolist(),
                center_mm=xyz.mean(0).round(2).tolist(),
                verticalGroups=[dict(anchor_mm=r["anchor"],length_mm=r["length"]) for r in pendants],
                instructions=config.get("goal",""))
    schema=d.obj(**{**SCHEMA["properties"],"observations":d.obj(**{key:d.TEXT for key in shots})})
    def check(answer):
        need(answer["observations"].keys()==shots.keys(),"missing view assessment")
        need((answer["progress"]=="initial")==bool(not history),"wrong comparison stage")
        if answer["action"]=="revise":
            operation(answer,xyz)
    schema["properties"]["progress"]=d.choice("better","same","worse","unclear") if history else d.choice("initial")
    for attempt in range(3):
        try:
            return d.request(job,"sculpt",PROMPT,inputs,pictures,schema,check,True,True,end,stop)
        except ValueError as error:
            if (stop() or attempt==2 or run_limits.exhausted(job)
                    or not str(error).startswith("sculpt unavailable:")):
                raise
            time.sleep(attempt+1)


def step(supervisor,config,expected,stamp):
    job=supervisor.job
    frozen=supervisor.frozen
    src=supervisor.src
    def stop():
        return supervisor.stop() or stamp(job)!=expected
    need(not src.get("diagnostic") and not src.get("build"),"sculpt on editable pre-physics copy")
    limit=config.get("limit",4)
    need(type(limit) is int and 1<=limit<=8 and len(config["cameras"])>=2,"sculpt limits / view coverage")
    draw,ids,xyz,tri,raw=geometry(src,config["part"])
    allowed(frozen["spec"],config,draw)
    if draw["vb"] in supervisor.data.get("pins",[]) or draw["vb"] in frozen["spec"]["protect"]:
        return "manual_protection"
    ledger=job/"sculpt.json"
    state=load(ledger) if ledger.exists() else {}
    context=digest([expected[0],config,src["plan"]])
    if state.get("current")!=src["id"] or context!=state.get("context"):
        state=dict(current=src["id"],context=context,history=[],original=src["mod"],files=src["files"])
    history=state["history"]
    if history and history[-1]["candidate"]==src["id"] and history[-1].get("phase"):
        return history[-1]["phase"]
    if run_limits.exhausted(job):
        return "budget"
    folder=Path(mkdtemp(dir=job,prefix=f"sculpt-{len(history):02d}-"))
    supervisor.record("capturing",folder=str(folder),iteration=len(history))
    shots=recapture.capture(folder/"views",src,config["character"],config["cameras"],stop)
    save(job/"recaptured.json",shots)
    supervisor.record("evaluating")
    hanging=pendants(xyz,tri)
    decision=review(job,frozen,src,config,xyz,shots,history,supervisor.end,stop,hanging)
    save(folder/"decision.json",decision)
    need(not stop() and tree(src["mod"])==src["files"],"changed during review")
    row=dict(candidate=src["id"],folder=str(folder),shots=shots,decision=decision)
    history.append(row)
    phase=None
    if decision["progress"]=="worse":
        phase="sculpt_regression"
    elif decision["action"]=="hold" or (hanging and decision["hanging"]=="unclear"):
        phase="sculpt_held"
    elif decision["action"]=="match":
        phase="sculpt_match" if decision["progress"] in ("initial","better","same") else "sculpt_held"
    elif len(history)>limit:
        phase="sculpt_limit"
    elif len(history)>=3 and all(r["decision"]["progress"] in ("same","unclear") for r in history[-2:]):
        phase="sculpt_stalled"
    if phase:
        row["phase"]=phase
        save(ledger,state)
        return phase
    op=operation(decision,xyz)
    op["pendants"]=hanging if decision["hanging"]=="free" else []
    vb=child(state["original"],draw["vb"])
    need(sha(vb)==state["files"][draw["vb"]],"starting geometry changed")
    original=np.fromfile(vb,"<f4").reshape(raw.shape)[ids]
    supervisor.record("sculpting",detail=decision["reason"])
    prior=history[-2].get("applied") if len(history)>1 else None
    variants=convergence.variants(op,prior) if prior else []
    if decision["progress"] in ("same","unclear") and not variants:
        half=dict(op)
        for field in ("rotate","shift","scale"):
            half[field]=[(v+(field=="scale"))/2 for v in op[field]]
        variants=[half,op]
    if variants:
        # The shared Blender queue is serial. Both drafts start from the same untouched source.
        panels={"current":[Path(s["image"]) for s in shots.values()]}
        trials={}
        for index,brush in enumerate(variants):
            name=f"variant-{index}"
            trial=folder/name
            trial.mkdir()
            output=export(job,src,trial,draw,ids,tri,raw.copy(),original,brush,stop,supervisor.record)
            preview=dict(mod=str(output[0]),files=output[1],id=digest(output[1]))
            captures=recapture.capture(trial/"views",preview,config["character"],config["cameras"],stop)
            need(all(s["camera"]==shots[k]["camera"] and s["triangles"]==shots[k]["triangles"]
                     for k,s in captures.items()),"unmatched comparison cameras")
            panels[name]=[Path(captures[k]["image"]) for k in shots]
            trials[name]=(brush,output)
        import wear
        wr=load(job/"wear.json") if (job/"wear.json").is_file() else None
        refs=[wear.image(job,frozen["spec"]["source"],k,wr) for k in config["references"]]
        comparison=convergence.blind(job,refs,panels,dict(part=config["part"],views=list(shots),
            goal=frozen["spec"]["goal"],preserve=decision["preserve"]),(True,True,supervisor.end,stop))
        row["blind"]=comparison
        if comparison["selected"] not in trials:
            row["phase"]="sculpt_stalled" if comparison["selected"]=="current" else "sculpt_held"
            save(ledger,state)
            return row["phase"]
        op,(dest,files,evidence)=trials[comparison["selected"]]
        save(folder/"export.json",evidence)
    else:
        dest,files,evidence=export(job,src,folder,draw,ids,tri,raw,original,op,stop,supervisor.record)
    row["applied"]={key:op[key] for key in ("rotate","shift","scale")}
    for rule in frozen["spec"].get("refine",{}).get("protect_ranges",[]):
        name,first,end=rule["file"],rule["start"],rule["end"]
        if name==draw["vb"]:
            need(vb.read_bytes()[first:end]==child(dest,name).read_bytes()[first:end],"protected range changed")
    need(evidence["sha"] not in [state["files"][draw["vb"]]]+[r["export"]["sha"] for r in history[:-1]],
         "repeated geometry")
    with release.lock(job/"running.lock"):
        need(h.candidate(job,frozen)==src and h.tools()==src["tools"] and tree(src["mod"])==src["files"]
             and tree(dest)==files and not stop(),"stale sculpt handoff")
        h.bind(job,dest,mesh=src["mesh"])
        supervisor.src=h.candidate(job,frozen)
        row.update(export=evidence,output=supervisor.src["id"])
        state.update(current=supervisor.src["id"])
        save(ledger,state)
        h.inspection.measure(job,frozen,supervisor.src)
        supervisor.record("rechecking",checkpoint=files)
    return "recheck"
