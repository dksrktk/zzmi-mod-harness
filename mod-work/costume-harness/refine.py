"""A frozen diagnosis and a separate working copy for existing costumes."""
from pathlib import Path
import re
import shutil
from PIL import Image, ImageChops

from common import child, digest, indexed, load, need, save, sha, tree
from inspection import changed_files
import panel


def validate(spec, files, job):
    task=spec["refine"]
    need(task["history"].strip() and task["preserve"].strip(), "handoff and preservation criteria required")
    need(spec["ini"] in files and set(spec["protect"])<=files.keys(), "missing baseline INI or protected file")
    need("mods" not in {s.lower() for s in job.resolve().parts}, "refine outside Mods")
    required=set(spec["review_items"]) | {p["id"] for p in spec["parts"]}
    need(task["targets"],"missing refinement targets")
    for target in task["targets"]:
        need(target["part"] in required and target["view"] in spec["views"] and target["issue"].strip(),
             "target must name a planned part, view and issue")
        paths=target["files"]
        need(isinstance(paths,list) and paths and not set(paths).intersection(spec["protect"]),
             "name editable outputs for each target")
        for name in paths:
            child(spec["baseline"],name)
    for segment in task.get("protect_ranges",[]):
        start,end=segment["start"],segment["end"]
        path=child(spec["baseline"],segment["file"])
        need(type(start) is int and type(end) is int and 0<=start<end<=path.stat().st_size,
             "invalid protected byte range")


def prepare(job, frozen):
    work=job/"work"
    shutil.copytree(frozen["spec"]["baseline"],work)
    need(tree(work)==frozen["baseline"],"baseline changed during copy")
    return work


def record(job, frozen, report, data):
    """A bad outfit is a valid starting point. Missing/invalid evidence isn't."""
    need(report["summary"]["H01"]=="clear" and report["files"]==frozen["baseline"],
         "diagnose unchanged source with current measurements")
    shots=indexed(data["shots"],"key")
    for row in report["checks"]["H13"]:
        evidence=row.get("evidence")
        if row["check"] in ("visual coverage","subscription direction"):
            continue
        if row["check"].endswith(" wearing state") and isinstance(evidence,dict) and "mode" in evidence:
            need(row["status"]=="clear","recapture baseline in matching state")
            continue
        need(isinstance(evidence,dict) and all(v.startswith("visual/") for v in evidence["invalid"]),
             "invalid baseline comparison "+row["check"])
    need(any(r["check"]=="visual coverage" for r in report["checks"]["H13"]),
         "baseline view checks incomplete")
    for target in frozen["spec"]["refine"]["targets"]:
        shot=shots[target["view"]]
        area=indexed(shot["comparisons"],"part")[target["part"]]
        need(area["finding"].strip() and area["status"] in ("clear","failed","incomplete"),
             "observe baseline target before editing")
    snapshot=dict(plan=digest(frozen),report=report,shots=shots)
    if not (job/"before.json").exists():
        save(job/"before.json",snapshot)
        save(job/"before-seal.json",digest(snapshot))
    else:
        need(snapshot==load(job/"before.json"),"diagnosis locked, open a new job for another baseline")


def previous(job, frozen, expected=None):
    doc=load(job/"before.json")
    key=digest(doc)
    need(key==load(job/"before-seal.json") and (expected is None or key==expected)
         and doc["plan"]==digest(frozen) and doc["report"]["files"]==frozen["baseline"],
         "baseline diagnosis changed")
    for shot in doc["shots"].values():
        need(sha(shot["image"])==shot["image_sha"],"original capture changed "+shot["key"])
    return doc


def carry(job, previous_job, frozen):
    """Start a revision with the latest edits, while diagnosing the untouched baseline."""
    old=load(previous_job/"plan.json")
    src=load(previous_job/"candidate.json")
    identity=src.pop("id")
    need(identity==digest(src) and src["plan"]==digest(old)==load(previous_job/"seal.json")
         and old["baseline"]==frozen["baseline"] and old["spec"]["outfit"]==frozen["spec"]["outfit"]
         and old["spec"]["baseline"]==frozen["spec"]["baseline"],"different revision lineage")
    parent=previous_job/"work" if src.get("diagnostic") else Path(src["mod"])
    files=tree(parent)
    need(files==src["files"],"bind the latest edits in the previous job before continuing")
    need(not job.is_relative_to(parent) and not parent.is_relative_to(job),"overlapping revision")
    if frozen["spec"]["scope"]=="refine":
        for name in frozen["baseline"].keys()-files.keys():
            child(job/"work",name).unlink()
    shutil.copytree(parent,job/"work",dirs_exist_ok=True)
    need(tree(job/"work")==files,"revision copy changed")
    save(job/"parent.json",dict(job=str(previous_job),candidate=identity,files=files))
    import convergence
    convergence.carry(previous_job,job)
    return src


def retain(job, frozen, files, context, revert=()):
    if context.get("diagnostic"):
        return
    prev=load(job/"candidate.json" if (job/"candidate.json").exists() else job/"parent.json")
    old=frozen["baseline"]
    if prev.get("diagnostic") and (job/"parent.json").exists():
        prev=load(job/"parent.json")
    if not prev.get("diagnostic"):
        prior=prev["files"]
        lost={k for k in old.keys()|prior.keys() if prior.get(k)!=old.get(k) and files.get(k)==old.get(k)}
        need(lost==set(revert),"revision would discard previous edits: "+str(sorted(lost)))
        if lost:
            context["intentional_revert"]=sorted(lost)


def bind_source(job, frozen, mod):
    base=Path(frozen["spec"]["baseline"]).resolve()
    if mod==base:
        need(not (job/"before.json").exists(),"baseline already recorded, bind the edited copy")
        return {"diagnostic":True}
    need(not mod.is_relative_to(base) and not base.is_relative_to(mod)
         and "mods" not in {s.lower() for s in mod.parts},"use a separate working copy outside Mods")
    need((job/"before.json").is_file(),"run baseline diagnosis first")
    return {"before":digest(previous(job,frozen))}


def check_files(c, spec, files, old, mod):
    changes=changed_files(old,files)
    for target in spec["refine"]["targets"]:
        changed=sorted(set(target["files"]).intersection(changes,files))
        c.test("H01","refine/"+target["part"],bool(changed),
               dict(issue=target["issue"],changed=changed))
    for row in spec["refine"].get("protect_ranges",[]):
        name,start,end=row["file"],row["start"],row["end"]
        with child(spec["baseline"],name).open("rb") as a, child(mod,name).open("rb") as b:
            a.seek(start)
            b.seek(start)
            c.test("H01",f"protect/{name}[{start}:{end}]",a.read(end-start)==b.read(end-start))


def panel_cycle(original, current, index, toggle):
    """Accept only the panel generator's exact expansion of this baseline cycle."""
    var = toggle["var"].lower()
    states = toggle["values"]
    command = f"commandlistzpanelpart{index}"
    assignment = var + "=" + ",".join(map(str, states))
    if (len(states) < 2 or original.count("type=cycle") != 1
            or original.count(assignment) != 1
            or any(not line.startswith(("key=", "condition="))
                   for line in original if line not in ("type=cycle", assignment))):
        return False
    key = toggle["binding"].lower()
    expected = ["run="+command if line == "type=cycle" else line
                for line in original if line != assignment]
    body = []
    for i, (a, b) in enumerate(zip(states, states[1:])):
        body.extend([("elif" if i else "if")+f"{var}=={a}", f"{var}={b}"])
    body.extend(["else", f"{var}={states[0]}", "endif"])
    return current.get(key) == expected and current.get(command) == body


def bindings(c, spec, ini):
    def normalized(path):
        return {k:[re.sub(r"\s+","",v) for v in lines]
                for k,lines in panel.sections(path).items()}
    original=normalized(child(spec["baseline"],spec["ini"]))
    current=normalized(ini)
    mappings = {p["binding"].lower():(i,p) for i,p in enumerate(spec.get("toggles", []), 1)
                if p.get("binding") and spec.get("panel") is not False}
    for name,lines in original.items():
        if name.startswith("key") and not name.startswith("keyzpanel"):
            same = current.get(name) == lines
            if not same and name in mappings:
                same = panel_cycle(lines, current, *mappings[name])
            c.test("H11","preserve/"+name,same)


def compare(c, spec, shots, before, packet):
    def setup(shot):
        # Each copy has a different viewer model ID.
        return (shot["pose"],shot["reference_sha"],shot["box"],
                {k:v for k,v in shot["camera"].items() if k!="model"})
    for key,old in before["shots"].items():
        new=shots[key]
        c.test("H13","same view/"+key,setup(new)==setup(old))
        parts=indexed(new["comparisons"],"part")
        for item in old["comparisons"]:
            part=item["part"]
            c.test("H13","same reference/"+key+"/"+part,part in parts and
                   parts[part]["reference_box"]==item["reference_box"])
    for target in spec["refine"]["targets"]:
        key,part=target["view"],target["part"]
        new,old=shots[key],before["shots"][key]
        area=indexed(new["comparisons"],"part")[part]
        change=area.get("change","").strip()
        prior=indexed(old["comparisons"],"part")[part]
        # Compare aligned pixels, so changing JPEG metadata or just the crop cannot count.
        with Image.open(old["image"]) as a, Image.open(new["image"]) as b:
            box=prior["box"]
            changed=ImageChops.difference(a.crop(box).convert("RGB"),b.crop(box).convert("RGB")).getbbox()
        c.test("H13","improvement/"+key+"/"+part,bool(change and changed),
               dict(issue=target["issue"],change=change),fail="incomplete")
    for shot in packet:
        if shot["key"] in before["shots"]:
            old=before["shots"][shot["key"]]
            shot.update(before=old["image"],before_sha=old["image_sha"])
