"""Carry observed costume units through a reviewed cut list to candidate evidence."""
from pathlib import Path
import re

from common import Checks, digest, indexed, load, need, save
import direction as d
import garment
import wear

TEXTS = dict(type="array", items=d.TEXT)
INVENTORY = d.obj(items=d.rows(id=d.TEXT, evidence=d.TEXT))
DRAFT = d.obj(units=d.rows(
    id=d.TEXT, source=d.TEXT, shape=d.TEXT, supports=TEXTS, seams=TEXTS, free=TEXTS,
    links=d.rows(kind=d.choice("attached","over","moves_with","independent","reveals","load"),
                 target=d.TEXT, detail=d.TEXT),
    movement=d.choice("cloth","rigid","fitted","surface","unknown"), placement=d.choice("crosses_center","other"),
    motion=d.TEXT, material=d.TEXT, verify=d.TEXT, evidence=d.TEXT))
REVIEW = d.obj(checks=d.rows(id=d.TEXT, verdict=d.choice("match","revise","unknown"), reason=d.TEXT),
               inventory=d.rows(id=d.TEXT, units=TEXTS, reason=d.TEXT),
               missing=TEXTS)
DISCOVER = """원본만 보고 독립적으로 착장 구성품을 열거한다. 영문 ID와 사진 번호별 근거를 쓴다.
가려진 안쪽 층, 움직여서 드러나는 부위, 같은 원단의 분리 자락과 선택 소품을 각각 살핀다."""
PLAN = """원본 분석의 모든 part를 빠짐없이 제작 단위로 설계한다. source에 원본 part ID를 쓴다.
독립적으로 움직이는 여러 자락은 좌우·중앙 등 각각 다른 영문 ID로 분리한다. 단일 부위는 원본 ID를 유지한다.
보완 시에만 원본 목록에서 빠진 독립 발견물을 additionalSources의 ID로 새 source에 추가할 수 있다.
위치·폭·기장과 재단, 고정부·봉제선·자유단, 재질, 착장별 겹침과 드러남, 실제 동작과 검증 조건을 적는다.
정지 기준에서 중앙 앞섶처럼 신체 좌우 중앙면을 가로지르는 것이 확실한 부위만 placement=crosses_center로 쓴다.
links는 다른 제작 단위의 ID를 참조한다. 사진명이나 영상 시각으로 근거를 남긴다. 구조 반증과 추가 관찰을
확인한다. 별도 천 물리가 필요하면 cloth, 움직임 판단이 불가능하면 unknown이다. 보완 요청도 반영한다."""
CHECK = """독립 검토자다. 원본, 독립 목록, 구조 반증의 omissions와 설계를 대조한다. 모든 설계 ID를 판정하고
독립 목록의 각 ID를 설계 ID들에 연결한다. 서로 다른 목록 항목에 같은 설계 단위를 쓰지 않는다.
근거 없는 통합, 누락한 층, 자락 수, 부착점, 운동·재질 오류를 찾는다.
미확인은 unknown이다. 누락은 missing에 근거와 함께 적는다. 완전할 때만 missing을 빈 배열로 둔다."""


def inventory(folder):
    origin = load(folder/"origin.json")
    analysis = load(folder/"analysis.json")
    record = load(folder/"wear.json")
    parts = indexed(analysis["parts"], "part")
    found = load(folder/"intake.json")["answer"]["parts"]
    need(parts and len(found)==len(set(found)) and set(found)==parts.keys()==record["parts"].keys(),
         "incomplete reference analysis: "+str(sorted((set(found)|parts.keys()|record["parts"].keys())
                                                    -(set(found)&parts.keys()&record["parts"].keys()))))
    return origin, analysis, record


def validate_units(rows, sources, additions=()):
    units = indexed(rows, "id")
    actual = {u["source"] for u in rows}
    missing = set(sources)-actual
    unknown = actual-set(sources)-set(additions)
    need(not missing and not unknown, "unresolved source parts: "+str(sorted(missing|unknown)))
    for name,u in units.items():
        need(re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,47}",name) and u["supports"],"invalid unit "+name)
        need(all(r["target"] in units and r["target"]!=name for r in u["links"]),"invalid link "+name)
        need(u["movement"]!="cloth" or u["free"],"missing free edge "+name)
    return units


def generate(folder, execute, retry=False, feedback=""):
    import design, run_limits
    origin,analysis,record = inventory(folder)
    spec = origin["spec"]
    source = spec["source"]
    need(garment.catalog(source)==origin["media"],"study media changed")
    options = (execute,retry,run_limits.deadline(folder,None),run_limits.study_stop(folder) if execute else lambda:False)
    if retry: run_limits.resume_study(folder)
    names = wear.photo_names(record,count=16)
    need(names,"no target version confirmed")
    images = [wear.image(folder,source,n,record) for n in names]
    def request(role,prompt,info,schema,check):
        return d.request(folder,"wear-"+role,prompt,info,images,schema,check,*options)
    blind = request("inventory",DISCOVER,dict(photos=names),INVENTORY,
                    lambda a: need(indexed(a["items"],"id"),"empty independent inventory"))
    context = dict(photos=names,analysis=analysis,feedback=feedback,
                   additional=[b["extra"] for b in record["batches"]])
    structure,_ = design.prepare(folder,spec["goal"],images,options,spec.get("product_url"),context)
    context["construction"] = structure["design"]
    sources = indexed(analysis["parts"],"part")
    for _ in range(2):
        draft = request("blueprint",PLAN,context,DRAFT,
                        lambda a:validate_units(a["units"],sources,context.get("additionalSources",{})))
        units = indexed(draft["units"],"id")
        def check(a):
            need(indexed(a["checks"],"id").keys()==units.keys(),"partial unit review")
            need(indexed(a["inventory"],"id").keys()==indexed(blind["items"],"id").keys(),
                 "partial independent inventory review")
            need(all(set(r["units"])<=units.keys() for r in a["inventory"]),"unknown review unit")
        review = request("blueprint-review",CHECK,dict(context,independent=blind,draft=draft),REVIEW,check)
        unresolved = [r["id"] for r in review["checks"] if r["verdict"]!="match"
                      or units[r["id"]]["movement"]=="unknown"]
        unresolved += [r["id"] for r in review["inventory"] if not r["units"]]+review["missing"]
        linked = [name for r in review["inventory"] for name in r["units"]]
        unresolved += sorted({name for name in linked if linked.count(name)>1})
        if not unresolved: break
        context["additionalSources"] = {"extra_"+r["id"]:r["evidence"] for r in blind["items"]}
        context["correction"] = dict(previous=draft,review=review,unresolved=unresolved)
    if execute:
        save(folder/"blueprint-review.json",dict(inventory=blind,review=review,unresolved=unresolved))
    need(not unresolved,"revise source interpretation: "+str(unresolved))
    need(not options[3]() and garment.catalog(source)==origin["media"],"study interrupted or changed")
    return dict(units=draft["units"],feedback=feedback,review=digest([blind,review]),
                additionalSources=context.get("additionalSources",{}),
                inputs=digest([origin,analysis,record,load(folder/"sources.json")]))


def cut(rows):
    return dict(shape=" / ".join(u["shape"] for u in rows),
                **{k:[v for u in rows for v in u[k]] for k in ("supports","seams","free")})


def prepare(folder, retry=False, feedback=""):
    need((folder/"analysis.json").is_file() and not (folder/"plan.json").exists(),"unbound analysis required")
    save(folder/"blueprint-review.json",dict(unresolved=["review pending"]))
    plan = generate(folder,True,retry,feedback)
    save(folder/"blueprint.json",plan)
    origin = load(folder/"origin.json")["spec"]
    parts = [dict(id=u["id"],construction=cut([u])) for u in plan["units"]]
    draft = dict(study=str(folder),source=origin["source"],parts=parts,review_items=[p["id"] for p in parts])
    if origin.get("product_url"): draft["product_url"]=origin["product_url"]
    save(folder/"spec.draft.json",draft)
    return dict(study=str(folder),units=[p["id"] for p in parts],draft=str(folder/"spec.draft.json"))


def assignments(spec, units):
    owners = {}
    repeated = set()
    for p in spec["parts"]:
        ids = p.get("units",[p["id"]])
        need(isinstance(ids,list) and ids and all(isinstance(i,str) for i in ids),"empty unit mapping "+p["id"])
        for name in ids:
            if name in owners: repeated.add(name)
            owners[name] = p["id"]
    excluded = spec.get("exclusions",{})
    for name,quote in excluded.items():
        need(name in units and name not in owners and quote.strip() and quote in spec["goal"],
             "exclusion needs a distinct unit and exact user instruction: "+name)
    return dict(owners=owners,missing=sorted(units.keys()-owners.keys()-excluded.keys()),
                unknown=sorted(owners.keys()-units.keys()),duplicates=sorted(repeated))


def audit(folder, document, layout=None):
    """Read legacy records without assigning new approvals or inferring ID aliases."""
    spec = document.get("spec",document)
    origin,analysis,record = inventory(folder)
    units = indexed(analysis["parts"],"part")
    level = "analysis"
    if (folder/"blueprint.json").is_file():
        plan = load(folder/"blueprint.json")
        need(plan["inputs"]==digest([origin,analysis,record,load(folder/"sources.json")]),"stale blueprint")
        units = validate_units(plan["units"],units,plan.get("additionalSources",{}))
        level = "blueprint"
    result = assignments(spec,units)
    result.update(level=level,required=len(units))
    layout = layout or spec.get("mesh")
    if layout:
        checks = Checks(["H05"])
        checks.attempt("H05",geometry,dict(blueprint=result),layout)
        result["geometry"] = [row for row in checks.rows["H05"] if row["status"]!="clear"]
    result["complete"] = not any(result.get(k) for k in ("missing","unknown","duplicates","geometry"))
    return result


def compile_spec(spec, media):
    if spec.get("local_only") and "local_design" in spec:
        local = spec.pop("local_design")
        analysis = local["analysis"]
        d.validate(DRAFT,local)
        validate_units(local["units"],indexed(analysis["parts"],"part"))
        need(all(r["movement"]!="unknown" for r in local["units"]),"unresolved local motion")
        plan = dict(units=local["units"],review=None,inputs=digest([media,analysis]))
        connect(spec,plan,analysis)
        return [dict(name=name,outfit="") for name in media]
    need(spec.get("study"),"run blueprint STUDY SOURCE before plan/refine and use spec.draft.json")
    folder = Path(spec["study"])
    need(folder.is_absolute(),"absolute study path required")
    origin,analysis,_ = inventory(folder)
    plan = load(folder/"blueprint.json")
    latest = load(folder/"blueprint-review.json")
    need(not latest["unresolved"] and digest([latest["inventory"],latest["review"]])==plan["review"],
         "unresolved or superseded blueprint review")
    need(origin["media"]==media and origin["spec"].get("product_url")==spec.get("product_url"),
         "reference set differs from study")
    need(generate(folder,False,feedback=plan["feedback"])==plan,"changed blueprint, repeat review")
    connect(spec,plan,analysis)
    rows = load(folder/"sources.json")
    need(indexed(rows,"name").keys()==media.keys(),"different source inventory")
    return [dict(r,outfit=spec["outfit"] if r["outfit"]==origin["spec"]["outfit"] else r["outfit"])
            for r in rows]


def connect(spec, plan, analysis):
    units = indexed(plan["units"],"id")
    links = assignments(spec,units)
    need(not any(links[k] for k in ("missing","unknown","duplicates")),"blueprint coverage: "+str(links))
    active = links["owners"]
    panels = set()
    for p in spec["parts"]:
        ids = p.get("units",[p["id"]])
        need(ids and (p["id"] not in units or p["id"] in ids),"ambiguous production ID "+p["id"])
        expected = cut([units[i] for i in ids])
        need(p.get("construction",expected)==expected,"cut differs from reviewed design: "+str(ids))
        p["construction"] = expected
        cloth = p.get("cloth") or []
        cloth = cloth if isinstance(cloth,list) else [cloth]
        dynamic = {i for i in ids if units[i]["movement"]=="cloth"}
        mapped = set()
        for row in cloth:
            need(isinstance(row,dict),"missing panel mapping: "+str(ids))
            key = (row["section"].lower(),row["index"])
            name = row.get("unit",ids[0] if len(ids)==1 else None)
            need(name in ids and key not in panels,"wrong or reused cloth panel: "+str(key))
            panels.add(key)
            mapped.add(name)
        need(dynamic<=mapped,"missing cloth panels: "+str(sorted(dynamic-mapped)))
    kept = [i for i in spec.get("review_items",[]) if i not in spec.get("exclusions",{})]
    spec["review_items"] = list(dict.fromkeys([*kept,*active]))
    spec["blueprint"] = dict(plan,owners=active,exclusions=spec.get("exclusions",{}),
                             parts=analysis["parts"],layers=analysis["layers"],
                             versions=analysis["versions"],uncertainties=analysis["uncertainties"])


def revisions(progress, plan):
    """Invalidate the affected comparison regions on a --previous handoff."""
    owners = plan["owners"]
    current = {u["id"]:dict(key=digest(u),owner=owners[u["id"]],
                             links=[r["target"] for r in u["links"]]) for u in plan["units"] if u["id"] in owners}
    prior = progress.get("unitDesigns",{})
    progress["unitDesigns"] = current
    changed = {i for i in current.keys()|prior.keys() if current.get(i)!=prior.get(i)}
    pending = list(changed)
    neighbors = {}
    for units in (prior,current):
        for name,row in units.items():
            for other in [row["owner"],*row["links"]]:
                neighbors.setdefault(name,set()).add(other)
                neighbors.setdefault(other,set()).add(name)
    while pending:
        more = neighbors[pending.pop()]-changed
        pending.extend(more)
        changed.update(more)
    return changed


def geometry(c, spec, layout, mod=None):
    """Merged draws need disjoint absolute index ranges, including on shared buffers."""
    owners = spec["blueprint"]["owners"]
    center = {r["id"] for r in spec["blueprint"].get("units",[]) if r["placement"]=="crosses_center"}
    crossed = set()
    seen = set()
    intervals = {}
    for draw in (layout or {}).get("draws",[]):
        ids = [k for k,v in owners.items() if v==draw["part"]]
        if not ids: continue
        first,count = draw["first"],draw["count"]
        regions = draw.get("units")
        if regions is None:
            regions = [dict(id=ids[0],first=first,count=count)] if len(ids)==1 else []
        for r in regions:
            name,start,n = r["id"],r["first"],r["count"]
            need(name in ids and type(start) is int and type(n) is int and n>0 and n%3==0
                 and first<=start and (start-first)%3==0 and start+n<=first+count,
                 "invalid unit range "+name)
            key = (draw["ib"].lower(),draw["vb"].lower(),draw["base"])
            ranges = intervals.setdefault(key,[])
            need(all(other==name or start+n<=a or start>=b for a,b,other in ranges),
                 "shared unit range "+name)
            ranges.append((start,start+n,name))
            seen.add(name)
            if mod and name in center and name not in crossed:
                import mesh_checks
                _,xyz,faces = mesh_checks.geometry(mod,dict(draw,first=start,count=n),layout["scale_mm"])
                x = xyz[faces,0]-layout.get("center_x_mm",0)
                # A pair of disjoint side panels can have a perfectly centred bounding box.
                if ((x.min(axis=1)<=0) & (x.max(axis=1)>=0)).any():
                    crossed.add(name)
    for name in owners:
        c.test("H05","blueprint/"+name,name in seen,dict(part=owners[name]),"incomplete")
        if mod and name in center and name in seen:
            c.test("H05","blueprint/"+name+"/center",name in crossed,"neutral mesh midline")
