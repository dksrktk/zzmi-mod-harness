"""The active viewer keeps its original model identity. Only reusable computation is content-keyed."""
from pathlib import Path
import hashlib
import os
from contextlib import ExitStack

from storage import Store,digest,inventory

PHYSICS={".ini",".buf",".vb",".ib",".bin",".hlsl",".hlsli",".npy",".npz"}


def physics_key(folder,actor,engine):
    files=[(p.relative_to(folder).as_posix(),digest(p)) for p in inventory(folder)
           if p.suffix.lower() in PHYSICS or p.name=="Patrol.ini.disabled"]
    return hashlib.sha256(repr((actor,engine,sorted(files))).encode()).hexdigest()


class MotionStore:
    def __init__(self,here,store=None):
        self.store=store or Store(os.environ.get("CODEX_THREAD_ID") or "motion-viewer")
        self.engine=[digest(here/name) for name in
                     ("pipeline.py","compute.py","takes.py","assets.py","world_motion.py","combat.py")]
        self.models={}
        self.readers={}
        self.playing=set()
        self.paths={}
        self.store.collect(True)

    def register(self,key,folder,actor):
        if key not in self.readers:
            with ExitStack() as leases:
                leases.enter_context(self.store.reserve(0,Path(folder).resolve()))
                self.models[key]=(actor,physics_key(folder,actor,self.engine))
                self.readers[key]=leases.pop_all()

    def frames(self,key,take):
        from takes import get
        from playback import capture_files
        actor,model=self.models[key]
        token=(key,take)
        if token not in self.paths:
            captures=[(p.name,digest(p)) for p in capture_files(get(actor,take))]
            self.paths[token]=self.store.cache_dir(repr(("motion-v2",model,take,captures)))
        return self.paths[token]

    def playback(self,key):
        path=self.store.cache_dir("playback-v2/"+key)
        self.playing.add(path)
        return path

    def prune(self,models,playbacks):
        active={p.path for p in playbacks.values()}
        active.update(folder for (key,_),folder in self.paths.items() if key in models)
        for token,path in list(self.paths.items()):
            if token[0] not in models:
                del self.paths[token]
                if path not in active:
                    self.store.close_cache(path,evict=True)
        for key in set(self.models)-models.keys():
            del self.models[key]
            self.readers.pop(key).close()
        for path in self.playing-active:
            self.store.close_cache(path,evict=True)
        self.playing={p.path for p in playbacks.values()}

    def publish(self,temporary,target):
        self.store.publish(Path(temporary),target)
