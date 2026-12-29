"""Fixed-camera re-render using the shared Nahida binary and a private model catalog."""
from pathlib import Path
import json
import socket
import subprocess
import time
from urllib.request import Request,build_opener,ProxyHandler
from PIL import Image, ImageStat

from common import ROOT, load, need, save, sha, tree

VIEWER=ROOT.parent/"nahida-panel-viewer"
EXE=VIEWER/"panel-zzmi.exe"


def capture(folder,src,character,cameras,stop):
    need(character and cameras and tree(src["mod"])==src["files"],"missing cameras or stale capture source")
    folder.mkdir(parents=True,exist_ok=False)
    catalog=folder/"catalog.json"
    save(catalog,[dict(id=1,character=character,label=character,name="comparison",path=src["mod"])])
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        url=f"http://127.0.0.1:{sock.getsockname()[1]}"
    opener=build_opener(ProxyHandler({}))
    cmd=[str(EXE),"--port",url.split(":")[-1],"--catalog",str(catalog.resolve())]
    shots={}
    with (folder/"viewer.log").open("ab") as log:
        server=subprocess.Popen(cmd,cwd=VIEWER,stdout=log,stderr=log,stdin=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            end=time.monotonic()+20
            while True:
                need(server.poll() is None and time.monotonic()<end and not stop(),"viewer startup interrupted")
                try:
                    with opener.open(url+"/health",timeout=1) as result:
                        need(result.headers.get("X-Panel-Lifetime")=="1" and
                             result.read()==b"nahida-zzmi-panel","unexpected viewer")
                    break
                except OSError:
                    time.sleep(.2)
            for i,(key,cam) in enumerate(cameras.items()):
                need(not stop() and server.poll() is None,"capture stopped")
                cam=dict(cam,model=1)
                need(all(128<=cam[k]<=4096 for k in ("width","height")),"camera dimensions")
                request=Request(url+"/render",json.dumps(cam).encode(),{"Content-Type":"application/json"})
                path=folder/f"{i}.jpg"
                with opener.open(request,timeout=90) as result:
                    path.write_bytes(result.read())
                with opener.open(url+"/info",timeout=10) as result:
                    info=json.load(result)
                with Image.open(path) as image:
                    need(info["model"]==1 and info["triangles"]>0 and image.size==(cam["width"],cam["height"])
                         and max(ImageStat.Stat(image).stddev)>3,"empty or incorrect capture")
                shots[key]=dict(viewer="nahida",candidate=src["id"],camera=cam,image=str(path.resolve()),
                                image_sha=sha(path),triangles=info["triangles"],meshes=info["meshes"])
        finally:
            if server.poll() is None:
                server.terminate()
            server.wait(timeout=10)
    need(not stop() and tree(src["mod"])==src["files"],"changed during capture")
    need(len({v["image_sha"] for v in shots.values()})==len(shots),"duplicate view")
    save(folder/"shots.json",shots)
    return shots


def refresh(job,frozen,src,stop,extra=False):
    """Rebuild shot observations, never copy prior verdicts or old measurements."""
    from tempfile import mkdtemp
    import inspection, release, wear
    spec=frozen["spec"]
    viewer=spec.get("viewer")
    if not viewer or not spec.get("direction"):
        return False
    path=job/"measurements.json"
    old=load(path) if path.exists() else {}
    current=old.get("candidate")==src["id"]
    shots=old.get("shots",[]) if current else []
    keys={s["key"] for s in shots}
    templates=viewer.get("extra" if extra else "shots",[])
    missing=[t for t in templates if t["key"] not in keys]
    if not missing:
        return False
    folder=Path(mkdtemp(dir=job,prefix="recapture-"))
    cameras={t["key"]:t["camera"] for t in missing}
    need(len(cameras)==len(missing),"duplicate shot key")
    rendered=capture(folder/"views",src,viewer["character"],cameras,stop)
    record=load(job/"wear.json") if (job/"wear.json").exists() else None
    added=[]
    for template in missing:
        item={k:template[k] for k in ("key","reference","pose","reference_pose","box")}
        if "frame" in template:
            item["frame"]=template["frame"]
        ref=wear.shot_image(job,spec["source"],item,record)
        item.update(rendered[item["key"]],reference_sha=sha(ref),outfit=spec["outfit"],
                    comparisons=[{k:r[k] for k in ("part","box","reference_box")}
                                 for r in template["comparisons"]])
        added.append(item)
    with release.lock(job/"running.lock"):
        need(load(job/"candidate.json")==src and tree(src["mod"])==src["files"] and not stop(),
             "stale viewer output")
        if current:
            data=dict(old)
        else:
            inspection.measure(job,frozen,src)
            data=load(job/"measurements.draft.json")
        if old:
            save(folder/"prior.json",old)
        need(not stop() and (load(path) if path.exists() else {})==old,"measurements changed")
        save(path,dict(data,shots=shots+added))
    return True
