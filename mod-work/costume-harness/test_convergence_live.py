"""Read-only replay. Explicit --compare spends subscription calls, never requests H14."""
from copy import deepcopy
import random
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import re
import sys

from common import ROOT,digest,load,need,save,sha
import convergence as cv


def pipeline_replay(data,job):
    """Run the production region filtering and history loader with archived reviewer answers.

    Old editable copies are unavailable. The temporary fixture holds only captures
    and review state and never produces a mod, release evidence or an approval.
    """
    import direction as d
    frozen=load(job/"plan.json")
    info=dict(parts=sorted({r["part"] for r in data[45][1]["opinion"]["checks"]}),
              latest="",goal=frozen["spec"]["goal"])
    with TemporaryDirectory(dir=ROOT) as directory:
        tmp=Path(directory)
        empty=tmp/"fixture"
        empty.mkdir()
        for revision in (45,46):
            m,review,images=deepcopy(data[revision])
            for s in m["shots"]:
                s["image"]=str(images[s["key"]])
            save(tmp/"sources.json",m["sources"])
            src=dict(id=m["candidate"],mod=str(empty),files={})
            save(tmp/"candidate.json",src)
            save(tmp/"measurements.json",m)
            def archived(*args):
                pairs=args[-2]
                def eligible(item):
                    return (item["view"],item["part"]) in pairs
                checks=list(filter(eligible,review["opinion"]["checks"]))
                tasks=list(filter(eligible,review["decision"]["tasks"]))
                need(len(checks)==len(pairs),"missing archived region")
                return dict(checks=checks),dict(action="revise" if tasks else "ready",tasks=tasks)
            with patch.object(d,"brief",return_value=(info,[],{})),patch.object(d,"context",return_value=(info,[])),\
                    patch.object(d,"judge",side_effect=archived):
                result=d.assess(tmp,frozen,src,m,{},execute=True)
        tasks=result["decision"]["tasks"]
        need(len(tasks)==2 and result["decision"]["action"]=="revise","unexpected replay decision")
        return dict(previousViews=len(data[45][0]["shots"]),currentViews=len(m["shots"]),
                    reused=sum(bool(r.get("reused")) for r in result["opinion"]["checks"]),
                    remaining=[(t["part"],t["view"]) for t in tasks])


def measured_replay(out,refs,columns,data,options):
    """New, blinded ratio estimates, kept separate from historical observations."""
    import direction as d
    order=list(columns)
    random.Random(digest(sorted(sha(f) for shots in columns.values() for f in shots))).shuffle(order)
    labels=dict(zip("ABC",order))
    shots=refs+[f for n in order for f in columns[n]]
    prompt="""원본 1과 후보 A(2·3), B(4·5), C(6·7)의 정면·근접을 비교한다. 세 후보와 원본에 같은 기준점을 쓴다.
복부 트임의 위끝에서 아래끝까지 세로 길이를 목 밑에서 하의 중앙 윗선까지의 몸통 세로 길이로 나눈 비율을 각각 추정한다.
가로 폭, V넥과 중앙 간격은 제외한다. 1이 100%다. basis에 양끝과 분모를 명시한다.
target은 원본, tolerance는 사진 판독의 절대 오차로 0보다 커야 한다. 비교가 불가능하면 low와 0을 쓴다.
reason은 후보별로 관찰한 실제 차이만 적는다. 실측값이나 보이지 않는 기준점을 만들지 않는다."""
    item=d.obj(value=d.NUM,confidence=d.choice("high","medium","low"),reason=d.TEXT)
    schema=d.obj(target=d.NUM,tolerance=d.NUM,basis=d.TEXT,**{k:item for k in labels})
    ratios=d.request(out,"slit-ratios",prompt,{},shots,schema,lambda a:None,*options)
    key=digest(["front","Halter"])
    progress={}
    steps={}
    for n in sorted(order):
        m,r,views=data[n]
        front=next(s for s in m["shots"] if s["key"]=="front")
        crop=cv.regions([front],views)[key]
        item=ratios[next(k for k in labels if labels[k]==n)]
        value=item["value"]
        within=abs(ratios["target"]-value)<=ratios["tolerance"]
        metric=dict(name="복부 트임 세로 길이",unit="ratio",basis=ratios["basis"],target=ratios["target"],
                    tolerance=ratios["tolerance"],value=value,confidence=item["confidence"],regression=item["reason"])
        task=dict(view="front",part="Halter")
        check=dict(task,verdict="match" if within else "defect",observation=item["reason"],
                   progress="unknown",metrics=[metric])
        decision=dict(action="ready" if within else "revise",tasks=[] if within else [task])
        facts=dict(views=[dict(view="front",reference=1,current=2)])
        action=cv.adjudicate(out,dict(checks=[check]),decision,progress,{key:crop},facts,
                             [refs[0],views["front"]],options)
        steps[n]=dict(estimate=item,decision=action,state=deepcopy(next(iter(progress["attributes"].values()))))
    return dict(labels=labels,ratios=ratios,steps=steps)


def replay(compare=False):
    root=ROOT.parent/"sixia-174257"
    job=root/"job"
    folder=job/"direction/rounds"
    out=ROOT.parent/"sixia-convergence-check"/"replay"
    out.mkdir(exist_ok=True,parents=True)
    files=list(folder.glob("*.json"))
    by_id={r["candidate"]:r for r in map(load,files) if r["opinion"]["checks"]}
    data={}
    for f in job.glob("measurement*.json"):
        m=load(f)
        if m.get("candidate") not in by_id or not m.get("shots"):
            continue
        revision=re.search(r"shots-r(\d+)",m["shots"][0]["image"])
        if not revision:continue
        n=int(revision[1])
        record=by_id[m["candidate"]]
        if not record["opinion"]["checks"]:continue
        views={k:folder/v["name"] for k,v in record["captures"].items()}
        data[n]=(m,record,views)
    need({45,46,49,52,53}<=data.keys(),"missing historical rounds")
    last={}
    events=[]
    results={}
    for n,(m,record,views) in sorted(data.items()):
        crops=cv.regions(m["shots"],views)
        checks=record["opinion"]["checks"]
        changed=[]
        for item in checks:
            key=digest([item["view"],item["part"]])
            if key not in crops:continue
            current=crops[key]
            if key in last:
                prev,prior,region=last[key]
                delta=cv.difference(region,current)
                if prior["verdict"]=="match" and item["verdict"]=="defect" and delta in ("identical","minor"):
                    reused=cv.reusable(dict(check=prior,signature=cv.signature(region)),current)
                    event=dict(previous=prev,revision=n,part=item["part"],view=item["view"],delta=delta,
                               old=prior["observation"],new=item["observation"],result="keep" if reused else "recheck")
                    events.append(event)
                    if reused:
                        changed.append((item["view"],item["part"]))
                        item=prior
            last[key]=n,item,current
        tasks=record["decision"]["tasks"]
        results[n]=dict(tasks=len(tasks),blocked=[t for t in tasks if (t["view"],t["part"]) in changed])
    need(any(e["previous"]==45 and e["revision"]==46 and e["part"]=="Halter" and
             e["view"]=="front" and e["result"]=="keep" for e in events),"missing identical reversal")
    observations={}
    for n in (49,52,53):
        observations[n]=next(x["observation"] for x in data[n][1]["opinion"]["checks"]
                             if x["part"]=="Halter" and x["view"]=="front")
    need("트임" in observations[49] and "일치" in observations[49] and "길고" in observations[52]
         and "짧아" in observations[53],"historical contradiction not found")
    state={}
    for n,opinion in observations.items():
        wording=opinion.split("트임",1)[1].split(".")[0]
        sign=0 if "일치" in wording else -1 if "길고" in wording else 1 if "짧아" in wording else None
        need(sign is not None,"unreadable historical direction")
        result=cv.observation(state,sign)
    need(result=="dampen" and state["fraction"]==.5,"unbounded reversal")
    report=dict(revisions=sorted(data),events=events,results=results,slit=observations,directionOnly=state)
    report["pipeline"]=pipeline_replay(data,job)
    print(report["pipeline"])
    need(len(results[46]["blocked"])==12 and results[46]["tasks"]==14,"unexpected task coverage")
    print("replayed",len(data),"events",len(events),"46:",len(results[46]["blocked"]),"/",results[46]["tasks"],flush=True)
    if compare:
        refs=[root/"ref"/"13.jpg"]
        columns={}
        for n in (49,52,53):
            m,r,views=data[n]
            shots={s["key"]:s for s in m["shots"]}
            keys=["front","neckB"]
            for key in keys:
                need(shots[key]["reference_sha"]==sha(refs[0]),"reference changed")
                need(cv.regions([shots[key]],views)[digest([key,"Halter"])]["basis"]==
                     cv.regions([next(s for s in data[49][0]["shots"] if s["key"]==key)],data[49][2])
                     [digest([key,"Halter"])]["basis"],"different view")
            columns[n]=[views[k] for k in keys]
        options=(True,True,None,lambda:False)
        criterion=dict(part="Halter",attribute="복부 중앙 트임 세로 길이와 몸통 대비 비례, 양옆 원단 폭",
                       preserve="각진 밑단·중앙 간격 유지",views=["정면","근접"])
        report["blind"]=cv.blind(out,refs,columns,criterion,options)
        report["countercheck"]=cv.blind(out,refs,{53:columns[53]},
             dict(part="Halter",attribute="복부 중앙 트임의 세로 길이만 비교",views=["정면","근접"]),options)
        print(report["blind"],report["countercheck"])
        report["newEstimates"]=measured_replay(out,refs,columns,data,options)
        for n,step in report["newEstimates"]["steps"].items():
            print(n,step["estimate"],step["decision"]["action"])
        steps=report["newEstimates"]["steps"]
        if steps[49]["estimate"]["value"]==steps[52]["estimate"]["value"] and (
                steps[53]["state"].get("no_gain",0)>=2):
            need(steps[53]["decision"]["action"]=="held","non-improving edits continued")
    save(out/("replay.json" if compare else "history.json"),report)


if __name__=="__main__":
    replay(sys.argv[1:]==["--compare"])
