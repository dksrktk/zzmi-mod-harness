"""Per-invocation permissions for the managed harness. Never change Codex approvals."""
import argparse
from collections import Counter
from contextlib import contextmanager, ExitStack
from contextvars import ContextVar
import json
import os
from pathlib import Path
import re
import threading
import subprocess
import sys
import time
import uuid

from common import digest, load, save, need, sha, tree
import controller
import direction
import maker
import release
import run_limits
import subscription_review as review
from supervisor_lock import active

SCOPES = {
    "references": "reference photos/video samples, garment observations, fabric swatches, public product research",
    "comparison": "H13 reference and candidate views, measurements, comparison criteria, feedback",
    "production": "comparison inputs, isolated mod copy and editing instructions",
    "independent": "H14 blind criteria and numbered comparison images for one packet",
}
ACTIONS = dict(survey="references",surface="references",analyze="references",design="references",
               direct="comparison",supervise="production",h14="independent")
TARGET="OpenAI ChatGPT subscription via Codex CLI"
launch_lock=threading.Lock()
LOCAL=re.compile(r"""(?ix)
    (?:\b[a-z]:[\\/]|file:[\\/]+|\\{2,}[^\\/\s"]+[\\/]|(?<![\w:/])/(?:users|home|mnt|tmp|var|private|root|volumes)/|
       https?://(?:localhost|127\.\d+\.\d+\.\d+|\[::1\])\b)
    [^"\r\n]*""")
SENSITIVE=re.compile(r"(?i)(?:\bsk-[\w-]{16,}|(?:authorization|api[_-]?key|access_token)\s*[:=]\s*\S+)")


def clean(text):
    # Keep string delimiters and required packet identifiers intact.
    text=LOCAL.sub("[local]",text)
    need(not LOCAL.search(text) and not SENSITIVE.search(text),"unsafe subscription payload")
    return text


def snapshot(job):
    candidate=job/"candidate.json"
    return load(candidate)["id"] if candidate.exists() else None


def events(job):
    return [load(f) for f in (job/"execution"/"calls").glob("*.json")]


def holds(job):
    return {f.stem:load(f) for f in (job/"execution"/"holds").glob("*.json")}


def defer(job,scope,reason):
    need(scope in SCOPES and reason.strip(),"specify blocked operation and reason")
    save(job/"execution"/"holds"/(scope+".json"),dict(state="approval_blocked",scope=scope,
         candidate=snapshot(job),reason=clean(reason)[:400],at=time.time()))


def counts(job):
    rows=events(job)
    return dict(started=dict(Counter(e["role"] for e in rows if e.get("started"))),
                received=dict(Counter(e["role"] for e in rows if e.get("received"))),
                unconfirmed=sum(e["state"]=="launching" for e in rows))


def stage(src):
    return "final" if src.get("build") else "first"


def current_view(job,expected):
    src=load(job/"candidate.json")
    need(not (job/"superseded.json").exists() and expected==src["id"] and
         tree(src["mod"])==src["files"] and snapshot(job)==expected,"stale viewer target")
    return dict(candidate=expected,mod=src["mod"],files=digest(src["files"]))


def ready(report):
    if not report.get("packet") or report.get("summary",{}).get("H13")!="clear":
        return False
    state=controller.decide(report)
    return state=="await_review" or (state=="waiting_queue" and "H14" in report["blockers"])


def status(job):
    candidate=snapshot(job)
    src=load(job/"candidate.json") if candidate else {}
    result=load(job/"result.json") if (job/"result.json").exists() else {}
    current=bool(candidate and candidate==result.get("candidate"))
    key=result.get("packet") if current else None
    ticket=job/"requests"/(key+".json") if key and re.fullmatch("[0-9a-f]{64}",key) else None
    ticket_state=load(ticket).get("state") if ticket and ticket.exists() else None
    pending=holds(job)
    return dict(candidate=candidate,recipient=TARGET,scopes=SCOPES,blocked=pending,
                calls=counts(job),budgetReservations=run_limits.read(job).get("roles",{}),
                H14=dict(stage=stage(src),packet=key,readyForPreflight=current and ready(result)
                         and not ticket_state and "independent" not in pending,ticket=ticket_state),
                local=["status","measure","control --wait 0","survey --local-fabric"])


@contextmanager
def diagnostic_turn(job):
    """One explicit H13 check on an independent copy during a direct request.
    A new prompt, pause, interrupt or existing production registration takes priority.
    """
    import stop_guard
    session=os.getenv("CODEX_THREAD_ID") or os.getenv("CODEX_SESSION_ID")
    need(session and controller.pause_requested.get() is None,"requires an interactive diagnostic turn")
    path=stop_guard.session_file(session)
    state=load(path)
    need(state.get("mode")=="direct" and state.get("turn") and
         all(Path(p).resolve()!=job for p in state.get("jobs",{}).values()),"not an independent direct request")
    need((job/"storage-owner.txt").is_file() and not active(job) and
         not any((job/p).exists() for p in ("supervisor.json","pause.json","superseded.json")),
         "diagnostic requires a separate, inactive job")
    def changed():
        return (not path.exists() or load(path)!=state or active(job) or
                any((job/p).exists() for p in ("pause.json","superseded.json","supervisor.json")))
    original=controller.stopped
    controller.stopped=changed
    try:
        yield
    finally:
        controller.stopped=original


def direct(h,job,retry):
    frozen=h.plan(job)
    need(direction.enabled(frozen["spec"]) and not active(job) and not controller.stopped()
         and not (job/"pause.json").exists() and not (job/"superseded.json").exists(),
         "direction disabled, paused, superseded or supervisor active")
    with release.lock(job/"running.lock"):
        src=h.candidate(job,frozen)
        report=h.evaluate(job)
        need(src["files"]==report["files"] and src["tools"]==h.tools(),"stale comparison")
        if report.get("direction"):
            return report
        data=load(job/"measurements.json") if (job/"measurements.json").exists() else {}
        need(not data or digest(data)==report["measurements"],"changed measurements")
    schedule=job/"schedule.json"
    until=load(schedule)["until"] if schedule.exists() else None
    direction.assess(job,frozen,src,data,direction.failures(report["checks"]),True,retry,
                     run_limits.deadline(job,until),controller.stopped)
    with release.lock(job/"running.lock"):
        need(h.candidate(job,frozen)==src,"candidate changed during comparison")
        return h.evaluate(job)


def independent(h,job,key,phase,limit,retry=False):
    """One exact packet, with a cumulative user-authorized ceiling across both stages."""
    need(re.fullmatch("[0-9a-f]{64}",key) and limit>0,"packet and explicit H14 limit required")
    need(not active(job) and not controller.stopped() and not (job/"pause.json").exists(),"paused or busy")
    with release.lock(job/"execution"/"independent.lock"):
        with release.lock(job/"running.lock"):
            frozen=h.plan(job)
            src=h.candidate(job,frozen)
            need(not (job/"superseded.json").exists() and src["tools"]==h.tools()
                 and stage(src)==phase and src["files"]==tree(src["mod"]),"changed candidate or review stage")
            report=h.evaluate(job)
            need(report["candidate"]==src["id"] and ready(report) and report["packet"]==key,
                 "run local control first, no current eligible H14 packet")
            need(not src.get("build") or controller.decide(report)=="await_review","final checks pending")
            packet=load(job/"blind.json")
            need(digest(packet)==key,"stale blind packet")
            prompt,pics=review.request(packet)
            clean(prompt)
            prior=[e for e in events(job) if e["role"]=="H14" and (e.get("started") or e["state"]=="launching")]
            need(len(prior)<limit,"H14 cumulative authorization exhausted")
            ticket=job/"requests"/(key+".json")
            need(not (job/("review-"+key+".json")).exists(),"already reviewed")
            if ticket.exists():
                previous=load(ticket)
                expired=previous["state"]=="reviewing" and previous.get("expires",float("inf"))<time.time()
                need(retry and (previous["state"]=="review_error" or expired),"already requested or in flight")
                ticket.rename(ticket.with_suffix(f".{time.time_ns()}.json"))
            else:
                need(not retry and not any(e.get("packet")==key for e in prior),"duplicate or missing retry ticket")
        return review.dispatch(job,report,frozen["spec"]["maker"],300)


class Transport:
    """Only the two subscription modules use this adapter. Login probes are local."""
    def __init__(self,scope,packet=None):
        self.scope=scope
        self.packet=packet
        self.call=ContextVar("subscription_call",default=None)
        self.reserve=run_limits.reserve

    def __getattr__(self,name):
        return getattr(subprocess,name)

    @contextmanager
    def budget(self,job,role,timeout,**kw):
        allowed=(self.scope=="independent" if role=="H14" else
                 self.scope=="production" if role in ("maker","sculpt","comparison") else
                 self.scope in ("comparison","production") if role in ("critic","director") else
                 self.scope in ("references","comparison","production"))
        category=("independent" if role=="H14" else "production" if role in ("maker","sculpt","comparison")
                  else "comparison" if role in ("critic","director","wear-anatomy","wear-recheck")
                  else "references")
        need(allowed and {self.scope,category}.isdisjoint(holds(job)),"subscription permission missing or blocked")
        usage=run_limits.read(job)
        timeout=min(timeout,run_limits.remaining(job,usage))
        schedule=job/"schedule.json"
        until=load(schedule).get("until") if schedule.exists() else None
        if until:
            timeout=min(timeout,until-time.time())
        need(timeout>=1 and not run_limits.exhausted(job),"subscription budget or deadline reached")
        with ExitStack() as stack:
            token=self.call.set((job,role,timeout,kw,stack,category))
            try:
                yield int(timeout)
            finally:
                self.call.reset(token)

    def launch(self,cmd,kwargs):
        need(self.call.get() is not None,"subscription outside authorized operation")
        job,role,timeout,opts,stack,category=self.call.get()
        root=Path(kwargs["cwd"])
        text=kwargs.get("input")
        if text is None:
            if role=="maker":
                text=(root/"task.json").read_text("utf8")
            else:
                text=self.prompt.get()
        need(clean(text)==text,"unfiltered outgoing prompt")
        images=[sha(root/cmd[i+1]) for i,arg in enumerate(cmd) if arg=="--image"]
        signature=digest([role,text,images,sha(root/"schema.json")])
        row=dict(role=role,scope=self.scope,recipient=TARGET,candidate=snapshot(job),packet=self.packet,
                 signature=signature,images=images,state="launching",at=time.time())
        path=job/"execution"/"calls"/(uuid.uuid4().hex+".json")
        with launch_lock,release.lock(job/"execution"/"launch.lock"):
            need({self.scope,category}.isdisjoint(holds(job)),"operation suspended")
            same=[e for e in events(job) if e["signature"]==signature]
            need(not any(e["state"] in ("launching","started") for e in same),"unconfirmed previous launch")
            need(len([e for e in same if e.get("started")])<3,"three identical subscription attempts, change inputs")
            allowed=stack.enter_context(self.reserve(job,role,timeout,**opts))
            save(path,row)
        def finish(state,**extra):
            row.update(state=state,**extra)
            save(path,row)
        def complete():
            if row["state"]=="started":
                # The CLI can create an empty output even when startup fails.
                # Only outbound() confirms a parsed review. Maker has a separate handoff.
                received=False
                if role=="maker":
                    try:
                        received=isinstance(load(root/"handoff.json"),dict)
                    except (ValueError,OSError):
                        pass
                finish("received" if received else "no_response",received=received)
        stack.callback(self.finish.reset,self.finish.set(finish))
        stack.callback(complete)
        return finish,allowed

    prompt=ContextVar("review_prompt",default="")
    finish=ContextVar("review_finish",default=None)

    def run(self,cmd,**kwargs):
        if cmd[1]!="exec":
            return subprocess.run(cmd,**kwargs)
        finish,allowed=self.launch(cmd,kwargs)
        kwargs["timeout"]=allowed
        try:
            result=subprocess.run(cmd,**kwargs)
        except subprocess.TimeoutExpired:
            finish("timeout",started=True)
            raise
        except OSError:
            finish("not_started")
            raise
        finish("started",started=True,exitCode=result.returncode)
        return result

    def Popen(self,cmd,**kwargs):
        finish,allowed=self.launch(cmd,kwargs)
        try:
            proc=subprocess.Popen(cmd,**kwargs)
        except OSError:
            finish("not_started")
            raise
        finish("started",started=True)
        return proc


@contextmanager
def guarded(scope,packet=None):
    """Install only in this CLI process, including any role-specific worker threads."""
    transport=Transport(scope,packet)
    ask=review.ask
    stage_files=maker.stage
    assess=direction.assess
    run=controller.run
    def outbound(prompt,pictures,schema,timeout,**kwargs):
        prompt=clean(prompt)
        need(clean(json.dumps(schema))==json.dumps(schema),"local path in response schema")
        token=transport.prompt.set(prompt)
        try:
            answer=ask(prompt,pictures,schema,timeout,**kwargs)
            if transport.finish.get():
                transport.finish.get()("received",started=True,received=True)
            return answer
        finally:
            transport.prompt.reset(token)

    def stage_maker(root,source,job,frozen,src,task):
        stage_files(root,source,job,frozen,src,task)
        # Only the disposable staging tree may be changed.
        task.update(json.loads(clean(json.dumps(task,ensure_ascii=False))))
        for path in root.glob("*.json"):
            save(path,json.loads(clean(json.dumps(load(path),ensure_ascii=False))))

    def assess_if_allowed(job,frozen,src,data,failures,execute=False,*args,**kwargs):
        if execute and scope not in ("comparison","production"):
            raise ValueError("local evaluation only, use direct for H13")
        return assess(job,frozen,src,data,failures,execute,*args,**kwargs)

    def local_review(h,job,args):
        need(args.reviewer=="manual" and not args.retry_review,"H14 uses the separate h14 command")
        return run(h,job,args)

    changes=[(review,"subprocess",transport),(maker,"subprocess",transport),
             (run_limits,"reserve",transport.budget),(review,"ask",outbound),
             (maker,"stage",stage_maker),(direction,"assess",assess_if_allowed),(controller,"run",local_review)]
    with ExitStack() as stack:
        for module,name,value in changes:
            stack.callback(setattr,module,name,getattr(module,name))
            setattr(module,name,value)
        yield


def invoke(h,job,mode):
    p=argparse.ArgumentParser(prog=mode,allow_abbrev=False)
    if mode=="permissions":
        print(json.dumps(status(job),ensure_ascii=False))
        return 0
    if mode=="view-target":
        p.add_argument("candidate")
        print(json.dumps(current_view(job,p.parse_args(sys.argv[3:]).candidate),ensure_ascii=False))
        return 0
    if mode=="defer":
        p.add_argument("scope",choices=SCOPES)
        p.add_argument("reason")
        args=p.parse_args(sys.argv[3:])
        need((job/"plan.json").is_file() or (job/"execution").is_dir(),"unknown job")
        defer(job,args.scope,args.reason)
        result=status(job)
        if (result["candidate"] and not active(job) and not controller.stopped()
                and not any((job/name).exists() for name in ("pause.json","superseded.json","running.lock"))):
            with guarded(None),release.lock(job/"running.lock"):
                src=h.candidate(job,h.plan(job))
                if src["tools"]==h.tools() and src["files"]==tree(src["mod"]):
                    report=h.evaluate(job)
                    result=status(job)
                    result["localChecks"]=report["summary"]
        print(json.dumps(result,ensure_ascii=False))
        return 2
    p.add_argument("--send",choices=SCOPES)
    p.add_argument("--resolved",metavar="NEW_AUTHORIZATION_OR_CHANGED_SCOPE")
    args,rest=p.parse_known_args(sys.argv[3:])
    scope=ACTIONS.get(mode)
    if mode in ("plan","refine") and rest and not rest[0].startswith("-"):
        if load(Path(rest[0])).get("source","").startswith("https://"):
            scope="references"
    if mode in ("survey","surface") and "--local-fabric" in rest:
        scope=None
    if mode=="supervise" and sys.argv[2] in ("status","pause"):
        scope=None
    if mode in ("control","advance") and any(a.startswith(("--reviewer","--retry-review")) for a in rest):
        raise ValueError("local control cannot request H14, use permissions then h14")
    need(args.send==scope,"expected --send "+str(scope) if scope else "local operation, do not use --send")
    if scope:
        print(json.dumps(dict(scope=scope,recipient=TARGET,materials=SCOPES[scope]),ensure_ascii=False),file=sys.stderr)
        pending=holds(job)
        if args.resolved:
            need(scope in pending and args.resolved.strip(),"no matching hold or missing resolution")
            save(job/"execution"/"resolutions"/(uuid.uuid4().hex+".json"),
                 dict(prior=pending[scope],resolution=clean(args.resolved),at=time.time()))
            (job/"execution"/"holds"/(scope+".json")).unlink()
        else:
            need(scope not in pending,"approval_blocked: see permissions before retry")
        if scope=="production":
            need("comparison" not in holds(job),"H13 is blocked, local checks remain available")
    if mode=="h14":
        opts=argparse.ArgumentParser(prog="h14",allow_abbrev=False)
        opts.add_argument("--packet",required=True)
        opts.add_argument("--stage",choices=("first","final"),required=True)
        opts.add_argument("--limit",required=True,type=int)
        opts.add_argument("--retry",action="store_true")
        arg=opts.parse_args(rest)
        with guarded(scope,arg.packet):
            ok=independent(h,job,arg.packet,arg.stage,arg.limit,arg.retry)
        print(json.dumps(status(job),ensure_ascii=False))
        return 0 if ok else 2
    with guarded(scope):
        if mode=="direct":
            opts=argparse.ArgumentParser(prog="direct",allow_abbrev=False)
            opts.add_argument("--diagnostic",action="store_true")
            opts.add_argument("--retry-direction",action="store_true")
            arg=opts.parse_args(rest)
            with ExitStack() as gate:
                if arg.diagnostic:
                    gate.enter_context(diagnostic_turn(job))
                report=direct(h,job,arg.retry_direction)
            print(json.dumps(dict(candidate=report["candidate"],direction=report.get("direction"),
                                  next=report["next"],calls=counts(job)),ensure_ascii=False))
            return 0 if report.get("direction") else 2
        original=sys.argv
        try:
            sys.argv=original[:3]+rest
            return h.cli()
        finally:
            sys.argv=original
