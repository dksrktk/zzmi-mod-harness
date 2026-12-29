"""No subscription access during tests. Exercise the real plan, control and H13 paths."""
from contextlib import redirect_stdout
from io import StringIO
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
import controller
import direction as d
import harness as h
import stop_guard
from common import ROOT, load, save, sha
from test_harness import fixture, MEDIA


class ArtDirection(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.enterContext(patch.dict(os.environ,CODEX_THREAD_ID="",CODEX_SESSION_ID=""))
        self.job=self.root/"job"
        # This suite exercises the director independently of source classification.
        import wear
        self.analyze=wear.analyze
        self.wear_mock=self.enterContext(patch('wear.analyze',return_value=None))
        self.design_patch=patch('design.production')
        self.design_patch.start()
        self.addCleanup(self.design_patch.stop)
        self.spec,self.data,self.mod,self.build=fixture(self.root)
        save(self.root/"spec.json",self.spec)
        self.cli("plan",self.root/"spec.json")
        self.assertTrue(h.plan(self.job)["spec"]["direction"])
        save(self.job/"sources.json",self.data["sources"])
        save(self.job/"reference-observations.json",self.data["observations"])
        key=h.bind(self.job,self.mod)
        self.data["candidate"]=key
        self.data["shots"][0]["candidate"]=key
        save(self.job/"measurements.json",self.data)
        self.calls=[]
        self.action="revise"
        self.model=self.enterContext(patch.object(d.subscription_review,"ask",side_effect=self.ask))

    def cli(self,*args):
        with patch.object(sys,"argv",["harness.py",args[0],str(self.job),*map(str,args[1:])]), redirect_stdout(StringIO()):
            return h.cli()

    def ask(self,prompt,images,schema,timeout):
        self.calls.append((prompt,len(images)))
        pair=dict(part="skirt",view="front")
        if "labels" in schema["properties"]:
            return dict(design="skirt",primary="m1",labels=["target"],reason="full view",parts=["skirt"])
        if schema is d.BRIEF:
            return dict(intent="reference",priorities="length",parts=[
                dict(part="skirt",observed="hem",preserve="length",build="pleats",verify="front")])
        if schema is d.CRITIQUE:
            self.assertNotIn("simulated pleats",prompt)
            return dict(overall="overall",regression="hem",quality={k:70 for k in d.QUALITY["properties"]},
                        checks=[dict(pair,observation="hem",progress="same",metrics=[],
                verdict={"ready":"match","revise":"defect","recapture":"uncertain"}[self.action])])
        return dict(action=self.action,reason="pleats",keep="length",tasks=[] if self.action=="ready" else [
            dict(pair,change="correct folds",verify="same front",alternative="inspect UV")])

    def control(self,*args):
        self.assertEqual(self.cli("control","--wait","0",*args),2)
        return load(self.job/"result.json")

    def test_independent_design_blocks_approval(self):
        import design
        self.design_patch.stop()
        self.assertTrue(h.plan(self.job)['spec']['design_review'])
        self.action='ready'
        def reply(prompt,images,schema,timeout):
            if schema is design.PROPOSAL:
                return dict(shape='target',questions=[dict(area='panel',seen='fold',first='a',second='b',falsify='side')])
            if schema is design.RULING:
                return dict(resources=[],conclusions=[dict(area='panel',certainty='inferred',
                    construction='split',rebuttal='anchor',verify='back')],omissions='none',body_target='original')
            found=dict(status='match',evidence='back',change='replace',verify='side')
            if schema is design.ANATOMY:
                return {k:dict(found,lock='none',status='defect' if k=='legs' else 'match') for k in schema['properties']}
            if schema is design.REVIEW:
                return dict(checks=[dict(found,area='panel',status='replan')],other=found)
            return self.ask(prompt,images,schema,timeout)
        self.model.side_effect=reply
        result=self.control()
        self.assertEqual(result['summary']['H13'],'failed',result['checks']['H13'])
        self.assertIsNone(result['packet'])
        actions={t['part']:t['action'] for t in result['next'][0]['tasks']}
        self.assertEqual(actions['design/legs'],'revise')
        self.assertEqual(actions['design/panel'],'revise')
        self.assertEqual(actions['design/body_reference'],'recapture')
        calls=self.model.call_count
        self.assertEqual(self.control()['direction'],result['direction'])
        self.assertEqual(calls,self.model.call_count)

    def test_multiple_views_require_individual_corrections(self):
        pairs={("front","skirt"),("back","skirt"),("front","trim")}
        _,schema,slots,extras=d.correction_request(pairs,pairs|{("side","trim")})
        self.assertEqual(set(slots),set(schema["properties"]["corrections"]["required"]))
        rows={key:dict(change="repair "+key,alternative="refit",verify="capture") for key in slots}
        raw=dict(action="revise",reason="shape",keep="fabric",corrections=rows,extra=[])
        d.validate(schema,raw)
        tasks=d.unpack_corrections(raw,slots,extras)["tasks"]
        self.assertEqual(pairs,{(t["view"],t["part"]) for t in tasks})
        raw["extra"]=[dict(slot="unregistered",**rows["item_1"])]
        with self.assertRaises(ValueError):
            d.validate(schema,raw)
        raw["extra"][0]["slot"]="review_1"
        self.assertEqual(d.unpack_corrections(raw,slots,extras)["tasks"][-1]["view"],"side")
        rows.pop("item_2")
        with self.assertRaises(ValueError):
            d.unpack_corrections(raw,slots,extras)

    def test_correction_and_next_revision(self):
        first=self.control()
        self.assertEqual(load(self.job/"control.json")["state"],"revise")
        self.assertEqual(first["summary"]["H13"],"failed")
        self.assertEqual(first["next"][0]["tasks"][0]["alternative"],"inspect UV")
        self.assertIsNone(first["packet"])
        self.assertEqual(self.control()["direction"],first["direction"])
        self.assertEqual(len(self.calls),3)
        self.action="ready"
        shot=self.data["shots"][0]
        for row in [shot,*shot["comparisons"]]:
            del row["finding"],row["status"]
        shutil.copyfile(MEDIA/"see1.jpg",shot["image"])
        shot["image_sha"]=sha(shot["image"])
        save(self.job/"measurements.json",self.data)
        second=self.control()
        self.assertEqual(len(self.calls),5)
        self.assertIn('"previous": 3',self.calls[-2][0])
        self.assertIn("correct folds",self.calls[-1][0])
        self.assertEqual(second["summary"]["H13"],"clear")
        self.assertEqual(second["summary"]["H14"],"incomplete")
        self.assertNotIn("status",load(self.job/"measurements.json")["shots"][0])
        shot["status"]="failed"
        save(self.job/"measurements.json",self.data)
        self.assertIsNone(h.evaluate(self.job)["packet"])
        del shot["status"]
        save(self.job/"measurements.json",self.data)
        self.assertEqual(load(self.job/"blind.json")["direction"],second["direction"])
        self.assertNotEqual(first["direction"],second["direction"])
        (self.job/"direction-feedback.txt").write_text("shorten only the left side")
        self.assertIsNone(h.evaluate(self.job)["packet"])
        self.action="recapture"
        self.assertEqual(self.control()["next"][0]["tasks"][0]["action"],"recapture")
        self.assertIn("shorten only the left side",self.calls[-1][0])

    def test_failed_request_and_user_override(self):
        self.model.side_effect=ValueError("offline")
        for _ in range(2):
            self.assertIsNone(self.control()["packet"])
        self.assertEqual(self.model.call_count,1)
        with patch.object(controller,"stopped",return_value=True):
            self.assertEqual(self.cli("control","--retry-direction"),2)
        self.assertEqual(self.model.call_count,1)
        self.model.side_effect=self.ask
        self.assertEqual(self.control("--retry-direction")["next"][0]["action"],"revise")

    def test_survey_then_edit_while_directing(self):
        with patch.object(h.inspection,"survey",return_value={"errors":{}}):
            save(self.job/"sources.json",[dict(name="001.jpg",outfit="")])
            self.cli("survey","--local-fabric")
            self.assertFalse(self.calls)
            self.cli("survey")
            source=load(self.job/"sources.json")[0]
            self.assertEqual(source["outfit"],self.spec["outfit"])
            self.assertTrue(source["primary"])
            self.assertEqual(load(self.job/"brief.json")["priorities"],"length")
            self.cli("survey")
            self.assertEqual(len(self.calls),2)
        def edit(*args):
            answer=self.ask(*args)
            if args[2] is d.DECISION:
                (self.mod/"surface.jpg").write_bytes(b"new user edit")
            return answer
        self.model.side_effect=edit
        result=self.control()
        self.assertFalse(result["allowed"])
        self.assertFalse((self.job/"direction.json").exists())
        self.assertEqual(len(self.calls),4)

    def test_missing_pair_cannot_approve(self):
        def omit(*args):
            answer=self.ask(*args)
            if args[2] is d.CRITIQUE:
                answer["checks"]=[]
            return answer
        self.model.side_effect=omit
        self.assertIsNone(self.control()["packet"])
        self.assertEqual(len(self.calls),2)
        self.assertFalse((self.job/"direction.json").exists())

    def test_inconsistent_and_stale(self):
        def wrong(*args):
            answer=self.ask(*args)
            if args[2] is d.DECISION:
                answer.update(action="ready",tasks=[])
            return answer
        self.model.side_effect=wrong
        self.assertIsNone(self.control()["packet"])
        self.assertFalse((self.job/"direction.json").exists())
        def edit(*args):
            answer=self.ask(*args)
            (self.job/"direction-feedback.txt").write_text("change of plan")
            return answer
        self.model.side_effect=edit
        self.assertIsNone(self.control("--retry-direction")["packet"])
        self.assertFalse((self.job/"direction.json").exists())

    def test_refine_copy_with_diagnosis(self):
        self.job=self.root/"refinement"
        base=self.root/"origin"
        shutil.copytree(self.mod,base)
        shutil.copyfile(MEDIA/"see1.jpg",base/"surface.jpg")
        self.spec.pop("install")
        self.spec.update(scope="refine",baseline=str(base),refine=dict(history="prior fitting",
            targets=[dict(part="skirt",view="front",issue="pattern scale",files=["surface.jpg"])],
            preserve="body",protect_ranges=[dict(file="test.vb",start=0,end=12)]))
        save(self.root/"refine.json",self.spec)
        self.cli("refine",self.root/"refine.json")
        save(self.job/"sources.json",self.data["sources"])
        save(self.job/"reference-observations.json",self.data["observations"])
        shot=self.data["shots"][0]
        old=self.root/"prior.jpg"
        shutil.copyfile(MEDIA/"see1.jpg",old)
        self.data["candidate"]=shot["candidate"]=load(self.job/"candidate.json")["id"]
        shot.update(image=str(old),image_sha=sha(old))
        save(self.job/"measurements.json",self.data)
        result=self.control()
        self.assertEqual(result["next"][0]["action"],"refine",result["next"])
        self.assertEqual(result["next"][0]["direction"]["action"],"revise")
        self.assertTrue((self.job/"before.json").exists())
        work=self.job/"work"
        shutil.copyfile(self.mod/"surface.jpg",work/"surface.jpg")
        self.data["candidate"]=shot["candidate"]=h.bind(self.job,work)
        capture=self.root/"capture.jpg"
        shot.update(image=str(capture),image_sha=sha(capture))
        shot["comparisons"][0]["change"]="smaller pattern"
        save(self.job/"measurements.json",self.data)
        self.action="ready"
        result=self.control()
        self.assertIn('"baseline":',self.calls[-2][0])
        self.assertEqual(result["summary"]["H13"],"clear",result["checks"]["H13"])

    def test_tool_request(self):
        self.assertEqual(stop_guard.classify("기존 세션들에서 내가 줬던 피드백들 전부 분석해서 구독 에이전트 중심으로 하네스 뜯어고쳐"),"direct")
        self.assertEqual(stop_guard.classify("의상 모드 만들어줘"),"new")

    def capture(self,i):
        from PIL import Image
        shot=self.data["shots"][0]
        path=shot["image"]
        with Image.open(path) as original:
            size=original.size
        Image.new("RGB",size,(i*30,80,30)).save(path)
        shot["image_sha"]=sha(path)
        save(self.job/"measurements.json",self.data)

    def test_no_improvement_stops_and_preserves_copy(self):
        for i,action in enumerate(["revise","revise","held","held"]):
            self.capture(i)
            step=self.control()["next"][0]
            self.assertEqual(step["action"],action,step)
        self.assertEqual(len(self.calls),7)
        self.assertEqual(load(self.job/"control.json")["state"],"held")
        waiting=dict(jobs={"job":str(self.job)},expected=1,started=0)
        self.assertEqual(stop_guard.parked(waiting),"외형 재평가 보류")
        self.assertEqual(sha(self.job/step["best"]["folder"]/"surface.jpg"),sha(self.mod/"surface.jpg"))
        self.assertFalse(self.control()["allowed"])
        (self.job/"direction-feedback.txt").write_text("different requirement")
        self.assertEqual(self.control()["next"][0]["action"],"revise")

    def test_reverting_capture_does_not_reset_history(self):
        for i,action in [(1,"revise"),(2,"revise"),(1,"held")]:
            self.capture(i)
            self.assertEqual(self.control()["next"][0]["action"],action)
        self.assertEqual(len(self.calls),5)

    def test_budget_hold(self):
        with patch("run_limits.limits",return_value=dict(calls=1,seconds=600,wall_seconds=1000)):
            self.assertEqual(self.control()["next"][0]["action"],"held")
            self.assertEqual(self.control("--retry-direction")["next"][0]["action"],"held")
            self.assertEqual(len(self.calls),1)
            self.assertEqual(load(self.job/"usage.json")["running"],{})

    def test_real_wear_pipeline_and_h13(self):
        import wear
        self.wear_mock.side_effect=self.analyze
        def respond(prompt,images,schema,timeout):
            if schema is wear.FORM:
                reviewer=next((x for x in wear.FOCI if x in prompt),"judge")
                return dict(reviewer=reviewer,extra="none",versions=["main"],parts=[dict(
                    part="skirt",layer="outer",default="worn",states=["displaced"],structure="hem",evidence="1")])
            return self.ask(prompt,images,schema,timeout)
        self.model.side_effect=respond
        self.action="ready"
        result=self.control()
        self.assertEqual(result["next"][0]["action"],"recapture",result["checks"]["H13"])
        self.assertIsNone(result["packet"])
        self.assertEqual(self.model.call_count,5)
        self.data["shots"][0]["wear"]={"skirt":"displaced"}
        shot=self.data["shots"][0]
        shutil.copyfile(MEDIA/"see1.jpg",shot["image"])
        shot["image_sha"]=sha(shot["image"])
        save(self.job/"measurements.json",self.data)
        result=self.control()
        self.assertEqual(result["summary"]["H13"],"clear",result["checks"]["H13"])
        self.assertEqual(self.model.call_count,7)
        self.assertEqual(load(self.job/"blind.json")["shots"][0]["regions"][0]["wear"]["referenceState"],"displaced")
        self.assertEqual(self.control()["packet"],result["packet"])
        self.assertEqual(self.model.call_count,7)

    def test_regression_restarts_from_best_without_overwriting(self):
        self.control()
        original=sha(self.mod/"surface.jpg")
        shutil.copyfile(MEDIA/"see1.jpg",self.mod/"surface.jpg")
        self.data["candidate"]=self.data["shots"][0]["candidate"]=h.bind(self.job,self.mod)
        self.capture(1)
        def worse(*args):
            answer=self.ask(*args)
            if args[2] is d.CRITIQUE:
                answer["checks"][0]["progress"]="worse"
            return answer
        self.model.side_effect=worse
        step=self.control()["next"][0]
        self.assertEqual(sha(self.job/step["workCopy"]/"surface.jpg"),original)
        self.assertEqual(sha(self.mod/"surface.jpg"),sha(MEDIA/"see1.jpg"))
        self.assertEqual(sha(self.job/step["restartFrom"]["folder"]/"surface.jpg"),original)
