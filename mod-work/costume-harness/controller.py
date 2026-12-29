"""One candidate at a time. Never execute commands taken from measurements or chat."""
from contextlib import redirect_stdout
from datetime import datetime
from io import StringIO
import json
import sys
import os
import shutil
from tempfile import mkdtemp
from pathlib import Path
import time

from common import STAGES, child, digest, load, need, save, tree
import cloth_jobs
import release
import stop_guard
import footwear
import subscription_review
import direction
from contextvars import ContextVar

pause_requested=ContextVar("pause_requested",default=None)


def decide(report):
    if report["allowed"]:
        return "finish"
    if report.get("next") and report["next"][0]["action"]=="held":
        return "held"
    if report.get("diagnostic"):
        return report["next"][0]["action"]
    if report.get("direction") and report["next"][0]["action"] in ("revise","recapture"):
        return report["next"][0]["action"]
    blocked=set(report["blockers"])
    if blocked.intersection((*STAGES[:7],"H11","H13")):
        return "repair"
    if report["summary"]["H14"]=="failed":
        return "repair_review"
    jobs=list(report["clothJobs"].values())
    if any(j["blender"] in ("invalid_reference","failed") or j["state"] in
           ("failed","missing","unavailable","held_changed","held_stale") for j in jobs):
        return "repair_cloth"
    if any(j["state"].startswith("held") for j in jobs):
        return "held"
    if any(j["state"] in ("queued","running") for j in jobs):
        return "waiting_queue"
    first=any(step["action"] in ("generate","replay_existing") for step in report["next"])
    if not first and blocked.intersection(("H08","H09","H10","H12")):
        return "panel" if "H12" in blocked else "repair"
    if any(step["action"]=="review" for step in report["next"]):
        return "await_review"
    if any(step["action"]=="replay_existing" for step in report["next"]):
        return "replay_existing"
    if any(step["action"]=="generate" for step in report["next"]):
        return "generate"
    return "repair"


def stopped():
    pause=pause_requested.get()
    if pause and pause():
        return True
    session=os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SESSION_ID")
    path=stop_guard.session_file(session) if session else None
    return path and path.exists() and load(path).get("mode") in ("direct","interrupted")


def integrate_panel(h,job,src,spec,config):
    folder=Path(mkdtemp(dir=job,prefix="panel-"))
    mod=Path(src["mod"])
    need(tree(mod)==src["files"],"candidate changed before panel integration")
    h.panel_build(config.resolve(),child(mod,spec["ini"]),folder/"ui")
    need(tree(mod)==src["files"],"candidate changed during panel integration")
    shutil.copytree(mod,folder/"mod")
    shutil.copytree(folder/"ui"/"patch",folder/"mod",dirs_exist_ok=True)
    return h.bind(job,folder/"mod",src["build"],folder/"ui",src["mesh"])


def prepare_shoes(h,job,frozen,src,adapter,until):
    """Fit the first editable export before measurements, review or physics."""
    import shoe_fit
    spec=frozen["spec"]
    parts=footwear.production_parts(spec,src)
    receipt=job/"shoe-fits"/(src["id"]+".json")
    if not parts:
        return src
    if receipt.exists():
        need(footwear.fitted(job,src,parts),"changed fitting evidence, inspect before rebinding")
        return src
    rules=spec.get("footwear",{})
    if not parts<=rules.keys():
        return src  # H07 reports the missing independent references.
    if adapter:
        need(adapter["part"] in parts and adapter["candidate"]==src["id"],
             "wrong fitting adapter or candidate")
        need(all(adapter.get(k)==v for k,v in rules[adapter["part"]].items()),"changed footwear criteria")
    need(src["tools"]==h.tools() and tree(src["mod"])==src["files"],"rebind changed candidate first")
    folder=Path(mkdtemp(dir=job,prefix="shoe-"))
    reports={}
    current=src
    for i,part in enumerate(sorted(parts)):
        if stopped() or (until and time.time()>=until):
            return src
        settings=adapter if adapter and part==adapter["part"] else rules[part]
        rule=dict(settings,part=part,candidate=current["id"])
        result=shoe_fit.fit(current,rule,folder/str(i))
        reports[part]=result["evidence"]
        mesh=load(result["mesh"])
        current=dict(mod=result["work"],mesh=mesh,files=load(result["evidence"])["files"],
                     reference=h.mesh_checks.fingerprint(mesh,result["work"]))
        current["id"]=digest(current)
    if stopped() or (until and time.time()>=until):
        return src
    need(h.candidate(job,frozen)==src and tree(src["mod"])==src["files"] and
         not (job/"superseded.json").exists() and src["tools"]==h.tools(),
         "candidate changed during shoe fitting")
    need(tree(current["mod"])==current["files"],"fitted files changed")
    identity=src["id"]
    if current["files"]!=src["files"]:
        identity=h.bind(job,current["mod"],ui=src.get("ui"),mesh=current["mesh"])
    save(job/"shoe-fits"/(identity+".json"),dict(source=src["id"],candidate=identity,reports=reports,
         hashes={k:h.sha(v) for k,v in reports.items()}))
    fitted=h.candidate(job,frozen)
    h.inspection.measure(job,frozen,fitted)
    return fitted


def run(h,job,args):
    need(args.wait is None or args.wait>=0,"negative wait time")
    frozen=h.plan(job)
    spec=frozen["spec"]
    directed=direction.enabled(spec)
    if not directed and spec["scope"] not in h.PRODUCTION:
        return h.advance(job,args.wait or 0)
    schedule=job/"schedule.json"
    need(not (args.until and args.clear_deadline),"choose a deadline or clear the old one")
    until=load(schedule)["until"] if schedule.is_file() else None
    if args.until or args.clear_deadline:
        until=datetime.fromisoformat(args.until).timestamp() if args.until else None
        save(schedule,dict(until=until))
    if args.wait is None and args.action=="control":
        limit=until or time.time()+120
    else:
        limit=time.time()+(args.wait or 0)
    if directed:
        import run_limits
        until=run_limits.deadline(job,until)
    if until is not None:
        limit=min(until,limit)
    attempts=0
    shoe=load(args.shoe_config) if getattr(args,"shoe_config",None) else None
    started=False
    identity=None
    attempted=set()
    while True:
        if directed and not stopped() and (not until or time.time()<until):
            with release.lock(job/"running.lock"):
                candidate=h.candidate(job,frozen)
                need(identity is None or candidate["id"]==identity,"new candidate, restart control")
                identity=candidate["id"]
                ready=h.evaluate(job)
            if not ready.get("direction") and identity not in attempted and ready["files"]==candidate["files"]:
                attempted.add(identity)
                try:
                    data=load(job/"measurements.json") if (job/"measurements.json").exists() else {}
                    need(not data or digest(data)==ready["measurements"],"updated measurements, run control again")
                    direction.assess(job,frozen,candidate,data,direction.failures(ready["checks"]),True,
                                     getattr(args,"retry_direction",False),until,stopped)
                except (ValueError,KeyError,TypeError,IndexError,OSError) as error:
                    print("direction:",error,file=sys.stderr)
        if directed and (stopped() or (spec["scope"] not in h.PRODUCTION and until and time.time()>=until)):
            print(json.dumps(dict(allowed=False,state="user_control" if stopped() else "deadline")))
            return 2
        if spec["scope"] not in h.PRODUCTION:
            return h.advance(job,args.wait or 0,expected=identity)
        with release.lock(job/"running.lock"):
            src=h.candidate(job,frozen)
            need(identity is None or src["id"]==identity,"new candidate, restart control")
            identity=src["id"]
            expired=until is not None and time.time()>=until
            if stopped():
                print(json.dumps(dict(allowed=False,state="user_control",candidate=identity)))
                return 2
            if not expired and footwear.production_parts(spec,src):
                try:
                    src=prepare_shoes(h,job,frozen,src,shoe,until)
                except (ValueError,KeyError,TypeError,IndexError,OSError) as error:
                    info=dict(candidate=identity,allowed=False,state="repair",stage="H07",
                              detail=str(error),next=[dict(action="repair",stage="H07",task="신발 드로우·발 기준·부착점 확인 후 재피팅")])
                    save(job/"control.json",info)
                    print(json.dumps(info,ensure_ascii=False))
                    return 2
                identity=src["id"]
                shoe=None
                if stopped() or (until and time.time()>=until):
                    print(json.dumps(dict(candidate=identity,allowed=False,state="user_control" if stopped() else "deadline")))
                    return 2
            cloth_jobs.manage(job,identity,until=until,release=args.release_held,expire=expired)
            args.release_held=[]
            report=h.evaluate(job)
            state=decide(report)
            def record(state,**details):
                save(job/"control.json",dict(state=state,candidate=report["candidate"],until=until,
                     packet=report["packet"],report=digest(report),updated=time.time(),**details))
            def done(state,**details):
                record(state,**details)
                print(json.dumps(dict(candidate=report["candidate"],allowed=False,state=state,
                      summary=report["summary"],next=report["next"],clothJobs=report["clothJobs"],
                      packet=report["packet"],**details),ensure_ascii=False))
                return 2
            if expired or (until and time.time()>=until):
                return done("deadline")
            if stopped():
                return done("user_control")
            if state in ("revise","recapture","held"):
                return done(state,direction=report.get("direction"))
            if (src.get("build") and not src.get("ui") and args.panel_config
                    and "H12" in report["blockers"] and not report.get("diagnostic")
                    and src["files"]==report["files"] and src["tools"]==h.tools()):
                identity=integrate_panel(h,job,src,spec,args.panel_config)
                h.inspection.measure(job,frozen,h.candidate(job,frozen))
                continue
            if state in ("repair","repair_review","refine","diagnose_baseline","repair_cloth","held"):
                return done(state)
            if (state=="waiting_queue" and not src["build"] and report["packet"] and "H14" in report["blockers"]
                    and args.reviewer!="manual" and not attempts):
                state="await_review"
            if state=="await_review":
                ticket=job/"requests"/(report["packet"]+".json")
                if args.retry_review and ticket.exists():
                    prior=load(ticket)
                    need(args.retry_review==report["packet"] and args.reviewer!="manual"
                         and (prior["state"]=="review_error" or (prior["state"]=="reviewing"
                              and prior["expires"]<=time.time())),"review retry not authorized or still running")
                    ticket.rename(ticket.with_suffix("."+str(time.time_ns())+".json"))
                    args.retry_review=None
                if ticket.exists():
                    info=load(ticket)
                    state=info["state"]
                    if state!="reviewing" or info.get("expires",0)<=time.time():
                        state="review_error"
                    return done(state,request=str(ticket),detail=info.get("detail",""))
                if args.reviewer=="manual" or (args.reviewer=="once" and attempts):
                    return done("await_review",request=str(job/"blind.json"))
                record("reviewing")
                review_id=report["packet"]
            else:
                review_id=None
        if review_id:
            # Network waits must not lock an outfit against the user's edits.
            attempts+=1
            timeout=min(300,until-time.time()-20) if until else 300
            if timeout<1:
                return done("await_review",request=str(job/"blind.json"))
            subscription_review.dispatch(job,report,spec["maker"],timeout)
            continue
        if state=="waiting_queue":
            if time.time()>=limit:
                return done(state)
            if not started and not cloth_jobs.worker_busy():
                started=cloth_jobs.start_pending(job,report["clothJobs"])
            record(state)
            cloth_jobs.wait_for_change(report["clothJobs"],limit,job,identity,stopped)
            continue
        if stopped() or (until and time.time()>=until):
            continue
        output=StringIO()
        old=os.environ.get("COSTUME_UNTIL")
        try:
            if until:
                os.environ["COSTUME_UNTIL"]=datetime.fromtimestamp(until).astimezone().isoformat()
            with redirect_stdout(output):
                result=h.advance(job,0,args.build,expected=identity)
        finally:
            if old is None:
                os.environ.pop("COSTUME_UNTIL",None)
            else:
                os.environ["COSTUME_UNTIL"]=old
        report=load(job/"result.json")
        if result==0:
            record("verified")
            print(output.getvalue().strip())
            return 0
        if report["candidate"]!=identity:
            identity=report["candidate"]
            continue
        record(decide(report))
        print(output.getvalue().strip())
        return result
