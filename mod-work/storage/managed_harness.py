"""Entry point for NEW jobs. Keep the old runner and its signed tool set unchanged."""
import importlib
from contextvars import ContextVar
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from storage import Store, WORK, ASSETS, inventory, private_copy, digest, plain

BASE=WORK/"costume-harness"
drafts=ContextVar("drafts",default=None)


def discrete_metrics(metric):
    """A half-count interval around an integer contains exactly that one count."""
    def measure(state,reading,delta):
        if (reading["unit"]!="count" or reading["confidence"]=="low" or
                (reading["tolerance"]!=0 and state.get("tolerance")!=0)):
            return metric(state,reading,delta)
        from common import number,need
        for field in ("target","value"):
            n=number(reading[field])
            need(n>=0 and n==int(n),"exact count requires nonnegative integers")
        need(number(reading["tolerance"])>=0,"negative count tolerance")
        first="target" not in state
        result=metric(state,dict(reading,tolerance=0.5) if reading["tolerance"]==0 else reading,delta)
        if first and "target" in state:
            state["tolerance"]=reading["tolerance"]
        return result
    return measure


class Copies:
    """A module-local copy adapter. The system shutil module is never modified."""
    def __init__(self,store,module):
        self.store=store
        self.module=module

    def __getattr__(self,name):
        return getattr(shutil,name)

    def copytree(self,source,target,**options):
        target=Path(target)
        if self.module=="refine" and "--previous" in sys.argv:
            # carry removes obsolete files and overlays the latest edited parent.
            # Both phases must use independent, writable targets.
            size=sum(p.stat().st_size for p in inventory(Path(source)))
            with self.store.reserve(size):
                return shutil.copytree(source,target,copy_function=private_copy,**options)
        role="work"
        private=set()
        if self.module=="direction":
            role="best" if target.parent.name=="best" else "recovery"
        elif self.module=="supervisor" and target.parent==self.store.scratch:
            role="trial"
        elif self.module in ("sculpt","shoe_fit","refine"):
            # Vertex writers, including numpy.tofile, need private writable handles.
            private=ASSETS-{".dds",".png",".jpg"}
        elif self.module=="fabric":
            private={".dds"}
        elif self.module=="controller":
            if options.get("dirs_exist_ok"):
                # Panel overlays are permitted to change an existing DDS.
                for p in inventory(source):
                    dst=target/p.relative_to(source)
                    if dst.exists() and dst.stat().st_nlink>1:
                        self.store.edit(dst)
                return shutil.copytree(source,target,**options)
        if options.get("dirs_exist_ok") and target.exists() and any(target.iterdir()):
            raise ValueError("managed copies require an empty destination")
        automatic=self.module in ("supervisor","sculpt","shoe_fit","controller","direction")
        copy=self.store.clone(source,target,role,private,managed=automatic)
        if automatic and drafts.get() is not None:
            drafts.get()[copy]=None
        return copy


class ChildProcess:
    """Re-enter this runner in the supervisor's hidden worker."""
    def __getattr__(self,name):
        return getattr(subprocess,name)

    def Popen(self,cmd,**kwargs):
        if len(cmd)>4 and Path(cmd[4])==BASE/"supervisor.py":
            cmd=[*cmd[:4],str(Path(__file__).resolve()),"supervise",*cmd[5:],"--send","production"]
        return subprocess.Popen(cmd,**kwargs)

    def run(self,cmd,**kwargs):
        if len(cmd)>4 and Path(cmd[4])==WORK/"gel-lab"/"game.py":
            cmd=[*cmd[:4],str(Path(__file__).with_name("managed_lab.py")),*cmd[5:]]
        return subprocess.run(cmd,**kwargs)


def configure(store):
    sys.path.insert(0,str(BASE))
    import harness,supervisor,maker,refine,sculpt,controller,shoe_fit,direction
    import convergence
    convergence.metric=discrete_metrics(convergence.metric)
    for name in ("direction","sculpt","shoe_fit","surface","surface_atlas","fabric","controller","supervisor"):
        module=importlib.import_module(name)
        module.shutil=Copies(store,name)
    refine.shutil=Copies(store,"refine")
    private=Copies(store,"maker")
    private.copytree=lambda src,dst,**kw:shutil.copytree(src,dst,copy_function=private_copy,**kw)
    maker.shutil=private
    harness.release.shutil=private
    supervisor.subprocess=ChildProcess()
    harness.physics.subprocess=ChildProcess()
    original=supervisor.Supervisor.attempt
    def attempt(self,*args,**kwargs):
        base=self.job/"work" if self.src.get("diagnostic") else Path(self.src["mod"])
        size=sum(p.stat().st_size for p in inventory(base))
        with store.reserve(size):
            return original(self,*args,**kwargs)
    def protected(job):
        src=harness.load(job/"candidate.json")
        spec=harness.load(job/"plan.json")["spec"]
        paths=[src["mod"],src.get("ui"),src.get("build"),(src.get("mesh") or {}).get("root"),
               spec["baseline"],spec["source"]]
        if (job/"sculpt.json").is_file():
            paths.append(harness.load(job/"sculpt.json").get("original"))
        return paths

    def batch(func,job_of):
        def work(*args,**kwargs):
            outputs={}
            token=drafts.set(outputs)
            try:
                result=func(*args,**kwargs)
                if outputs:
                    job=job_of(*args)
                    keep=protected(job)
                    for path,files in outputs.items():
                        if path.exists() and not any(Path(p).is_relative_to(path) for p in keep if p):
                            store.reject(path,files,series=str(job.resolve()))
                return result
            finally:
                drafts.reset(token)
        return work

    supervisor.Supervisor.attempt=batch(attempt,lambda worker,*_:worker.job)
    sculpt.step=batch(sculpt.step,lambda worker,*_:worker.job)
    controller.prepare_shoes=batch(controller.prepare_shoes,lambda h,job,*_:job)
    export=sculpt.export
    def finished_export(job,src,folder,*args,**kwargs):
        temporary=[folder/name for name in ("input.npz","edited.npy") if not (folder/name).exists()]
        result=export(job,src,folder,*args,**kwargs)
        if drafts.get() is not None and result[0] in drafts.get():
            drafts.get()[result[0]]=result[1]
            # The queue has finished and export.json contains the verified output hash.
            for path in temporary:
                if path.is_file() and not path.is_symlink() and path.stat().st_nlink==1:
                    plain(path).unlink()
        return result
    sculpt.export=finished_export
    fit=shoe_fit.fit
    def fitted(src,rule,out):
        stages={}
        token=drafts.set(stages)
        result=None
        try:
            result=fit(src,rule,out)
            return result
        finally:
            drafts.reset(token)
            dest=Path(result["work"]) if result else None
            for stage in stages:
                store.moved_draft(stage,dest)
            if dest and drafts.get() is not None:
                drafts.get()[dest]=harness.load(Path(result["evidence"]))["files"]
    shoe_fit.fit=fitted
    assess=direction.assess
    def reviewed(job,*args,**kwargs):
        record=assess(job,*args,**kwargs)
        latest=job/"direction.json"
        if record and latest.is_file() and harness.load(latest)==record:
            for role in ("best","recovery"):
                path=job/"direction"/role/record["round"]
                if path.is_dir():
                    store.advance(path,series=str(job.resolve()),slot=role,keep=protected(job))
        return record
    direction.assess=reviewed
    def revision(*,dir,prefix):
        if prefix!="revision-":
            raise ValueError("unexpected supervisor output")
        return tempfile.mkdtemp(dir=store.scratch,prefix=prefix)
    supervisor.mkdtemp=revision
    bind=harness.bind
    def publish(job,mod,*args,**kwargs):
        key=bind(job,mod,*args,**kwargs)
        src=harness.load(job/"candidate.json")
        if src["id"]==key:
            store.advance(Path(src["mod"]),series=str(job.resolve()),files=src["files"],keep=protected(job))
        return key
    harness.bind=publish
    # Keep the storage implementation in new jobs' evidence, without changing legacy job hashes.
    tools=harness.tools
    def versions():
        return tools() | {str(f):digest(f) for f in (Path(__file__).resolve(),
                            Path(__file__).with_name("execution.py").resolve(),
                            Path(__file__).with_name("storage.py").resolve(),
                            Path(__file__).with_name("managed_lab.py").resolve())}
    harness.tools=versions
    return harness


def main():
    if len(sys.argv)<3 or sys.argv[1] in ("-h","--help"):
        sys.path.insert(0,str(BASE))
        import harness
        return harness.cli()
    mode=sys.argv[1]
    path=Path(sys.argv[3] if mode=="supervise" and len(sys.argv)>3 else sys.argv[2]).resolve()
    marker=path/"storage-owner.txt"
    if mode in ("permissions","view-target"):
        sys.path.insert(0,str(BASE))
        import execution
        return execution.invoke(None,path,mode)
    if marker.is_file():
        owner=marker.read_text("utf-8").strip()
    else:
        owner=os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SESSION_ID") or str(path)
        if (path/"plan.json").exists():
            # Old jobs retain the exact integration they started with.
            sys.path.insert(0,str(BASE))
            import harness
            return harness.cli()
    sys.path.insert(0,str(BASE))
    import execution
    os.environ["NAHIDA_STORAGE_OWNER"]=owner
    store=Store(owner)
    runner=configure(store)
    if mode=="status" or mode=="supervise" and sys.argv[2] in ("status","pause"):
        return runner.cli()
    if mode in ("plan","refine","supervise","control") and sys.argv[2] not in ("status","pause"):
        store.collect(True)
    with store.reserve(0,path):
        try:
            return execution.invoke(runner,path,mode)
        finally:
            if mode in ("plan","refine") and (path/"plan.json").is_file() and not marker.exists():
                with marker.open("x",encoding="utf-8") as out:
                    out.write(owner)


if __name__=="__main__":
    try:
        sys.exit(main())
    except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as e:
        sys.exit(f"blocked: {e}")
