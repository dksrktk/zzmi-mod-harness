"""Run with no network, live jobs, review authorization or installed files."""
import json
import os
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from storage import WORK
sys.path.insert(0,str(WORK/"costume-harness"))
import execution as e
import harness as h
import test_controller
import test_direction
from common import load,save


class ExactCounts(unittest.TestCase):
    def test_integer_count_with_zero_tolerance(self):
        import convergence,managed_harness
        metric=managed_harness.discrete_metrics(convergence.metric)
        item=dict(unit="count",value=2,target=2,tolerance=0,confidence="high",basis="two wing mounts")
        state={}
        self.assertEqual(metric(state,item,"changed"),"keep")
        self.assertEqual(state["tolerance"],0)
        self.assertEqual(metric({},dict(item,value=1),"changed"),"revise")
        for invalid in (dict(value=1.5),dict(target=-1),dict(basis=""),dict(unit="ratio"),dict(tolerance=-1)):
            with self.assertRaises(ValueError):
                metric({},dict(item,**invalid),"changed")


class Cases(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,CODEX_THREAD_ID="",CODEX_SESSION_ID=""))
        self.original=subprocess.run
        self.enterContext(patch.object(subprocess,"run",side_effect=self.offline))
        self.enterContext(patch.object(e.review,"subscription",return_value=("offline",{})))
        self.requests=[]

    def offline(self,cmd,**opts):
        if cmd[0]!="offline":
            return self.original(cmd,**opts)
        self.assertEqual(cmd[:2],["offline","exec"])
        self.requests.append(opts["input"])
        self.assertNotIn("Users",opts["input"])
        self.assertNotIn(str(self.job),opts["input"])
        self.assertNotIn("file://",opts["input"])
        if self.reply:
            save(opts["cwd"]/"response.json",self.reply)
        return subprocess.CompletedProcess(cmd,0 if self.reply else 1,stderr="offline test")

    def fixture(self):
        case=test_controller.Controller()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.job=case.job
        report=h.evaluate(self.job)
        self.assertTrue(e.ready(report),report["summary"])
        self.packet=report["packet"]
        self.reply=case.verdict(load(self.job/"blind.json"),300)
        return case

    def cli(self,mode,*args):
        with patch.object(sys,"argv",["managed_harness.py",mode,str(self.job),*args]), \
                redirect_stdout(StringIO()) as result,redirect_stderr(StringIO()):
            code=e.invoke(h,self.job,mode)
            return code,json.loads(result.getvalue())

    def review(self,limit="1",stage="first",retry=False):
        return self.cli("h14","--send","independent","--packet",self.packet,
                        "--stage",stage,"--limit",limit,*(["--retry"] if retry else []))

    def test_seed_local_control_and_exact_packet(self):
        self.fixture()
        for _ in range(3):
            code,status=self.cli("control","--wait","0")
            self.assertEqual(status["state"],"await_review")
        self.assertEqual(e.counts(self.job)["started"],{})
        self.assertFalse((self.job/"requests").exists())
        with self.assertRaisesRegex(ValueError,"local control"):
            self.cli("control","--reviewer","once")
        with self.assertRaisesRegex(ValueError,"stage"):
            self.review(stage="final")
        self.assertEqual(self.review()[0],0)
        self.assertEqual(e.counts(self.job)["started"],{"H14":1})
        self.assertEqual(e.counts(self.job)["received"],{"H14":1})
        self.assertEqual(load(self.job/"requests"/(self.packet+".json"))["state"],"clear")
        with self.assertRaises(ValueError):
            self.review(limit="2")
        self.assertEqual(len(self.requests),1)

    def test_seed_edited_after_packet(self):
        case=self.fixture()
        current=e.snapshot(self.job)
        self.assertEqual(self.cli("view-target",current)[1]["mod"],str(case.f.work))
        with self.assertRaisesRegex(ValueError,"stale viewer"):
            self.cli("view-target","obsolete")
        (case.f.work/"surface.jpg").write_bytes(b"user edit")
        with self.assertRaisesRegex(ValueError,"stale viewer"):
            self.cli("view-target",current)
        with self.assertRaisesRegex(ValueError,"changed candidate"):
            self.review()
        self.assertFalse(self.requests)

    def test_review_error_requires_new_allowance(self):
        self.fixture()
        self.reply=None
        self.assertEqual(self.review()[0],2)
        with self.assertRaisesRegex(ValueError,"exhausted"):
            self.review(retry=True)
        with self.assertRaisesRegex(ValueError,"already requested"):
            self.review(limit="2")
        self.assertEqual(len(self.requests),1)
        self.assertEqual(e.counts(self.job)["received"],{})

    def test_login_failure_is_not_a_review(self):
        self.fixture()
        with patch.object(e.review,"subscription",side_effect=ValueError("offline login")):
            self.assertEqual(self.review()[0],2)
        self.assertFalse(e.events(self.job))
        self.assertEqual(e.run_limits.read(self.job)["calls"],0)
        self.assertEqual(self.review(retry=True)[0],0)

    def test_approval_hold_allows_measure_and_local_checks(self):
        self.fixture()
        code,hold=self.cli("defer","independent","unapproved packet")
        self.assertEqual(code,2)
        self.assertEqual(hold["localChecks"]["H13"],"clear")
        self.assertFalse(hold["H14"]["readyForPreflight"])
        with self.assertRaisesRegex(ValueError,"approval_blocked"):
            self.review()
        code,data=self.cli("measure")
        self.assertTrue(Path(data["draft"]).is_file())
        self.assertEqual(data["maps"],1)
        self.assertEqual(data["errors"],{"waist":"no plane specified"})
        self.assertEqual(self.cli("control","--wait","0")[1]["state"],"await_review")
        self.assertEqual(self.cli("permissions")[1]["blocked"]["independent"]["state"],"approval_blocked")
        self.assertFalse(self.requests)
        self.assertEqual(self.cli("h14","--send","independent","--packet",self.packet,
            "--stage","first","--limit","1","--resolved","fixture approval for this exact packet")[0],0)
        self.assertFalse(self.cli("permissions")[1]["H14"]["readyForPreflight"])

    def test_h13_is_separate(self):
        case=test_direction.ArtDirection()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.job=case.job
        self.cli("control","--wait","0")
        self.assertFalse(case.calls)
        with self.assertRaises(ValueError):
            self.cli("direct","--send","independent")
        code,data=self.cli("direct","--send","comparison")
        self.assertEqual(code,0)
        self.assertTrue(case.calls)
        self.assertTrue(data["direction"])
        self.assertFalse((self.job/"requests").exists())

    def test_public_survey_and_supervisor_have_no_h14_authority(self):
        self.job=Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent)))
        self.reply={"verdict":"test"}
        with e.guarded("references"):
            with e.run_limits.reserve(self.job,"wear-intake",20):
                e.review.ask("reference",[],{},20,text_only=True)
            with self.assertRaises(ValueError),e.run_limits.reserve(self.job,"maker",20):
                self.fail()
        with e.guarded("production"):
            with self.assertRaises(ValueError),e.run_limits.reserve(self.job,"H14",20):
                self.fail()
            with e.run_limits.reserve(self.job,"critic",20):
                e.review.ask("comparison",[],{},20,text_only=True)
            with e.run_limits.reserve(self.job,"maker",20):
                root=self.job/"maker"
                save(root/"task.json",dict(views=[]))
                save(root/"schema.json",{})
                with patch.object(subprocess,"Popen") as launch:
                    e.maker.subprocess.Popen(["offline","exec"],cwd=root)
                    launch.assert_called_once()
                    save(root/"handoff.json",{})
        self.assertEqual(e.counts(self.job)["received"],{"wear-intake":1,"critic":1,"maker":1})

    def test_local_mode_has_no_network_authority(self):
        self.job=Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent)))
        with e.guarded(None):
            for role in ("wear-intake","select","critic","director","maker","sculpt","H14"):
                with self.assertRaises(ValueError),e.run_limits.reserve(self.job,role,20):
                    self.fail(role)
        self.assertFalse(e.events(self.job))
        self.assertFalse((self.job/"usage.json").exists())

    def test_no_event_on_outer_denial_and_no_charge_on_spawn_error(self):
        self.job=Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent)))
        e.defer(self.job,"references","unapproved transfer")
        for scope in ("references","comparison","production"):
            with e.guarded(scope):
                with self.assertRaises(ValueError),e.run_limits.reserve(self.job,"plan",20):
                    self.fail()
        self.assertFalse(e.events(self.job))
        with e.guarded("comparison"),patch.object(subprocess,"run",side_effect=PermissionError):
            with self.assertRaises(PermissionError),e.run_limits.reserve(self.job,"critic",20):
                e.review.ask("test",[],{},20,text_only=True)
        self.assertEqual(e.events(self.job)[0]["state"],"not_started")
        self.assertFalse(e.counts(self.job)["started"])

    def test_cissia_limit_and_sanitized_transport(self):
        self.job=Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent)))
        self.reply={"verdict":"test"}
        private=json.dumps(dict(references=['C:/Users/name/file.jpg',r"D:\Users\job\photo.png",
            "file:///Users/name","/home/name/private",r"\\Users\share\file","http://localhost:9988/x"]))
        with e.guarded("comparison"):
            for i in range(3):
                with e.run_limits.reserve(self.job,"critic",20):
                    e.review.ask(private,[],{},20,text_only=True)
            with self.assertRaisesRegex(ValueError,"three identical"),e.run_limits.reserve(self.job,"critic",20):
                e.review.ask(private,[],{},20,text_only=True)
            with self.assertRaisesRegex(ValueError,"permission"),e.run_limits.reserve(self.job,"H14",20):
                self.fail("unauthorized review")
            with self.assertRaisesRegex(ValueError,"unsafe"),e.run_limits.reserve(self.job,"critic",20):
                e.review.ask("API_KEY=fake",[],{},20,text_only=True)
        self.assertEqual(len(self.requests),3)
        self.assertEqual(e.run_limits.read(self.job)["calls"],3)
        self.assertEqual(json.loads(self.requests[0])["references"],["[local]"]*6)


if __name__=="__main__":
    unittest.main()
