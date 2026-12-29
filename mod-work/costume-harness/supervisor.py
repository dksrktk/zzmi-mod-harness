"""Run outside the chat turn. Only control + final_check may declare success."""
import argparse
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory, mkdtemp
import time
from types import SimpleNamespace
import uuid

from common import digest, load, need, read, save, sha, tree
import controller
import direction
import harness as h
import maker
import release
import run_limits
import stop_guard
from supervisor_lock import active,lease


def changed(a,b):
    return {p for p in a.keys() | b.keys() if a.get(p)!=b.get(p)}


def stamp(job):
    return (direction.inputs(job),{p:sha(job/p) if (job/p).exists() else None for p in
            ("schedule.json","measurements.json","candidate.json","plan.json","seal.json","before.json")})


def inspect(job):
    args=SimpleNamespace(action="control",until=None,clear_deadline=False,wait=2,build=None,
                         panel_config=None,reviewer="manual",release_held=[],retry_review=None)
    output=StringIO()
    with redirect_stdout(output):
        result=controller.run(h,job,args)
    if controller.stopped():
        return "paused",[]
    status=load(job/"control.json")
    need(status["candidate"]==load(job/"candidate.json")["id"],"stale control")
    if result==0:
        issue,_=stop_guard.final_check(job,0,h.plan(job)["spec"]["scope"])
        need(not issue,issue)
        return "verified",[]
    need(status["state"]!="verified","inconsistent completion")
    if "next" in status:
        return status["state"],status["next"]
    report=load(job/"result.json")
    need(status["report"]==digest(report),"stale checks")
    return status["state"],report["next"]


def state(job):
    path=job/"supervisor.json"
    return load(path) if path.is_file() else {}


class Supervisor:
    def __init__(self,job):
        self.job=job
        self.frozen=h.plan(job)
        self.spec=self.frozen["spec"]
        need(self.spec["scope"] in h.PRODUCTION and not self.spec.get("local_only"),
             "subscription production jobs only")
        self.src=h.candidate(job,self.frozen)
        self.pause=job/"pause.json"
        self.data={}
        self.session=os.getenv("CODEX_THREAD_ID") or os.getenv("CODEX_SESSION_ID")
        self.owner=stop_guard.session_file(self.session) if self.session else None
        self.until=load(job/"schedule.json")["until"] if (job/"schedule.json").exists() else None
        self.end=run_limits.deadline(job,self.until)

    def record(self,phase,**extra):
        self.data.update(phase=phase,updated=time.time(),candidate=self.src["id"],mod=self.src["mod"],**extra)
        save(self.job/"supervisor.json",self.data)
        return phase

    def stop(self):
        if self.pause.exists() or (self.job/"superseded.json").exists() or time.time()>=self.end:
            return True
        schedule=self.job/"schedule.json"
        if (load(schedule)["until"] if schedule.exists() else None)!=self.until:
            return True
        if self.owner and self.owner.is_file():
            owner=load(self.owner)
            return owner.get("mode") in ("direct","interrupted") or (
                self.owned and (owner.get("started")!=self.owned or
                                str(self.job) not in owner.get("jobs",{}).values()))
        return bool(self.owned)

    def before_bind(self,job,files):
        need(job==self.job and not self.stop(),"paused or superseded")
        if self.manual is not None:
            need(all(files.get(k)==v for k,v in self.manual.items()),"automatic step changed a manual edit")

    def start(self,resume=False):
        with lease(self.job):
            self.data=state(self.job)
            self.data.update(pid=os.getpid(),run=uuid.uuid4().hex,worker=None)
            self.owned=None
            if self.owner:
                need(stop_guard.register(self.job,self.spec,create=True) is not False,"another revision is active")
            if self.owner and self.owner.is_file():
                owner=load(self.owner)
                if str(self.job) in owner.get("jobs",{}).values():
                    self.owned=owner.get("started")
            self.data["owner"]=self.owned
            token=controller.pause_requested.set(self.stop)
            self.manual=None
            guard=h.binding_guard.set(self.before_bind)
            try:
                if resume:
                    if self.pause.exists():
                        self.pause.unlink()
                    self.data.update(stalls=0,note="",recent=[],last=None)
                elif self.pause.exists() or self.data.get("phase")=="paused":
                    return self.record("paused",detail="explicit resume required")
                self.record("starting")
                return self.loop(resume)
            except Exception as exc:
                self.record("paused" if self.stop() else "error",worker=None,detail=str(exc))
                raise
            finally:
                h.binding_guard.reset(guard)
                controller.pause_requested.reset(token)

    def loop(self,resume):
        job=self.job
        while True:
            if self.stop():
                return self.record("deadline" if time.time()>=self.end else "paused",worker=None)
            with release.lock(job/"running.lock"):
                current=h.candidate(job,self.frozen)
                files=tree(current["mod"])
                if resume:
                    prior=self.data.get("checkpoint",self.src["files"])
                    pins=set(self.data.get("pins",[])) | changed(prior,files)
                    self.data["pins"]=sorted(pins)
                    if files!=current["files"] or current["tools"]!=h.tools():
                        need(not current.get("diagnostic"),"bind the editable refine copy first")
                        h.bind(job,current["mod"],mesh=current["mesh"])
                        current=h.candidate(job,self.frozen)
                        h.inspection.measure(job,self.frozen,current)
                    self.src=current
                    resume=False
                if current!=self.src or current["files"]!=files:
                    return self.record("paused",detail="external edit or rebind")
                need(current["tools"]==h.tools(),"tools changed, resume to remeasure")
                self.manual={k:files.get(k) for k in self.data.get("pins",[])}
            self.record("checking",checkpoint=files,detail="")
            prior=direction.inputs(job)
            config=self.spec.get("sculpt")
            if config and not self.src.get("diagnostic") and not self.src.get("build"):
                import sculpt
                phase=sculpt.step(self,config,stamp(job),stamp)
                if phase=="recheck":
                    continue
                if phase!="sculpt_match" or config.get("only"):
                    return self.record(phase,detail="see sculpt.json")
            if self.spec.get("viewer"):
                import recapture
                self.record("capturing")
                snapshot=stamp(job)
                if recapture.refresh(job,self.frozen,self.src,
                                     lambda:self.stop() or stamp(job)!=snapshot):
                    continue
                self.record("checking")
            action,steps=inspect(job)
            if self.stop():
                continue
            if prior!=direction.inputs(job):
                return self.record("paused",detail="direction changed")
            self.src=h.candidate(job,self.frozen)
            if tree(self.src["mod"])!=self.src["files"]:
                return self.record("paused",detail="changed during checks")
            self.record("checked",action=action,next=steps,checkpoint=self.src["files"])
            if action=="refine" and config and self.src.get("diagnostic"):
                with release.lock(job/"running.lock"):
                    need(h.candidate(job,self.frozen)==self.src and prior==direction.inputs(job)
                         and not self.stop(),"diagnosis or direction changed")
                    h.bind(job,job/"work",mesh=self.src["mesh"])
                    self.src=h.candidate(job,self.frozen)
                    h.inspection.measure(job,self.frozen,self.src)
                continue
            if action=="recapture" and self.spec.get("viewer"):
                snapshot=stamp(job)
                self.record("capturing")
                if recapture.refresh(job,self.frozen,self.src,
                                     lambda:self.stop() or stamp(job)!=snapshot,extra=True):
                    continue
            if action=="waiting_queue":
                time.sleep(1)
                continue
            if action not in ("refine","repair","repair_review","repair_cloth","revise"):
                return self.record(action)
            if run_limits.exhausted(job):
                return self.record("budget")
            if self.data.get("stalls",0)>=3:
                return self.record("stalled")
            expected=stamp(job)
            if prior!=expected[0] or h.candidate(job,self.frozen)!=self.src:
                return self.record("paused",detail="candidate or feedback changed")
            if self.attempt(steps,expected)=="paused":
                return self.record("deadline" if time.time()>=self.end else "paused",worker=None)

    def attempt(self,steps,expected):
        job=self.job
        src=self.src
        base=Path(src["mod"]) if not src.get("diagnostic") else job/"work"
        files=tree(base)
        feedback=job/"direction-feedback.txt"
        number=self.data.get("attempts",0)+1
        protected=sorted(set(self.spec.get("protect",[])) | set(self.data.get("pins",[])))
        task=dict(goal=self.spec["goal"],outfit=self.spec["outfit"],parts=self.spec["parts"],
                  toggles=self.spec["toggles"],next=steps,attempt=number,files=files,protected=protected,
                  feedback=read(feedback) if feedback.exists() else "",last=self.data.get("last"),
                  handoff=self.data.get("note",""))
        def cancelled():
            return self.stop() or stamp(job)!=expected
        def started(proc):
            self.record("making",worker=proc.pid,attempts=number)
        recent=self.data.get("recent",[])
        with TemporaryDirectory(prefix="costume-maker-") as tmp:
            root=Path(tmp)
            maker.stage(root,base,job,self.frozen,src,task)
            if (cancelled() or tree(root/"mod")!=files or
                    (not src.get("diagnostic") and files!=src["files"])):
                return "paused"
            with run_limits.reserve(job,"maker",min(600,self.end-time.time())) as timeout:
                result,note=maker.run(root,task,timeout,cancelled,started)
            self.record("checking_edits",worker=None)
            if cancelled() or result=="paused" or tree(base)!=files:
                return "paused"
            output=tree(root/"mod")
            delta=changed(files,output)
            if result=="returned":
                if not delta:
                    result="unchanged"
                elif digest(output) in recent:
                    result="repeated"
                else:
                    need(files.keys()==output.keys() and not delta.intersection(protected),"protected paths")
                    folder=Path(mkdtemp(dir=job,prefix="revision-"))
                    shutil.copytree(root/"mod",folder,dirs_exist_ok=True)
                    with release.lock(job/"running.lock"):
                        need(tree(folder)==output,"copy mismatch")
                        if (h.candidate(job,self.frozen)!=src or tree(base)!=files or
                                (src.get("diagnostic") and tree(src["mod"])!=src["files"]) or cancelled()):
                            return "paused"
                        if h.tools()!=src["tools"]:
                            self.record("pausing",detail="tools changed during production, resume to remeasure")
                            return "paused"
                        h.bind(job,folder,mesh=src["mesh"])
                        self.src=h.candidate(job,self.frozen)
                        h.inspection.measure(job,self.frozen,self.src)
                    result="bound"
                    recent=(recent+[digest(files),digest(output)])[-16:]
        stalls=0 if result=="bound" else self.data.get("stalls",0)+1
        history=self.data.get("history",[])
        history.append(dict(attempt=number,source=src["id"],result=result,candidate=self.src["id"],
                            files=sorted(delta) if result=="bound" else [],note=note[:300]))
        self.record("rechecking",note=note,last=result,stalls=stalls,recent=recent,
                    checkpoint=self.src["files"],history=history[-64:])
        if stalls:
            time.sleep(stalls)
        return result


def cli(argv):
    p=argparse.ArgumentParser()
    p.add_argument("action",choices=("start","run","pause","resume","status"))
    p.add_argument("job",type=Path)
    p.add_argument("--foreground",action="store_true")
    args=p.parse_args(argv)
    job=args.job.resolve()
    h.plan(job)
    action=args.action
    if action=="pause":
        save(job/"pause.json",dict(at=time.time()))
        limit=time.monotonic()+15
        while active(job) and time.monotonic()<limit:
            time.sleep(.2)
    elif action!="status":
        need(not active(job),"already active")
        if args.foreground or action=="run":
            phase=Supervisor(job).start(action=="resume")
            print(phase)
            return 0 if phase=="verified" else 2
        opts=(dict(creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
              if os.name=="nt" else dict(start_new_session=True))
        cmd=[sys.executable,"-B","-X","utf8",str(Path(__file__).resolve()),action,str(job),"--foreground"]
        with (job/"supervisor.log").open("ab") as log:
            proc=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=log,stderr=log,**opts)
        limit=time.monotonic()+15
        while time.monotonic()<limit and proc.poll() is None:
            if state(job).get("pid")==proc.pid and active(job):
                break
            time.sleep(.15)
        need(state(job).get("pid")==proc.pid and proc.poll() in (None,0,2),
             "start failed, see supervisor.log")
    info=state(job)
    running=active(job)
    print(json.dumps(dict(running=running,pauseRequested=(job/"pause.json").exists(),
                          **{k:v for k,v in info.items() if k not in ("checkpoint","recent","history")}),
                     ensure_ascii=False))
    return 2 if action=="pause" and running else 0


if __name__=="__main__":
    sys.exit(cli(sys.argv[1:]))
