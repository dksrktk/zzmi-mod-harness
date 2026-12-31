"""Offline scope, budget and progress tests. No Codex invocation."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

import auto_harness as a
from common import digest,save,load,sha
from test_auto_live import diagram


class Review(unittest.TestCase):
    def setUp(self):
        self.job=Path(self.enterContext(tempfile.TemporaryDirectory(dir=a.ENTRY.parent))).resolve()
        self.spec=dict(scope="new")
        self.plan=dict(spec=self.spec)
        save(self.job/"plan.json",self.plan)
        save(self.job/"seal.json",digest(self.plan))
        save(self.job/"candidate.json",dict(id="current"))
        capture=self.job/"captures"/"test.jpg"
        capture.parent.mkdir()
        reference=self.job/"reference.jpg"
        diagram(reference,8)
        diagram(capture,3)
        self.packet=dict(candidate="current",goal="panel count",shots=[
            dict(key="front",image=str(capture),image_sha=sha(capture),
                 reference=str(reference),reference_sha=sha(reference),regions=[dict(part="skirt")])])
        self.key=digest(self.packet)
        save(self.job/"blind.json",self.packet)
        save(self.job/"result.json",dict(packet=self.key,candidate="current",allowed=False,
             summary=dict(H13="clear",H14="incomplete"),blockers=["H14"],clothJobs={},next=[dict(action="review")]))

    def record(self,i,issues=1,visual="old",state="received"):
        key=digest(i)
        save(self.job/"execution"/"calls"/(key+".json"),dict(role="H14",packet=key,at=i,
             started=True,state=state))
        save(self.job/"execution"/"reviews"/(key+".json"),dict(stage="first",visual=visual))
        save(self.job/("review-"+key+".json"),dict(status="failed",observations=[
            dict(view="front",part=str(p),status="failed") for p in range(issues)]))

    def reason(self,stage="first",**extra):
        return a.gate(self.job,dict(self.spec,**extra),stage,self.packet)

    def test_one_packet_and_bounded_revisions(self):
        self.assertEqual(self.reason(),"outside_review_scope")
        with self.assertRaises(ValueError):
            a.review_scope(self.job,"f"*64,True)
        a.review_scope(self.job,self.key,False)
        self.assertIsNone(self.reason())
        changed=dict(self.packet,candidate="revision")
        self.assertFalse(a.covered(self.job,changed))
        a.review_scope(self.job,self.key,True)
        self.assertTrue(a.covered(self.job,changed))
        self.assertFalse(a.covered(self.job,dict(changed,goal="other request")))
        for k,v in [("reference_sha","other"),("before_sha","other"),
                    ("image",str(self.job.parent/"captures/test.jpg")),
                    ("image",str(self.job/"work/secret.jpg"))]:
            q=deepcopy(changed)
            q["shots"][0][k]=v
            self.assertFalse(a.covered(self.job,q))
        other=self.job/"other"
        save(other/"seal.json",digest(self.plan))
        file="execution/review-scope.json"
        save(other/file,load(self.job/file))
        self.assertFalse(a.covered(other,self.packet))

    def test_explicit_limits_and_global_budget(self):
        a.review_scope(self.job,self.key,True)
        self.assertEqual(self.reason(local_only=True),"disabled_stage")
        self.assertEqual(self.reason(h14=dict(stages=["final"])),"disabled_stage")
        self.assertEqual(self.reason(h14=dict(limit=0)),"user_limit")
        for rule in (dict(limit=False),dict(limit=-1),dict(stages=["both"]),dict(limt=3)):
            with self.assertRaises(ValueError):
                self.reason(h14=rule)
        self.record(1)
        self.assertIsNone(self.reason())
        self.assertEqual(self.reason("final",h14=dict(limit=1)),"user_limit")
        save(self.job/"usage.json",dict(calls=64,seconds=1,running={}))
        self.assertEqual(self.reason(),"budget")

    def test_duplicate_views_rebind_and_final(self):
        a.review_scope(self.job,self.key,True)
        self.record(1,visual=a.visual_key(self.packet,"first"))
        self.packet["candidate"]="different"
        self.assertEqual(self.reason(),"unchanged_views")
        self.assertIsNone(self.reason("final"))

    def test_progress_and_pending(self):
        a.review_scope(self.job,self.key,True)
        for i,n in enumerate([3,3,3,2,2,2]):
            self.record(i,n)
            self.assertIsNone(self.reason())
        self.record(6,2)
        self.assertEqual(self.reason(),"no_review_progress")
        self.record(7,state="launching")
        self.assertEqual(self.reason(),"unconfirmed_review")
        a.e.defer(self.job,"independent","test hold")
        self.assertEqual(self.reason(),"approval_blocked")

    def test_startup_error_is_distinct_from_timeout(self):
        file=self.job/"requests"/(self.key+".json")
        details="unable to open database file, failed to initialize in-process app-server client"
        for state,detail,expected in [("review_error",details,True),("review_error","timeout",False),
                                      ("reviewing",details,False),("review_error","rejected",False)]:
            save(file,dict(packet=self.key,state=state,detail=detail))
            self.assertEqual(a.startup_failure(self.job,self.key),expected)


if __name__=="__main__":
    unittest.main()
