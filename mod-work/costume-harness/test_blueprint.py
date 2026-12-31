"""Offline study -> blueprint -> sealed plan and negative controls on the old Astra candidate."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from common import ROOT, Checks, load, save
import blueprint as bp
import design
import harness as h
import intake
import review
import wear
from test_harness import fixture


def unit(name="skirt"):
    return dict(id=name,source=name,shape="pleats",supports=["belt"],seams=["waist"],free=["hem"],
                links=[],movement="cloth",placement="other",motion="free hem",material="woven",
                evidence="001.jpg",verify="front")


class Blueprint(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ,CODEX_THREAD_ID="",CODEX_SESSION_ID=""))
        self.root=Path(tmp.name)
        self.study=self.root/"study"
        self.job=self.root/"production"
        self.spec,self.data,self.mod,_=fixture(self.root)
        self.spec.update(study=str(self.study),review_runner="auto-v1")
        self.ask=self.enterContext(patch("subscription_review.ask",side_effect=self.answer))
        self.reject=False
        intake.study(self.study,Path(self.spec["source"]))

    def answer(self,prompt,images,schema,timeout):
        if schema is bp.INVENTORY:self.assertNotIn("skirt",prompt)
        result=self.study_answer(prompt,images,schema,timeout)
        if self.reject and schema is bp.REVIEW:result["missing"]=["front_drape"]
        return result

    def test_sealed_production_and_replay(self):
        bp.prepare(self.study)
        calls=self.ask.call_count
        self.spec["parts"][0].pop("construction")
        h.initialize(self.job,self.spec)
        self.assertEqual(self.ask.call_count,calls)
        plan=h.plan(self.job)["spec"]
        self.assertEqual(plan["parts"][0]["construction"]["shape"],"pleats")
        self.assertEqual(plan["blueprint"]["owners"],{"skirt":"skirt"})
        self.assertEqual(load(self.job/"sources.json")[0]["outfit"],"Test")
        key=h.bind(self.job,self.mod)
        self.assertEqual(key,load(self.job/"candidate.json")["id"])
        self.assertEqual(plan["blueprint"],load(self.job/"blueprint.json"))
        modified=load(self.study/"blueprint.json")
        modified["units"][0]["shape"]="edited"
        save(self.study/"blueprint.json",modified)
        with self.assertRaisesRegex(ValueError,"changed blueprint"):
            h.initialize(self.root/"bad",self.spec)

    @staticmethod
    def study_answer(prompt,images,schema,timeout):
        props=schema["properties"]
        if "labels" in props:
            return dict(design="dress",primary="m1",labels=["target"],parts=["skirt"],reason="full")
        if "layers" in props:
            return dict(design="dress",layers="outer",versions="one",uncertainties="none",
                        parts=[dict(part="skirt",structure="hem",motion="free",evidence="001.jpg",
                                    materials=[dict(zone="outer",appearance="woven")])])
        if schema is bp.INVENTORY:
            return dict(items=[dict(id="lower",evidence="1")])
        if schema is design.PROPOSAL:
            return dict(shape="full",questions=[dict(area="hem",seen="edge",first="free",second="fixed",falsify="side")])
        if schema is design.RULING:
            return dict(resources=[],conclusions=[dict(area="hem",certainty="observed",construction="free",
                        rebuttal="motion",verify="side")],omissions="none",body_target="proportions")
        if schema is bp.DRAFT:
            return dict(units=[unit()])
        if schema is bp.REVIEW:
            return dict(checks=[dict(id="skirt",verdict="match",reason="full")],
                        inventory=[dict(id="lower",units=["skirt"],reason="full")],
                        missing=[])
        if schema is wear.FORM:
            return dict(reviewer=next((x for x in wear.FOCI if x in prompt),"judge"),extra="none",
                        versions=["main"],parts=[dict(part="skirt",layer="outer",default="worn",
                        structure="hem",evidence="1",states=["visible"])])
        raise AssertionError(str(props))

    def test_review_veto(self):
        self.reject=True
        with self.assertRaisesRegex(ValueError,"front_drape"):bp.prepare(self.study)
        self.assertFalse((self.study/"spec.draft.json").exists())

    def test_rejected_revision_invalidates_prior_review(self):
        bp.prepare(self.study)
        self.reject=True
        with self.assertRaisesRegex(ValueError,"front_drape"):
            bp.prepare(self.study,feedback="new structural evidence")
        with self.assertRaisesRegex(ValueError,"superseded blueprint"):
            h.initialize(self.job,self.spec)
        self.assertFalse(self.job.exists())

    def test_required_study_and_explicit_local_mode(self):
        self.spec.pop("study")
        with self.assertRaisesRegex(ValueError,"blueprint STUDY"):h.initialize(self.job,self.spec)
        self.spec.update(local_only=True,local_design=dict(
            analysis=load(self.study/"analysis.json"),units=[unit()]))
        self.ask.reset_mock()
        h.initialize(self.job,self.spec)
        self.ask.assert_not_called()
        self.assertIsNone(h.plan(self.job)["spec"]["blueprint"]["review"])

    def test_split_units_and_cloth_identity(self):
        a,b=unit("left"),unit("right")
        a["source"]=b["source"]="skirt"
        units=bp.validate_units([a,b],["skirt"])
        p=self.spec["parts"][0]
        p.pop("construction")
        p["units"]=list(units)
        p["cloth"]=[dict(p["cloth"],unit=name) for name in units]
        args=self.spec,dict(units=[a,b]),load(self.study/"analysis.json")
        with self.assertRaisesRegex(ValueError,"reused cloth panel"):bp.connect(*args)
        p["cloth"][1]["index"]=1
        bp.connect(*args)
        self.assertEqual(set(self.spec["review_items"]),{"skirt","left","right"})

    def test_centered_mesh_and_off_axis_control(self):
        spec=dict(blueprint=dict(owners={"skirt":"skirt"},units=[dict(unit(),placement="crosses_center")]))
        for x,expected in [(.5,"clear"),(2,"failed")]:
            c=Checks(["H05"])
            bp.geometry(c,spec,dict(self.spec["mesh"],center_x_mm=x),self.mod)
            self.assertEqual(c.result()["summary"]["H05"],expected)

    def test_observations_cannot_skip_merged_unit(self):
        import garment
        self.spec["blueprint"]=dict(owners={"front_drape":"skirt"})
        c=Checks(["H02"])
        garment.references(c,self.spec,self.data,self.job)
        self.assertFalse(c.result()["allowed"])
        self.assertIn("blueprint/front_drape",[r["check"] for r in c.rows["H02"] if r["status"]=="incomplete"])

    def test_revised_front_does_not_reset_unrelated_hat(self):
        progress={}
        plan=dict(owners={"front":"Veils","lining":"Inside","hat":"Hat"},
                  units=[unit("hat"),unit("lining"),dict(unit("front"),links=[dict(target="lining")])])
        bp.revisions(progress,plan)
        self.assertFalse(bp.revisions(progress,plan))
        plan["units"][-1]["shape"]="long panel"
        self.assertEqual(bp.revisions(progress,plan),{"front","Veils","lining","Inside"})

    def test_replan_prevents_repeating_the_same_cut(self):
        import direction
        c=Checks(["H13"])
        row=dict(round="r",decision=dict(action="revise",tasks=[]),opinion=dict(checks=[]),
                 design=dict(issues=[dict(status="replan",area="front_drape")]))
        save(self.job/"direction.json",row)
        with patch.object(direction,"assess",return_value=row):
            direction.evaluate(c,self.job,dict(spec=dict(blueprint={"units":[unit()]})),{},self.data,{})
        action=c.rows["H13"][0]["evidence"]
        self.assertEqual(action["action"],"held")
        self.assertEqual(action["replan"][0]["area"],"front_drape")

    def test_missing_before_freeze_and_no_panel(self):
        bp.prepare(self.study)
        self.spec["parts"][0]["id"]="other"
        with self.assertRaisesRegex(ValueError,"missing.*skirt"):h.initialize(self.job,self.spec)
        self.assertFalse(self.job.exists())
        self.spec["parts"][0]["id"]="skirt"
        self.spec["parts"][0].pop("cloth")
        with self.assertRaisesRegex(ValueError,"cloth panels.*skirt"):h.initialize(self.job,self.spec)
        self.assertFalse(self.job.exists())

    def test_baseline_view_cannot_cover_original(self):
        bp.prepare(self.study)
        h.initialize(self.job,self.spec)
        plan=h.plan(self.job)
        data=self.data
        data["shots"][0]["candidate"]="current"
        def check():
            c=Checks(["H13"])
            review.board(c,plan["spec"],data,self.job,"current",plan["media"])
            return next(r for r in c.rows["H13"] if r["check"]=="visual coverage")
        self.assertEqual(check()["status"],"clear")
        data["sources"][0]["role"]="baseline viewer"
        self.assertEqual(check()["evidence"],["skirt"])

    def test_shared_draw_needs_distinct_ranges(self):
        spec=dict(blueprint=dict(owners={"a":"skirt","b":"skirt"},units=[unit("a"),unit("b")]))
        draw=dict(part="skirt",first=3,count=6,ib="a",vb="b",base=0)
        def check():
            c=Checks(["H05"])
            c.attempt("H05",bp.geometry,spec,dict(draws=[draw]))
            return c.result()["allowed"]
        self.assertFalse(check())
        draw["units"]=[dict(id="a",first=3,count=3),dict(id="b",first=6,count=3)]
        self.assertTrue(check())
        draw["units"][1]["first"]=3
        self.assertFalse(check())


ASTRA=ROOT.parent/"refine-astra-witch"
STUDY=ASTRA/"study/folder-test"
CURRENT=ASTRA/"current"


@unittest.skipUnless((STUDY/"analysis.json").is_file() and (CURRENT/"candidate.json").is_file(),
                     "local Astra records unavailable")
class Astra(unittest.TestCase):
    def test_actual_analysis_against_spec(self):
        _,analysis,wearing=bp.inventory(STUDY)
        self.assertEqual(len(analysis["parts"]),15)
        evidence=wearing["parts"]["front_drape"]["evidenceByState"]
        self.assertEqual((len(evidence["visible"]),len(evidence["displaced"])),(98,37))
        spec=load(CURRENT/"plan.json")["spec"]
        # These are explicit correspondences from the cut descriptions, not guessed aliases.
        mapping={"Sleeves":"detached_sleeves","Bodice":"bodice","Veils":"side_drapes"}
        for p in spec["parts"]:p["units"]=[mapping[p["id"]]]
        report=bp.audit(STUDY,spec)
        self.assertIn("front_drape",report["missing"])
        self.assertNotIn("side_drapes",report["missing"])
        self.assertFalse(report["complete"])
        # Isolate the single omission from other untracked accessories in this old partial refine.
        spec["parts"].extend(dict(id=k) for k in report["missing"] if k!="front_drape")
        self.assertEqual(bp.audit(STUDY,spec)["missing"],["front_drape"])
        spec["parts"].append(dict(id="front_drape"))
        self.assertEqual(bp.audit(STUDY,spec)["missing"],[])
        self.assertFalse(bp.audit(STUDY,spec)["complete"])  # still no actual draw

    def test_relabelled_side_cloth_is_not_a_front_panel(self):
        candidate=load(CURRENT/"candidate.json")
        layout=candidate["mesh"]
        front=dict(unit("front_drape"),placement="crosses_center")
        spec=dict(blueprint=dict(owners={"front_drape":"Veils"},units=[front]))
        c=Checks(["H05"])
        bp.geometry(c,spec,layout,candidate["mod"])
        self.assertEqual(c.result()["summary"]["H05"],"failed")
        self.assertIn("front_drape",c.rows["H05"][-1]["check"])
