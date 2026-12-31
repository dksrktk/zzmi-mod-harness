"""Local costume workflow. All CLI paths in plans and observations are absolute."""
import argparse
from contextvars import ContextVar
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from datetime import datetime

from common import (ROOT, STAGES, PANEL, XXMI, Checks, child, digest, indexed, load, need,
                    save, sha, tree)
import garment
import cloth_jobs
import inspection
import reference_fabrics
import mesh_checks
import chest
import design
import footwear
import panel
import physics
import release
import review
import refine
import stop_guard
import direction
from ini_toggle_inventory import inventory_bytes

PRODUCTION = ("new","refine")
binding_guard=ContextVar("binding_guard",default=None)
GENERATE = (*PRODUCTION,"physics")
SCOPES = {"new": set(STAGES), "refine": set(STAGES), "material": {"H01","H02","H06","H13","H14","H15"},
          "physics": set(STAGES[6:])|{"H01"}, "panel": set(STAGES[10:])|{"H01"},
          "diagnose": set(STAGES), "verify": set(STAGES)}


def tools():
    files = [p for p in ROOT.glob("*.py") if not p.name.startswith(("test_", "acceptance"))]
    files += [PANEL/"check.py",PANEL/"panel.py",footwear.LAB/"body_sections.py"]
    files += [XXMI/(x+".py") for x in ["fit_intent_audit","ini_toggle_inventory","draw_range_audit","package_audit"]]
    return {str(p):sha(p) for p in files}


def initialize(job, spec, build=None, ui=None, previous=None):
    need(spec["scope"] in SCOPES and spec["goal"].strip() and spec["maker"].strip(),"request scope")
    labels=None
    if spec["scope"] in PRODUCTION and (spec.get("study") or spec.get("review_runner")=="auto-v1"):
        import blueprint
        from copy import deepcopy
        spec=deepcopy(spec)
        media=garment.catalog(spec["source"])
        labels=blueprint.compile_spec(spec,media)
    if previous:
        need(spec["scope"] in PRODUCTION and not (previous/"superseded.json").exists(),"not the latest job")
        prior=plan(previous)["spec"]
        need(prior["scope"]==spec["scope"] and prior["ini"]==spec["ini"],"different production scope or entry INI")
    need(spec["outfit"] and spec["views"] and spec["review_items"],"visual review coverage")
    need(spec["parts"] and indexed(spec["parts"],"id"),"empty parts")
    if spec["scope"] in PRODUCTION and spec.get("panel") is False:
        need(spec.get("panel_exception"),"new ZZMI requires panel unless explicitly excluded")
    for k in ("source","baseline"):
        need(Path(spec[k]).is_absolute(),"absolute paths only")
        p = Path(spec[k]).resolve()
        need(p != job.resolve() and p not in job.resolve().parents,"job inside input")
    baseline = tree(spec["baseline"])
    need(baseline and spec["approval"].strip(),"explicit baseline required")
    if spec["scope"]=="refine":
        refine.validate(spec,baseline,job)
    if labels is None:
        media = garment.catalog(spec["source"])
    need(media,"no visual reference")
    target = None
    before = None
    if spec.get("install"):
        need(spec["scope"] not in ("verify","diagnose"),"read-only scope")
        target = release.safe_target(Path(spec["install"]["root"]),spec["install"]["name"])
        need(target != job.resolve() and target not in job.resolve().parents,"job inside install target")
        before = tree(target) if target.exists() else None
        need(before is None or before==baseline,"different installation baseline")
    frozen = dict(spec=spec,baseline=baseline,media=media,target=str(target) if target else None,before=before)
    job.mkdir(parents=True,exist_ok=False)
    save(job/"plan.json",frozen)
    save(job/"seal.json",digest(frozen))
    save(job/"sources.json",labels or [dict(name=name,outfit="") for name in media])
    if labels:
        save(job/"blueprint.json",spec["blueprint"])
        if spec["blueprint"]["review"]:
            save(job/"intake.json",load(Path(spec["study"])/"intake.json"))
    result=dict(job=str(job),media=len(media),baseline_files=len(baseline))
    if reference_fabrics.enabled(spec):
        save(job/reference_fabrics.INPUT,[])
        result['reference_observations']=str(job/reference_fabrics.INPUT)
    if spec["scope"]=="refine":
        result.update(work=str(refine.prepare(job,frozen)),
                      baseline_candidate=bind(job,spec["baseline"],build,ui),
                      next="measure baseline, complete measurements.json and run before editing work")
        if previous:
            refine.carry(job,previous,frozen)
    elif previous:
        parent=refine.carry(job,previous,frozen)
        work=job/"work"
        result.update(work=str(work),candidate=bind(job,work,build,ui,parent.get("mesh")),
                      next="survey and measure the new plan before review")
    return result


def plan(job):
    frozen = load(job/"plan.json")
    need(digest(frozen)==load(job/"seal.json"),"plan changed, create a new revision")
    return frozen


def baseline(c, frozen, files):
    spec = frozen["spec"]
    old = frozen["baseline"]
    c.test("H01","approved baseline",tree(spec["baseline"])==old,spec["approval"])
    c.test("H01","source inventory",garment.catalog(spec["source"])==frozen["media"])
    changed = set(inspection.changed_files(old,files))
    if spec["scope"]=="panel":
        extra = {p for p in changed if p!=spec["ini"] and not p.startswith("ZZPanel/")}
    elif spec["scope"] in ("new","verify") or (spec["scope"]=="refine" and "allow" not in spec):
        extra = set()
    else:
        extra = changed-set(spec["allow"])
    c.test("H01","scope",not extra,sorted(extra))
    for name in spec["protect"]:
        c.test("H01","protect/"+name,name in old and name not in changed)


def bind(job, mod, build=None, ui=None, mesh=None, revert=()):
    frozen = plan(job)
    spec = frozen["spec"]
    mod = Path(mod).resolve()
    context=refine.bind_source(job,frozen,mod) if spec["scope"]=="refine" else {}
    need(not mod.is_relative_to(job.resolve()/"direction"/"best"),"use an editable copy, preserve the best snapshot")
    need(job.resolve() not in mod.parents or mod.parent.name not in ("verified","backups"),"candidate location")
    need(mod not in job.resolve().parents and mod!=job.resolve(),"job in candidate")
    files = tree(mod)
    need(files and spec["ini"] in files,"missing entry INI")
    if spec["scope"]=="refine" or (job/"parent.json").exists():
        refine.retain(job,frozen,files,context,revert)
    evidence = {}
    if build:
        build = Path(build).resolve()
        evidence = physics_files(build)
    layout = mesh if mesh is not None else spec.get("mesh")
    reference = mesh_checks.fingerprint(layout,mod) if layout else {}
    source = dict(mod=str(mod),files=files,build=str(build) if build else None,
                  physics=evidence,ui=str(Path(ui).resolve()) if ui else None,tools=tools(),mesh=layout,reference=reference,
                  plan=digest(frozen),**context)
    if "H03" in SCOPES[spec["scope"]] and (spec.get("body_reference") or (job/"body-reference.json").exists()):
        source["body_reference"] = chest.fingerprint(design.body_reference(job,spec))
    if ui and (Path(ui)/"labels.json").is_file():
        source["panel_labels"]=sha(Path(ui)/"labels.json")
    if (job/"pattern").exists():
        source["pattern"]=tree(job/"pattern")
    if spec.get("surface") and (job/"finish-plan.json").is_file():
        source["surface"]=sha(job/"finish-plan.json")
    identity = digest(source)
    inventory = inventory_bytes(child(mod,spec["ini"]).read_bytes())
    guard=binding_guard.get()
    if guard:
        guard(job,files)
    save(job/"keys.json",inventory)
    save(job/"draws.json",panel.draw_lines(panel.sections(child(mod,spec["ini"]))))
    save(job/"candidate.json",dict(source,id=identity))
    cloth_jobs.retire(job,identity,build)
    return identity


def physics_files(path):
    return cloth_jobs.signature(path)


def preflight(job, report):
    need(not report.get("diagnostic"),"baseline diagnostic only")
    need(not set(report["blockers"]).intersection(STAGES[:7]+["H13","H14"]),"preflight incomplete")
    need(all(info["blender"]=="clear" for info in report["clothJobs"].values()),
         "unresolved cloth diagnostic")
    # Only accept a pre-physics shape when a second reviewer actually saw this revision.
    need(report["packet"] and report["summary"]["H14"]=="clear","preflight lacks independent review")
    save(job/"preflight.json",dict(candidate=report["candidate"],packet=report["packet"],
                                  plan=digest(plan(job)),files=report["files"],
                                  review=sha(job/("review-"+report["packet"]+".json"))))


def provenance(c, job, src, identity, build):
    first = load(job/"preflight.json")
    verdict = job/("review-"+first["packet"]+".json")
    c.test("H14","first silhouette",first["plan"]==src["plan"] and first["candidate"]!=identity
           and first["review"]==sha(verdict) and load(verdict)["status"]=="clear",fail="incomplete")
    spec=plan(job)["spec"]
    if physics.existing(spec,Path(src["mod"])):
        request=load(job/"replay-request.json")
        need(request["candidate"]==first["candidate"] and request["files"]==digest(first["files"]),
             "stale existing runtime replay")
        physics.check_existing(build,request)
    linked = digest(first["files"])==src["physics"]["mod/"]
    for record in job.glob("build-*.json"):
        generated=load(record)
        if generated.get("output")==str(build):
            linked = generated.get("inputs")==digest(first["files"]) and generated["signature"]==src["physics"]
            break
    c.test("H10","generated from reviewed shape",linked,fail="incomplete")


def verify_binding(c, build, files, ini, ui):
    original = tree(build/"mod")
    changes = {p for p in original.keys() | files.keys() if original.get(p)!=files.get(p)}
    if ui:
        changes = {p for p in changes if p!=ini and not p.startswith("ZZPanel/")}
        a = panel.sections(child(build/"mod",ini))
        b = panel.sections(child(Path(ui)/"patch",ini))
        # Modified physics branches require fresh replay, even if command names stayed the same.
        for s in a.keys() | b.keys():
            if s.startswith(("textureoverride","shaderoverride","customshader","commandlist","resource")) and not s.startswith(("customshaderzpanel","commandlistzpanel","resourcezpanel")):
                if a.get(s)!=b.get(s):
                    changes.add("["+s+"]")
    c.test("H10","same physics build",not changes,sorted(changes),"incomplete")


def field_checks(c, spec, data):
    # Evidence of representative states is required in addition to the static INI inventory.
    captured = indexed(data["transitions"], "var")
    for p in spec["toggles"]:
        states = p["values"]
        got = indexed(captured[p["var"]]["states"],"value")
        for i,v in enumerate(states):
            row = got[v]
            c.test("H11",p["var"]+str(v),row["next"]==states[(i+1)%len(states)]
                   and row["visible"]==p["visible"][str(v)] and row["restored"]==p["restored"][str(v)]
                   and row["load"]==p["load"][str(v)] and row["other_changes"]==[])
    if not spec["toggles"]:
        c.test("H11","no toggle requests",bool(spec.get("no_toggles_reason")),fail="incomplete")


def candidate(job, frozen):
    src = load(job/"candidate.json")
    identity = src.pop("id")
    need(identity==digest(src) and src["plan"]==digest(frozen),"candidate identity")
    return dict(src,id=identity)


def evaluate(job):
    frozen = plan(job)
    spec = frozen["spec"]
    src = candidate(job,frozen)
    identity = src["id"]
    mod = Path(src["mod"])
    ini = child(mod,spec["ini"])
    files = tree(mod)
    active = SCOPES[spec["scope"]].copy()
    if spec.get("alpha_change"):
        active.update(("H05","H11"))
    if spec.get("panel",spec["scope"] in PRODUCTION) or (mod/"ZZPanel").exists() or (Path(spec["baseline"])/"ZZPanel").exists():
        active.update(("H11","H12"))
    elif spec["scope"]!="panel":
        active.discard("H12")
    c = Checks(active)
    c.test("H01","candidate immutable",files==src["files"])
    c.test("H01","tool version",tools()==src["tools"],fail="incomplete")
    if "pattern" in src or (job/"pattern").exists():
        pattern=job/"pattern"
        current=tree(pattern) if pattern.exists() else None
        c.test("H01","tailoring input",bool(current) and src.get("pattern")==current,fail="incomplete")
        snapshot=Path(src["build"])/"pattern" if src["build"] else None
        if snapshot:
            c.test("H10","same tailoring input",snapshot.is_dir() and tree(snapshot)==current)
        else:
            c.attempt("H01",lambda checks: checks.test("H01","tailoring snapshot",
                                                      load(pattern/"snapshot.json")==files))
    c.attempt("H01",baseline,frozen,files)
    diagnostic=src.get("diagnostic",False)
    refining=spec["scope"]=="refine" and not diagnostic
    before=None
    if refining:
        try:
            before=refine.previous(job,frozen,src["before"])
        except (ValueError,OSError,KeyError,TypeError) as error:
            c.mark("H01","baseline diagnosis unavailable","incomplete",str(error))
            c.mark("H13","cannot compare baseline","incomplete")
        c.attempt("H01",refine.check_files,spec,files,frozen["baseline"],mod)
    data = load(job/"measurements.json") if (job/"measurements.json").exists() else {}
    if data.get("candidate")!=identity:
        c.mark("H01","stale or absent measurements","incomplete",identity)
        data = {}
    c.attempt("H02",garment.references,spec,data,job)
    fabrics={}
    if reference_fabrics.enabled(spec) and c.result()["summary"]["H02"]=="clear":
        fabrics=c.attempt("H02",reference_fabrics.check,job,frozen,data) or {}
    c.attempt("H03",garment.body,spec,data,mod)
    if "H03" in active and ("body_reference" in src or (job/"body-reference.json").exists()
                            or any(r["part"].lower() in ("skin","body") for r in (src.get("mesh") or {}).get("draws",[]))):
        c.attempt("H03",chest.inspect_chest,job,spec,src,mod)
    c.attempt("H04",garment.structure,spec,data)
    c.attempt("H05",garment.layers,spec,data,mod)
    material_spec = spec
    if diagnostic and spec["scope"]=="refine" and "fabric" in spec:
        material_spec = {k:v for k,v in spec.items() if k!="fabric"}
    c.attempt("H06",garment.materials,material_spec,data,mod,ini)
    finished=set()
    if spec.get('surface') and not diagnostic:
        import surface
        recipe=job/'finish-plan.json'
        c.test('H06','bound finish plan',recipe.is_file() and sha(recipe)==src.get('surface'),fail='incomplete')
        finished=c.attempt('H06',surface.verify,job,frozen,fabrics,mod) or set()
    if reference_fabrics.enabled(spec) and fabrics and not diagnostic:
        if not spec.get("surface") and any(m.get("fabric_draws") for m in data.get("materials",[])):
            import draw_fabrics
            finished=c.attempt("H06",draw_fabrics.verify,fabrics,data["materials"],src["mesh"],mod,ini) or set()
        c.attempt("H06",reference_fabrics.selections,fabrics,data,spec,inspection.changed_files(frozen['baseline'],files),finished)
    c.attempt("H07",garment.fit,spec,data,mod)
    layout = src.get("mesh")
    if spec.get("blueprint"):
        import blueprint
        c.attempt("H05",blueprint.geometry,spec,layout,mod)
    fitting=footwear.production_parts(spec,src)
    pending=fitting and not footwear.fitted(job,src,fitting)
    if fitting:
        c.test("H07","initial shoe fit",not pending,"control before review",fail="incomplete")
    if (footwear.check(c,layout,mod,spec) or pending) and not diagnostic:
        c.mark("H13","footwear geometry","incomplete","H07 footwear checks required before review")
    if active.intersection({"H05","H07"}) or ("H11" in active and spec["scope"]!="panel"):
        try:
            need(layout and mesh_checks.fingerprint(layout,mod)==src["reference"],
                 "bind --mesh with unchanged pre-export geometry and complete draw mapping")
        except (KeyError,TypeError,OSError,ValueError) as exc:
            for stage in ("H05","H07","H11"):
                c.mark(stage,"mesh reference","incomplete",str(exc))
        else:
            c.attempt("H05",mesh_checks.inspect_mesh,layout,mod,spec)
            c.attempt("H07",mesh_checks.fit,layout,mod,spec)
            if spec["toggles"]:
                c.attempt("H11",mesh_checks.transitions,layout,ini,spec)
    audits = {}
    if "H08" in active and src["build"]:
        build = Path(src["build"])
        if spec["scope"] in PRODUCTION and not diagnostic:
            c.attempt("H14",provenance,job,src,identity,build)
        try:
            unchanged = src["physics"]==physics_files(build)
            c.test("H10","build evidence",unchanged,fail="incomplete")
        except (OSError,ValueError,KeyError,TypeError) as exc:
            unchanged = False
            c.mark("H10","build evidence","incomplete",str(exc))
        c.attempt("H10",verify_binding,build,files,spec["ini"],src["ui"])
        audits = c.attempt("H10",physics.inspect,build,spec["parts"],ini,job,identity) or {}
        if unchanged and audits and c.result()["summary"]["H09"]=="clear":
            seal = job/"cloth-receipts"/(identity+".json")
            final = {k:v["review"] for k,v in audits.items()}
            if not seal.exists():
                save(seal,final)
            c.test("H09","same final review",load(seal)==final,fail="incomplete")
    if "H09" in active and (job/"diagnostics"/identity).exists():
        diagnostics = c.attempt("H09",cloth_jobs.standalone,job,identity)
        audits.update(diagnostics or {})
    if "H08" in active and not src["build"]:
        for h in ("H08","H09","H10"):
            c.mark(h,"integrated build","incomplete")
    if "H11" in active:
        prior_ini = child(spec["baseline"],spec["ini"]) if spec["scope"]=="panel" else None
        c.attempt("H11",panel.toggles,ini,spec,prior_ini)
        if refining:
            c.attempt("H11",refine.bindings,spec,ini)
        if "transitions" in data or not spec["toggles"] or spec["scope"]=="panel":
            c.attempt("H11",field_checks,spec,data)
    if "H12" in active:
        if src["ui"]:
            c.attempt("H12",panel.inspect,src["ui"],ini,spec)
            c.attempt("H12",panel.presentation,src["ui"],ini,spec,data,src.get("panel_labels"))
        else:
            c.mark("H12","panel output","incomplete")
    directed=direction.enabled(spec)
    visual=data
    if directed:
        current=c.attempt("H13",direction.evaluate,job,frozen,src,data,direction.failures(c.rows))
        direction_detail=c.rows["H13"][-1].get("evidence")
        if current:
            record=load(job/"direction"/"rounds"/(current+".json"))
            visual=direction.observations(data,record)
    packet = c.attempt("H13",review.board,spec,visual,job,identity,frozen["media"],before,diagnostic)
    if directed and packet:
        packet["direction"]=current
        packet["comparison_digest"]=digest(indexed(data["shots"],"key"))
        save(job/"blind.json",packet)
    if packet:
        review_path = job/("review-"+digest(packet)+".json")
        if review_path.exists():
            c.attempt("H14",review.independent,packet,load(review_path),spec["maker"])
        else:
            c.mark("H14","independent review required","incomplete",digest(packet))
    else:
        c.mark("H14","no current views","incomplete")
    c.attempt("H15",release.package,mod)
    if "H08" in active and not src["build"]:
        c.mark("H15","preflight only","incomplete")
    if spec["scope"]=="diagnose" or diagnostic:
        c.mark("H15","diagnostic only","incomplete")
    observation = job/"observations"/(identity+".json")
    game = load(observation)[-1]["status"] if observation.exists() else "unverified"
    if game=="failed":
        c.mark("H15","in-game failure","failed",str(observation))
    report = dict(c.result(),candidate=identity,files=files,mod=str(mod),target=frozen["target"],
                  before=frozen["before"],packet=digest(packet) if packet else None,
                  inGame=game,measurements=digest(data),clothJobs=audits,fabrics=fabrics)
    if directed:
        report["direction"]=current
        report["directionInputs"]=direction.inputs(job)
    if diagnostic:
        report["diagnostic"]=True
        try:
            need(not directed or current,"baseline needs subscription diagnosis")
            refine.record(job,frozen,report,visual)
            report["next"]=[dict(action="refine",work=str(job/"work"),targets=spec["refine"]["targets"])]
        except (ValueError,OSError,KeyError,TypeError,AttributeError) as exc:
            report["next"]=[dict(action="diagnose_baseline",detail=str(exc))]
    else:
        if refining and before:
            report["diagnosis"]=src["before"]
            report["regressions"]=[h for h in STAGES if before["report"]["summary"][h]=="clear"
                                   and report["summary"][h]!="clear"]
        report["next"] = next_steps(report,spec,src)
    if directed and current:
        decision=direction_detail
        if decision["action"]!="ready":
            step=dict(stage="H13",round=current,**decision)
            if decision.get("replan"):
                report["next"]=[step]
            elif diagnostic:
                report["next"][0]["direction"]=step
            elif decision["action"]=="held":
                report["next"]=[step]
            else:
                report["next"].insert(0,step)
    elif directed:
        report["next"].append(dict(action="direction",stage="H13",task=direction_detail))
    if directed and not report["allowed"]:
        import run_limits
        if run_limits.exhausted(job) and (not current or report["next"][0]["action"] in ("revise","recapture","review")):
            report["next"]=[dict(action="held",stage="H13" if not current or not report["packet"] else "H14",
                                 reason="구독 호출 또는 사용 시간 한도",usage=run_limits.read(job))]
    save(job/"result.json",report)
    return report


REPAIR = dict(zip(STAGES,[
    "기준·후보 지문과 현재 측정 자료를 대조하고 바뀐 사본을 다시 bind",
    "원본·부위·시점과 원단 영역 확인. fabric-search.json의 후보가 없으면 쿼리·영역을 보완하거나 실제 대체 근거 기록",
    "기준 바디와 현재 단면 대조", "원본 재단선·고정점·여유 재검토",
    "내보내기 전 기준과 최종 버퍼의 누락 면·이음새·면 방향 수정",
    "게임 드로의 UV·맵·색 공간 재검사", "피부 교차와 지지면 간격을 실제 단면과 대조",
    "정지·동작·장력별 실패 파츠와 입력 분류 수정",
    "기준이 유효한지 확인하고 실패 프레임·정점·밑단의 실제 런타임 동작 수정",
    "검토한 형상으로 생성한 동일 빌드의 리플레이·셰이더·최종 드로 대조",
    "키 조건과 전체 상태별 실제 드로·복원·다른 부위 변화를 대조",
    "최종 패널 검사와 표시·단축키·클릭 동작 재확인",
    "H13의 시점·부위별 불일치는 형상·재질을 수정하고, 가림·근거 누락은 재촬영 후 README의 comparisons로 대조",
    "현재 후보와 원본을 독립 검토하고 지적된 부위를 수정",
    "배포 파일과 실제 호출 대상을 대조하고 누락된 리소스 복구"
]))


def next_steps(report,spec,src):
    if report["allowed"]:
        return [{"action":"finish"}]
    steps=[]
    waiting = [x["id"] for x in report["clothJobs"].values() if x["state"] in ("queued","running")]
    if waiting:
        busy=cloth_jobs.worker_busy()
        steps.append(dict(action="wait" if busy else "check_worker",jobs=waiting,workerLock=busy))
    missing_build = not src["build"] and "H08" in report["blockers"]
    for stage in report["blockers"]:
        failures = [row for row in report["checks"][stage] if row["status"] not in ("clear","na")
                    and row["check"] not in ("integrated build","preflight only")]
        if not failures:
            continue
        action = "repair"
        if stage=="H03":
            chest_rows=[r for r in failures if r["check"].startswith("chest/") or r["check"]=="inspect_chest"]
            if chest_rows:
                steps.append(dict(action="repair",stage=stage,
                    task="확대 전 독립 피부와 같은 자세에서 흉골·명치 깊이를 복원하고 양쪽 가슴만 확대해 재검사"
                         if any(r["status"]=="failed" for r in chest_rows) else
                         "확대 전 body-reference.json과 후보 skin 드로우의 자세·단위·범위를 확인한 뒤 다시 bind",
                    checks=[r["check"] for r in chest_rows]))
                failures=[r for r in failures if r not in chest_rows]
                if not failures:
                    continue
        if stage in ("H02","H06"):
            issues=[r for r in failures if r["check"].startswith("fabric") or "fabric_id" in str(r.get("evidence",""))]
            if issues:
                steps.append(dict(action="repair",stage=stage,
                    task="소재별 표본·검색어와 대체 근거를 확인하고 선택한 ID를 materials의 fabric_id 또는 fabric_ids[zone]과 대조",
                    checks=[r["check"] for r in issues]))
                failures=[r for r in failures if r not in issues]
                if not failures:
                    continue
        if stage=="H07" and any(r["check"].startswith(("footwear/","audit")) for r in failures):
            steps.append(dict(action="repair",stage=stage,task="독립 양발과 원본 신발 드로우·착화 자세·재단을 대조하고 첫 피팅부터 control로 재검사",
                              checks=[r["check"] for r in failures if r["check"].startswith(("footwear/","audit"))]))
            failures=[r for r in failures if not r["check"].startswith(("footwear/","audit"))]
            if not failures:
                continue
        if stage=="H14" and report["summary"][stage]=="incomplete":
            action="review" if report["packet"] else "await_views"
        if stage=="H09":
            for tag,info in report["clothJobs"].items():
                if info["state"]=="failed":
                    cancelled="cancelled at user request" in (info.get("error") or "").lower()
                    steps.append(dict(action="cancelled" if cancelled else "inspect_worker_failure",
                                      tag=tag,id=info["id"],detail=info.get("error")))
        steps.append(dict(action=action,stage=stage,task=REPAIR[stage],
                          checks=[f["check"] for f in failures][:10]))
    if missing_build:
        mode="generate" if spec["scope"] in GENERATE else "bind_existing_build"
        if physics.existing(spec,Path(src["mod"])):
            mode="replay_existing"
        steps.append(dict(action=mode))
    return steps


def advance(job, wait, existing_build=None, expected=None):
    """Re-evaluate on progress. Never hold the job lock during a queue wait."""
    deadline = time.monotonic()+wait
    original = None
    started = False
    while True:
        with release.lock(job/"running.lock"):
            frozen=plan(job)
            spec=frozen["spec"]
            src=candidate(job,frozen)
            need(expected is None or expected==src["id"],"candidate changed during control")
            if original is not None:
                need(original==src["id"],"newer candidate bound during wait")
            original=src["id"]
            report=evaluate(job)
            if report["allowed"]:
                release.promote(job,Path(report["mod"]),report)
                package=release.archive(job,report)
                save(job/"receipts"/(original+".json"),report)
                verdict=load(job/("review-"+report["packet"]+".json"))
                save(package.with_suffix(".json"),dict(candidate=original,report=digest(report),
                                                       review=digest(verdict),zip=sha(package)))
                print(json.dumps(dict(candidate=original,allowed=True,package=str(package))))
                return 0
            ready = (not report.get("diagnostic") and not src["build"] and spec["scope"] in GENERATE
                     and all(info["blender"]=="clear" for info in report["clothJobs"].values())
                     and not set(report["blockers"]).intersection(STAGES[:7]+["H13","H14"]))
            if ready:
                preflight(job,report)
                if physics.existing(spec,Path(src["mod"])):
                    req=physics.replay_request(job,src,spec)
                    build=existing_build or spec["refine"].get("existing_build")
                    if not build:
                        print(json.dumps(dict(candidate=original,allowed=False,next=report["next"],
                                              request=str(job/"replay-request.json"))))
                        return 2
                    build=Path(build).resolve()
                    physics.check_existing(build,req)
                else:
                    build=physics.generate(job,Path(report["mod"]))
                need(tree(src["mod"])==src["files"],"source changed during generation")
                bind(job,build/"mod",build,mesh=src["mesh"])
                inspection.measure(job,plan(job),candidate(job,plan(job)))
                report=evaluate(job)
                original=report["candidate"]
            pending = any(x["action"]=="wait" for x in report["next"])
            if (not pending and not started and not ready and time.monotonic()<deadline
                    and spec["scope"] in GENERATE and report["summary"]["H01"]=="clear"
                    and any(x["action"]=="check_worker" for x in report["next"])):
                started=cloth_jobs.start_pending(job,report["clothJobs"])
                pending=started
            if not pending or time.monotonic()>=deadline or ready:
                print(json.dumps({k:report[k] for k in ("candidate","allowed","summary","next","clothJobs")},
                                 ensure_ascii=False,indent=2))
                return 2
        # No queue submissions or candidate writes during polling.
        time.sleep(min(10,max(0,deadline-time.monotonic())))


def panel_build(config, ini, out):
    need(not out.exists() and "mods" not in {p.lower() for p in out.resolve().parts},"use new output outside Mods")
    for args in [(PANEL/"panel.py","build",config,out,"--ini",ini),(PANEL/"check.py",out)]:
        subprocess.run([sys.executable,"-B","-X","utf8",*args],check=True,stdout=sys.stderr)
    cfg=load(config)
    save(out/"labels.json",dict(labels={p["var"]:p["label"] for p in cfg["parts"]},
         images={k:sha(out/k) for k in ("atlas.png","preview.png")}))


def cli():
    if sys.argv[1:2]==["supervise"]:
        import supervisor
        return supervisor.cli(sys.argv[2:])
    p = argparse.ArgumentParser()
    p.add_argument("action",choices="design analyze blueprint coverage plan refine survey bind measure diff chest feet fit-shoes fit-library fabric surface run resume status preflight generate draft panel review promote advance control audit install observe restore".split())
    p.add_argument("--product-url",help="public figure page for design, plan, refine or analyze")
    p.add_argument("--captures",action="append",help="design: capture path or glob for one candidate")
    p.add_argument("--goal",help="optional target description for source-only analysis")
    p.add_argument("job",type=Path)
    p.add_argument("input",nargs="?")
    p.add_argument("--build",type=Path)
    p.add_argument("--ui",type=Path)
    p.add_argument("--out",type=Path,help="new working folder for fit-shoes, fit-library or fabric")
    p.add_argument("--ini",type=Path)
    reference = p.add_mutually_exclusive_group()
    reference.add_argument("--mesh",type=Path,help="pre-export geometry and indexed draw mapping")
    reference.add_argument("--reference",type=Path,help="independent pre-integration ZZMI folder")
    p.add_argument("--allow",action="append",help="permitted relative file in diff (repeatable)")
    p.add_argument("--regions",type=Path,help="named section rules for diff")
    p.add_argument("--retry-cloth",metavar="TAG",help="resume one failed Blender audit through the shared queue")
    p.add_argument("--wait",type=int,help="seconds to follow live cloth jobs, 0 for one check")
    p.add_argument("--previous",type=Path,help="plan (new) or refine: continue the latest job of the same scope")
    p.add_argument("--revert",action="append",default=[],help="bind: explicitly discard one previous file change")
    p.add_argument("--until",help="ISO local time or ISO timestamp with timezone")
    p.add_argument("--reviewer",choices=("manual","once","auto"),default="manual")
    p.add_argument("--local-fabric",action="store_true",help="survey without new subscription calls")
    p.add_argument("--local-only",action="store_true",help="plan an explicitly local job without subscription analysis")
    p.add_argument("--retry-direction",action="store_true",help="retry a failed art direction request")
    p.add_argument("--retry-fabric",action="store_true",help="retry an interrupted fabric analysis")
    p.add_argument("--retry-review",help="explicitly retry one failed subscription request by packet hash")
    p.add_argument("--panel-config",type=Path,help="checked ZZMI panel config for the integrated build")
    p.add_argument("--shoe-config",type=Path,help="optional candidate-specific adapter for the initial footwear fit")
    p.add_argument("--clear-deadline",action="store_true",help="explicitly resume without the earlier deadline")
    p.add_argument("--release-held",type=int,action="append",default=[])
    args = p.parse_args()
    job,a = args.job.resolve(),args.action
    if args.input and a=='blueprint' and args.input.startswith('https://'):
        import figure, run_limits
        need(not args.local_only and not args.local_fabric,"product study requires reference review")
        need(not args.product_url or args.product_url==args.input,"conflicting product URLs")
        folder=job.with_name(job.name+".product")
        folder.mkdir(parents=True,exist_ok=True)
        options=True,args.retry_direction,run_limits.deadline(folder,None),run_limits.study_stop(folder)
        index=figure.collect(folder,args.input,options,True)
        need(index["images"],"product photos missing, supply a local source and --product-url")
        args.product_url,args.input=args.input,folder/"catalog"
    elif args.input and a=='analyze' and args.input.startswith('https://'):
        args.product_url=args.input
        a='design'
    elif args.input:
        args.input=Path(args.input)
    if a=="chest":
        need(args.input and args.mesh,"chest BEFORE.json CANDIDATE_DIR --mesh CANDIDATE.json")
        c=Checks(["H03"])
        c.attempt("H03",chest.check,load(job),load(args.mesh),args.input)
        print(json.dumps(c.rows["H03"],indent=2,ensure_ascii=False))
        return 0 if c.result()["allowed"] else 2
    if a=='design':
        need(args.product_url and not args.local_only and not args.local_fabric,'design needs a public product URL and subscription')
        print(json.dumps(design.study(job,args.product_url,args.goal or '상품 의상 재현',args.captures,
                                      args.mesh,args.retry_direction),ensure_ascii=False))
        return 0
    if a=='analyze':
        import intake
        need(args.input and not args.local_only and not args.local_fabric,'analyze JOB SOURCE uses subscription vision')
        print(json.dumps(intake.study(job,args.input,args.retry_direction,args.goal,args.product_url),ensure_ascii=False))
        return 0
    if a=="blueprint":
        import blueprint,intake
        need(not args.local_only and not args.local_fabric,"blueprint requires reference review")
        if args.input:
            intake.study(job,args.input,args.retry_direction,args.goal,args.product_url)
        feedback="" if args.input else (args.goal or "")
        print(json.dumps(blueprint.prepare(job,args.retry_direction,feedback),
                         ensure_ascii=False))
        return 0
    if a=="coverage":
        import blueprint
        need(args.input,"coverage STUDY SPEC.json [--mesh layout.json]")
        result=blueprint.audit(job,load(args.input),load(args.mesh) if args.mesh else None)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0 if result["complete"] else 2
    if a=="fabric":
        import fabric
        need(args.out and not args.input,"fabric RULE.json --out NEW")
        report=fabric.process(load(job),args.out)
        print(json.dumps(dict(asset=report["selection"]["asset"],draws=len(report["draws"]),
                              changed=report["changed"],folder=str(args.out)),ensure_ascii=False))
        return 0
    if a=="fit-library":
        import shoe_fit
        need(args.out and not args.input and not args.shoe_config,"fit-library RULE.json --out NEW")
        report=shoe_fit.fit_library(load(job),args.out)
        print(json.dumps(dict(passed=report["passed"],folder=str(args.out))))
        return 0 if report["passed"] else 2
    if args.shoe_config and a not in ("control","advance"):
        p.error("--shoe-config requires control or advance")
    if args.retry_cloth and a!="resume":
        p.error("--retry-cloth requires resume")
    if a=="diff":
        need(args.input,"diff needs before and after folders")
        report = inspection.diff(job,args.input,args.allow,load(args.regions) if args.regions else {})
        print(json.dumps(report,indent=2,ensure_ascii=False))
        return 2 if report["unexpected"] or report["errors"] else 0
    if a in ("plan","refine"):
        until=datetime.fromisoformat(args.until).timestamp() if args.until else None
        need(until is None or until>time.time(),"requested deadline has passed")
        spec=load(args.input)
        folder=None
        if args.product_url:spec['product_url']=args.product_url
        if spec.get('source','').startswith('https://'):
            import figure, run_limits
            need(not args.local_only and not job.exists(),'product source requires a new online job')
            url=spec['source']
            need(spec.get('product_url',url)==url,'conflicting product URLs')
            folder=job.with_name(job.name+'.references')
            folder.mkdir(parents=True,exist_ok=True)
            options=True,args.retry_direction,until,run_limits.study_stop(folder)
            index=figure.collect(folder,url,options,True)
            need(index['images'],'product photos missing, supply a local source and --product-url')
            spec.update(source=str(folder/'catalog'),product_url=url)
        if a=="refine":
            need(spec.get("scope","refine")=="refine","refine needs a refinement plan")
            spec["scope"]="refine"
        if spec["scope"]=="refine":
            if args.mesh:
                spec["mesh"]=load(args.mesh)
            elif args.reference:
                spec["mesh"]=mesh_checks.from_reference(args.reference,spec)
        previous=args.previous.resolve() if args.previous else None
        if spec["scope"] in (*PRODUCTION,"material","verify"):
            spec["direction"]=not args.local_only
        if spec['scope'] in PRODUCTION and spec['direction']:
            spec['design_review']=True
        if args.local_only:
            spec["local_only"]=True
        info=initialize(job,spec,args.build,args.ui,previous)
        if folder is not None:
            import shutil
            shutil.copyfile(folder/'product.json',job/'product.json')
            shutil.copytree(folder/'direction'/'wear-public-search',job/'direction'/'wear-public-search')
            shutil.copyfile(folder/'usage.json',job/'usage.json')
        if until is not None:
            save(job/"schedule.json",dict(until=until))
        elif previous and (previous/"schedule.json").exists():
            save(job/"schedule.json",load(previous/"schedule.json"))
        registered=stop_guard.register(job,plan(job)["spec"],create=True,previous=previous)
        if previous and registered:
            save(previous/"superseded.json",dict(job=str(job)))
            cloth_jobs.retire(previous,None)
        if spec["scope"]=="refine" or previous:
            info["guard_registered"]=bool(registered)
        print(json.dumps(info,ensure_ascii=False))
        return 0
    frozen = plan(job)
    args.local_fabric=args.local_fabric or frozen["spec"].get("local_only",False)
    if a=="survey" and direction.enabled(frozen["spec"]) and not args.local_fabric:
        import controller
        until=load(job/"schedule.json")["until"] if (job/"schedule.json").exists() else None
        direction.brief(job,frozen,True,args.retry_direction,until,controller.stopped)
    if a=='surface':
        import surface
        need(args.out and 'surface' in frozen['spec'],'surface JOB --out NEW requires spec.surface.zones')
        found=reference_fabrics.collect(job,frozen,dict(sources=load(job/'sources.json'),
            observations=reference_fabrics.observations(job)),preliminary=True)
        if not args.local_fabric:surface.prepare(job,frozen,found,args.retry_fabric)
        print(json.dumps(surface.build(job,frozen,found,args.out),ensure_ascii=False))
        return 0
    if a=="fit-shoes":
        import shoe_fit
        need(args.input and args.out and not (job/"superseded.json").exists(),"need current job, fitting map and --out")
        result=shoe_fit.fit(candidate(job,frozen),load(args.input),args.out)
        print(json.dumps(result,ensure_ascii=False))
        return 0
    if a=="feet":
        src=candidate(job,frozen)
        spec=frozen["spec"].copy()
        if args.input:
            spec["footwear"]=load(args.input)
        need(tree(src["mod"])==src["files"],"changed files, bind the current candidate first")
        need(footwear.required(spec,src["mesh"]),"no footwear identified")
        checks=Checks({"H07"})
        blocked=footwear.check(checks,src["mesh"],Path(src["mod"]),spec)
        print(json.dumps(dict(candidate=src["id"],H07=checks.result()["summary"]["H07"],
                              checks=checks.rows["H07"]),ensure_ascii=False,indent=2))
        return 2 if blocked else 0
    if a in ("bind","advance","resume","run","control","generate","promote","install"):
        need(not (job/"superseded.json").exists(),"old revision: see superseded.json, use status for inspection")
        active=stop_guard.register(job,frozen["spec"],create=a=="control")
        need(active is not False,"another revision is active, use status or refine --previous")
    if a in ("control","advance"):
        import controller
        from supervisor_lock import active as supervised
        need(not supervised(job),"supervisor is already running control, use supervise status or pause")
        return controller.run(sys.modules[__name__],job,args)
    if a=="status":
        print(json.dumps(dict(candidate=load(job/"candidate.json").get("id") if (job/"candidate.json").exists() else None,
                         result=load(job/"result.json") if (job/"result.json").exists() else None,
                         control=load(job/"control.json") if (job/"control.json").exists() else None),ensure_ascii=False))
        return 0
    with release.lock(job/"running.lock"):
        if a=="audit":
            src=candidate(job,frozen)
            need(args.input and "H09" in SCOPES[frozen["spec"]["scope"]],"diagnostic folder required")
            binding,_=cloth_jobs.audit_inputs(args.input.resolve(),src["id"])
            path=job/"diagnostics"/src["id"]/(str(binding["id"])+".json")
            need(not path.exists() or load(path)==binding,"changed audit")
            save(path,binding)
        if args.retry_cloth:
            need(frozen["spec"]["scope"] in GENERATE,"read-only or unrelated scope")
            src = candidate(job,frozen)
            need(src["build"] and tree(src["mod"])==src["files"] and tools()==src["tools"],
                 "changed candidate or missing build")
            build = Path(src["build"])
            need(build.parent==physics.LAB/"game-builds" and build.name.startswith("build-")
                 and src["physics"]==physics_files(build),"changed or unrelated physics inputs")
            cloth_jobs.retry(job,src["id"],build,args.retry_cloth)
        if a in ("survey","measure"):
            result = (inspection.survey(job,frozen,subscription=not args.local_fabric,retry_fabric=args.retry_fabric) if a=="survey" else
                      inspection.measure(job,frozen,candidate(job,frozen)))
            if a=='survey' and args.out and not result['errors'] and frozen['spec'].get('surface'):
                import surface
                result['surface']=surface.build(job,frozen,result['fabrics'],args.out)
            print(json.dumps(result,indent=2,ensure_ascii=False))
            return 2 if result["errors"] else 0
        if a=="bind":
            layout = mesh_checks.from_reference(args.reference,frozen["spec"]) if args.reference else (
                load(args.mesh) if args.mesh else None)
            print(bind(job,args.input,args.build,args.ui,layout,args.revert))
            return 0
        if a=="draft":
            need(args.input and not args.input.exists(),"new config required")
            subprocess.run([sys.executable,"-B","-X","utf8",PANEL/"panel.py","draft",args.ini,args.input],check=True)
            return 0
        if a=="panel":
            panel_build(args.input,args.ini,args.ui)
            return 0
        if a in ("preflight","generate"):
            need(frozen["spec"]["scope"] in GENERATE,"generation outside requested scope")
            due=load(job/"schedule.json")["until"] if (job/"schedule.json").exists() else None
            need(not due or due>time.time(),"deadline reached")
            report = evaluate(job)
            need(not load(job/"candidate.json")["build"],"already generated")
            preflight(job,report)
            src=candidate(job,frozen)
            if physics.existing(frozen["spec"],Path(src["mod"])):
                physics.replay_request(job,src,frozen["spec"])
                need(a!="generate","existing physics: use control --build with replay-request.json")
            if a=="preflight":
                print("shape verified",report["candidate"])
                return 0
            output = physics.generate(job,Path(report["mod"]))
            print(json.dumps(dict(output=str(output),clothJobs=cloth_jobs.track(
                output,load(output/"report.json"))),indent=2))
            return 0
        if a=="observe":
            t = frozen["spec"]["install"]
            target = release.safe_target(Path(t["root"]),t["name"])
            status = release.observe(job,target,load(args.input))
            print("inGame",status)
            return 0 if status=="clear" else 2
        if a in ("install","restore"):
            t = frozen["spec"]["install"]
            key = str(args.input)
            need(re.fullmatch("[0-9a-f]{64}",key),"verified candidate ID")
            if a=="install":
                latest = evaluate(job)
                need(latest["candidate"]==key and latest["allowed"],"cloth verification expired")
            release.deploy(job,Path(t["root"]),t["name"],key,a=="restore")
            print(a,key)
            return 0
        if a=="review":
            latest=evaluate(job)
            packet = load(job/"blind.json")
            need(latest["packet"]==digest(packet) and latest["summary"]["H13"]=="clear","views changed")
            response = load(args.input)
            need(response["status"] in ("clear","incomplete","failed"),"invalid verdict")
            review.independent(Checks(),packet,response,frozen["spec"]["maker"])
            save(job/("review-"+digest(packet)+".json"),response)
        report = evaluate(job)
        print(json.dumps({k:report[k] for k in ("candidate","summary","allowed","resume","packet","inGame","clothJobs","next")},indent=2,ensure_ascii=False))
        if a=="promote" and report["allowed"]:
            print(release.promote(job,Path(report["mod"]),report))
            save(job/"receipts"/(report["candidate"]+".json"),report)
        return 0 if report["allowed"] else 2


if __name__=="__main__":
    try:
        sys.exit(cli())
    except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as e:
        sys.exit(f"blocked: {e}")
