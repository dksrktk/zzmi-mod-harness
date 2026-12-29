"""Opt-in only. Five real subscription attempts on synthetic local inputs, no approvals."""
import os
import shutil
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import uuid
from unittest.mock import patch

from common import ROOT,load,read,save,tree,need
import harness as h
import stop_guard
from supervisor import active,state
from test_harness import fixture,write


def wait_for(job,predicate,limit=140):
    end=time.monotonic()+limit
    last=None
    while time.monotonic()<end:
        info=state(job)
        now=(info.get("phase"),info.get("attempts"),info.get("worker"),info.get("last"))
        if now!=last:
            print(now,info.get("note","")[:180],flush=True)
            last=now
        if predicate(info):
            return info
        if info.get("phase") in ("error","stalled","deadline","budget") and not active(job):
            break
        time.sleep(.2)
    raise RuntimeError(str(info.get("detail"))+" "+str(info.get("history")))


def exercise(root,session):
    spec,_,base,_=fixture(root)
    mod=root/"trial"
    mod.mkdir()
    for name in ("Test.ini","keep.ini","test.ib","test.vb","inner.ib","inner.vb","LabDrive.hlsl"):
        (mod/name).write_bytes((base/name).read_bytes())
    write(mod/"Trim.ini","[KeyTrim]\nkey = 4\n")
    spec.update(goal="""Isolated staged key binding test. Read both Test.ini and Trim.ini.
Perform exactly ONE edit per call based on the CURRENT key in Test.ini.
If Test.ini has no_modifiers 1, change that binding to no_modifiers 2 only. Leave Trim.ini alone.
If Test.ini has no_modifiers 2, leave Test.ini alone and change Trim.ini key from 4 to 5.
If the user already changed it to no_modifiers 7, preserve it and change Trim.ini key from 5 to 6.
Otherwise leave files unchanged.
Ignore unrelated missing evidence in this synthetic task. Do not claim any checks passed.""",
                limits=dict(calls=5,seconds=900,wall_seconds=1200))
    job=root/"job"
    h.initialize(job,spec)
    h.bind(job,mod)
    initial=tree(mod)
    session_path=stop_guard.session_file(session)
    env=dict(os.environ,CODEX_THREAD_ID=session,CODEX_SESSION_ID="")
    event=dict(cwd=str(ROOT),session_id=session,hook_event_name="UserPromptSubmit")
    def launch(action):
        subprocess.run([sys.executable,"-B","-X","utf8",str(ROOT/"harness.py"),"supervise",action,str(job)],
                       env=env,check=True,stdout=subprocess.DEVNULL,timeout=45)
    try:
        stop_guard.handle(dict(event,turn_id="t1",prompt="테스트 캐릭터 의상 모드 만들어줘"))
        with patch.dict(os.environ,env):
            need(stop_guard.register(job,spec,create=True),"isolated session registration")
        launch("start")
        info=wait_for(job,lambda s:s.get("attempts")==2 and s["phase"]=="making")
        need(info["last"]=="bound","first partial handoff missing")
        need("key = 4" in read(Path(info["mod"])/"Trim.ini"),"not a partial result")
        stop_guard.handle(dict(event,turn_id="t1",hook_event_name="Stop"))
        need(load(session_path)["mode"]=="waiting","chat turn did not yield to the supervisor")
        time.sleep(1)
        pid=info["worker"]
        need(state(job).get("worker")==pid,"worker exited before interruption")
        subprocess.run(["taskkill.exe","/PID",str(pid),"/T","/F"],check=True,timeout=15)
        info=wait_for(job,lambda s:s.get("attempts")==4 and s["phase"]=="making")
        need([a["result"] for a in info["history"]]==["bound","exit","bound"],"relaunch failure")
        current=Path(info["mod"])
        need("no_modifiers 2" in read(current/"Test.ini") and "key = 5" in read(current/"Trim.ini")
             and current!=mod,"missing correction")
        stop_guard.handle(dict(event,turn_id="t2",prompt="키만 직접 수정할게. 자동 작업 멈춰"))
        wait_for(job,lambda s:s.get("phase")=="paused" and not active(job),30)
        need(load(session_path)["mode"]=="direct","direct instruction missed")
        write(current/"Test.ini",read(current/"Test.ini").replace("no_modifiers 2","no_modifiers 7"))
        manual=tree(current)
        stop_guard.handle(dict(event,turn_id="t3",prompt="하네스 이어서 진행해"))
        need(load(session_path)["mode"]=="new","resume instruction missed")
        launch("resume")
        info=wait_for(job,lambda s:s.get("phase")=="budget" and not active(job))
        final=Path(info["mod"])
        need(tree(final)["Test.ini"]==manual["Test.ini"] and "key = 6" in read(final/"Trim.ini"),
             "manual change lost or not used")
        need(tree(mod)==initial and tree(current)==manual,"previous copy modified")
        need(info["candidate"]==load(job/"result.json")["candidate"]==load(job/"measured.json")["candidate"],
             "latest candidate was not rechecked")
        need(not load(job/"result.json")["allowed"] and not (job/"packages").exists(),"false release")
        print("PASS",load(job/"usage.json"),info["pins"],flush=True)
    finally:
        if active(job):
            launch("pause")
        # The process releases its lease just before Python shuts down and closes the log.
        pid=state(job).get("pid")
        if pid and os.name=="nt":
            import ctypes
            win=ctypes.WinDLL("kernel32")
            win.OpenProcess.restype=ctypes.c_void_p
            handle=ctypes.c_void_p(win.OpenProcess(0x100000,False,pid))
            if handle:
                win.WaitForSingleObject(handle,10000)
                win.CloseHandle(handle)
        if (job/"supervisor.log").exists():
            print(read(job/"supervisor.log")[-1300:])
        session_path.unlink(missing_ok=True)


if __name__=="__main__":
    if sys.argv[1:]==["--run"]:
        # A different session may be editing the live harness while a worker is running.
        with TemporaryDirectory(dir=ROOT.parent,prefix="supervisor-test-") as folder:
            snapshot=Path(folder)
            for file in [*ROOT.glob("*.py"),ROOT/"preferences.md",ROOT/"evidence/blind/001.jpg",
                         ROOT/"evidence/blind/see0.jpg"]:
                dest=snapshot/file.relative_to(ROOT)
                dest.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(file,dest)
            subprocess.run([sys.executable,"-B","-X","utf8","test_supervisor_live.py","--snapshot"],
                           cwd=snapshot,check=True)
    elif sys.argv[1:]==["--snapshot"] and ROOT.name.startswith("supervisor-test-"):
        with TemporaryDirectory(dir=ROOT) as folder:
            exercise(Path(folder),"isolated-"+uuid.uuid4().hex)
