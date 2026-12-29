"""Convergence policy tests. No subscription, Blender or installed mod required."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from common import digest,load,save
import convergence as cv


def metric(value,name="slit",**extra):
    return dict(dict(name=name,target=.8,value=value,basis="slit/torso",unit="ratio",
                     confidence="high",regression="none",tolerance=.01),**extra)


class Convergence(unittest.TestCase):
    def setUp(self):
        self.progress={}
        self.key=digest(["front","halter"])

    def step(self,pixel,*metrics,verdict="defect"):
        row=dict(view="front",part="halter",metrics=list(metrics),progress="better",
                 observation="comparison",verdict=verdict)
        task=dict(part="halter",view="front",change="adjust",verify="front",alternative="retry")
        decision=dict(action="revise",tasks=[task]) if verdict!="match" else dict(action="ready",tasks=[])
        crops={self.key:dict(basis="A",pixels=str(pixel),sample=bytes([pixel]*3).hex())}
        facts=dict(views=[dict(view="front",current=2,reference=1)])
        return cv.adjudicate(None,dict(checks=[row]),decision,self.progress,crops,facts,["ref","cur"],())

    def test_shrinking_bracket(self):
        state={}
        for sign,value,goal in [(-1,100,None),(1,72,86),(-1,86,79)]:
            cv.observation(state,sign,value)
            self.assertEqual(state.get("next"),goal)
        self.assertEqual(state["fraction"],.25)
        self.assertEqual(cv.observation(state,1,86,same=True),"dispute")

    def test_locked_landmarks_and_tolerance(self):
        state={}
        self.assertEqual(cv.metric(state,metric(.795),"new"),"keep")
        self.assertEqual(cv.metric(state,metric(.75),"changed"),"dispute")
        self.assertEqual(cv.metric(state,metric(.75,basis="other"),"changed"),"dispute")
        self.assertEqual(cv.metric(state,metric(.75,target=.73),"changed"),"dispute")
        self.assertEqual(cv.metric(state,metric(.75,regression="shorter"),"changed"),"revise")
        self.assertEqual(state["target"],.8)

    def test_only_moving_property_is_revised(self):
        self.step(1,metric(1),metric(.8,"width"))
        with patch.object(cv,"blind",return_value=dict(selected="current",direction="increase")) as tie:
            task=self.step(60,metric(.72),metric(.8,"width"))["tasks"][0]
        self.assertEqual(task["locked"],["width"])
        self.assertEqual(len(task["adjust"]),1)
        self.assertEqual(task["adjust"][0]["target"],.86)
        tie.assert_called_once()

    def test_disagreement_pauses_only_one_property(self):
        self.step(10,metric(.99),metric(.4,"print"))
        with patch.object(cv,"blind",return_value=dict(selected="current",direction="decrease")):
            decision=self.step(35,metric(.72),metric(.55,"print"))
        self.assertEqual([v["attribute"] for v in decision["tasks"][0]["adjust"]],["print"])
        self.assertEqual(len(self.progress["held_attributes"]),1)

    def test_preference_question(self):
        self.step(3,metric(1))
        with patch.object(cv,"blind",return_value=dict(selected=None,direction="preference",reason="A or B?")):
            decision=self.step(70,metric(.72))
        self.assertEqual(decision["action"],"held")
        self.assertEqual(decision["questions"],["A or B?"])

    def test_unknown_and_false_match_cannot_pass(self):
        for i in range(3):
            self.assertEqual(self.step(i,metric(0,confidence="low"),verdict="match")["action"],
                             "held" if i==2 else "recapture")
        self.assertNotIn("tries",next(iter(self.progress["attributes"].values())))
        self.progress={}
        self.assertNotEqual(self.step(5,metric(.2),verdict="match")["action"],"ready")

    def test_no_visual_improvement(self):
        self.assertEqual([self.step(i)["action"] for i in (10,10,10)],["revise","revise","held"])
        self.progress={}
        self.assertEqual([self.step(i)["action"] for i in (40,41,42)],["revise"]*3)
        self.assertEqual(cv.difference(dict(basis=1,pixels="a",sample="000000"),
                                       dict(basis=1,pixels="b",sample="000001")),"minor")

    def test_extension_requires_improvement(self):
        for improve,budget in [(True,6),(False,3)]:
            state={}
            for i in range(budget):
                self.assertEqual(cv.observation(state,1,improving=improve),"revise")
            self.assertEqual(cv.observation(state,1,improving=improve),"hold")

    def test_identical_error_then_regression(self):
        for i,val in enumerate((.6,.6,.5)):
            self.assertEqual(self.step(i*50,metric(val))["action"],"held" if i==2 else "revise")
        self.assertEqual(next(iter(self.progress["attributes"].values()))["tries"],2)

    def test_preference_priority_and_technical_tiebreak(self):
        def score(p,s,fail=0):
            return cv.objective(dict(quality=dict(preservation=p,similarity=s),checks=[]),{"H08":["x"]*fail})
        self.assertLess(score(99,20),score(98,99))
        self.assertLess(score(99,99,1),score(99,98))
        self.assertLess(score(99,99),score(99,99,1))

    def test_explicit_handoff_without_old_work_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)
            save(path/"direction.json",dict(progress=dict(lineage="a",seen=["one"],best={"folder":"old"})))
            cv.carry(path,path/"next")
            self.assertEqual(load(path/"next/direction/inherited.json"),dict(lineage="a",seen=["one"]))
