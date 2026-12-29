"""No CLI login or GPU needed. Real draw/measurement IO with simulated external boundaries."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import numpy as np

from common import ROOT,load,save,sha,tree
import harness as h
import recapture
import sculpt
import supervisor
from test_harness import fixture


class SculptTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ,CODEX_THREAD_ID="",CODEX_SESSION_ID=""))
        self.root=Path(tmp.name)
        self.job=self.root/"job"
        self.spec,self.data,self.mod,_=fixture(self.root)
        self.spec["mesh"]["scale_mm"]=1000
        self.spec.update(sculpt=dict(character="test",part="skirt",only=True,limit=2,
                            references=["001.jpg"],cameras={"front":{},"angle":{"yaw":1}}))
        self.initial=tree(self.mod)
        self.count=0

    def prepare(self):
        h.initialize(self.job,self.spec)
        self.key=h.bind(self.job,self.mod)
        self.src=h.candidate(self.job,h.plan(self.job))
        self.enterContext(patch.object(recapture,"capture",side_effect=self.render))

    def render(self,folder,src,character,cameras,stop):
        self.assertFalse(stop())
        folder.mkdir(parents=True)
        shots={}
        for key,cam in cameras.items():
            file=folder/(key+".test")
            file.write_text(key+src["id"])
            shots[key]=dict(candidate=src["id"],camera=cam,image=str(file),image_sha=sha(file),
                            viewer="nahida",meshes=2,triangles=2)
        return shots

    def queue(self,job,src,folder,stop,record):
        self.count+=1
        vertices=np.load(folder/"input.npz")["vertices"]
        vertices[:,2]+=.001*load(folder/"brush.json")["op"]["shift"][2]
        np.save(folder/"edited.npy",vertices)
        save(folder/"blender.json",dict(simulated=True))
        return self.count

    def run_trial(self,progress,interrupt=False,reverse=False):
        self.prepare()
        def judge(prompt,images,schema,timeout,**kw):
            nonlocal interrupt
            self.assertFalse(kw["cancel"]())
            if interrupt:
                interrupt=False
                raise ValueError("unexpected maker exit")
            self.assertEqual(set(schema["properties"]["observations"]["properties"]),{"front","angle"})
            v=dict(x=0,y=0,z=0)
            step=progress[self.count]
            return dict(action="match" if step=="same" else "revise",progress=step,reason="test",preserve="test",hanging="fixed",
                        observations=dict(front="test",angle="test"),pivot=v,radius=0,rotate=v,
                        shift=dict(v,z=-1 if reverse and self.count else 1),
                        scale=dict(x=1,y=1,z=1))
        with patch.object(sculpt,"enqueue",self.queue),patch.object(sculpt.d.subscription_review,"ask",judge):
            return supervisor.Supervisor(self.job).start()

    def test_three_assessments_and_two_edits(self):
        self.assertEqual(self.run_trial(["initial","better","same"]),"sculpt_match")
        trail=load(self.job/"sculpt.json")["history"]
        self.assertEqual(len(trail),3)
        self.assertEqual(trail[1]["candidate"],trail[0]["output"])
        self.assertEqual(trail[1]["output"],trail[2]["candidate"])
        self.assertEqual(self.initial,tree(self.mod))
        self.assertFalse((self.job/"packages").exists())

    def test_bound_and_regression(self):
        self.assertEqual(self.run_trial(["initial","better","better"]),"sculpt_limit")
        self.assertEqual(self.count,2)

    def test_two_reduced_drafts_from_one_source(self):
        with patch.object(sculpt.convergence,"blind",return_value=dict(selected="variant-0")) as compare:
            self.assertEqual(self.run_trial(["initial","better",None,"same"],reverse=True),"sculpt_match")
        panels=compare.call_args.args[2]
        self.assertEqual(len({sha(v[0]) for v in panels.values()}),3)
        row=load(self.job/"sculpt.json")["history"][1]
        self.assertEqual(row["applied"]["shift"][2],-.25)
        self.assertEqual(len({load(p/"brush.json")["candidate"] for p in Path(row["folder"]).glob("variant-*")}),1)
        self.assertEqual(self.initial,tree(self.mod))

    def test_relaunch_after_missing_judgment(self):
        self.assertEqual(self.run_trial(["initial","same"],True),"sculpt_match")
        self.assertEqual(load(self.job/"usage.json")["calls"],3)

    def test_disconnected_hanging_and_bead(self):
        positions=np.array([[-100,0,0],[100,0,0],[0,0,0],[0,0,-1],[1,0,-1],
                            [0,1,-70],[0,0,-70],[1,0,-71],[0,1,-70]],float)
        items=sculpt.pendants(positions,np.arange(9).reshape(-1,3))
        self.assertEqual(len(items),1)
        self.assertEqual(set(items[0]["ids"]),set(range(3,9)))

    def test_regression_stops(self):
        self.assertEqual(self.run_trial(["initial","worse"]),"sculpt_regression")
        self.assertEqual(self.count,1)

    def test_protected_and_shared_draw(self):
        self.spec["protect"].append("test.vb")
        self.assertEqual(self.run_trial([]),"manual_protection")
        self.src["mesh"]["draws"][1]["vb"]="test.vb"
        with self.assertRaisesRegex(ValueError,"shared vertex"):
            sculpt.geometry(self.src,"skirt")

    def test_inverted_or_noop_export_rejected(self):
        self.prepare()
        _,ids,_,tri,raw=sculpt.geometry(self.src,"skirt")
        with self.assertRaisesRegex(ValueError,"inverted"):
            sculpt.check_vertices(raw[ids],raw[ids][::-1],tri,raw[ids])
        with self.assertRaisesRegex(ValueError,"negligible"):
            sculpt.check_vertices(raw[ids],raw[ids],tri,raw[ids])

    def test_refine_protected_bytes(self):
        self.spec.update(refine=dict(protect_ranges=[dict(file="test.vb",start=0,end=12)]))
        with self.assertRaisesRegex(ValueError,"protected range"):
            self.run_trial(["initial"])
        self.assertEqual(self.key,load(self.job/"candidate.json")["id"])

    def test_capture_is_fresh(self):
        self.spec.update(direction=True,viewer=dict(character="test",shots=self.data["shots"]))
        self.prepare()
        save(self.job/"measurements.json",dict(candidate="old",invented="stale"))
        args=(self.job,h.plan(self.job),self.src,lambda:False)
        self.assertTrue(recapture.refresh(*args))
        self.assertFalse(recapture.refresh(*args))
        data=load(self.job/"measurements.json")
        self.assertNotIn("invented",data)
        self.assertNotIn("status",data["shots"][0])
        self.assertNotIn("finding",data["shots"][0]["comparisons"][0])
        self.assertEqual(data["shots"][0]["candidate"],self.key)

    def test_cancelled_capture_does_not_replace_user_input(self):
        self.spec.update(direction=True,viewer=dict(character="test",shots=self.data["shots"]))
        self.prepare()
        current=dict(candidate=self.key,shots=[],note="user")
        def changed(*args):
            result=self.render(*args)
            save(self.job/"measurements.json",current)
            return result
        with patch.object(recapture,"capture",side_effect=changed):
            with self.assertRaisesRegex(ValueError,"measurements changed"):
                recapture.refresh(self.job,h.plan(self.job),self.src,lambda:False)
        self.assertEqual(load(self.job/"measurements.json"),current)
