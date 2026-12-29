"""No subscriptions or live jobs. Only a frozen, previously isolated diagnostic copy is read."""
import json
from storage import *
from motion_store import physics_key
from managed_harness import Copies


def run():
    source=WORK/"sixia-convergence-check/job/work"
    baseline=json.loads((source.parent/"plan.json").read_text(encoding="utf-8-sig"))["baseline"]
    def check(path):
        return {p.relative_to(path).as_posix():digest(p) for p in inventory(path)}
    assert len(baseline)==115 and check(source)==baseline
    root=Path(tempfile.mkdtemp(prefix="usage-test-",dir=Path(__file__).resolve().parent))
    try:
        store=Store("replay",root/"managed",hours=0)
        before=root/"full"
        for i in range(4):
            shutil.copytree(source,before/str(i),copy_function=shutil.copyfile)
        full=footprint(before)
        assert all(check(before/str(i))==baseline for i in range(4))
        versions=[]
        for i in range(4):
            versions.append(store.clone(source,role="trial"))
            assert check(versions[-1])==baseline
        linked=footprint(store.home)
        assert store.linked and linked["allocated"] < .55*full["allocated"]
        name=max((p for p in inventory(source) if p.suffix.lower()==".dds"),
                 key=lambda p:p.stat().st_size).relative_to(source)
        path=versions[-1]/name
        assert path.samefile(versions[0]/name) and not path.samefile(source/name)
        store.edit(path)
        with path.open("r+b") as stream:
            stream.seek(150)
            v=stream.read(1)[0]
            stream.seek(150)
            stream.write(bytes([v^1]))
        assert all(check(p)==baseline for p in versions[:-1])
        assert {n for n,h in check(versions[-1]).items() if baseline[n]!=h}=={name.as_posix()}
        edited=footprint(store.home)
        store.mark(versions[0],"best")
        store.mark(versions[-1],"latest")
        assert len(store.collect(True))==2
        assert check(versions[0])==baseline
        # Reproduce actual module-level adapters for best, recovery and sculpt.
        snapshots=Copies(store,"direction")
        best=snapshots.copytree(source,root/"direction/best/one")
        recovery=snapshots.copytree(best,root/"direction/recovery/two")
        sculpt=Copies(store,"sculpt").copytree(recovery,root/"variant")
        assert check(best)==check(recovery)==check(sculpt)==baseline
        assert (best/name).samefile(sculpt/name)
        assert not (sculpt/"CissiaBodyPosition.buf").samefile(recovery/"CissiaBodyPosition.buf")
        assert physics_key(versions[0],"actor","v")==physics_key(versions[-1],"actor","v")
        assert check(source)==baseline
        report=dict(inputFiles=len(baseline),copies=4,full=full,shared=linked,edited=edited,
                    savingPercent=round(100*(1-linked["allocated"]/full["allocated"]),2),
                    detached=str(name),retained=["best","latest"],removed=2)
    finally:
        discard(root)
    assert not root.exists()
    report["temporaryRemoved"]=True
    print(json.dumps(report,indent=2))


def sandbox():
    import managed_harness
    from unittest.mock import patch
    source=WORK/"sixia-convergence-check/job/work"
    plan=json.loads((source.parent/"plan.json").read_text(encoding="utf-8-sig"))
    baseline=plan["baseline"]
    root=Path(tempfile.mkdtemp(prefix="sandbox-test-",dir=Path(__file__).resolve().parent))
    try:
        store=Store("sandbox",root/"managed")
        store.linked=False
        h=managed_harness.configure(store)
        from test_harness import fixture
        from common import tree
        import supervisor
        assert len(baseline)==115 and tree(source)==baseline
        spec,_,_,_=fixture(root)
        spec.pop("install")
        spec.pop("mesh",None)
        spec.update(ini=plan["spec"]["ini"])
        job=root/"job"
        h.initialize(job,spec)
        full=root/"full"
        versions=[]
        count=8
        with store.reserve(0,job),patch.object(os,"link",side_effect=AssertionError("unexpected link")):
            for i in range(count):
                mod=full/str(i)
                shutil.copytree(source,mod,copy_function=shutil.copyfile)
                with (mod/spec["ini"]).open("ab") as f:
                    f.write(f"\n; storage test {i}\n".encode())
                dest=Path(supervisor.mkdtemp(dir=job,prefix="revision-"))
                supervisor.shutil.copytree(mod,dest,dirs_exist_ok=True)
                h.bind(job,dest)
                versions.append(dest)
                assert [p for p in versions if p.exists()]==versions[-2:]
                assert all(p.stat().st_nlink==1 for p in inventory(dest))
        before,after=footprint(full),footprint(store.home)
        assert after["allocated"] < .27*before["allocated"]
        assert tree(source)==baseline and not any(store.pool.iterdir())
        for i in (-1,-2):
            assert tree(versions[i])==tree(full/str(count+i))
        assert Path(h.candidate(job,h.plan(job))["mod"])==versions[-1]
        h.bind(job,versions[-2])
        assert h.candidate(job,h.plan(job))["files"]==tree(full/str(count-2))
        with patch.object(os,"link",side_effect=AssertionError("unexpected link")):
            failed=store.clone(full/"0",store.scratch/"revision-invalid","trial")
            (failed/spec["ini"]).unlink()
            try:
                h.bind(job,failed)
            except ValueError:
                pass
            else:
                raise AssertionError("accepted missing INI")
            assert all(p.exists() for p in versions[-2:])
            assert Path(h.candidate(job,h.plan(job))["mod"])==versions[-2]
        report=dict(copies=count,full=before,managed=after,links=False,rollback=True,
                    failedBindPreserved=True,saved=before["allocated"]-after["allocated"],originalFiles=len(baseline))
    finally:
        discard(root)
    assert not root.exists()
    print(json.dumps(dict(report,temporaryRemoved=True),indent=2))


def harness_tests():
    import unittest
    from managed_harness import configure
    root=Path(tempfile.mkdtemp(prefix="harness-test-",dir=Path(__file__).resolve().parent))
    try:
        store=Store("regression",root/"storage")
        store.linked=False
        configure(store)
        from test_sculpt import SculptTests
        from common import load
        class Retention(SculptTests):
            def test_rejected_copy(self):
                self.test_two_reduced_drafts_from_one_source()
                row=load(self.job/"sculpt.json")["history"][1]
                folder=Path(row["folder"])
                self.assertTrue((folder/"variant-0/mod").is_dir())
                self.assertFalse((folder/"variant-1/mod").exists())
                for variant in folder.glob("variant-*"):
                    self.assertTrue((variant/"export.json").is_file())
                    self.assertTrue((variant/"views").is_dir())
                    self.assertFalse((variant/"edited.npy").exists())
                    self.assertFalse((variant/"input.npz").exists())
        suite=unittest.defaultTestLoader.loadTestsFromNames(["test_supervisor","test_sculpt",
            "test_direction","test_refine","test_guard","test_controller","test_convergence","test_shoe_fit"])
        suite.addTest(Retention("test_rejected_copy"))
        if not unittest.TextTestRunner().run(suite).wasSuccessful():
            sys.exit(1)
    finally:
        discard(root)


if __name__=="__main__":
    if "--harness" in sys.argv:
        harness_tests()
    elif "--links" in sys.argv:
        run()
    else:
        sandbox()
