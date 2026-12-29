"""Refinement runs on disposable local copies, never installed mods."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from common import ROOT, load, save, sha, tree
import harness as h
import stop_guard as guard
from test_harness import fixture, MEDIA


class NewRevision(unittest.TestCase):
    def test_scene_only_baseline(self):
        with TemporaryDirectory(dir=ROOT) as folder:
            root=Path(folder)
            spec,_,mod,_=fixture(root)
            base=root/"scene"
            base.mkdir()
            (base/"original.blend").write_bytes(b"source")
            spec.pop("install")
            spec.update(baseline=str(base),protect=[])
            first=root/"first"
            h.initialize(first,spec)
            before=h.bind(first,mod)
            spec.update(goal="recheck the latest assembly")
            next_job=root/"second"
            info=h.initialize(next_job,spec,previous=first)
            self.assertEqual(load(next_job/"parent.json")["candidate"],before)
            self.assertEqual(tree(info["work"]),tree(mod))
            self.assertNotEqual(info["candidate"],before)
            self.assertFalse((next_job/"result.json").exists())
            (next_job/"work"/"surface.jpg").unlink()
            with self.assertRaisesRegex(ValueError,"discard previous edits"):
                h.bind(next_job,next_job/"work")
            with self.assertRaisesRegex(ValueError,"different revision lineage"):
                h.initialize(root/"other",dict(spec,outfit="Other"),previous=first)
            (mod/"surface.jpg").write_bytes(b"edit")
            with self.assertRaisesRegex(ValueError,"bind the latest"):
                h.initialize(root/"changed",spec,previous=first)
            save(first/"superseded.json",dict(job=str(next_job)))
            with self.assertRaisesRegex(ValueError,"not the latest"):
                h.initialize(root/"stale",spec,previous=first)


class Refine(unittest.TestCase):
    def test_generated_panel_preserves_cycle(self):
        import refine
        from common import Checks
        with TemporaryDirectory() as folder:
            base = Path(folder)/"old.ini"
            ini = Path(folder)/"new.ini"
            spec = dict(baseline=folder,ini=base.name,toggles=[
                dict(binding="KeyLook",var="$look",values=[1,0,2])])
            key = "[KeyLook]\ncondition = $seen == 1\nkey = no_modifiers 1\n"
            base.write_text(key+"type = cycle\n$look = 1, 0, 2\n")
            merged = (key+"run = CommandListZPanelPart1\n[CommandListZPanelPart1]\n"
                      "if $look == 1\n$look = 0\nelif $look == 0\n$look = 2\n"
                      "else\n$look = 1\nendif\n")
            def check(text):
                ini.write_text(text)
                checks=Checks()
                refine.bindings(checks,spec,ini)
                return checks.rows["H11"][0]["status"]
            self.assertEqual(check(merged),"clear")
            for old,new in [("modifiers 1","modifiers 2"),("$seen == 1","$seen == 0"),
                            ("$look = 2","$look = 1"),("Part1","Part2"),
                            ("$look","$hair"),("endif","endif\n$other = 1")]:
                self.assertEqual(check(merged.replace(old,new)), "failed", old)
            spec["panel"] = False
            self.assertEqual(check(merged),"failed")

    def setUp(self):
        d=TemporaryDirectory(dir=ROOT)
        self.addCleanup(d.cleanup)
        self.root=Path(d.name)
        self.enterContext(patch.object(guard,"STATES",self.root/"turns"))
        self.enterContext(patch.dict(os.environ,CODEX_THREAD_ID="refine-test"))
        self.job=self.root/"job"
        self.spec,self.data,self.mod,self.build=fixture(self.root)
        self.base=self.root/"prior"
        shutil.copytree(self.mod,self.base)
        shutil.copyfile(MEDIA/"see1.jpg",self.base/"surface.jpg")
        self.old=tree(self.base)
        self.spec.pop("install")
        self.spec.update(scope="refine",baseline=str(self.base),
            refine=dict(history="previous fitting session",preserve="keep the body and toggle",
                        protect_ranges=[dict(file="test.vb",start=0,end=12)],
                        targets=[dict(part="skirt",view="front",issue="pattern scale",files=["surface.jpg"])]))
        self.shot=self.data["shots"][0]
        self.work=self.job/"work"
        self.event("UserPromptSubmit",prompt="기존 스킨을 하네스 refine으로 개선해줘")
        save(self.root/"spec.json",self.spec)
        info=self.cli("refine",self.root/"spec.json")
        self.assertTrue(info["guard_registered"])
        self.assertEqual(tree(self.work),self.old)
        self.before=info["baseline_candidate"]

    def event(self,kind="Stop",**kw):
        return guard.handle(dict(hook_event_name=kind,session_id="refine-test",
                                 turn_id="t",cwd=str(ROOT),**kw))

    def cli(self,action,*args,code=0):
        if action=="refine":
            args=(*args,"--local-only")
        with patch.object(sys,"argv",["harness.py",action,str(self.job),*map(str,args)]),redirect_stdout(StringIO()) as out:
            self.assertEqual(h.cli(),code,out.getvalue())
        return json.loads(out.getvalue())

    def submit(self,key,old=False):
        path=self.root/("original.jpg" if old else "capture.jpg")
        if old:
            shutil.copyfile(MEDIA/"see1.jpg",path)
        self.shot.update(candidate=key,image=str(path),image_sha=sha(path))
        self.data["candidate"]=key
        self.shot["comparisons"][0].update(status="failed" if old else "clear",
            finding="prior pattern oversized" if old else "new pattern follows pleats",
            change="" if old else "reduced motif size at the hem")
        save(self.job/"measurements.json",self.data)

    def diagnose(self):
        self.submit(self.before,True)
        result=self.cli("run",code=2)
        self.assertEqual(result["next"][0]["action"],"refine",result["next"])
        self.assertFalse(result["allowed"])
        self.assertEqual(result["summary"]["H13"],"failed")
        self.assertFalse((self.job/"blind.json").exists())
        shutil.copyfile(self.mod/"surface.jpg",self.work/"surface.jpg")

    def reviewed(self,build=None):
        key=h.bind(self.job,self.work,build)
        self.submit(key)
        r=h.evaluate(self.job)
        self.assertIsNotNone(r["packet"],r["checks"]["H13"])
        self.assertIn("before",load(self.job/"blind.json")["shots"][0])
        answer=dict(packet=r["packet"],status="clear",reviewer="test-verifier",
                    observations=[dict(part="skirt",view="front",reference="001.jpg",
                                       finding="mock comparison",status="clear",outcome="improved")])
        save(self.root/"reply.json",answer)
        self.cli("review",self.root/"reply.json",code=0 if build else 2)
        return key

    def test_release(self):
        self.assertEqual(self.event()["decision"],"block")
        self.diagnose()
        self.assertIn("기준본",self.event()["reason"])
        self.reviewed()
        with patch.object(h.physics,"generate",return_value=self.build) as gen:
            self.cli("advance",code=2)
            gen.assert_called_once()
        self.assertFalse((self.job/"packages").exists())
        key=self.reviewed(self.build)
        out=self.cli("advance")
        self.assertTrue(Path(out["package"]).is_file())
        self.assertEqual(out["candidate"],key)
        self.assertEqual(tree(self.base),self.old)
        self.assertEqual(self.event(),{})
        self.assertEqual(load(guard.session_file("refine-test"))["mode"],"verified")
        (self.root/"original.jpg").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            guard.final_check(self.job,0)

    def test_review_must_confirm_improvement(self):
        self.diagnose()
        self.reviewed()
        answer=load(self.root/"reply.json")
        for outcome,status in ((None,"incomplete"),("preserved","failed"),("regressed","failed")):
            answer["observations"][0]["outcome"]=outcome
            save(self.job/("review-"+answer["packet"]+".json"),answer)
            r=h.evaluate(self.job)
            self.assertEqual(r["summary"]["H14"],status)
            with self.assertRaises(ValueError):
                h.preflight(self.job,r)

    def test_no_skip_or_unchanged_promotion(self):
        with self.assertRaisesRegex(ValueError,"diagnosis first"):
            h.bind(self.job,self.work)
        with patch.object(h.physics,"generate") as gen:
            result=self.cli("advance",code=2)
            gen.assert_not_called()
        self.assertEqual(result["next"][0]["action"],"diagnose_baseline")
        self.diagnose()
        with self.assertRaisesRegex(ValueError,"already recorded"):
            h.bind(self.job,self.base)
        shutil.copyfile(self.base/"surface.jpg",self.work/"surface.jpg")
        key=h.bind(self.job,self.work)
        self.submit(key)
        r=h.evaluate(self.job)
        self.assertIn("H01",r["blockers"])
        self.assertIn("H01",r["regressions"])
        self.assertEqual(self.event()["decision"],"block")

    def test_preservation_and_views(self):
        self.diagnose()
        ini=self.work/"Test.ini"
        ini.write_text(ini.read_text().replace("no_modifiers 1","no_modifiers 2"))
        (self.work/"keep.ini").write_text("changed")
        with (self.work/"test.vb").open("r+b") as f:
            f.write(b"\x01")
        key=h.bind(self.job,self.work)
        self.shot["camera"]["yaw"]=1
        self.submit(key)
        r=h.evaluate(self.job)
        failures=[row["check"] for rows in r["checks"].values() for row in rows if row["status"]=="failed"]
        self.assertTrue({"protect/keep.ini","protect/test.vb[0:12]","preserve/keyskirt","same view/front"}
                        <=set(failures),failures)
        self.assertIsNone(r["packet"])
        self.assertEqual(tree(self.base),self.old)

    def test_user_control(self):
        for prompt in ("왼쪽 소매만 줄여","refine 모드부터 구현하고 검증해","하네스 없이 기존 의상 개선해",
                       "리파인 모드로 하면 돼?","refine 모드로 하지마"):
            self.assertEqual(guard.classify(prompt),"direct")
        for prompt in ("시드 나들이 refine으로 이어가. 게임에 설치하지 마.",
                       "기존 의상 하네스로 개선해줘","벨리나 원피스 리파인해줘"):
            self.assertEqual(guard.classify(prompt),"refine")
        self.event("UserPromptSubmit",prompt="직접 수정할게")
        self.assertEqual(self.event(),{})
        self.event("UserPromptSubmit",prompt="하네스 이어서 진행")
        self.assertEqual(self.event()["decision"],"block")
        self.event("Interrupt")
        self.assertEqual(self.event(),{})

    def test_capture_reuse_and_stale_diagnosis(self):
        self.diagnose()
        key=h.bind(self.job,self.work)
        shutil.copyfile(self.root/"original.jpg",self.root/"capture.jpg")
        self.submit(key)
        report=h.evaluate(self.job)
        self.assertIn("H13",report["blockers"])
        self.assertIsNone(report["packet"])
        save(self.job/"before.json",{})
        report=h.evaluate(self.job)
        self.assertTrue({"H01","H13"}<=set(report["blockers"]))
        self.assertFalse(report["allowed"])
