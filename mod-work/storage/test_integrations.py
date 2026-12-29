"""Exercise public integration boundaries using only isolated inputs and outputs."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import json
import os
import struct
import sys
import tempfile
import unittest

from storage import Store,WORK,discard,digest
from motion_store import MotionStore
import managed_harness


class Integrations(unittest.TestCase):
    def setUp(self):
        self.root=Path(tempfile.mkdtemp(dir=Path(__file__).parent))
        self.addCleanup(discard,self.root)
        self.store=Store("integration",self.root/"storage")
        self.enterContext(patch.dict(os.environ,CODEX_THREAD_ID="",CODEX_SESSION_ID=""))
        self.enterContext(patch.object(sys,"path",sys.path.copy()))

    def test_lab(self):
        import managed_lab
        lab=managed_lab.configure(self.store)
        src=self.root/"input"
        src.mkdir()
        (src/"item.ini").write_text("test")
        for name in ["map.dds","body.buf","unrelated.log"]:
            (src/name).write_bytes(os.urandom(128*1024))
        for name in ("first","next"):
            out=self.root/name
            out.mkdir()
            lab.inputs(src,out,independent=True)
            self.assertFalse((out/"unrelated.log").exists())
            self.assertFalse((src/"map.dds").samefile(out/"map.dds"))
        self.assertEqual((self.root/"first/map.dds").samefile(out/"map.dds"),self.store.linked)
        self.assertFalse((self.root/"first/body.buf").samefile(out/"body.buf"))
        (out/"body.buf").write_bytes(b"modified")
        self.assertEqual(digest(src/"body.buf"),digest(self.root/"first/body.buf"))

    def test_motion(self):
        import numpy as np
        here=WORK/"nahida-panel-viewer/motion"
        sys.path.insert(0,str(here))
        import playback,takes,pipeline
        manager=MotionStore(here,self.store)
        self.enterContext(patch.object(pipeline,"managed",manager))
        capture=self.root/"raw.bin"
        capture.write_bytes(b"raw")
        t=SimpleNamespace(actor="actor",key="take",gap=[])
        self.enterContext(patch.object(takes,"get",return_value=t))
        self.enterContext(patch.object(playback,"capture_files",return_value=[capture]))
        parts=np.zeros(4)
        model=SimpleNamespace(actor=t.actor,key="one",x=parts,w=parts,j=parts,ids=parts,f=parts)
        meta=json.dumps(dict(vibration=None)).encode()
        data=struct.pack("<I",len(meta))+meta+b"\0"*128
        runner=SimpleNamespace(model=model,vibration=SimpleNamespace(history=[],names=[]),
                               frame=lambda *a:data)
        src=self.root/"mod"
        src.mkdir()
        (src/"Body.buf").write_bytes(b"physics")
        manager.register(model.key,src,t.actor)
        cache=pipeline.cache(model.key,t.key)
        raw=cache/"frame.tmp.npz"
        np.savez_compressed(raw,position=np.zeros(1000),tick=1)
        manager.publish(raw,cache/"0.npz")
        old=playback.Playback(runner,t,"after",())
        old.prepare(0,())
        (src/"Body.dds").write_bytes(b"material")
        model.key="two"
        manager.register(model.key,src,t.actor)
        self.assertEqual(pipeline.cache(model.key,t.key),cache)
        runner.frame=lambda *a:self.fail("recomputed identical playback")
        new=playback.Playback(runner,t,"after",())
        new.prepare(0,())
        self.assertEqual(new.file(0),old.file(0))
        self.assertNotEqual(new.token,old.token)
        (src/"Body.buf").write_bytes(b"geometry")
        manager.register("three",src,t.actor)
        active=pipeline.cache("three",t.key)
        self.assertNotEqual(active,cache)
        manager.prune({"three":model},{})
        self.assertFalse(cache.exists())
        self.assertTrue(active.exists())
        manager.prune({},{})
        self.assertFalse(active.exists())
        self.assertEqual(self.store.status()["pending"],[])

    def test_managed_refine_and_status(self):
        sys.path.insert(0,str(managed_harness.BASE))
        from test_harness import fixture
        from common import tree,save
        spec,data,src,_=fixture(self.root)
        job=self.root/"job"
        spec.pop("install")
        spec.update(scope="refine",baseline=str(src),
            refine=dict(history="previous work",preserve="shape",
                        targets=[dict(part="skirt",view="front",issue="pattern",files=["surface.jpg"])]))
        (src/"Extra.dds").write_bytes(os.urandom(256*1024))
        save(self.root/"spec.json",spec)
        argv=["managed_harness.py","refine",str(job),str(self.root/"spec.json"),"--local-only"]
        with patch.object(sys,"argv",argv),patch.object(managed_harness,"Store",return_value=self.store):
            self.assertEqual(managed_harness.main(),0)
        self.assertTrue((job/"storage-owner.txt").is_file())
        self.assertEqual(tree(job/"work"),tree(src))
        import harness as h
        candidate=h.candidate(job,h.plan(job))
        self.assertEqual(h.tools(),candidate["tools"])
        self.assertIn(str(Path(managed_harness.__file__).resolve()),candidate["tools"])
        self.assertFalse((src/"Extra.dds").samefile(job/"work/Extra.dds"))
        self.assertEqual(self.store.status()["items"][0][:2],("integration","work"))


if __name__=="__main__":
    unittest.main()
