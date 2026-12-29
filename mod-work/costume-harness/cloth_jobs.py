"""Follow the lab's moving-cloth audits without changing the generator's output."""
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time

from common import LAB, ROOT, child, digest, load, need, sha, tree

QUEUE = ROOT.parents[1]/"asset-library/reusable-parts/tools/blender_queue.py"
DATABASE = ROOT.parent/"blender-queue/jobs.sqlite3"
AUDIT = ROOT.parent/"cloth-contact-lab/audit.py"


def manage(job,identity,build=None,*,until=None,release=(),expire=False):
    """Never retarget someone else's row, a running child, or a legacy unbound job."""
    if not DATABASE.exists():
        need(not release,"missing queue")
        return
    with closing(sqlite3.connect(DATABASE.as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
        exists=db.execute("SELECT 1 FROM sqlite_master WHERE name='job_policy'").fetchone()
        if not release and (not exists or not db.execute("SELECT 1 FROM job_policy WHERE owner=?",
                (str(job.resolve()),)).fetchone()):
            return
    with closing(sqlite3.connect(DATABASE.as_uri()+"?mode=rw",uri=True,timeout=5)) as db:
        db.row_factory=sqlite3.Row
        sys.path.insert(0,str(QUEUE.parent))
        try:
            import queue_policy
        finally:
            sys.path.pop(0)
        if not exists:
            queue_policy.schema(db)
        with db:
            db.execute("BEGIN IMMEDIATE")
            for key in release:
                row=db.execute("SELECT * FROM jobs WHERE id=?",(key,)).fetchone()
                if not row or row["state"]!="held_refine_20261228":
                    continue
                saved=load(job/"diagnostics"/identity/(str(key)+".json"))
                binding,_=audit_inputs(Path(saved["folder"]),identity)
                need(binding==saved and key==binding["id"] and not row["attempts"],"legacy audit changed")
                inputs=queue_policy.fingerprint([row["script"],binding["solver"],binding["source"]])
                db.execute("INSERT INTO job_policy VALUES(?,?,?,?,?,?,?)",
                           (key,str(job.resolve()),identity,600,1800,until,json.dumps(inputs,sort_keys=True)))
                db.execute("UPDATE jobs SET state='held_deadline' WHERE id=?",(key,))
            rows=db.execute("""SELECT p.*,j.state,j.arguments,j.cwd FROM job_policy p
                JOIN jobs j ON j.id=p.job_id WHERE owner=? AND
                (j.state='queued' OR j.state LIKE 'held%')""",(str(job.resolve()),)).fetchall()
            pending=set(release)
            for row in rows:
                key=row["job_id"]
                stale=row["candidate"]!=identity
                if stale and build and identity:
                    args=json.loads(row["arguments"])
                    source=(Path(row["cwd"])/args[0]).resolve() if args else None
                    if source and source.is_relative_to(Path(build).resolve()) and str(source) in json.loads(row["inputs"]):
                        db.execute("UPDATE job_policy SET candidate=? WHERE job_id=?",(identity,key))
                        stale=False
                if stale or expire:
                    db.execute("UPDATE jobs SET state=? WHERE id=? AND state='queued'",
                               ("held_stale" if stale else "held_deadline",key))
                    continue
                if until is not None:
                    db.execute("UPDATE job_policy SET deadline=? WHERE job_id=?",(until,key))
                if key in pending:
                    need(row["state"]=="held_deadline","only a matching deadline hold can resume")
                    need(not queue_policy.hold_reason(dict(row,deadline=until,candidate=identity),time.time()),
                         "deadline or inputs changed")
                    db.execute("UPDATE job_policy SET deadline=? WHERE job_id=?",(until,key))
                    db.execute("UPDATE jobs SET state='queued' WHERE id=? AND state='held_deadline'",(key,))
                    pending.remove(key)
                elif until and time.time()+row['estimate']>=until:
                    db.execute("UPDATE jobs SET state='held_deadline' WHERE id=? AND state='queued'",(key,))
            need(not pending,"unknown, stale, or unowned held job")


def retire(job,identity,build=None):
    manage(job,identity,build)


def wait_for_change(jobs,limit,job,identity,stopped):
    """Use the small queue records until an event, not a full mesh scan every ten seconds."""
    states={x["id"]:x["state"] for x in jobs.values() if x["state"] in ("queued","running")}
    until=min(limit,time.time()+120)
    while time.time()<until:
        time.sleep(max(0,min(5,until-time.time())))
        if stopped() or load(job/"candidate.json")["id"]!=identity or not worker_busy():
            return
        with closing(sqlite3.connect(DATABASE.as_uri()+"?mode=ro",uri=True,timeout=3)) as db:
            for key,state in states.items():
                if db.execute("SELECT state FROM jobs WHERE id=?",(key,)).fetchone()!=(state,):
                    return


def worker_busy():
    # A second sandbox can see zero Blender processes. The shared worker holds an
    # exclusive CreateFile handle inherited by Blender, even if the worker dies.
    try:
        with (DATABASE.parent/"worker.lock").open("rb"):
            return False
    except FileNotFoundError:
        return False
    except PermissionError:
        return True


def deviation(review):
    row = review["candidate"]
    return dict(referenceFailures=review["reference"]["fail"],
                violations=[dict(metric=k,value=row.get(k),limit=review.get("limits",{}).get(k))
                            for k in row["fail"]],
                peak_frame=row.get("peak_frame"),peak_vertex=row.get("peak_vertex"),
                hit_frames=row.get("hit_frames",[]))


def audit_inputs(folder, identity):
    """Attach a separate diagnostic to this candidate, never as a replacement for replay."""
    need(load(folder/"scope.json")["candidate"]==identity,"different diagnostic candidate")
    key = load(folder/"queue.json")["id"]
    with closing(sqlite3.connect(DATABASE.as_uri()+"?mode=ro",uri=True,timeout=3)) as db:
        row = db.execute("SELECT state,cwd,script,arguments FROM jobs WHERE id=?",(key,)).fetchone()
    need(row and Path(row[2])==AUDIT,"unknown cloth audit")
    args = json.loads(row[3])
    need(len(args)==4 and args[-1]=="--moving","unexpected audit arguments")
    source,solver,output = [(Path(row[1])/name).resolve() for name in args[:3]]
    need(source==folder/"input.npz" and solver.parent==folder and output==folder/"review",
         "diagnostic outside requested folder")
    return dict(id=key,folder=str(folder),source=str(source),solver=str(solver),
                inputs=[sha(source),sha(solver)]),row[0]


def standalone(c, job, identity):
    result = {}
    for path in (job/"diagnostics"/identity).glob("*.json"):
        saved = load(path)
        folder = Path(saved["folder"])
        binding,state = audit_inputs(folder,identity)
        need(binding==saved,"diagnostic inputs changed")
        tag = "diagnostic-"+str(binding["id"])
        info = dict(id=binding["id"],state=state,blender="incomplete")
        result[tag]=info
        if state=="succeeded":
            report = load(folder/"review/report.json")
            need(all(Path(report[k])==Path(binding[k]) for k in ("source","solver")),"unrelated review")
            a = report["candidate"]
            status = a["status"]
            if report["reference"]["fail"]:
                status = "invalid_reference"
            elif a["fail"] or a["hit_frames"]:
                status = "failed"
            info.update(blender=status if status in ("clear","invalid_reference","failed") else "incomplete",
                        review=digest(report),details=deviation(report))
        c.mark("H09",tag,info["blender"],info)
    return result


def asynchronous(report):
    return bool(report.get("pending") or any("gpuStatus" in b or "job" in b or "auditError" in b
                for b in report["replay"]["cloth"]["batches"]))


def folder_for(build, tag):
    need(re.fullmatch(r"Cloth[0-9]+", tag), "invalid cloth tag")
    return child(build,tag)


def signature(build):
    """Only the fields populated by game.summarize and cloth_replay.apply_review can evolve."""
    report = load(build/"report.json")
    files = {"mod/":digest(tree(build/"mod")), "fit.json":sha(build/"fit.json")}
    if (build/"pattern").is_dir():
        files["pattern/"]=digest(tree(build/"pattern"))
    if not asynchronous(report):
        for path in [build/"report.json",build/"replay.json",*build.glob("*/review/report.json")]:
            files[path.relative_to(build).as_posix()] = sha(path)
        return files
    report.pop("pending",None)
    report.pop("status")
    cloth = report["replay"]["cloth"]
    cloth.pop("status")
    for batch in cloth["batches"]:
        folder = folder_for(build,batch["tag"])
        for name in ("input.npz","candidate.npy","draw-hits.npy"):
            path = child(folder,name)
            files[path.relative_to(build).as_posix()] = sha(path)
        for key in ("status","job","auditError","blender","referenceFailures","candidateFailures",
                    "strain","baselineHits","candidateHits","pinMm","hem95Mm"):
            batch.pop(key,None)
    files["gpu"] = digest(report)
    return files


def lookup(folder, item, recovery):
    """The background launcher may not publish a job id until Blender exits."""
    args = [str(folder/"input.npz"),str(folder/"candidate.npy"),str(folder/"review"),"--moving"]
    with closing(sqlite3.connect(DATABASE.as_uri()+"?mode=ro",uri=True,timeout=3)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("SELECT id,arguments,state,attempts,substr(output,-500) AS error FROM jobs "
                          "WHERE script=? COLLATE NOCASE AND cwd=? COLLATE NOCASE "
                          "AND instr(arguments,?)>0 ORDER BY id",
                          (str(AUDIT),str(LAB), json.dumps(args[0],ensure_ascii=False))).fetchall()
    original, retries = [], []
    for row in rows:
        fields = json.loads(row["arguments"])
        if fields == args:
            original.append(row)
        elif (recovery and len(fields)==4 and fields[:2]==args[:2] and fields[3]=="--moving"
              and Path(fields[2]).parent==recovery):
            retries.append(row)
    if not original:
        return dict(state="missing",id=item.get("job"))
    need(len(original)==1 and item.get("job",original[0]["id"])==original[0]["id"],
         "ambiguous or mismatched queue job")
    row = original[0]
    if row["state"]=="failed" and retries:
        row = retries[-1]
    info = dict(row)
    info["output"] = json.loads(info.pop("arguments"))[2]
    if info["state"]!="failed":
        info.pop("error")
    return info


def track(build, report, job=None, identity=None):
    states = {}
    if not asynchronous(report):
        return states
    for b in report["replay"]["cloth"]["batches"]:
        tag = b["tag"]
        folder = folder_for(build,tag)
        recovery = job/"cloth-recovery"/identity/tag if job else None
        try:
            info = lookup(folder,b,recovery)
        except (sqlite3.Error,OSError,ValueError) as exc:
            info = dict(state="unavailable",error=str(exc))
        info["gpu"] = b.get("gpuStatus", "failed" if b["failed"] else "unverified")
        info["blender"] = "incomplete"
        states[tag] = info
    return states


def blender_active():
    sys.path.insert(0,str(QUEUE.parent))
    try:
        from blender_queue import blender_running
    finally:
        sys.path.pop(0)
    return worker_busy() or blender_running()


def start_pending(job, states):
    """Start the shared worker only for our own queue head. Never reclaim running jobs."""
    owned = {item["id"] for item in states.values() if item["state"]=="queued"}
    if not owned or blender_active():
        return False
    with closing(sqlite3.connect(DATABASE.as_uri()+"?mode=ro",uri=True,timeout=3)) as db:
        head = db.execute("SELECT min(id) FROM jobs WHERE state='queued' AND NOT EXISTS "
                          "(SELECT 1 FROM jobs WHERE state='running')").fetchone()[0]
    if head not in owned or worker_busy():
        return False
    with (job/"worker.log").open("ab") as log:
        subprocess.Popen([sys.executable,"-B","-X","utf8",str(QUEUE),"run"],cwd=LAB,
                         stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    return True


def retry(job, identity, build, tag):
    """Called only for a requested recovery. Keep partial output and the original job intact."""
    folder = folder_for(build,tag)
    current = track(build,load(build/"report.json"),job,identity)[tag]
    need(current["state"]=="failed","only a confirmed failed audit can be retried")
    need("cancelled at user request" not in (current.get("error") or "").lower(),"user cancelled audit")
    need(not (Path(current["output"])/"report.json").exists(),"review already exists, inspect it first")
    # A dead Windows worker may have left a live Blender child. Do not duplicate its work.
    need(not blender_active(),"wait for the active Blender worker before retrying")
    dest = child(job,f"cloth-recovery/{identity}/{tag}")
    dest.mkdir(parents=True,exist_ok=True)
    output = dest/str(current["id"])
    need(not output.exists(),"recovery output already exists")
    cmd = [sys.executable,"-B","-X","utf8",str(QUEUE)]
    # Queue enforces uniqueness even if two harness jobs target the same failed audit.
    key = "costume-recover-"+str(current["id"])
    result = subprocess.run([*cmd,"enqueue","--key",key,"--job",str(job.resolve()),"--candidate",identity,
                             "--script",str(AUDIT),"--args",
                             str(folder/"input.npz"),str(folder/"candidate.npy"),str(output),"--moving"],
                            cwd=LAB,check=True,capture_output=True,encoding="utf8")
    record = json.loads(result.stdout)
    start_pending(dest,{tag:record})
    return record


def resolved(report, build, states):
    """Read successful jobs locally even when the original collector stopped before publication."""
    result = deepcopy(report)
    cloth = result["replay"]["cloth"]
    for b in cloth["batches"]:
        tag = b["tag"]
        info = states[tag]
        if info["state"]!="succeeded":
            continue
        folder = folder_for(build,tag)
        path = Path(info["output"])/"report.json"
        review = load(path)
        need(Path(review["source"])==folder/"input.npz" and Path(review["solver"])==folder/"candidate.npy"
             and review["frames"]==b["frames"],"review does not belong to this trajectory")
        a = review["candidate"]
        if "blender" in b and not b.get("auditError"):
            need(a["status"]==b["blender"] and a["fail"]==b["candidateFailures"]
                 and review["reference"]["fail"]==b["referenceFailures"],"published audit disagrees")
        info["review"] = digest(review)
        info["blender"] = "invalid_reference" if review["reference"]["fail"] else a["status"]
        b.pop("auditError",None)
        b.update(blender=a["status"],candidateFailures=a["fail"],referenceFailures=review["reference"]["fail"])
        # Older generators did not expose gpuStatus. Only trust an explicit final passing result.
        gpu = b.get("gpuStatus",b["status"])
        if b["status"]=="failed" or gpu=="failed" or a["status"]=="failed":
            b["status"]="failed"
        elif gpu=="clear" and a["status"]=="clear" and not a["fail"] and not review["reference"]["fail"]:
            b["status"]="clear"
        else:
            b["status"]="incomplete"
    if (states and all(s["state"]=="succeeded" for s in states.values())
            and all(b["status"]=="clear" for b in cloth["batches"]) and not cloth["skipped"]):
        result.pop("pending",None)
        cloth["status"]="clear"
        replay = result["replay"]
        awaiting = report.get("pending")=="Blender Cloth" or any(
            b.get("auditError") for b in report["replay"]["cloth"]["batches"])
        if (result["status"]=="incomplete" and awaiting
                and not result.get("error") and not result["lab"].get("passive")
                and not result["lab"].get("inferredTrim") and result.get("restoredRig",{}).get("maxGapMm",0)<=1
                and all(x["status"]=="clear" for x in (result["fit"],replay,replay["contacts"],replay["seams"]))):
            result["status"]="clear"
    return result
