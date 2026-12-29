"""Closed-pump fitter and controller regression against the real, unmodified export."""
from argparse import Namespace
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import numpy as np

from common import ROOT, load, save, tree
import harness as h
import controller
import shoe_fit as fit


class Pump(unittest.TestCase):
    def test_passing_mary_janes_are_fitted_before_first_evaluation(self):
        old=ROOT.parent/"refine-velina-sweater/combined"
        ref=fit.LIBRARY.parent/"Velina.npz"
        if not (old/"candidate.json").exists() or not ref.exists():
            self.skipTest("local Mary Jane archive absent")
        src=load(old/"candidate.json")
        if not src["id"].startswith("5658a2e1ee"):
            self.skipTest("local source replaced")
        rule=dict(coverage="toe_box",ankle_z_mm=135,scale_mm=1000,reference=str(ref),
                  sha256=h.sha(ref),toe_limit_mm=32,basis="Mary Jane toe cap")
        spec=dict(h.plan(old)["spec"],scope="new",footwear={"heels":rule})
        spec.pop("install",None)
        with TemporaryDirectory(dir=ROOT) as tmp:
            job=Path(tmp)/"job"
            h.initialize(job,spec)
            first=h.bind(job,src["mod"],mesh=src["mesh"])
            args=Namespace(action="control",wait=0,until=None,clear_deadline=False,release_held=[],
                           reviewer="manual",panel_config=None)
            with patch.object(controller,"stopped",return_value=False),redirect_stdout(StringIO()):
                self.assertEqual(controller.run(h,job,args),2)
            latest=h.candidate(job,h.plan(job))
            receipt=load(job/"shoe-fits"/(latest["id"]+".json"))
            self.assertEqual(receipt["source"],first)
            log=load(receipt["reports"]["heels"])
            self.assertTrue(log["passed"])
            self.assertNotIn("LegsTexCoord.buf",log["changed"])
            self.assertEqual(tree(src["mod"]),src["files"])
            self.assertEqual(load(job/"result.json")["candidate"],latest["id"])
            with patch.object(fit,"fit",side_effect=AssertionError("repeated fit")):
                self.assertEqual(controller.prepare_shoes(h,job,h.plan(job),latest,None,None),latest)
            save(receipt["reports"]["heels"],{})
            self.assertFalse(h.footwear.fitted(job,latest,{"heels"}))

    def test_only_production_target_is_automatic(self):
        spec=dict(scope="refine",parts=[dict(id="shoes")],refine=dict(targets=[dict(part="skirt")]))
        self.assertFalse(h.footwear.production_parts(spec,{}))
        spec["refine"]["targets"].append(dict(part="shoes"))
        self.assertEqual(h.footwear.production_parts(spec,{}),{"shoes"})
        for src in (dict(diagnostic=True),dict(build="existing")):
            self.assertFalse(h.footwear.production_parts(spec,src))
        for scope in ("panel","verify","material","diagnose"):
            self.assertFalse(h.footwear.production_parts(dict(spec,scope=scope),{}))

    def test_invalid_library_key(self):
        with self.assertRaises(KeyError):
            fit.library(dict(library="../unrelated"))

    def test_twisted_seam(self):
        t=np.linspace(0,2*np.pi,73)
        loop=np.stack((25*np.sin(t),80*np.cos(t),np.cos(t*2+1)*20),axis=1)
        ring=fit.ribbon(loop,np.empty((73,8,3)),1.2)
        np.testing.assert_allclose(ring[0],ring[-1])
        np.testing.assert_allclose(ring[:,0],ring[:,-1])
        np.testing.assert_allclose(np.linalg.norm(ring-loop[:,None],axis=2),1.2)

    def archive(self):
        job=ROOT.parent/"refine-robin-magical/job-panel"
        config=ROOT.parent/"robin-shoe-fit/fit.json"
        if not config.exists() or not (job/"candidate.json").exists():
            self.skipTest("local pump archive absent")
        self.rule=load(config)
        self.src=load(job/"candidate.json")
        if self.src["id"]!=self.rule["candidate"]:
            self.skipTest("archived Robin candidate replaced")
        tmp=TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        return h.plan(job)["spec"]

    def test_invalid_inputs_never_publish(self):
        self.archive()
        out=self.root/"fit"
        for fields in (dict(candidate="stale"),dict(donor_sha256="changed"),
                       dict(sides={}),dict(coverage="open")):
            with self.subTest(fields=fields),self.assertRaises(ValueError):
                fit.fit(self.src,dict(self.rule,**fields),out)
            self.assertFalse(out.exists())
        with self.assertRaises(ValueError):
            fit.fit(self.src,self.rule,self.root)
        self.assertEqual(tree(self.src["mod"]),self.src["files"])

    def test_control_refits_both_feet_from_real_draws(self):
        spec=self.archive()
        fixed={k:self.rule[k] for k in ("reference","sha256","ankle_z_mm","scale_mm",
                                        "coverage","toe_limit_mm","basis")}
        spec.update(scope="new",footwear={"heels":fixed})
        job=self.root/"job"
        h.initialize(job,spec)
        old=h.bind(job,self.src["mod"],mesh=self.src["mesh"])
        config=self.root/"fit.json"
        save(config,dict(self.rule,candidate=old))
        args=Namespace(action="control",wait=0,until=None,clear_deadline=False,release_held=[],
                       shoe_config=config,reviewer="manual",panel_config=None)
        before=h.evaluate(job)
        self.assertEqual(sum(r["status"]=="failed" and r["check"].startswith("footwear/")
                             for r in before["checks"]["H07"]),6)
        with patch.object(controller,"stopped",return_value=True),redirect_stdout(StringIO()):
            self.assertEqual(controller.run(h,job,args),2)
        self.assertEqual(load(job/"candidate.json")["id"],old)
        with patch.object(controller,"stopped",return_value=False),redirect_stdout(StringIO()):
            self.assertEqual(controller.run(h,job,args),2)  # still needs visual review and measurements
        current=load(job/"candidate.json")
        self.assertNotEqual(current["id"],old)
        mod=Path(current["mod"])
        report=load(job/"result.json")
        self.assertEqual(report["candidate"],current["id"])
        self.assertFalse(report["allowed"])
        checks=[r for r in report["checks"]["H07"] if r["check"].startswith("footwear/")]
        self.assertEqual([r["status"] for r in checks],["clear"]*6)
        log=load(mod.parent/"shoe-fit.json")
        self.assertTrue(log["passed"])
        self.assertEqual(log["source"],old)
        self.assertEqual(log["files"],tree(mod))
        self.assertEqual(self.src["files"],tree(self.src["mod"]))
        self.assertEqual(len(log["changed"]),3)
        for key in ("-X","+X"):
            poses=log["checks"][key]["synthetic"]
            self.assertEqual([r["crossings"] for r in poses],[0]*8)
            section=next(r for r in checks if r["check"].endswith(key+"/sections"))
            self.assertEqual(len(section["evidence"]["samples"]),18)
        ids=np.concatenate([idx for side in self.rule["sides"].values() for idx in fit.patch_list(side)])
        for name,width in (("RobinBodyPosition.buf",40),("RobinBodyBlend.buf",32),("RobinBodyTexcoord.buf",24)):
            a=np.fromfile(Path(self.src["mod"])/name,"u1").reshape(-1,width)
            b=np.fromfile(mod/name,"u1").reshape(-1,width)
            mask=np.ones(len(a),bool)
            mask[ids]=False
            self.assertTrue(np.array_equal(a[mask],b[mask]))
            if width==24:
                self.assertTrue(np.array_equal(a[:,:8],b[:,:8]))
                self.assertTrue(np.array_equal(a[:,14:],b[:,14:]))
