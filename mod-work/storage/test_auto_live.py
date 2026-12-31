"""Opt-in H14 transport test on synthetic skirt diagrams. No game, user files or delivery."""
from contextlib import redirect_stdout
from io import StringIO
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import auto_harness as a
import stop_guard
import supervisor
import test_harness
from common import load,save,sha,need


def diagram(path,panels):
    from PIL import Image, ImageDraw
    im=Image.new("RGB",(650,940),"#faf9f3")
    draw=ImageDraw.Draw(im)
    for n in range(panels):
        x=205+n*240/panels
        y=110+n*430/panels
        draw.polygon([(x,250),(x+240/panels,250),(y+430/panels,680),(y,680)],
                     fill=("#31538b","#7497c9")[n%2],outline="#182b50",width=3)
    draw.rectangle((205,228,445,258),fill="#102547")
    im.save(path,quality=92)


def run(root,live):
    # Only the fixture's own hook state and disposable job exist in this test.
    test_harness.MEDIA=root
    stop_guard.STATES=root/"turns"
    for name,n in (("001.jpg",8),("see0.jpg",3)):
        diagram(root/name,n)
    spec,data,mod,_=test_harness.fixture(root)
    spec.pop("install")
    from unittest.mock import patch
    import blueprint, intake
    from test_blueprint import Blueprint
    study=root/"study"
    with patch("subscription_review.ask",side_effect=Blueprint.study_answer):
        intake.study(study,Path(spec["source"]))
        blueprint.prepare(study)
    spec["study"]=str(study)
    spec["goal"]="Isolated transport test. Compare skirt panel count, colour and outline."
    data["observations"][0]["crop"]=[110,228,540,680]
    shot=data["shots"][0]
    shot["comparisons"][0].update(reference_box=[95,220,555,700],box=[95,220,555,700])
    job=root/"job"
    h=a.configure(a.managed.Store("auto-test-"+root.name,home=root/"storage"))
    h.initialize(job,spec)
    (job/"captures").mkdir()
    shot["image"]=str(job/"captures"/"front.jpg")
    (job/"storage-owner.txt").write_text("auto-test-"+root.name,encoding="utf8")
    save(job/"sources.json",data["sources"])
    save(job/"reference-observations.json",data["observations"])
    # Isolated H13 contract fixture only. No production diagnosis, queue or ZIP.
    def bind(n):
        diagram(mod/"surface.jpg",n)
        diagram(Path(shot["image"]),n)
        data["candidate"]=shot["candidate"]=h.bind(job,mod)
        shot["image_sha"]=sha(Path(shot["image"]))
        save(job/"measurements.json",data)
    def control(send,worker=False):
        sys.argv=[str(a.ENTRY),"control",str(job),"--wait","0"]
        if send:
            sys.argv.extend(["--send","independent"])
            a.e.ACTIONS["control"]="independent"
        if worker:
            with a.e.guarded("production"):
                supervisor.inspect(job)
        else:
            with redirect_stdout(StringIO()):
                a.e.invoke(h,job,"control")
        info=a.status(job)
        result=load(job/"result.json")
        key=result.get("packet")
        ticket=job/"requests"/(str(key)+".json")
        answer=job/("review-"+str(key)+".json")
        print(json.dumps(dict(state=load(job/"control.json")["state"],H13=result["summary"]["H13"],
              H14=result["summary"]["H14"],packet=key,usage=info["calls"],
              review=load(answer) if answer.exists() else None,
              ticket=load(ticket) if ticket.exists() else None),ensure_ascii=False),flush=True)
        return info
    bind(3)
    first=control(False)
    need(first["H14"].get("hold")=="outside_review_scope" and not a.e.events(job),"unexpected permission")
    a.review_scope(job,first["H14"]["packet"],True)
    need(a.status(job)["H14"]["readyForPreflight"],"ineligible fixture")
    if not live:
        return
    for i,n in enumerate((3,6),1):
        if i>1:
            bind(n)
        info=control(True,worker=i==2)
        need(info["calls"]["received"].get("H14")==i and
             (job/("review-"+info["H14"]["packet"]+".json")).exists(),"missing validated subscription review")
        need(control(True)["calls"]==info["calls"],"duplicate review")
    need(len({r["packet"] for r in a.e.events(job)})==2,"not distinct revisions")
    need(all(r["scope"]=="independent" for r in a.e.events(job)),"H14 must use the blind scope")


if __name__=="__main__":
    need(sys.argv[1:] in (["--check"],["--run"]),"--run uses two real subscription reviews")
    with TemporaryDirectory(dir=a.ENTRY.parent,prefix="auto-live-") as tmp:
        run(Path(tmp),sys.argv[1]=="--run")
