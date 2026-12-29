"""CLI path from an empty job through two reviews, promotion and isolated restore."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import sys
import os
import subprocess

from common import ROOT, digest, load, save, sha, tree
from test_harness import fixture


class Workflow(unittest.TestCase):
    def test_commands(self):
        with TemporaryDirectory(dir=ROOT) as d:
            root = Path(d)
            spec,data,mod,build = fixture(root)
            job = root/"job"
            save(root/"spec.json",spec)

            def cli(action,*args,code=0):
                p = subprocess.run([sys.executable,"-B","-X","utf8",str(ROOT/"harness.py"),
                                    action,job,*args],encoding="utf8",capture_output=True,
                                   env=dict(os.environ,CODEX_THREAD_ID="",CODEX_SESSION_ID=""))
                self.assertEqual(p.returncode,code,(action,p.stderr,p.stdout))
                return p.stdout.strip()

            def review(extra=()):
                key = cli("bind",mod,*extra)
                data["candidate"] = key
                data["shots"][0]["candidate"] = key
                save(job/"measurements.json",data)
                result = json.loads(cli("run",code=2))
                self.assertIn("H14",result["resume"] if extra else result["summary"])
                answer = dict(packet=result["packet"],status="clear",reviewer="mock",
                              observations=[dict(part="skirt",reference="001.jpg",view="front",
                                                 finding="contract sample",status="clear")])
                save(root/"response.json",answer)
                cli("review",root/"response.json",code=0 if extra else 2)
                return key

            cli("plan",root/"spec.json","--local-only")
            save(job/"sources.json",data["sources"])
            save(job/"reference-observations.json",data["observations"])
            surveyed=json.loads(cli("survey","--local-fabric"))
            proposals=surveyed["fabrics"]["skirt"]
            self.assertTrue(proposals["ids"])
            self.assertEqual(proposals["mode"],"crop")
            review()
            cli("measure",code=2)  # No section plane in this fixture.
            self.assertTrue((job/"measurements.draft.json").is_file())
            cli("preflight")
            cli("promote",code=2)
            self.assertFalse((job/"verified").exists())
            key = review(("--build",build))
            cli("resume")
            approved = json.loads(cli("advance"))
            package=Path(approved["package"])
            receipt=load(job/"receipts"/(key+".json"))
            self.assertEqual(receipt["fabrics"]["skirt"]["search"],proposals["search"])
            self.assertEqual(receipt["summary"]["H02"],"clear")
            self.assertEqual(load(package.with_suffix(".json")),dict(candidate=key,zip=sha(package),
                report=digest(receipt),review=digest(load(job/("review-"+receipt["packet"]+".json")))))
            dest = Path(spec["baseline"])
            old = tree(dest)
            cli("install",key)
            self.assertEqual(tree(dest),tree(mod))
            save(root/"game.json",dict(candidate=key,actions="simulated key change",
                                       finding="simulated problem",status="failed"))
            cli("observe",root/"game.json",code=2)
            self.assertEqual(load(job/"observations"/(key+".json"))[-1]["status"],"failed")
            cli("restore",key)
            self.assertEqual(tree(dest),old)
            cli("install",key,code=1)
            cli("observe",root/"game.json",code=1)
