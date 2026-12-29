from storage import *
import unittest
from unittest.mock import patch
import subprocess
import shutil
from motion_store import physics_key

class StorageTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.source=self.root/"sample"
        self.source.mkdir()
        self.payload=os.urandom(256*1024)
        (self.source/"test.dds").write_bytes(self.payload)
        (self.source/"test.ini").write_text("label")
        self.store=Store("alpha",self.root/"store",hours=0)
        self.addCleanup(self.clean)

    def clean(self):
        for path in self.store.scratch.iterdir():
            discard(path)
        for p in self.store.pool.iterdir():
            unlink(p)

    def test_isolation(self):
        a=self.store.clone(self.source,role="trial")
        b=self.store.clone(self.source,role="trial")
        path=a/"test.dds"
        self.assertEqual(path.samefile(b/path.name),self.store.linked)
        self.assertFalse(path.samefile(self.source/path.name))
        if os.name=="nt" and self.store.linked:
            with self.assertRaises(PermissionError):
                path.write_bytes(b"blocked")
        self.store.edit(path)
        path.write_bytes(b"edited")
        self.assertEqual((b/path.name).read_bytes(),self.payload)
        self.assertEqual((self.source/path.name).read_bytes(),self.payload)
        self.assertEqual(self.store.collect(True),[str(b)])
        self.assertTrue(path.exists())

    def test_sandbox_archive_and_rollback(self):
        self.store.linked=False
        a=self.store.checkpoint(self.source,"shirt")
        for role in ("best","approved","recovery"):
            pinned=self.store.checkpoint(self.source,"shirt",role)
        for i in range(5):
            (self.source/"test.ini").write_text("v"+str(i))
            b=self.store.checkpoint(self.source,"shirt")
        self.assertLess(footprint(self.store.home)["allocated"],2*len(self.payload))
        self.assertFalse(a.exists())
        restored=self.store.restore(pinned,self.root/"restored")
        self.assertEqual((restored/"test.ini").read_text(),"label")
        self.assertEqual((restored/"test.dds").read_bytes(),self.payload)
        self.assertEqual(self.store.collect(True),[])
        self.assertEqual(len(list(self.store.history.iterdir())),5)
        self.assertTrue(b.exists())
        self.assertNotIn(str(restored),self.store.collect())
        with self.assertRaises(ValueError):
            self.store.restore(b,self.source)

    def test_reject_over_budget_before_copy(self):
        self.store.policy["job"]=4096
        with self.assertRaises(OSError):
            self.store.clone(self.source,self.root/"large")
        self.assertFalse((self.root/"large").exists())
        self.assertEqual(list(self.store.pool.iterdir()),[])
        self.store.policy["floor"]=10**18
        with self.assertRaises(OSError),self.store.reserve(0):
            self.fail()

    def test_no_links_rolling_rollback_and_isolation(self):
        self.store.linked=False
        self.store.policy["hours"]=48
        other=Store("beta",self.store.home)
        other.linked=False
        foreign=other.revision(self.source,"skirt")
        sibling=self.store.revision(self.source,"top")
        def save():
            return self.store.revision(self.source,"skirt")
        with self.store.reserve(0,self.root),patch.object(os,"link",side_effect=AssertionError):
            a,b=save(),save()
            self.store.advance(a,series="manual/skirt")
            with patch("storage.private_copy",side_effect=OSError),self.assertRaises(OSError):
                save()
            self.assertTrue(a.exists() and b.exists())
            c=save()
            self.assertFalse(b.exists())
            self.store.mark(c,"approved")
            (a/"test.ini").write_text("manual edit")
            d=save()
            with other.reserve(0,d):
                e,f=save(),save()
                self.assertTrue(d.exists())
            g=save()
            self.assertFalse(d.exists() or e.exists())
            self.assertTrue(all(p.exists() for p in (foreign,sibling,a,c,f,g)))
            self.assertEqual((a/"test.ini").read_text(),"manual edit")

    def test_automatic_best_and_replaced_or_changed_output(self):
        self.store.linked=False
        def best(i):
            folder=self.store.clone(self.source,self.root/str(i),"best",managed=True)
            self.store.advance(folder,series="a",slot="best")
            return folder
        old=best(0)
        new=best(1)
        self.assertFalse(old.exists())
        new.rename(old)
        shutil.copytree(old,new)
        best(2)
        self.assertTrue(new.exists())
        draft=self.store.clone(self.source,self.root/"variant"/"mod",managed=True)
        (draft/"other").write_text("user")
        self.store.reject(draft)
        self.assertTrue((draft/"other").exists())

    def test_archive_reclaims_unreferenced_payloads(self):
        self.store.linked=False
        for i in range(5):
            (self.source/"test.dds").write_bytes(bytes([i])*65536)
            last=self.store.checkpoint(self.source,"a")
        self.assertEqual(len(list(self.store.pool.iterdir())),3)
        self.assertEqual(len(list(self.store.history.iterdir())),2)
        self.assertTrue(last.exists())

    def test_session_isolation(self):
        a=self.store.clone(self.source,role="trial")
        b=Store("beta",self.store.home,hours=0)
        self.assertEqual(b.collect(True),[])
        with self.assertRaises(ValueError):
            b.edit(a/"test.dds")
        with self.store.reserve(0):
            self.assertEqual(self.store.collect(True),[])
        self.assertEqual(self.store.collect(True),[str(a)])

    def test_active_revision_and_modified_draft(self):
        def revision(name):
            return self.store.clone(self.source,self.store.scratch/("revision-"+name),"trial")
        a,b,c=[revision(n) for n in "abc"]
        self.store.advance(a)
        self.store.advance(b)
        self.store.mark(b,"approved")
        self.store.advance(c)
        self.assertFalse(a.exists())
        self.assertEqual(self.store.collect(True),[])
        self.assertTrue(c.exists() and b.exists())

    def test_exception_cleanup(self):
        with self.assertRaises(ArithmeticError):
            with self.store.experiment(MIB) as trial:
                (trial/"array.npy").write_bytes(self.payload)
                self.assertEqual(self.store.status()["reserved"],MIB)
                raise ArithmeticError()
        self.assertFalse(trial.exists())
        self.assertEqual(self.store.status()["reserved"],0)

    def test_reservations_across_processes_and_crash(self):
        code="""from storage import *
import sys
s=Store('beta',Path(sys.argv[1]),total=1000)
with s.reserve(600):
    os._exit(0)
"""
        def spawn():
            return subprocess.run([sys.executable,"-B","-c",code,str(self.store.home)],
                                  cwd=Path(__file__).parent,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        with self.store.reserve(500):
            conflict=spawn()
            self.assertIn(b"storage budget",conflict.stderr)
        self.assertEqual(spawn().returncode,0)
        self.assertEqual(self.store.status()["reserved"],0)

    def test_cache_leases_and_lru(self):
        self.store.policy['cache']=300000
        def populate(d):
            temp=d/"frame.tmp"
            temp.write_bytes(self.payload)
            self.store.publish(temp,d/"frame.npz")
        a=self.store.cache_dir("foo")
        populate(a)
        b=self.store.cache_dir("bar")
        with self.assertRaises(OSError):
            populate(b)
        self.assertTrue(a.is_dir())
        self.store.close_cache(a)
        populate(b)
        self.assertFalse(a.exists())
        self.assertEqual((b/"frame.npz").read_bytes(),self.payload)
        self.assertEqual(self.store.collect(True),[])
        self.store.close_cache(b)
        self.assertEqual(self.store.collect(True),[str(b)])

    def test_physics_key(self):
        alt=self.root/"alt"
        shutil.copytree(self.source,alt)
        (alt/"test.dds").write_bytes(b"new texture")
        self.assertEqual(physics_key(alt,"A","v"),physics_key(self.source,"A","v"))
        for suffix in ["buf","ini","hlsl","hlsli","ib"]:
            prev=physics_key(alt,"A","v")
            (alt/("body."+suffix)).write_bytes(b"new data")
            self.assertNotEqual(physics_key(alt,"A","v"),prev)

    def test_private_fallback_and_refusal(self):
        with patch.object(os,"link",side_effect=PermissionError):
            a=self.store.clone(self.source,role="trial")
        self.assertEqual((a/"test.dds").stat().st_nlink,1)
        with self.assertRaises(ValueError):
            self.store.clone(self.source,self.root/"external",role="trial")
        with self.assertRaises(FileExistsError):
            self.store.clone(a,self.source)
        self.assertEqual((self.source/"test.dds").read_bytes(),self.payload)

if __name__=="__main__":
    unittest.main()
