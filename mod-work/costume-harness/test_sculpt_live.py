"""Opt-in live integration exercise using an untouched Astra mod as the input."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

from common import ROOT,load,save,need,tree,sha
import harness as h
from supervisor import Supervisor


def exercise(job):
    study=ROOT.parent/"refine-astra-witch"
    previous=load(study/"job/candidate.json")
    mod=Path(previous["mod"])
    files=tree(mod)
    layout=load(study/"layout.json")
    need(files["HairPosition.buf"]==previous["files"]["HairPosition.buf"],"different mod revision")
    cameras={key:dict(model=1,width=800,height=800,zoom=2.35,pan=.69,yaw=yaw,pitch=.01,
                      parts={},values={},gloss=True,shift=[0,0,0])
             for key,yaw in [("front",0),("angle",-.72),("side",1.32)]}
    spec=dict(scope="new",outfit="Astra Midnight Witch",maker="sculpt-integration",
              goal="화보의 마녀 모자와 실제 모드 모자를 대조해서 실루엣과 착용 각도를 시각적으로 더 가깝게 조형한다. "
                   "얼굴·머리·의상·장식 디테일은 유지. 색이나 재질은 수정하지 않는다.",
              source=str(study/"reference"),baseline=str(mod),ini="Astra.ini",
              approval="comparison baseline only, no installation",protect=["Astra.ini"],
              panel=False,panel_exception="isolated geometry exercise",parts=[dict(id="Hat")],
              views=list(cameras),review_items=["Hat"],toggles=[],regions={},mesh=layout,
              limits=dict(calls=7,seconds=1400,wall_seconds=2100),
              sculpt=dict(part="Hat",character="astra-yao",cameras=cameras,limit=5,only=True,
                          references=["1 (4).jpg","1 (11).jpg","1 (19).jpg"]))
    h.initialize(job,spec)
    work=job/"input"
    shutil.copytree(mod,work,symlinks=True)
    need(tree(work)==files,"source copy")
    h.bind(job,work)
    phase=Supervisor(job).start()
    state=load(job/"sculpt.json")
    rows=state["history"]
    need(tree(mod)==files==tree(work),"changed source or initial copy")
    for i,r in enumerate(rows):
        print(i,r.get("export",{}).get("queue"),r["decision"]["progress"],r["decision"]["reason"],flush=True)
        need(set(r["shots"])==set(cameras) and all(s["camera"]==cameras[k] and s["candidate"]==r["candidate"]
             and sha(s["image"])==s["image_sha"] for k,s in r["shots"].items()),"missing recapture")
        if i:
            need(rows[i-1]["output"]==r["candidate"] and
                 all(r["shots"][k]["image_sha"]!=rows[i-1]["shots"][k]["image_sha"] for k in cameras),
                 "missing or invisible edit")
    need(not (job/"packages").exists() and not list(job.glob("review-*.json")),"unauthorized release")
    print("FINAL",phase,len(rows)-1,"edits",load(job/"usage.json"),flush=True)
    need(len(rows)>=3 and rows[-1]["candidate"]==load(job/"candidate.json")["id"],"insufficient repeated cycles")


if __name__=="__main__":
    if sys.argv[1:]==["--run"]:
        sys.path.insert(0,str(ROOT.parent/"storage"))
        from storage import Store,GIB
        store=Store(os.environ.get("CODEX_THREAD_ID") or "sculpt-test")
        with store.experiment(4*GIB,ROOT.parent,"sculpt-trial-") as folder:
            for path in [*ROOT.glob("*.py"),ROOT/"preferences.md"]:
                shutil.copyfile(path,folder/path.name)
            env=dict(os.environ,CODEX_THREAD_ID="",CODEX_SESSION_ID="")
            code=subprocess.call([sys.executable,"-B","-X","utf8","test_sculpt_live.py","--trial"],
                                 cwd=folder,env=env)
            evidence=store.home/"reports"/folder.name
            for name in ("usage.json","sculpt.json","result.json"):
                if (folder/"job"/name).exists():
                    evidence.mkdir(parents=True,exist_ok=True)
                    shutil.copyfile(folder/"job"/name,evidence/name)
            print("report",evidence,flush=True)
            sys.exit(code)
    if sys.argv[1:]==["--trial"] and ROOT.name.startswith("sculpt-trial-"):
        exercise(ROOT/"job")
