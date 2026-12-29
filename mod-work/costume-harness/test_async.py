"""Run the production queue schema and enqueue logic in an isolated temporary database."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cloth_jobs as jobs
from common import ROOT, load, save, tree
import harness
import physics
from test_harness import fixture

sys.path.insert(0,str(jobs.QUEUE.parent))
import blender_queue
sys.path.pop(0)


class AsyncAudit(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.spec,self.data,self.mod,self.build = fixture(self.root)
        self.job = self.root/"job"
        self.folder = self.build/"Cloth0"
        self.review = self.folder/"review/report.json"
        self.review.unlink()
        for name in ("input.npz","candidate.npy","draw-hits.npy"):
            (self.folder/name).write_bytes(b"test")
        self.report = load(self.build/"report.json")
        self.report.update(status="incomplete",pending="Blender Cloth",lab={})
        self.cloth = self.report["replay"]["cloth"]
        self.cloth["status"]="incomplete"
        self.batch = self.cloth["batches"][0]
        for k in ("blender","candidateFailures","referenceFailures"):
            self.batch.pop(k)
        self.batch.update(status="incomplete",gpuStatus="clear")
        self.publish()
        self.spec.update(scope="verify",baseline=str(self.mod))
        self.spec.pop("install")
        harness.initialize(self.job,self.spec)
        self.key = harness.bind(self.job,self.mod,self.build)
        self.data["candidate"]=self.data["shots"][0]["candidate"]=self.key
        save(self.job/"measurements.json",self.data)
        db = blender_queue.connect(self.root)
        self.addCleanup(db.close)
        self.db = db
        self.enterContext(patch.object(jobs,"DATABASE",self.root/"jobs.sqlite3"))
        self.args=[str(self.folder/name) for name in ("input.npz","candidate.npy","review")]+["--moving"]
        self.enqueue(self.args)

    def enqueue(self,args,key=None):
        with patch.object(Path,"cwd",return_value=jobs.LAB):
            return blender_queue.enqueue(self.db,jobs.AUDIT,args,key=key)

    def publish(self):
        save(self.build/"report.json",self.report)
        save(self.build/"replay.json",self.report["replay"])

    def transition(self,state,id=1):
        self.db.execute("UPDATE jobs SET state=? WHERE id=?",(state,id))

    def finish(self,path=None,id=1):
        self.transition("succeeded",id)
        save(path or self.review,dict(source=self.args[0],solver=self.args[1],frames=3,
            reference=dict(fail=[]),candidate=dict(status="clear",fail=[],hit_frames=[])))

    def evaluate(self):
        r=harness.evaluate(self.job)
        self.assertEqual(r["candidate"],self.key)
        return r

    def test_background_finish_preserves_identity(self):
        for state in ("queued","running"):
            self.transition(state)
            r=self.evaluate()
            self.assertEqual(r["clothJobs"]["Cloth0"]["state"],state)
            self.assertEqual(r["summary"]["H09"],"incomplete")
            self.assertEqual(r["clothJobs"]["Cloth0"]["gpu"],"clear")
            self.assertFalse(r["allowed"])
        self.finish()
        r=self.evaluate()
        self.assertEqual(r["blockers"],["H14"])
        self.report.pop("pending")
        self.report["status"]=self.cloth["status"]="clear"
        self.batch.update(job=1,status="clear",blender="clear",strain=.1,pinMm=0,
                          candidateFailures=[],referenceFailures=[])
        self.publish()
        final=self.evaluate()
        self.assertEqual(final["blockers"],["H14"])
        self.assertEqual(final["packet"],r["packet"])
        self.assertEqual(self.key,harness.bind(self.job,self.mod,self.build))
        review=load(self.review)
        review["candidate"]["strain"]=.2
        save(self.review,review)
        self.assertIn("H09",self.evaluate()["blockers"])

    def test_invalid_job_and_missing_result(self):
        self.batch["job"]=500
        self.publish()
        self.assertEqual(self.evaluate()["clothJobs"]["Cloth0"]["state"],"unavailable")
        self.batch.pop("job")
        self.publish()
        self.transition("succeeded")
        self.assertIn("H09",self.evaluate()["blockers"])
        self.finish()
        record=load(self.review)
        record["solver"]=str(self.mod)
        save(self.review,record)
        self.assertIn("H09",self.evaluate()["blockers"])

    def test_queue_id_not_written_yet_and_collector_timeout(self):
        self.db.execute("UPDATE jobs SET arguments='[]'")
        self.assertEqual(self.evaluate()["clothJobs"]["Cloth0"]["state"],"missing")
        self.db.execute("UPDATE jobs SET arguments=?",(json.dumps(self.args,ensure_ascii=False),))
        self.report.pop("pending")
        self.batch.update(job=1,auditError="timed out")
        self.publish()
        self.finish()
        result=self.evaluate()
        self.assertEqual(result["blockers"],["H14"])
        self.assertEqual(result["clothJobs"]["Cloth0"]["blender"],"clear")

    def test_invalid_blender_reference(self):
        self.finish()
        data=load(self.review)
        data["reference"]["fail"]=["strain"]
        data["candidate"]["status"]="invalid_reference"
        save(self.review,data)
        r=self.evaluate()
        self.assertEqual(r["summary"]["H09"],"invalid_reference")
        self.assertEqual(r["clothJobs"]["Cloth0"]["gpu"],"clear")

    def test_idle_worker_only_for_current_head(self):
        states={"Cloth0":dict(id=1,state="queued")}
        with patch.object(blender_queue,"blender_running",return_value=False), \
             patch.object(subprocess,"Popen") as worker:
            self.assertFalse(jobs.start_pending(self.job,{"other":dict(id=2,state="queued")}))
            self.transition("running")
            self.assertFalse(jobs.start_pending(self.job,states))
            self.transition("queued")
            with patch.object(jobs,"worker_busy",return_value=True):
                self.assertFalse(jobs.start_pending(self.job,states))
            self.assertTrue(jobs.start_pending(self.job,states))
            worker.assert_called_once()
        self.assertEqual(self.db.execute("select count(*) from jobs").fetchone()[0],1)

    def test_cancelled_never_resubmitted(self):
        self.db.execute("UPDATE jobs SET state='failed',output='Cancelled at user request (previous state: queued).'")
        with patch.object(subprocess,"run") as submit,self.assertRaisesRegex(ValueError,"cancelled"):
            jobs.retry(self.job,self.key,self.build,"Cloth0")
        submit.assert_not_called()

    def test_partial_report_and_mismatched_replay(self):
        self.finish()
        (self.build/"report.json").write_text("{",encoding="utf8")
        self.assertIn("H10",self.evaluate()["blockers"])
        save(self.build/"report.json",self.report)
        save(self.build/"replay.json",{})
        self.assertIn("H10",self.evaluate()["blockers"])
        self.publish()
        self.assertEqual(self.evaluate()["blockers"],["H14"])

    def test_retry_preserves_old_review_folder(self):
        self.transition("failed")
        before=tree(self.build)
        self.assertEqual(self.evaluate()["clothJobs"]["Cloth0"]["state"],"failed")
        def retry():
            return jobs.retry(self.job,self.key,self.build,"Cloth0")
        def submit(cmd,**kwargs):
            row=self.enqueue(cmd[cmd.index("--args")+1:],cmd[cmd.index("--key")+1])
            return subprocess.CompletedProcess(cmd,0,json.dumps(row),"")
        with patch.object(blender_queue,"blender_running",return_value=True) as busy, \
             patch.object(subprocess,"run",side_effect=submit) as run,patch.object(subprocess,"Popen") as worker:
            with self.assertRaisesRegex(ValueError,"active Blender"):
                retry()
            busy.return_value=False
            self.assertEqual(retry()["id"],2)
            with self.assertRaisesRegex(ValueError,"confirmed failed"):
                retry()
            run.assert_called_once()
            worker.assert_called_once()
        info=self.evaluate()["clothJobs"]["Cloth0"]
        self.assertEqual((info["id"],info["state"]),(2,"queued"))
        self.finish(Path(info["output"])/"report.json",2)
        self.assertEqual(self.evaluate()["blockers"],["H14"])
        self.assertEqual(before,tree(self.build))

    def test_gpu_failure_cannot_be_cleared_by_blender(self):
        self.batch.update(gpuStatus="failed",failed=["drawCrossing"])
        self.publish()
        self.finish()
        self.assertEqual(self.evaluate()["summary"]["H09"],"failed")

    def test_input_and_other_failure_stay_blocked(self):
        self.finish()
        self.report["status"]="failed"
        self.publish()
        self.assertEqual(self.evaluate()["summary"]["H10"],"failed")
        self.report["status"]="incomplete"
        self.publish()
        (self.folder/"candidate.npy").write_bytes(b"changed")
        self.assertIn("H10",self.evaluate()["blockers"])

    def test_cache_reuses_background_build(self):
        lab=self.root/"lab"
        lab.mkdir()
        path=lab/"game-builds"/"build-async"
        path.parent.mkdir()
        self.build.rename(path)
        with patch.object(physics,"LAB",lab),patch.object(subprocess,"run") as run:
            run.return_value=subprocess.CompletedProcess([],2,json.dumps({"game":{"output":str(path)}}),"")
            self.assertEqual(physics.generate(self.job,self.mod),path)
            self.build=path
            self.report.pop("pending")
            self.batch.update(job=1,blender="clear",candidateFailures=[],referenceFailures=[])
            self.publish()
            self.assertEqual(physics.generate(self.job,self.mod),path)
            self.batch["seamMaxMm"]=50
            self.publish()
            with self.assertRaisesRegex(ValueError,"cached build changed"):
                physics.generate(self.job,self.mod)
            run.assert_called_once()
