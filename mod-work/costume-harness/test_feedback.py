"""Local edits can be checked independently of any running production jobs."""
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from common import ROOT, Checks, load, save, tree
import garment
import harness as h
import inspection
import physics
import release
from test_harness import fixture, write


class Feedback(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.spec,self.data,self.mod,self.build = fixture(self.root)
        self.job = self.root/"job"
        self.edit = self.root/"edit"
        self.spec.pop("install")
        self.spec.update(scope="verify",baseline=str(self.mod))
        shutil.copytree(self.mod,self.edit)

    def test_manual_while_jobs_locked(self):
        other = self.root/"other"
        h.initialize(self.job,self.spec)
        h.initialize(other,self.spec)
        h.bind(self.job,self.mod,self.build)
        h.bind(other,self.edit)
        original = tree(self.job),tree(other),tree(self.mod)
        shutil.copyfile(self.spec["source"],self.edit/"surface.jpg")
        with release.lock(self.job/"running.lock"), release.lock(other/"running.lock"):
            cmd = [sys.executable,"-B","-X","utf8",ROOT/"harness.py","diff",self.mod,self.edit,
                   "--allow","surface.jpg"]
            p = subprocess.run(cmd,capture_output=True,encoding="utf8")
            self.assertEqual(p.returncode,0,p.stderr)
            self.assertIn("surface.jpg",p.stdout)
            write(self.edit/"keep.ini","unexpected")
            p = subprocess.run(cmd,capture_output=True,encoding="utf8")
            self.assertEqual(p.returncode,2,p.stderr)
            self.assertIn("keep.ini",p.stdout)
        self.assertEqual(original,(tree(self.job),tree(other),tree(self.mod)))
        self.assertEqual(h.evaluate(other)["summary"]["H01"],"failed")

    def test_recheck_current_without_reusing_review(self):
        h.initialize(self.job,self.spec)
        key = h.bind(self.job,self.edit,self.build)
        self.data["candidate"] = self.data["shots"][0]["candidate"] = key
        save(self.job/"measurements.json",self.data)
        r = h.evaluate(self.job)
        self.assertEqual(r["blockers"],["H14"])
        save(self.job/("review-"+r["packet"]+".json"),dict(packet=r["packet"],reviewer="mock",
             status="clear",observations=[dict(part="skirt",view="front",reference="001.jpg",
             finding="test",status="clear")]))
        self.assertTrue(h.evaluate(self.job)["allowed"])
        shutil.copyfile(self.spec["source"],self.edit/"surface.jpg")
        self.assertNotEqual(key,h.bind(self.job,self.edit,self.build))
        r = h.evaluate(self.job)
        self.assertTrue({"H01","H10","H13","H14"}<=set(r["blockers"]))
        self.assertIsNone(r["packet"])

    def test_survey_archive(self):
        archive = self.root/"refs.zip"
        with ZipFile(archive,"w") as z:
            for name in ["a.jpg","b.jpg","<test>/c.jpg"]:
                z.write(self.spec["source"],name)
            z.writestr("bad.jpg",b"broken")
        self.spec["source"] = str(archive)
        h.initialize(self.job,self.spec)
        labels = load(self.job/"sources.json")
        labels[0]["outfit"]="manual"
        save(self.job/"sources.json",labels)
        r = inspection.survey(self.job,h.plan(self.job))
        self.assertEqual((r["total"],r["unclassified"]),(4,3))
        self.assertEqual(list(r["errors"]),["bad.jpg"])
        self.assertEqual(load(self.job/"sources.json"),labels)
        rows = load(self.job/"survey.json")["media"]
        self.assertEqual(sum("duplicate_of" in x for x in rows),2)
        self.assertIn("&lt;test&gt;",(self.job/"survey.html").read_text("utf8"))

    def test_buffer_measurements(self):
        for folder,width in [(self.mod,2),(self.edit,4)]:
            (folder/"test.ib").write_bytes(struct.pack("<6I",0,1,2,1,2,3))
            (folder/"test.vb").write_bytes(struct.pack("<12f",0,0,-1,width,0,1,0,2,1,width,2,-1))
        draw = dict(self.data["layers"][0]["draw"],count=6)
        plane = dict(origin_mm=[0]*3,axes=[[1,0,0],[0,1,0],[0,0,1]],scale_mm=1,half_size_mm=[10,10])
        rule = self.spec["regions"]["waist"]
        rule.update(draw=draw,plane=plane,width_mm=[3,5],depth_mm=[1,3])
        self.spec["body_sections"] = dict(thorax=dict(draw=draw,plane=plane,axis="width_mm"))
        self.spec["body_mm"]["thorax"]=[3,5]
        h.initialize(self.job,self.spec)
        h.bind(self.job,self.edit)
        frozen = h.plan(self.job)
        save(self.job/"measurements.json",self.data)
        r = inspection.measure(self.job,frozen,h.candidate(self.job,frozen))
        self.assertFalse(r["errors"])
        self.assertEqual((r["maps"],r["body"]),(1,1))
        self.assertEqual(load(self.job/"measurements.json"),self.data)
        draft = load(r["draft"])
        self.data["regions"][0].update(draft["regions"][0])
        self.data["body"]["measurements"].update(draft["body"]["measurements"])
        self.assertEqual(draft["regions"][0]["before_width_mm"],2)
        self.assertEqual(draft["body"]["measurements"]["thorax"],4)
        def check():
            c = Checks(["H03","H07"])
            garment.body(c,self.spec,self.data,self.edit)
            garment.fit(c,self.spec,self.data,self.edit)
            return c.result()["blockers"]
        self.assertFalse(check())
        self.data["regions"][0]["before_width_mm"]=3
        self.data["body"]["measurements"]["thorax"]=3
        self.assertEqual(check(),["H03","H07"])
        diff = inspection.diff(self.mod,self.edit,["test.vb"],self.spec["regions"])
        self.assertEqual(diff["regions"][0]["delta_width_mm"],2)
        self.assertFalse(diff["unexpected"])

    def test_readonly_and_overlap(self):
        with self.assertRaisesRegex(ValueError,"read-only"):
            h.initialize(self.job,dict(self.spec,install=dict(root="",name="")))
        with self.assertRaisesRegex(ValueError,"inside input"):
            h.initialize(self.mod/"job",self.spec)
        self.assertFalse((self.mod/"job").exists())

    def test_generator_resume_after_interruption(self):
        self.job.mkdir()
        lab = self.root/"lab"
        out = lab/"game-builds"/"fixture"
        shutil.copytree(self.build,out)
        with patch.object(physics,"LAB",lab), patch.object(physics.subprocess,"run") as run:
            import json
            run.return_value = subprocess.CompletedProcess([],2,json.dumps({"game":{"output":str(out)}}),"")
            self.assertEqual(physics.generate(self.job,self.mod),out)
            self.assertEqual(physics.generate(self.job,self.mod),out)
            self.assertEqual(run.call_count,1)
            run.side_effect = OSError("interrupted")
            with self.assertRaises(OSError):
                physics.generate(self.job,self.edit)
            with self.assertRaisesRegex(ValueError,"unfinished generation"):
                physics.generate(self.job,self.edit)
            self.assertEqual(run.call_count,2)
