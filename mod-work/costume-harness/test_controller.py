"""Isolated regression cases for the six controller failure modes."""
import argparse
from datetime import datetime
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from common import ROOT, load, save, sha, tree
import harness as h
import controller
import cloth_jobs
import stop_guard
import subscription_review
import test_refine

sys.path.insert(0,str(cloth_jobs.QUEUE.parent))
import blender_queue as queue
import queue_policy
sys.path.pop(0)


class Controller(unittest.TestCase):
    def setUp(self):
        fixture=test_refine.Refine()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.diagnose()
        self.f=fixture
        self.job=fixture.job
        self.path=stop_guard.session_file("refine-test")
        fixture.submit(h.bind(self.job,fixture.work))

    def verdict(self,packet,timeout):
        return dict(packet=h.digest(packet),reviewer="mock-reviewer",status="clear",
                    observations=[dict(view="front",part="skirt",reference="001.jpg",
                                       finding="test comparison",status="clear",outcome="improved")])

    def test_wait_not_failure(self):
        result=self.f.cli("control",code=2)
        self.assertEqual(result["state"],"await_review")
        self.assertNotIn("decision",self.f.event())
        self.assertEqual(load(self.path)["blocks"],0)
        self.assertEqual(load(self.path)["mode"],"waiting")
        self.f.event("UserPromptSubmit",prompt="하네스 이어서 진행")
        self.f.event("UserPromptSubmit",prompt="소매만 수정해")
        self.assertEqual(self.f.event(),{})

    def test_pending_review_does_not_hide_a_user_edit(self):
        self.f.cli("control",code=2)
        (self.f.work/"surface.jpg").write_bytes(b"changed")
        self.assertEqual(self.f.event()["decision"],"block")

    def test_queue_wait_and_direct_edit(self):
        r=h.evaluate(self.job)
        r["clothJobs"]={"Cloth0":dict(id=11,state="queued",blender="incomplete")}
        save(self.job/"result.json",r)
        with patch.object(h,"evaluate",return_value=r):
            out=self.f.cli("control","--wait",0,code=2)
        self.assertEqual(out["state"],"waiting_queue")
        self.assertNotIn("decision",self.f.event())
        self.assertEqual(load(self.path)["blocks"],0)
        self.f.event("UserPromptSubmit",prompt="양말만 직접 수정해")
        with patch.object(subscription_review,"run") as mock:
            self.assertEqual(self.f.cli("control","--reviewer","auto",code=2)["state"],"user_control")
            mock.assert_not_called()

    def test_hook_omission_and_unrelated_status(self):
        self.path.unlink()
        self.f.cli("control",code=2)
        self.assertEqual(list(load(self.path)["jobs"].values()),[str(self.job)])
        state=load(self.path)
        self.f.cli("status")
        self.assertEqual(load(self.path),state)

    def test_failure_not_parked(self):
        r=h.evaluate(self.job)
        r["clothJobs"]={"Cloth0":dict(id=11,state="failed",blender="incomplete")}
        self.assertEqual(controller.decide(r),"repair_cloth")
        r["clothJobs"]["Cloth0"].update(state="succeeded",blender="invalid_reference")
        self.assertEqual(controller.decide(r),"repair_cloth")

    def test_control_real_panel_copy(self):
        f=self.f
        f.job=f.root/"panel-job"
        f.spec.update(panel=True)
        f.spec["toggles"][0]["label"]="치마"
        save(f.root/"panel-spec.json",f.spec)
        f.cli("refine",f.root/"panel-spec.json","--previous",self.job)
        self.job=f.job
        f.work=f.job/"work"
        f.before=load(self.job/"candidate.json")["id"]
        f.diagnose()
        spec=h.plan(self.job)["spec"]
        ui=load(ROOT.parent/"zzmi-panel/qa/test2.json")
        ui["parts"]=[dict(label="치마",var="$skirt",binding="KeySkirt")]
        config=f.root/"ui.json"
        save(config,ui)
        f.reviewed()
        before=tree(f.build/"mod")
        with patch.object(h.physics,"generate",return_value=f.build):
            f.cli("control","--panel-config",config,code=2)
        src=load(self.job/"candidate.json")
        self.assertEqual(before,tree(f.build/"mod"))
        self.assertTrue(src["ui"])
        ini=Path(src["mod"])/spec["ini"]
        checks=h.Checks()
        h.refine.bindings(checks,spec,ini)
        h.panel.simulate(checks,ini,spec)
        for stage in ("H11","H12"):
            self.assertEqual(checks.result()["summary"][stage],"clear",checks.rows[stage])

    def test_interrupt_during_wait(self):
        r=h.evaluate(self.job)
        r["clothJobs"]={"Cloth0":dict(id=11,state="running",blender="incomplete")}
        def interrupt(delay):
            self.assertFalse((self.job/"running.lock").exists())
            self.f.event("Interrupt")
        with patch.object(h,"evaluate",return_value=r),patch.object(cloth_jobs,"worker_busy",return_value=True), \
             patch.object(controller.time,"sleep",side_effect=interrupt):
            result=self.f.cli("control","--wait",45,code=2)
        self.assertEqual(result["state"],"user_control")

    def test_once_and_distinct_final_review(self):
        with patch.object(subscription_review,"run",side_effect=self.verdict) as review,patch.object(
                h.physics,"generate",return_value=self.f.build) as gen:
            self.f.cli("control","--reviewer","once",code=2)
            self.assertEqual(review.call_count,1)
            gen.assert_called_once()
            self.assertFalse((self.job/"packages").exists())
            self.f.submit(load(self.job/"candidate.json")["id"])
            self.f.cli("control",code=2)
            self.assertEqual(review.call_count,1)
            r=self.f.cli("control","--reviewer","auto")
            self.assertEqual(review.call_count,2)
            self.assertTrue(Path(r["package"]).is_file())
            self.assertNotEqual(*[a.args[0]["candidate"] for a in review.call_args_list])

    def test_bad_reply_and_no_duplicate_charge(self):
        with patch.object(subscription_review,"run",return_value={"observations":[]}) as mock:
            for _ in range(2):
                self.assertEqual(self.f.cli("control","--reviewer","once",code=2)["state"],"review_error")
            mock.assert_called_once()
            self.assertFalse(list(self.job.glob("review-*.json")))

    def test_edit_while_review_runs(self):
        report=h.evaluate(self.job)
        def edit(packet,timeout):
            self.assertFalse((self.job/"running.lock").exists())
            (self.f.work/"surface.jpg").write_bytes(b"changed")
            return self.verdict(packet,timeout)
        with patch.object(subscription_review,"run",side_effect=edit):
            self.assertFalse(subscription_review.dispatch(self.job,report,"maker",60))
        self.assertFalse(list(self.job.glob("review-*.json")))
        self.assertEqual(load(self.job/"requests"/(report["packet"]+".json"))["state"],"review_error")

    def test_expired_does_not_review(self):
        with patch.object(subscription_review,"run") as mock:
            result=self.f.cli("control","--until","2020-01-01T00:00:00+09:00","--reviewer","once",code=2)
            self.assertEqual(result["state"],"deadline")
            mock.assert_not_called()
            self.assertNotIn("decision",self.f.event())

    def test_replace_and_rollback(self):
        old=self.job
        f=self.f
        self.assertFalse(stop_guard.register(f.root/"other",f.spec))
        f.job=f.root/"new"
        f.cli("refine",f.root/"spec.json","--previous",old)
        self.assertEqual(tree(f.job/"work"),tree(f.work))
        self.assertFalse(stop_guard.register(old,f.spec))
        self.assertEqual(list(load(self.path)["jobs"].values()),[str(f.job)])
        f.submit(load(f.job/"candidate.json")["id"],True)
        f.cli("run",code=2)
        (f.job/"work"/"surface.jpg").write_bytes((f.base/"surface.jpg").read_bytes())
        with self.assertRaisesRegex(ValueError,"discard previous edits"):
            h.bind(f.job,f.job/"work")

    def test_existing_draw_replay(self):
        f=self.f
        ini=f.work/"Test.ini"
        ini.write_text(ini.read_text()+"\ndispatch = 1, 1, 1\n")
        f.reviewed()
        with patch.object(h.physics,"generate") as gen:
            f.cli("control",code=2)
            gen.assert_not_called()
        request=load(self.job/"replay-request.json")
        self.assertGreater(len(request["draws"]),1)
        (f.build/"mod"/"Test.ini").write_bytes(ini.read_bytes())
        report=load(f.build/"report.json")
        replay=report["replay"]
        replay["streams"]=[dict(row,frames=replay["frames"],output="ResourceLabVertex",
            vb_sha=sha(f.work/row["vb"]),ib_sha=sha(f.work/row["ib"]),failed=[],missing=[])
            for row in request["draws"]]
        save(f.build/"report.json",report)
        save(f.build/"replay.json",replay)
        h.physics.check_existing(f.build,request)
        save(f.build/"report.json",dict(report,replay=dict(replay,streams=replay["streams"][:1])))
        with self.assertRaisesRegex(ValueError,"missing or duplicate"):
            h.physics.check_existing(f.build,request)
        save(f.build/"report.json",report)
        with patch.object(h.physics,"generate") as gen:
            f.cli("control","--build",f.build,code=2)
            gen.assert_not_called()
        self.assertEqual(load(self.job/"candidate.json")["build"],str(f.build))
        f.submit(load(self.job/"candidate.json")["id"])
        result=h.evaluate(self.job)
        self.assertEqual(result["blockers"],["H14"],result["summary"])


class QueueTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.db=queue.connect(self.root)
        self.addCleanup(self.db.close)
        self.enterContext(patch.object(cloth_jobs,"DATABASE",self.root/"jobs.sqlite3"))
        save(self.root/"candidate.json",dict(id="shape"))
        self.script=self.root/"input.py"
        self.script.write_text("pass")
    def submit(self,name,seconds=4,deadline=None):
        args=argparse.Namespace(script=self.script,job=self.root,candidate="shape",estimate=seconds,
                                timeout=300,until=deadline,input=[],args=[name])
        return queue.enqueue(self.db,self.script,args.args,name,managed=queue_policy.policy(args))["id"]
    def test_priority_and_fifo(self):
        slow=self.submit("slow",60)
        short=self.submit("short",5)
        foreign=queue.enqueue(self.db,self.script,["foreign"])["id"]
        last=self.submit("last",1)
        self.assertEqual([queue.claim(self.db)["id"] for _ in range(4)],[short,slow,foreign,last])
    def test_deadline_and_release(self):
        i=self.submit("late",300,datetime.fromtimestamp(time.time()+2))
        self.assertIsNone(queue.claim(self.db))
        self.assertEqual(queue.status(self.db,i)["state"],"held_deadline")
        cloth_jobs.manage(self.root,"shape",release=[i])
        self.assertEqual(queue.claim(self.db)["id"],i)
    def test_changed_sources_and_replacement(self):
        changed=self.submit("files")
        self.script.write_text("different")
        self.assertIsNone(queue.claim(self.db))
        self.assertEqual(queue.status(self.db,changed)["state"],"held_changed")
        i=self.submit("old")
        other=queue.enqueue(self.db,self.script,["unmanaged"])["id"]
        cloth_jobs.retire(self.root,"next")
        self.assertEqual(queue.status(self.db,i)["state"],"held_stale")
        self.assertEqual(queue.claim(self.db)["id"],other)

    def test_deadline_never_releases_another_candidate(self):
        key=self.submit("later")
        cloth_jobs.manage(self.root,"shape",expire=True)
        with self.assertRaises(ValueError):
            cloth_jobs.manage(self.root,"another",release=[key])
        self.assertEqual(queue.status(self.db,key)["state"],"held_deadline")
        self.script.write_text("changed")
        with self.assertRaises(ValueError):
            cloth_jobs.manage(self.root,"shape",release=[key])
        self.assertEqual(queue.status(self.db,key)["state"],"held_deadline")

    def test_legacy_audit_requires_original_proof(self):
        folder=self.root/"shots"
        folder.mkdir()
        save(folder/"scope.json",{"candidate":"shape"})
        for name in ("input.npz","native.npy"):
            (folder/name).write_bytes(b"test")
        args=[str(folder/name) for name in ("input.npz","native.npy","review")]+["--moving"]
        item=queue.enqueue(self.db,cloth_jobs.AUDIT,args)
        save(folder/"queue.json",item)
        key=item["id"]
        self.db.execute("UPDATE jobs SET state='held_refine_20261228' WHERE id=?",(key,))
        with self.assertRaises(FileNotFoundError):
            cloth_jobs.manage(self.root,"shape",release=[key])
        binding,_=cloth_jobs.audit_inputs(folder,"shape")
        save(self.root/"diagnostics"/"shape"/(str(key)+".json"),binding)
        cloth_jobs.manage(self.root,"shape",release=[key])
        self.assertEqual(queue.claim(self.db)["id"],key)
    def test_real_child_timeout(self):
        with subprocess.Popen([sys.executable,"-c","import time;time.sleep(20)"],
                              stdout=subprocess.PIPE) as process:
            code,log=queue_policy.collect(process,.2,1024)
            self.assertIsNone(code)
            self.assertIsNotNone(process.poll())
            self.assertIn("limit",log)
