"""Negative controls from the first costume run. User/game files are never modified."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import cloth_jobs
from common import Checks, ROOT, load, read, save
import harness as h
import mesh_checks
import release
from test_harness import fixture, write


class Production(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.spec,self.data,self.mod,self.build=fixture(self.root)
        self.mesh=self.spec["mesh"]
        self.job=self.root/"job"
        self.ini=self.mod/"Test.ini"

    def bind(self,build=None):
        if not self.job.exists():
            h.initialize(self.job,self.spec)
        identity=h.bind(self.job,self.mod,build)
        self.data["candidate"]=self.data["shots"][0]["candidate"]=identity
        save(self.job/"measurements.json",self.data)
        return identity

    def test_missing_reference_is_not_zero(self):
        self.spec.pop("mesh")
        self.bind()
        r=h.evaluate(self.job)
        self.assertTrue({"H05","H07","H11"}<=set(r["blockers"]))
        self.assertFalse((self.job/"packages").exists())

    def test_fabricated_zero_counts(self):
        (self.mod/"test.ib").write_bytes(struct.pack("<III",0,2,1))
        self.bind()
        r=h.evaluate(self.job)
        self.assertEqual(r["summary"]["H05"],"failed")
        self.assertTrue(any(x["check"].endswith("/faces") and x["status"]=="failed"
                            for x in r["checks"]["H05"]))

    def test_split_seam_and_duplicate(self):
        draw=self.mesh["draws"][0]
        draw["count"]=6
        ref=Path(self.mesh["root"])
        for folder in (ref,self.mod):
            (folder/"test.ib").write_bytes(struct.pack("<6I",0,1,2,3,4,2))
            offset=0 if folder==ref else .2
            (folder/"test.vb").write_bytes(struct.pack("<15f",0,0,0,1,0,0,0,1,0,1+offset,0,0,1,1,0))
        c=Checks(["H05"])
        mesh_checks.inspect_mesh(c,self.mesh,self.mod,self.spec)
        self.assertTrue(any(x["check"].endswith("/seams") and x["status"]=="failed" for x in c.rows["H05"]))
        for folder in (ref,self.mod):
            (folder/"test.ib").write_bytes(struct.pack("<6I",0,1,2,1,2,0))
        c=Checks(["H05"])
        mesh_checks.inspect_mesh(c,self.mesh,self.mod,self.spec)
        self.assertTrue(any(x["check"].endswith("/duplicates") and x["status"]=="failed" for x in c.rows["H05"]))

    def test_two_good_claimed_samples_do_not_override_geometry(self):
        (self.mod/"test.vb").write_bytes(struct.pack("<9f",0,0,0,1,0,0,0,1,9))
        self.bind()
        r=h.evaluate(self.job)
        self.assertEqual(r["summary"]["H07"],"failed")
        self.assertEqual(r["checks"]["H07"][-1]["evidence"]["excess_gap_count"],1)

    def test_fabricated_transitions(self):
        write(self.ini,read(self.ini).replace("if $skirt == 1","if $skirt == 0"))
        self.bind()
        r=h.evaluate(self.job)
        self.assertEqual(r["summary"]["H11"],"failed")
        self.assertTrue(any(x["check"]=="draw visibility" for x in r["checks"]["H11"]))

    def test_qualified_call_must_really_be_included(self):
        config=self.root/"runtime"
        core=config/"Core"
        core.mkdir(parents=True)
        write(config/"d3dx.ini","[Include]\ninclude = Core\\main.ini")
        write(core/"main.ini","[Include X]\ninclude = commands.ini")
        commands=core/"commands.ini"
        write(commands,"namespace = ZZMI\n[CommandListSetTextures]\n$x = 1")
        write(self.ini,read(self.ini).replace("run = CustomShaderLabDrive","run = CommandList\\ZZMI\\SetTextures"))
        with patch.object(release,"ZZMI",config):
            c=Checks(["H15"])
            release.package(c,self.mod)
            self.assertTrue(c.result()["allowed"])
            write(core/"main.ini","[Include X]\n; include = commands.ini")
            release.package(c,self.mod)
            self.assertFalse(c.result()["allowed"])

    def test_bad_views_stop_review_and_archive(self):
        self.data["shots"][0]["reference_pose"]="different pose"
        self.bind()
        with redirect_stdout(StringIO()):
            self.assertEqual(h.advance(self.job,0),2)
        r=load(self.job/"result.json")
        self.assertIsNone(r["packet"])
        self.assertIn("pose",r["checks"]["H13"][0]["evidence"]["invalid"])
        self.assertIn("H13",[x.get("stage") for x in r["next"]])
        self.assertFalse((self.job/"packages").exists())

    def test_official_export_rejects_modified_zip(self):
        self.spec.update(scope="verify",baseline=str(self.mod))
        self.spec.pop("install")
        self.bind(self.build)
        r=h.evaluate(self.job)
        save(self.job/("review-"+r["packet"]+".json"),dict(packet=r["packet"],status="clear",reviewer="mock",
             observations=[dict(part="skirt",view="front",reference="001.jpg",finding="mock",status="clear")]))
        with redirect_stdout(out:=StringIO()):
            self.assertEqual(h.advance(self.job,0),0)
        path=Path(json.loads(out.getvalue())["package"])
        with ZipFile(path,"a") as z:
            z.writestr("unexpected","x")
        with self.assertRaisesRegex(ValueError,"ZIP contents"):
            h.advance(self.job,0)

    def test_standalone_diagnostic_cannot_approve_integrated_build(self):
        identity=self.bind()
        case=self.root/"motion"
        case.mkdir()
        binding=dict(id=123,folder=str(case),source=str(case/"input.npz"),solver=str(case/"motion.npy"))
        save(self.job/"diagnostics"/identity/"123.json",binding)
        candidate=dict(status="failed",hit_frames=[],peak_frame=15,peak_vertex=1074,peak_mm=62,fail=["peak_mm"])
        save(case/"review/report.json",dict(binding,limits=dict(peak_mm=50),reference=dict(fail=[]),candidate=candidate))
        with patch.object(cloth_jobs,"audit_inputs",return_value=(binding,"succeeded")):
            r=h.evaluate(self.job)
            self.assertEqual(r["summary"]["H09"],"failed")
            evidence=r["clothJobs"]["diagnostic-123"]["details"]
            self.assertEqual(evidence["peak_vertex"],1074)
            self.assertEqual(evidence["violations"][0]["limit"],50)
            candidate.update(status="clear",fail=[],peak_mm=2)
            save(case/"review/report.json",dict(binding,reference=dict(fail=[]),candidate=candidate))
            self.assertEqual(h.evaluate(self.job)["summary"]["H09"],"incomplete")

    def test_generated_mod_must_match_preflight(self):
        self.bind(self.build)
        src=h.candidate(self.job,h.plan(self.job))
        path=self.job/"review-first.json"
        save(path,dict(status="clear"))
        save(self.job/"preflight.json",dict(candidate="prior",plan=src["plan"],packet="first",
             files={"other":"model"},review=h.sha(path)))
        self.assertEqual(h.evaluate(self.job)["summary"]["H10"],"incomplete")

    def test_first_review_starts_one_build_and_invalidates_old_shots(self):
        self.bind()
        r=h.evaluate(self.job)
        save(self.job/("review-"+r["packet"]+".json"),dict(packet=r["packet"],status="clear",reviewer="mock",
             observations=[dict(part="skirt",view="front",reference="001.jpg",finding="test",status="clear")]))
        with patch.object(h.physics,"generate",return_value=self.build) as generate,redirect_stdout(StringIO()):
            self.assertEqual(h.advance(self.job,0),2)
            self.assertEqual(h.advance(self.job,0),2)
            generate.assert_called_once()
        self.assertEqual(load(self.job/"candidate.json")["build"],str(self.build))
        self.assertIsNone(load(self.job/"result.json")["packet"])

    def test_locked_queue_wait_releases_job(self):
        self.bind()
        counts=[]
        def check_unlocked(_):
            self.assertFalse((self.job/"running.lock").exists())
            counts.append(True)
        waiting=dict(h.evaluate(self.job),next=[dict(action="wait")])
        src=h.candidate(self.job,h.plan(self.job))
        with patch.object(h,"evaluate",side_effect=[dict(waiting,candidate=src["id"]),
             dict(waiting,next=[],candidate=src["id"])]),patch.object(h.time,"sleep",side_effect=check_unlocked),redirect_stdout(StringIO()):
            self.assertEqual(h.advance(self.job,30),2)
        self.assertEqual(counts,[True])
