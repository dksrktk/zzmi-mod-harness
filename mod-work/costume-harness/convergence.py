"""Evidence and convergence rules shared by art direction and historical replay."""
import hashlib
from pathlib import Path
import random
import numpy as np
from PIL import Image

from common import digest,load,need,number,sha


def regions(shots,paths=None,wear=None):
    """Candidate IDs, file encodings and annotations outside the crop are not visual changes."""
    out={}
    for shot in shots:
        view=shot["key"]
        camera={k:v for k,v in shot.get("camera",{}).items() if k not in
                ("model","fit_measurement","pose_note") and not k.endswith("_mm")}
        if "fit_pose" in camera:
            camera["fit_pose"]={k:v for k,v in camera["fit_pose"].items() if k not in ("source","posed")}
        path=paths[view] if paths else Path(shot["image"])
        need(sha(path)==shot["image_sha"],"changed capture")
        with Image.open(path) as im:
            image=im.convert("RGB")
        for r in shot["comparisons"]:
            part=r["part"]
            box=r["box"]
            a,b,c,d=box
            need(0<=a<c<=image.width and 0<=b<d<=image.height,"invalid review region")
            crop=image.crop(tuple(box))
            key=digest([view,part])
            basis=digest([shot["reference_sha"],r["reference_box"],shot["pose"],shot.get("reference_pose"),
                          camera,box,(wear or {}).get((view,part))])
            pixels=hashlib.sha256(crop.tobytes()).hexdigest()
            small=crop.resize((48,48),Image.Resampling.BOX)
            out[key]=dict(basis=basis,pixels=pixels,sample=small.tobytes().hex(),view=view,part=part)
    return out


def signature(region):
    return digest([region["basis"],region["pixels"]])


def reusable(accepted,region):
    return accepted["check"]["verdict"]=="match" and signature(region)==accepted["signature"]


def variants(op,prior):
    """Only reduce steps on axes which reversed. Never expand the proposed displacement."""
    scales={}
    for field in ("scale","rotate","shift"):
        neutral=1 if field=="scale" else 0
        scales[field]=[.5 if (x-neutral)*(y-neutral)<0 else 1.
                       for x,y in zip(op[field],prior[field])]
    def at(factor):
        out=dict(op)
        for field,w in scales.items():
            base=1 if field=="scale" else 0
            out[field]=[base+(x-base)*factor*a for x,a in zip(op[field],w)]
        return out
    return [at(.5),at(1.)] if any(min(x)<1 for x in scales.values()) else []


def difference(old,new):
    if not old or old["basis"]!=new["basis"]:
        return "new"
    if old["pixels"]==new["pixels"]:
        return "identical"
    def sample(item):
        return np.frombuffer(bytes.fromhex(item["sample"]),np.uint8).astype("i2")
    diff=np.abs(sample(old)-sample(new)).reshape(-1,3)
    # Avoid blind spots for small, high contrast changes such as a broken seam.
    if diff.mean()<.8 and diff.max()<=12 and (diff.max(1)>5).mean()<.01:
        return "minor"
    return "changed"


def observation(state,direction,value=None,*,same=False,improving=False,recapture=False):
    """A reversal on a changed candidate brackets the solution; on identical input it needs adjudication."""
    if recapture:
        state["captures"]=state.get("captures",0)+1
        return "recapture" if state["captures"]<=2 else "hold"
    before=state.get("sign")
    if direction==0:
        state.update(sign=0,locked=True,stale=0)
        return "keep"
    if same and before is not None and before!=direction:
        return "dispute"
    state.update(locked=False,sign=direction)
    if value is not None:
        number(value)
        lo,hi=state.get("low"),state.get("high")
        if (direction>0 and hi is not None and value>=hi) or (direction<0 and lo is not None and value<=lo):
            state["sign"]=before
            return "dispute"
        if direction>0:
            state["low"]=max(lo,value) if lo is not None else value
        else:
            state["high"]=min(hi,value) if hi is not None else value
        if "low" in state and "high" in state:
            state["next"]=(state["low"]+state["high"])/2
    if before and before!=direction:
        state["reversals"]=state.get("reversals",0)+1
        state["fraction"]=.5**state["reversals"]
    state["stale"]=0 if improving else state.get("stale",0)+1
    if state.get("tries",0)>=6 or state["stale"]>3 or (state.get("tries",0)>=3 and not improving):
        return "hold"
    state["tries"]=state.get("tries",0)+1
    return "bracket" if "next" in state else "dampen" if state.get("reversals") else "revise"


def metric(state,m,delta):
    """Freeze the first credible source observation, not successive model estimates."""
    if m["confidence"]=="low" or m["unit"]=="unseen":
        return observation(state,0,recapture=True)
    value=m["value"]
    target=m["target"]
    tolerance=m["tolerance"]
    for x in (value,target,tolerance):number(x)
    need(tolerance>0 and m["basis"].strip(),"missing tolerance or landmark")
    if "target" not in state:
        state.update(target=target,tolerance=tolerance,unit=m["unit"],basis=m["basis"],confidence=m["confidence"])
    if (m["unit"]!=state["unit"] or m["basis"]!=state["basis"]
            or abs(target-state["target"])>state["tolerance"]):
        return "dispute"
    error=state["target"]-value
    direction=0 if abs(error)<=state["tolerance"] else (1 if error>0 else -1)
    if state.get("locked") and direction and (delta!="changed" or not m["regression"].strip()
                                              or m["regression"].lower() in ("none","없음","-")):
        return "dispute"
    if delta=="identical" and state.get("value") is not None and abs(value-state["value"])>state["tolerance"]:
        return "dispute"
    improved=delta=="changed" and "error" in state and abs(error)+state["tolerance"]*.25<state["error"]
    if direction and state.get("sign")==direction and not improved:
        state["no_gain"]=state.get("no_gain",0)+1
        if state["no_gain"]>=2:
            state.update(value=value,error=abs(error),improved=False)
            return "hold"
    else:
        state["no_gain"]=0
    answer=observation(state,direction,value,same=delta=="identical",improving=improved)
    if answer!="dispute":
        state.update(value=value,error=abs(error),improved=improved)
    return answer


def objective(opinion,failures):
    """Lexicographic visual preference is separate from mandatory release gates."""
    ranks=opinion.get("quality",{})
    return [-ranks.get(k,0) for k in ("preservation","similarity","silhouette","details","stability")]+[
            sum(len(v) for v in failures.values()),sum(r["verdict"]!="match" for r in opinion["checks"])]


def blind(job,reference,candidates,criterion,options):
    """Subscription tie-break. Never expose filenames, previous judgments, chronology or the maker."""
    import direction as d
    need(1<=len(candidates)<=3,"invalid comparison size")
    items=list(candidates.items())
    # Stable for cache replay, unrelated to filenames and manufacturing order.
    seed=digest(sorted([sha(path) for _,paths in items for path in paths]))
    random.Random(seed).shuffle(items)
    pics=list(reference)
    slots={}
    for i,(_,paths) in enumerate(items):
        slots["ABC"[i]]=list(range(len(pics)+1,len(pics)+len(paths)+1))
        pics.extend(paths)
    schema=d.obj(selection=d.choice(*slots,"uncertain"),direction=d.choice("increase","decrease","keep","uncertain"),
                 reason=d.TEXT)
    prompt="""다른 평가를 보지 않은 비교자이다. 번호는 첨부 순서다. 기준 사진과 각 후보를 같은 시점끼리 대조한다.
보존 조건 위반을 먼저 제외하고 전체 유사도, 실루엣 완성도, 디테일·재질, 기술적 안정성 순으로 고른다.
판독할 수 없으면 uncertain. 한 후보인 경우 해당 속성을 키울지 줄일지 유지할지 직접 판단한다.
후보 순서와 제작 이력을 추측하지 않는다. 근거를 짧게 쓴다."""
    if criterion.get("askPreference"):
        schema["properties"]["direction"]=d.choice("increase","decrease","keep","uncertain","preference")
        prompt+=" 사진으로 우열을 정할 수 없는 중요한 취향 선택만 preference로 두고 reason에 선택 질문을 쓴다. 증거 부족은 uncertain."
    info=dict(reference=list(range(1,len(reference)+1)),candidates=slots,criterion=criterion)
    answer=d.request(job,"comparison",prompt,info,pics,schema,lambda a:None,*options)
    return dict(answer,selected={k:item[0] for k,item in zip(slots,items)}.get(answer["selection"]))

def adjudicate(job,opinion,decision,progress,crops,facts,images,options):
    """Turn the observations into bounded, property-specific work, with recapture kept separate."""
    attrs=progress.setdefault("attributes",{})
    previous=progress.get("regions",{})
    plateau=progress.setdefault("plateau",{})
    changes={}
    outcomes={}
    holds={}
    questions=[]
    required=[]
    requested={(t["view"],t["part"]) for t in decision["tasks"]}
    for row in opinion["checks"]:
        key=digest([row["view"],row["part"]])
        if key not in crops:
            continue  # independent design audit, not a photographed region
        region=crops[key]
        delta=difference(previous.get(key),region)
        changes[key]=delta
        plateau[key]=(plateau.get(key,0)+1 if delta in ("identical","minor")
                      and row["verdict"]=="defect" else 0)
        if delta in ("identical","minor") and row["progress"]=="better":
            row["progress"]="same"
        if row.get("reused"):
            continue
        metrics=row.get("metrics",[])
        verified={}
        known={v["name"]:v for v in attrs.values() if v["view"]==row["view"]
               and v["part"]==row["part"] and v["basis_key"]==region["basis"]}
        for m in metrics:
            name=m["name"].strip().lower()
            need(name and name not in verified,"duplicate attribute")
            identity=digest([key,region["basis"],name])
            prior=attrs.get(identity,dict(name=name,view=row["view"],part=row["part"],basis_key=region["basis"]))
            state=dict(prior)
            if row["verdict"]=="uncertain":
                result=observation(state,0,recapture=True)
            else:
                result=metric(state,m,delta)
                if row["verdict"]=="match" and result in ("bracket","dampen","revise"):
                    state=dict(prior)
                    result=observation(state,0,recapture=True)
            conflict=result=="dispute" or (result in ("bracket","dampen") and
                                           state.get("reversals",0)>prior.get("reversals",0))
            if conflict:
                view=next(v for v in facts["views"] if v["view"]==row["view"])
                tie=blind(job,[images[view["reference"]-1]],{"current":[images[view["current"]-1]]},
                          dict(part=row["part"],name=name,basis=prior.get("basis",m["basis"]),
                               askPreference=True),options)
                state["comparison"]=tie
                sign={"increase":1,"decrease":-1,"keep":0}.get(tie["direction"])
                if tie["direction"]=="preference":
                    questions.append(tie["reason"])
                    state=dict(prior,comparison=tie)
                    result="hold"
                elif not tie["selected"] or sign is None:
                    state=dict(prior,comparison=tie)
                    result=observation(state,0,recapture=True)
                elif result=="dispute" or sign!=state.get("sign"):
                    result="keep" if prior.get("locked") and delta in ("identical","minor") else "hold"
                    state=dict(prior,comparison=tie)
            if result=="keep" and prior.get("locked"):
                state["locked"]=True
            state["result"]=result
            attrs[identity]=state
            verified[name]=state
        for name in known.keys()-verified.keys():
            verified[name]=dict(known[name],result="keep" if known[name].get("locked") else "hold")
        if row["verdict"]=="match" and any(v["result"]!="keep" for v in verified.values()):
            row.update(verdict="uncertain",progress="unknown")
            holds[key]="속성 측정과 합격 의견 불일치"
        if row["verdict"]=="uncertain" and (row["view"],row["part"]) not in requested:
            required.append(dict(view=row["view"],part=row["part"],action="recapture",
                                 change="기준점과 측정값 재확인",verify=row["observation"],alternative="추가 시점 확보"))
        if verified:
            outcomes[key]=verified
    progress["regions"]={**previous,**crops}
    progress["changes"]=changes
    tasks=[]
    captures=progress.setdefault("recaptures",{})
    uncertain={(r["view"],r["part"]) for r in opinion["checks"] if r["verdict"]=="uncertain"}
    for t in decision["tasks"]+required:
        key=digest([t["view"],t["part"]])
        states=outcomes.get(key,{})
        if ((t["view"],t["part"]) in uncertain or t.get("action")=="recapture" or
                any(v["result"]=="recapture" for v in states.values())):
            captures[key]=captures.get(key,0)+1
            if captures[key]<=2 and not any(v["result"]=="hold" for v in states.values()):
                tasks.append(dict(t,action="recapture",change="동일 기준점을 볼 수 있는 추가 시점 확보"))
            else:
                holds[key]="판독 근거 부족 또는 재촬영 한도 도달"
            continue
        if plateau.get(key,0)>=2 and decision["action"]=="revise":
            holds[key]="연속 두 차례 국소 시각 변화 미미"
            continue
        actions={k:v for k,v in states.items() if v["result"] in ("revise","bracket","dampen")}
        for name,v in states.items():
            if v["result"]=="hold":
                holds[key+"/"+name]=("두 번 연속 목표 오차가 줄지 않음" if v.get("no_gain",0)>=2
                                     else "목표·검토 불일치 또는 속성별 수정 한도")
        if states:
            locked=[k for k,v in states.items() if v.get("locked")]
            if actions:
                proposed=[]
                for name,v in actions.items():
                    target=v.get("next",v["value"]+(v["target"]-v["value"])*v.get("fraction",1))
                    proposed.append(dict(attribute=name,unit=v["unit"],current=v["value"],target=target,
                                         tolerance=v["tolerance"],basis=v["basis"]))
                t=dict(t,change="지정 속성만 조정. 고정 속성은 유지.",adjust=proposed,locked=locked,
                       alternative="목표 구간을 벗어나면 재촬영 후 재평가")
            else:
                if not any(v["result"]=="hold" for v in states.values()):
                    holds[key]="허용 범위 안의 속성만 남아 현재 형태 유지"
                continue
        tasks.append(t)
    progress["held_attributes"]=holds
    if holds and not tasks:
        result=dict(action="held",reason="속성별 증거 부족 또는 허용 범위 도달",tasks=[],paused=holds,
                    best=progress.get("best"))
        if questions:result["questions"]=questions
        return result
    if tasks and all(t.get("action")=="recapture" for t in tasks):
        return dict(decision,action="recapture",tasks=tasks)
    return dict(decision,tasks=tasks)


def carry(previous,job):
    """Inherit evidence and limits on explicit handoffs, never an older editable copy."""
    latest=previous/"direction.json"
    if not latest.exists():
        return
    from common import save
    old=load(latest)
    progress=old.get("progress",{})
    if not progress.get("lineage"):
        return
    save(job/"direction"/"inherited.json",{k:v for k,v in progress.items() if k not in ("best","archive")})
