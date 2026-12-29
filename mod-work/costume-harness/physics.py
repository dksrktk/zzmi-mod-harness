"""Read a specific integrated build. Never infer which job finished last."""
import json
from pathlib import Path
import re
import subprocess
import sys
import os
import panel
import cloth_jobs

from common import LAB, child, digest, indexed, load, need, number, read, save, sha, tree


def dispatches(ini):
    sections=panel.sections(ini)
    return {name:lines for name,lines in sections.items()
            if name.startswith("customshader") and any(re.match(r"dispatch\s*=",x) for x in lines)}


def existing(spec,mod):
    if spec["scope"]!="refine":
        return False
    previous=dispatches(child(spec["baseline"],spec["ini"]))
    current=dispatches(child(mod,spec["ini"]))
    return bool(previous or current or spec["refine"].get("existing_build"))


def replay_request(job,src,spec):
    """Keep existing dispatches intact. Identify every draw that replay must cover."""
    folder=Path(src["mod"])
    shaders=dispatches(child(folder,spec["ini"]))
    original=dispatches(child(spec["baseline"],spec["ini"]))
    need(original.keys()<=shaders.keys(),"original GPU dispatch missing: "+str(sorted(original.keys()-shaders.keys())))
    draws=[{k:d[k] for k in ("section","first","count","base","vb","ib")}
           for d in src["mesh"]["draws"]]
    record=dict(candidate=src["id"],mod=str(folder),files=digest(src["files"]),
                shaders=sorted(shaders),draws=draws)
    save(job/"replay-request.json",record)
    return record


def check_existing(folder,request):
    need(digest(tree(folder/"mod"))==request["files"],"runtime replay is not for this exact shape")
    report=load(folder/"report.json")
    declared={"customshader"+s["name"].lower() for s in report["shaders"]}
    need(set(request["shaders"])<=declared,"unverified existing dispatch")
    ini=child(folder/"mod",report["ini"])
    bindings=dispatches(ini)
    need(set(request["shaders"])==bindings.keys(),"incomplete dispatch inventory")
    for program in report["shaders"]:
        lines=bindings.get("customshader"+program["name"].lower())
        if lines:
            paths=[line.split("=",1)[1].strip() for line in lines if re.match(r"cs\s*=",line)]
            need(len(paths)==1 and Path(paths[0])==Path(program["file"].lower()),"different compute program")
    trace=report["replay"]["streams"]
    fields=("section","first","count","base","vb","ib")
    def key(row):
        return tuple(row[k] for k in fields)
    need(len(trace)==len(request["draws"])==len({key(x) for x in trace})
         and {key(x) for x in trace}=={key(x) for x in request["draws"]},
         "missing or duplicate draw in existing GPU replay")
    for row in trace:
        need(row["frames"]==report["replay"]["frames"] and row["frames"]>1
             and row["vb_sha"]==sha(child(folder/"mod",row["vb"]))
             and row["ib_sha"]==sha(child(folder/"mod",row["ib"]))
             and row["output"].strip() and not row["missing"] and not row["failed"],
             "incomplete GPU draw replay "+row["section"])


def generate(job, source):
    """Only explicit generate launches the shared generator. Pin its output for resume."""
    source = Path(source).resolve()
    code = {p.name: sha(p) for p in LAB.iterdir()
            if p.suffix in (".py", ".hlsl", ".js", ".cjs")}
    inputs = tree(source) if source.is_dir() else sha(source)
    pattern=job/"pattern"
    options=[]
    evidence=[code,str(source),inputs]
    if pattern.exists():
        evidence.append(tree(pattern))
        need(load(pattern/"snapshot.json")==inputs,"pattern snapshot differs from candidate")
        options=["--pattern",str(pattern.resolve())]
    key = digest(evidence)
    record = job / ("build-" + key + ".json")
    if record.exists():
        cached = load(record)
        need(cached.get("output"), "unfinished generation: check original worker and job before retrying")
        out = Path(cached["output"])
        if "signature" in cached:
            need(cached["signature"]==cloth_jobs.signature(out),"cached build changed")
        else:
            need(cached["mod"] == tree(out/"mod") and cached["report"] == sha(out/"report.json"),
                 "cached build changed")
        return out
    with record.open("x") as f:
        json.dump({"source": str(source), "state": "running"}, f)
    env=os.environ.copy()
    if (job/"candidate.json").exists():
        env.update(COSTUME_JOB=str(job.resolve()),COSTUME_CANDIDATE=load(job/"candidate.json")["id"])
    limit=None
    if (job/"schedule.json").exists():
        import time
        due=load(job/"schedule.json")["until"]
        if due:
            limit=due-time.time()
            need(limit>0,"deadline reached before generation")
    p = subprocess.run([sys.executable, "-B", "-X", "utf8", str(LAB/"game.py"), str(source),*options],
                       cwd=LAB, capture_output=True, encoding="utf8", errors="replace",env=env,timeout=limit)
    save(job/"generator-log.json", dict(code=p.returncode, stderr=p.stderr, stdout=p.stdout))
    need(p.returncode in (0, 2), "generation failed. See generator-log.json")
    out = Path(json.loads(p.stdout)["game"]["output"]).resolve()
    need(out.parent == LAB/"game-builds", "unexpected generator path")
    need((tree(source) if source.is_dir() else sha(source))==inputs,"source changed during generation")
    if options:
        need(tree(pattern)==tree(out/"pattern")==evidence[-1],"pattern changed during generation")
    save(record, dict(source=str(source),inputs=digest(inputs),output=str(out),
                      signature=cloth_jobs.signature(out), code=p.returncode))
    return out


def signals(c, path, report, parts):
    fit = load(path/"fit.json")
    c.mark("H08", "fit.status", report["fit"]["status"])
    c.mark("H08", "fit snapshot", fit["status"])
    frames = indexed(fit["frames"], "label")
    required = {"rest", "wave"}
    if any(p.get("tension") for p in parts):
        required.add("tension x1.5")
    else:
        c.test("H08", "load case", bool({"gravity x1.2","tension x1.5"} & frames.keys()), fail="incomplete")
    c.test("H08","required poses",required <= frames.keys(),sorted(required-frames.keys()),"incomplete")
    for label,frame in frames.items():
        c.mark("H08", label, frame["status"], frame.get("missing"))
        actual = indexed(frame["parts"], "name")
        for p in parts:
            if "fit_part" not in p:
                continue
            a = actual[p["fit_part"]]
            c.test("H08", label + "/" + p["id"], not a["fail"]
                   and not a["crossings"] and not a["base"], a["fail"])
            c.test("H08", label + "/" + p["id"] + "/inputs", not a["missing"],
                   a["missing"], "incomplete")
            if p.get("tension"):
                c.test("H08", p["id"] + "/load paths", len(a["paths"]) >= p["tension"],
                       len(a["paths"]), "incomplete")
    c.test("H08", "declared fit subjects", any("fit_part" in p for p in parts), fail="incomplete")


def cloth(c, path, report, parts, states=None):
    expected = []
    for part in parts:
        panel=part.get("cloth")
        if panel:
            expected.extend(panel if isinstance(panel,list) else [panel])
    extracted = report["cloth"]
    replay = report["replay"]["cloth"]
    src = indexed(extracted["batches"], "tag")
    dst = indexed(replay["batches"], "tag")
    if extracted["skipped"] or replay["skipped"]:
        c.mark("H09", "skipped", "incomplete", [extracted["skipped"], replay["skipped"]])
    if replay["status"] == "not_detected":
        verified = not expected and not src and not dst and parts and all(
            p.get("no_cloth_reason") for p in parts)
        c.mark("H09", "not_detected", "na" if verified else "incomplete", expected)
        return
    c.mark("H09", "replay.cloth.status", replay["status"])
    c.test("H09", "extraction/replay", bool(src) and src.keys() == dst.keys(),
           list(src.keys() ^ dst.keys()), "incomplete")
    # Section + ordinal disambiguate panels with the same material/name on both arms.
    found = {}
    for tag, batch in src.items():
        for index, panel in enumerate(batch["panels"]):
            key = (batch["section"].lower(), index)
            need(key not in found, "duplicate cloth section/panel")
            found[key] = panel
            c.test("H09", str(key), panel["vertices"] > panel["pins"] > 0 and panel["hem"] > 0,
                   panel, "incomplete")
        item = dst[tag]
        c.test("H09", tag + "/panel identity", item["panels"] == batch["panels"])
        gpu = item.get("gpuStatus",item["status"])
        c.mark("H09", tag + "/gpu", gpu if gpu in ("clear","failed") else "incomplete", item.get("failed"))
        if item.get("auditError"):
            c.mark("H09", tag + "/auditError", "incomplete", item["auditError"])
        if item.get("failed") or item.get("drawHitFrames"):
            c.mark("H09", tag + "/draw", "failed", item.get("drawHitFrames"))
        c.test("H09", tag + "/motion", item["frames"] > 1 and bool(item["drivers"])
               and number(item["skinMotionMm"]) > 0 and number(item["peakMm"]) > 0,
               fail="incomplete")
        c.mark("H09", tag + "/blender", item.get("blender") if item.get("blender")!="na" else "incomplete")
        review = child(path, tag)/"review/report.json"
        if states:
            state = states[tag]
            if state["state"]!="succeeded":
                continue
            review = Path(state["output"])/"report.json"
        if not review.is_file():
            c.mark("H09", tag + "/reference", "incomplete", str(review))
            continue
        evidence = load(review)
        if states:
            need(digest(evidence)==states[tag]["review"],"review changed while reading")
        if evidence["reference"]["fail"] or item.get("referenceFailures"):
            c.mark("H09", tag + "/reference", "invalid_reference", evidence["reference"]["fail"])
        a = evidence["candidate"]
        if a["fail"] or evidence["reference"]["fail"]:
            c.mark("H09",tag+"/deviation","invalid_reference" if evidence["reference"]["fail"] else "failed",
                   cloth_jobs.deviation(evidence))
        c.mark("H09", tag + "/candidate", a["status"], a["fail"])
        c.test("H09", tag + "/audit agreement",
               a["status"] == item.get("blender") and a["fail"] == item["candidateFailures"]
               and not (a["status"] == "clear" and (a["fail"] or a["hit_frames"])))
    wanted = indexed([dict(p, key=(p["section"].lower(), p["index"])) for p in expected], "key")
    c.test("H09", "required panels", bool(wanted) and wanted.keys() == found.keys(),
           sorted(wanted.keys() ^ found.keys()), "incomplete")
    for key in wanted.keys() & found.keys():
        c.test("H09", str(key) + "/lining", all(found[key][k] == wanted[key][k]
               for k in ("name", "linings", "sleeve")), found[key])


def runtime(c, folder, report, ini, original=None):
    r = report["replay"]
    c.test("H10", "same replay", (original or r) == load(folder/"replay.json"),fail="incomplete")
    if report.get("pending") or report.get("error"):
        c.mark("H10","unfinished generator","incomplete",report.get("pending") or report.get("error"))
    for name, section in [("replay", r), ("contacts", r["contacts"]), ("seams", r["seams"])]:
        c.mark("H10", name, section["status"])
    c.test("H10", "GPU failures", not r["failed"], r["failed"])
    c.test("H10", "GPU coverage", not r["missing"] and {30, 60, 120} <= set(r["fps"])
           and r["frames"] > 1, r["missing"], "incomplete")
    c.test("H10", "contact frames", bool(r["contacts"]["frames"]) and
           not any(x["crossed"] for x in r["contacts"]["frames"]))
    text = read(ini).lower()
    c.test("H10", "shader dispatch", bool(report["shaders"]) and all(
        child(folder/"mod", shader["file"]).is_file() and
        re.search(r"(?m)^\s*run\s*=\s*customshader" + re.escape(shader["name"].lower()) + r"\s*$", text)
        for shader in report["shaders"]))
    for b in report["cloth"]["batches"]:
        if r.get("streams") and b.get("outputResource"):
            out=b["outputResource"].lower()
            need(re.fullmatch(r"resource\w+",out),"invalid cloth output binding")
            c.test("H10",b["tag"]+"/vb0",any(s["output"].lower()==out and
                   s["section"].lower()==b["section"].lower() for s in r["streams"])
                   and bool(re.search(r"(?m)^\s*vb0\s*=\s*"+re.escape(out)+r"\s*$",text)))
            continue
        name = "resourcelab" + b["tag"].lower()
        out = "resourcelabvertex" if b["primary"] else name + "vertex"
        c.test("H10", b["tag"] + "/vb0", out + " = ref " + name + "output" in text
               and "vb0 = " + out in text)
    for b in r["cloth"]["batches"]:
        c.test("H10", b["tag"] + "/mapping", number(b["seamMaxMm"]) <= .001
               and number(b["mappingErrorMm"]) <= .01 and number(b["resetMm"]) <= .001)
    # Ignore the menu's own sections. Preserve original conditional dispatch and draw order.
    def stream(s):
        return [line.strip() for line in s.lower().splitlines() if
                re.match(r"\s*(run\s*=.*lab|vb[012]\s*=|resourcelab|drawindexed|dispatch\s*=)", line)]
    original = child(folder/"mod", report["ini"])
    c.test("H10", "post-panel draw order", stream(read(original)) == stream(text))


def inspect(c, folder, parts, ini=None, job=None, identity=None):
    folder = Path(folder).resolve()
    report = load(folder/"report.json")
    if report.get("output"):
        c.test("H10","build path", Path(report["output"]).resolve()==folder)
    c.attempt("H08", signals, folder, report, parts)
    original = report["replay"]
    states = cloth_jobs.track(folder,report,job,identity)
    for tag,info in states.items():
        c.test("H09",tag+"/queue",info["state"]=="succeeded",info,"incomplete")
    if states:
        try:
            report = cloth_jobs.resolved(report,folder,states)
        except (ValueError,KeyError,OSError,TypeError) as exc:
            c.mark("H09","audit result","incomplete",str(exc))
    c.attempt("H09", cloth, folder, report, parts,states)
    if ini is None and report.get("ini"):
        ini = child(folder/"mod", report["ini"])
    c.attempt("H10", runtime, folder, report, ini,original)
    c.mark("H10", "integrated status", report["status"], report.get("error"))
    return states
