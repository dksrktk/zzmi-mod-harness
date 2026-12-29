"""Deterministic supervisor regressions. No subscription calls or installs."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from common import ROOT,load,read,save,tree
import harness as h
import maker
import stop_guard
import supervisor as s
from test_harness import fixture,write


class Supervision(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.job=self.root/"job"
        self.spec,self.data,self.mod,_=fixture(self.root)
        self.enterContext(patch.dict(os.environ,CODEX_THREAD_ID="unit",CODEX_SESSION_ID=""))
        self.enterContext(patch.object(stop_guard,"STATES",self.root/"turns"))
        h.initialize(self.job,self.spec)
        self.id=h.bind(self.job,self.mod)
        stop_guard.register(self.job,self.spec,create=True)
        self.run_maker=self.enterContext(patch.object(maker,"run",side_effect=AssertionError("unexpected call")))

    def test_partial_then_no_changes(self):
        def worker(root,task,*args):
            if not task["last"]:
                write(root/"mod/Test.ini",read(root/"mod/Test.ini").replace("no_modifiers 1","no_modifiers 2"))
            return "returned","done"
        self.run_maker.side_effect=worker
        with patch.object(time,"sleep"):
            self.assertEqual(s.Supervisor(self.job).start(),"stalled")
            self.assertEqual(s.Supervisor(self.job).start(),"stalled")
        status=s.state(self.job)
        self.assertEqual([x["result"] for x in status["history"]],["bound"]+3*["unchanged"])
        self.assertEqual(self.run_maker.call_count,4)
        self.assertNotEqual(status["candidate"],self.id)
        self.assertEqual(load(self.job/"measured.json")["candidate"],status["candidate"])
        self.assertIn("no_modifiers 1",read(self.mod/"Test.ini"))
        self.assertFalse(load(self.job/"result.json")["allowed"])
        self.assertFalse((self.job/"packages").exists())

    def test_late_result_after_direct_edit(self):
        def worker(root,task,*args):
            write(root/"mod/Test.ini","late")
            write(self.mod/"Test.ini","manual")
            return "returned","done"
        self.run_maker.side_effect=worker
        self.assertEqual(s.Supervisor(self.job).start(),"paused")
        self.assertEqual(load(self.job/"candidate.json")["id"],self.id)
        self.assertEqual(read(self.mod/"Test.ini"),"manual")
        self.assertEqual(s.Supervisor(self.job).start(),"paused")
        self.run_maker.assert_called_once()

    def test_feedback_or_rebind(self):
        def worker(root,task,*args):
            write(root/"mod/Test.ini","late")
            write(self.job/"direction-feedback.txt","소매만 고쳐")
            return "returned","done"
        self.run_maker.side_effect=worker
        self.assertEqual(s.Supervisor(self.job).start(),"paused")
        self.assertEqual(load(self.job/"candidate.json")["id"],self.id)

    def test_pins_also_apply_to_control(self):
        import shutil
        other=self.root/"other"
        shutil.copytree(self.mod,other)
        write(self.mod/"LabDrive.hlsl","// manual edit")
        def clobber(job):
            h.bind(job,other)
        with patch.object(s,"inspect",clobber),self.assertRaisesRegex(ValueError,"manual edit"):
            s.Supervisor(self.job).start(resume=True)
        self.assertEqual(load(self.job/"candidate.json")["mod"],str(self.mod))
        self.assertEqual(s.state(self.job)["pins"],["LabDrive.hlsl"])

    def test_tool_change_discards_pending_edit(self):
        def worker(root,task,*args):
            write(root/"mod/Test.ini","outdated")
            self.enterContext(patch.object(h,"tools",return_value={"changed":"tool"}))
            return "returned","done"
        self.run_maker.side_effect=worker
        self.assertEqual(s.Supervisor(self.job).start(),"paused")
        self.assertIn("tools changed",s.state(self.job)["detail"])
        self.assertEqual(load(self.job/"candidate.json")["id"],self.id)
        self.assertIn("no_modifiers 1",read(self.mod/"Test.ini"))

    def test_candidate_view_staging(self):
        from common import digest
        save(self.job/"sources.json",self.data["sources"])
        self.data["candidate"]=self.id
        self.data["shots"][0]["candidate"]=self.id
        save(self.job/"measurements.json",self.data)
        save(self.job/"result.json",dict(candidate=self.id,direction="test",measurements=digest(self.data)))
        folder=self.root/"stage"
        folder.mkdir()
        task={}
        maker.stage(folder,self.mod,self.job,h.plan(self.job),load(self.job/"candidate.json"),task)
        self.assertEqual(len(task["images"]),2)
        self.assertEqual(task["views"][0]["current"],2)
        self.assertTrue(all((folder/name).exists() for name in task["images"]))

    def test_lease_and_interrupt_after_turn(self):
        owner=stop_guard.session_file("unit")
        initial=load(owner)
        save(self.job/"supervisor.json",dict(owner=initial["started"],candidate=self.id,phase="making"))
        self.assertFalse(stop_guard.parked(initial))
        with s.lease(self.job):
            with self.assertRaises(FileExistsError):
                s.Supervisor(self.job).start()
            self.assertTrue(s.active(self.job))
            for event in ("Stop","Interrupt"):
                stop_guard.handle(dict(cwd=str(ROOT),session_id="unit",hook_event_name=event))
            self.assertEqual(load(owner)["mode"],"interrupted")
        self.assertFalse(s.active(self.job))
        self.assertEqual(s.Supervisor(self.job).start(),"paused")

    def test_no_worker_on_hold_review_or_deadline(self):
        for action in ("held","recapture","await_review","review_error","panel"):
            with patch.object(s,"inspect",return_value=(action,[])):
                self.assertEqual(s.Supervisor(self.job).start(),action)
        save(self.job/"schedule.json",dict(until=time.time()-1))
        self.assertEqual(s.Supervisor(self.job).start(),"deadline")
        self.run_maker.assert_not_called()

    def test_no_release_by_claim(self):
        save(self.job/"control.json",dict(candidate=self.id,state="verified"))
        with patch.object(s.controller,"run",return_value=0):
            with self.assertRaises((ValueError,FileNotFoundError)):
                s.Supervisor(self.job).start()
        self.assertEqual(s.state(self.job)["phase"],"error")

    def test_patch_constraints(self):
        files=tree(self.mod)
        def apply(name,a,b,pos=-1):
            maker.apply(self.mod,dict(edits=[dict(path=name,before=a,after=b,offset=pos)]),files,["keep.ini"])
        for name,text in [("../Test.ini","a"),("keep.ini","$old"),("Test.ini","missing"),("Test.ini","global")]:
            with self.assertRaises(ValueError):
                apply(name,text,"x")
        with self.assertRaises(ValueError):
            apply("test.vb","ffffff","112233",0)
        self.assertEqual(tree(self.mod),files)
        apply("test.vb","00000000","0000803f",0)
        self.assertEqual((self.mod/"test.vb").read_bytes()[:4],bytes.fromhex("0000803f"))
