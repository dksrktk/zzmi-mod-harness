"""New managed jobs. Keep existing jobs on their signed runner and review contract."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

import managed_harness as managed
sys.path.insert(0,str(managed.BASE))
import execution as e
import harness
from common import digest, load, need, save, sha, tree

ENTRY=Path(__file__).resolve()
STAGES=("first","final")
configure_managed=managed.configure
initialize_managed=harness.initialize
run_control=e.controller.run
get_status=e.status


def policy(spec):
    rule=spec.get("h14",{})
    need(isinstance(rule,dict) and not set(rule)-{"limit","stages"},"invalid h14 policy")
    stages=rule.get("stages",list(STAGES))
    cap=rule.get("limit")
    need(isinstance(stages,list) and all(s in STAGES for s in stages),"invalid H14 stages")
    need("limit" not in rule or type(cap) is int and cap>=0,"invalid H14 limit")
    if spec.get("local_only") or spec["scope"] not in ("new","refine","verify","material"):
        stages=[]
    return dict(stages=stages,limit=cap)


def initialize(job,spec,*args,**kw):
    policy(spec)
    return initialize_managed(job,dict(spec,review_runner="auto-v1"),*args,**kw)


def visual_key(packet,stage):
    # Paths, report edits, candidate IDs and image metadata are not visual changes.
    import hashlib
    from PIL import Image
    def pixels(path):
        with Image.open(path) as im:
            im.thumbnail((1024,1024))
            return hashlib.sha256(im.convert("RGBA").tobytes()).hexdigest()
    return digest([stage,sorted([pixels(s["reference"]),pixels(s["image"])] for s in packet["shots"])])


def criteria(packet):
    return digest({k:packet[k] for k in ("goal","outfit","protect","required","refine","footwear")
                   if k in packet})


def review_scope(job,key,revisions):
    """Bind the material scope of an existing user authorization to this job."""
    spec=harness.plan(job)["spec"]
    need(policy(spec)["stages"] and not e.active(job) and not (job/"superseded.json").exists(),
         "local-only, disabled, superseded or active")
    with e.release.lock(job/"running.lock"):
        packet=load(job/"blind.json")
        report=load(job/"result.json")
        need(e.ready(report) and report["packet"]==digest(packet)==key and
             report["candidate"]==packet["candidate"]==e.snapshot(job),"stale or unready packet")
        e.clean(e.review.request(packet)[0])
        scope=dict(job=digest(str(job.resolve())),plan=load(job/"seal.json"),recipient=e.TARGET,
                   packet=key,revisions=revisions,
                   references=sorted({s["reference_sha"] for s in packet["shots"]}),
                   before=sorted({s["before_sha"] for s in packet["shots"] if "before" in s}),
                   criteria=criteria(packet))
        save(job/"execution"/"review-scope.json",scope)
        return scope


def covered(job,packet):
    path=job/"execution"/"review-scope.json"
    if not path.exists():
        return False
    scope=load(path)
    if (scope["job"]!=digest(str(job.resolve())) or scope["plan"]!=load(job/"seal.json")
            or scope["recipient"]!=e.TARGET):
        return False
    if scope["packet"]==digest(packet):
        return True
    if not scope["revisions"] or scope["criteria"]!=criteria(packet):
        return False
    for s in packet["shots"]:
        if (s["reference_sha"] not in scope["references"] or ("before" in s)!=("before_sha" in s)
                or "before_sha" in s and s["before_sha"] not in scope["before"]):
            return False
        image=Path(s["image"]).resolve()
        if not image.is_relative_to(job.resolve()):
            return False
        rel=image.relative_to(job.resolve())
        if image.suffix.lower() not in (".jpg",".jpeg",".webp",".png") or not (
                rel.parts[0]=="captures" or len(rel.parts)==3 and rel.parts[0].startswith("recapture-")
                and rel.parts[1]=="views"):
            return False
    return True


def startup_failure(job,key):
    """Only a confirmed local CLI initialization failure, never an ambiguous timeout."""
    path=job/"requests"/(key+".json")
    if not path.exists():
        return False
    ticket=load(path)
    detail=ticket.get("detail","")
    return (ticket.get("packet")==key and ticket["state"]=="review_error"
            and "failed to initialize in-process app-server client" in detail
            and "unable to open database file" in detail)


def gate(job,spec,stage,packet,visual=None):
    rule=policy(spec)
    if stage not in rule["stages"]:
        return "disabled_stage"
    if "independent" in e.holds(job):
        return "approval_blocked"
    if not covered(job,packet):
        return "outside_review_scope"
    if e.run_limits.exhausted(job):
        return "budget"
    calls=[row for row in e.events(job) if row["role"]=="H14"]
    if any(row["state"] in ("launching","started") for row in calls):
        return "unconfirmed_review"
    if rule["limit"] is not None and sum(bool(row.get("started")) for row in calls)>=rule["limit"]:
        return "user_limit"
    visual=visual or visual_key(packet,stage)
    best=None
    stalls=0
    for row in sorted(calls,key=lambda r:r["at"]):
        key=row["packet"]
        path=job/"execution"/"reviews"/(key+".json")
        if not row.get("started") or not path.exists():
            continue
        previous=load(path)
        if previous["stage"]!=stage:
            continue
        if row["state"]=="no_response" and key==digest(packet) and previous.get("retryStart"):
            continue
        if previous["visual"]==visual:
            return "unchanged_views"
        answer=job/("review-"+key+".json")
        if not answer.exists():
            continue
        result=load(answer)
        issues={(x["view"],x["part"]) for x in result["observations"]
                if x["status"]!="clear" or x.get("outcome") in ("regressed","incomplete")}
        score=max(len(issues),int(result["status"]!="clear"))
        if score==0:
            best,stalls=None,0
        elif best is None or score<best:
            best,stalls=score,0
        else:
            stalls+=1
    if stalls>=3:
        return "no_review_progress"
    return None


def status(job):
    result=get_status(job)
    spec=harness.plan(job)["spec"]
    info=result["H14"]
    info["policy"]=policy(spec)
    scope=job/"execution"/"review-scope.json"
    info["scope"]=load(scope) if scope.exists() else None
    if info["readyForPreflight"]:
        packet=load(job/"blind.json")
        reason=gate(job,spec,info["stage"],packet)
        info.update(hold=reason,readyForPreflight=not reason and digest(packet)==info["packet"])
    return result


def dispatch(job,report,maker,timeout):
    key=report["packet"]
    with e.release.lock(job/"execution"/"independent.lock"):
        with e.release.lock(job/"running.lock"):
            frozen=harness.plan(job)
            src=harness.candidate(job,frozen)
            stage=e.stage(src)
            packet=load(job/"blind.json")
            need(e.ready(report) and digest(packet)==key and report["candidate"]==src["id"]
                 and src["tools"]==harness.tools() and src["files"]==tree(src["mod"])
                 and digest(load(job/"measurements.json"))==report["measurements"]
                 and not (job/"superseded.json").exists(),"stale independent review")
            visual=visual_key(packet,stage)
            reason=gate(job,frozen["spec"],stage,packet,visual)
            if reason or e.controller.stopped() or (job/"pause.json").exists():
                print("H14 held:",reason or "paused",file=sys.stderr)
                return False
            prior=[r for r in e.events(job) if r.get("packet")==key and r.get("started")]
            record=job/"execution"/"reviews"/(key+".json")
            need(not prior or (len(prior)==1 and prior[0]["state"]=="no_response"
                 and load(record).get("retryStart")),"previous H14 launch needs reconciliation")
            e.clean(e.review.request(packet)[0])
            save(record,dict(visual=visual,stage=stage))
        # The synchronous controller has finished production calls. Use the blind
        # transport only for this packet and restore the previous scope afterwards.
        transport=e.review.subprocess
        need(isinstance(transport,e.Transport) and transport.scope in ("independent","production"),
             "independent transport required")
        original=transport.scope,transport.packet
        try:
            transport.scope,transport.packet="independent",key
            return e.review.dispatch(job,report,maker,timeout)
        finally:
            transport.scope,transport.packet=original


def control(h,job,args):
    transport=e.review.subprocess
    if isinstance(transport,e.Transport) and transport.scope in ("independent","production"):
        args.reviewer="once"
        if transport.scope=="independent" and restart_key:
            recover(job,restart_key)
        if h.plan(job)["spec"]["scope"] not in h.PRODUCTION:
            with e.release.lock(job/"running.lock"):
                report=h.evaluate(job)
            if e.ready(report) and not (job/"requests"/(report["packet"]+".json")).exists():
                dispatch(job,report,h.plan(job)["spec"]["maker"],300)
    return run_control(h,job,args)


restart_key=None


def recover(job,key):
    with e.release.lock(job/"execution"/"independent.lock"),e.release.lock(job/"running.lock"):
        packet=load(job/"blind.json")
        need(digest(packet)==key and packet["candidate"]==e.snapshot(job) and startup_failure(job,key)
             and not e.controller.stopped() and not (job/"pause.json").exists(),"unconfirmed CLI startup failure")
        prior=[r for r in e.events(job) if r.get("packet")==key and r.get("started")]
        need(len(prior)==1 and prior[0]["state"]=="no_response" and
             not (job/("review-"+key+".json")).exists(),"ambiguous or already retried")
        record=job/"execution"/"reviews"/(key+".json")
        prev=load(record)
        save(record,dict(prev,retryStart=True))
        reason=gate(job,harness.plan(job)["spec"],prev["stage"],packet)
        if reason:
            save(record,prev)
            raise ValueError(reason)
        ticket=job/"requests"/(key+".json")
        ticket.rename(ticket.with_suffix(".startup.json"))


class Worker(managed.ChildProcess):
    def Popen(self,cmd,**kw):
        if len(cmd)>4 and Path(cmd[4])==managed.BASE/"supervisor.py":
            cmd=[*cmd[:4],str(ENTRY),"supervise",*cmd[5:],"--send","production"]
        return super().Popen(cmd,**kw)


def configure(store):
    import supervisor
    from types import SimpleNamespace
    h=configure_managed(store)
    tools=h.tools
    h.tools=lambda:tools() | {str(ENTRY):sha(ENTRY)}
    h.initialize=initialize
    supervisor.subprocess=Worker()
    e.controller.run=control
    e.controller.subscription_review=SimpleNamespace(dispatch=dispatch)
    return h


def main():
    global restart_key
    e.ACTIONS["blueprint"]="references"
    if len(sys.argv)<3 or sys.argv[1] in ("-h","--help"):
        return managed.main()
    mode=sys.argv[1]
    job=Path(sys.argv[3] if mode=="supervise" and len(sys.argv)>3 else sys.argv[2]).resolve()
    if (job/"plan.json").is_file():
        spec=harness.plan(job)["spec"]
        if spec.get("review_runner")!="auto-v1":
            return managed.main()
        need((job/"storage-owner.txt").is_file(),"missing managed job owner")
        e.SCOPES["references"]+=", baseline silhouette chart derived locally from body sections"
        e.SCOPES["production"]+=", blind H14 only within separately registered job scope"
        if mode=="review-scope":
            parser=argparse.ArgumentParser(allow_abbrev=False)
            parser.add_argument("--packet",required=True)
            parser.add_argument("--revisions",action="store_true")
            args=parser.parse_args(sys.argv[3:])
            print(json.dumps(review_scope(job,args.packet,args.revisions)))
            return 0
        if mode=="permissions":
            print(json.dumps(status(job),ensure_ascii=False))
            return 0
        if spec.get("local_only"):
            need(not any(a=="--send" or a.startswith("--send=") for a in sys.argv),"local-only job")
        need(mode!="h14","use control JOB --send independent on automatic jobs")
        if mode=="control" and any(a=="--send" or a.startswith("--send=") for a in sys.argv):
            e.ACTIONS["control"]="independent"
            parser=argparse.ArgumentParser(add_help=False,allow_abbrev=False)
            parser.add_argument("--retry-start")
            args,sys.argv[3:]=parser.parse_known_args(sys.argv[3:])
            restart_key=args.retry_start
    managed.configure=configure
    return managed.main()


if __name__=="__main__":
    try:
        sys.exit(main())
    except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as exc:
        sys.exit(f"blocked: {exc}")
