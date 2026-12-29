"""Geometry regression tests. Real jobs are inputs only. Never advance an existing job."""
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from common import Checks, ROOT, load, save, sha
import footwear
import harness as h


class Footwear(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.mod=Path(tmp.name)/"mod"
        self.mod.mkdir()
        self.ref=self.mod.parent/"feet.npz"
        # Two separate feet. No drawn skin is supplied to the audit.
        self.tri=np.array([[0,1,2],[0,2,3],[4,6,5],[4,7,6],[0,4,1],[1,4,5],
                           [1,5,2],[2,5,6],[2,6,3],[3,6,7],[3,7,0],[0,7,4]],dtype="u4")
        f=np.vstack([self.tri,self.tri+8])
        self.p=np.array([[x+t,y,z] for t in (-50,50) for z in (0,32)
                         for x,y in ((-20,-90),(20,-90),(20,60),(-20,60))],dtype="f4")
        np.savez(self.ref,p=self.p,f=f)
        self.shoe=self.p.copy()
        self.shoe[:,0]+=np.sign(self.p[:,0]-np.sign(self.p[:,0])*50)*5
        self.shoe[:,1]+=np.sign(self.p[:,1])*5
        self.shoe[:,2]+=(self.p[:,2]>0)*10-5
        f.tofile(self.mod/"shoe.ib")
        self.layout=dict(scale_mm=1,draws=[dict(part="heels",ib="shoe.ib",vb="shoe.buf",
                         stride=12,format="R32_UINT",count=f.size,first=0,base=0)])
        self.rule=dict(reference=str(self.ref),sha256=sha(self.ref),scale_mm=1,ankle_z_mm=45,
                       toe_limit_mm=7,basis="fixture",coverage="closed")
        self.spec=dict(scope="refine",parts=[dict(id="heels")],footwear=dict(heels=self.rule))

    def run_check(self,want):
        self.shoe.tofile(self.mod/"shoe.buf")
        c=Checks({"H07"})
        self.assertEqual(footwear.check(c,self.layout,self.mod,self.spec),want!="clear")
        self.assertEqual(c.result()["summary"]["H07"],want,c.rows["H07"])
        return c.rows["H07"]

    def test_both_clear(self):
        self.run_check("clear")

    def test_one_foot_hidden_and_flat(self):
        self.shoe[8:,2]+=23
        rows=self.run_check("failed")
        self.assertTrue(all(r["status"]=="clear" for r in rows if "-X" in r["check"]))
        self.assertIn("footwear/heels/+X/sections",[r["check"] for r in rows if r["status"]=="failed"])

    def test_overlong_toe(self):
        self.shoe[self.shoe[:,1]<0,1]-=70
        rows=self.run_check("failed")
        self.assertEqual(sum(r["status"]=="failed" and "extension" in r["check"] for r in rows),2)

    def test_missing_side(self):
        self.layout["draws"][0]["count"]=self.tri.size
        self.run_check("incomplete")

    def test_stale_or_absent_foot(self):
        self.rule["sha256"]="0"*64
        self.run_check("incomplete")
        del self.spec["footwear"]
        self.run_check("incomplete")

    def test_joint_pose(self):
        p=self.p[:8].astype(float)
        r=dict(ankle_mm=[-50,0,0],ankle_deg=15,toe_mm=[-50,-40,0],toe_deg=-15)
        w=(p[:,1]<0).astype(float)
        with self.assertRaises(ValueError):
            footwear.posed(p,r,None)
        q=footwear.posed(p,r,w)
        self.assertAlmostEqual(np.linalg.norm(q[0]-q[4]),32)
        self.assertAlmostEqual(np.linalg.norm(q[2]-q[6]),32)

    def test_views_and_part_recognition(self):
        for shape in ("금장 구두","메리제인","롱부츠","하이힐","펌프스","leather boots"):
            spec=dict(scope="new",parts=[dict(id="outfit",construction=dict(shape=shape))])
            self.assertEqual(footwear.required(spec),{"outfit"})
        shots=[dict(camera=dict(yaw=y,pitch=p),regions=[dict(part="heels")])
               for y,p in [(0,0),(math.pi/2,0),(-.7,0),(0,1.4)]]
        for group,want in ((shots,"clear"),(shots[:3],"incomplete"),(shots[2:3]*4,"incomplete")):
            c=Checks({"H13"})
            footwear.views(c,{"heels"},group)
            self.assertEqual(c.result()["summary"]["H13"],want)

    def test_review_cannot_bypass_footwear(self):
        from test_harness import fixture
        root=self.mod.parent
        spec,data,mod,build=fixture(root)
        spec["parts"][0]["construction"]["shape"]="금장 구두"
        job=root/"job"
        h.initialize(job,spec)
        key=h.bind(job,mod,build)
        data["candidate"]=data["shots"][0]["candidate"]=key
        save(job/"measurements.json",data)
        report=h.evaluate(job)
        self.assertEqual(report["summary"]["H07"],"incomplete")
        self.assertIn("footwear geometry",[r["check"] for r in report["checks"]["H13"]])
        self.assertFalse(report["packet"])
        self.assertFalse(report["allowed"])
        with self.assertRaises(ValueError):
            h.preflight(job,report)

    def test_velina_open_instep_real_buffers(self):
        job=ROOT.parent/"refine-velina-sweater/combined"
        if not (job/"candidate.json").exists():
            self.skipTest("local Mary Jane archive absent")
        src=load(job/"candidate.json")
        if not src["id"].startswith("5658a2e1ee"):
            self.skipTest("archived candidate replaced")
        spec=h.plan(job)["spec"]
        base=Path(spec["baseline"])
        np.savez(self.ref,p=np.fromfile(base/"LegsPosition.buf","10f")[:,:3],
                 f=np.fromfile(base/"LegsA.ib","3I")[:75738//3])
        self.rule.update(sha256=sha(self.ref),scale_mm=1000,ankle_z_mm=135,
                         coverage="toe_box",toe_limit_mm=32,basis="retained Mary Jane toe")
        spec["footwear"]={"heels":self.rule}
        c=Checks({"H07"})
        self.assertFalse(footwear.check(c,src["mesh"],Path(src["mod"]),spec))
        self.assertEqual(len(c.rows["H07"]),6)

    def test_robin_real_buffers(self):
        job=ROOT.parent/"refine-robin-magical/job-panel"
        path=ROOT.parent/"leeuw-fitting/Robin.npz"
        if not path.exists() or not (job/"candidate.json").exists():
            self.skipTest("local Robin archive absent")
        src=load(job/"candidate.json")
        if not src["id"].startswith("a12f797615"):
            self.skipTest("archived candidate replaced")
        # Deliberately allow the entire measured toe extension. Geometry must still fail.
        rule=dict(reference=str(path),sha256=sha(path),scale_mm=1000,ankle_z_mm=160,
                  coverage="closed",toe_limit_mm=66.4,basis="diagnostic upper bound only")
        save(self.mod/"rule.json",dict(heels=rule))
        proc=subprocess.run([sys.executable,"-B","-X","utf8",str(ROOT/"harness.py"),"feet",
                             str(job),str(self.mod/"rule.json")],capture_output=True,encoding="utf8")
        self.assertEqual(proc.returncode,2,proc.stderr)
        result=json.loads(proc.stdout)
        self.assertEqual(result["H07"],"failed")
        for side in ("-X","+X"):
            rows={r["check"].split("/")[-1]:r for r in result["checks"] if side in r["check"]}
            self.assertEqual(rows["toe extension"]["status"],"clear")
            self.assertEqual(rows["sections"]["status"],"failed")
            self.assertGreater(rows["hidden skin"]["evidence"]["crossing_triangles"],0)
            ball=rows["sections"]["evidence"]["samples"][6]
            self.assertGreater(ball["sole_above_foot_mm"],20)
            self.assertGreater(ball["thickness_deficit_mm"],9)
