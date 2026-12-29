"""Persistent job limits. Only uncached model calls reserve time and a call."""
from contextlib import contextmanager
import threading
import time
from common import load,need,save
import release

_guard=threading.Lock()

def limits(job):
    spec=load(job/'plan.json')['spec'] if (job/'plan.json').exists() else {}
    cfg=spec.get('limits',{})
    values=dict(calls=cfg.get('calls',64),seconds=cfg.get('seconds',7200),wall_seconds=cfg.get('wall_seconds',14400))
    need(all(type(v) is int and v>0 for v in values.values()),'invalid subscription limits')
    return values

def read(job):
    file=job/'usage.json'
    return load(file) if file.exists() else dict(calls=0,seconds=0,running={})

def resume_study(job):
    """An interrupted accounting write must never refund an unconfirmed call."""
    with _guard,release.lock(job/'usage.lock'):
        u=read(job)
        if not u['running']:return
        need(not (job/'plan.json').exists() and not any((job/'direction').glob('*/*.lock')),
             'active requests in reference study')
        u.setdefault('chargedAtTimeout',{}).update(u['running'])
        u['seconds']+=sum(u['running'].values())
        u['running']={}
        save(job/'usage.json',u)

def remaining(job,usage):
    cap=limits(job)
    active=cap['seconds']-usage['seconds']-sum(usage['running'].values())
    return min(active,usage.get('started',time.time())+cap['wall_seconds']-time.time())

def deadline(job,until):
    start=read(job).get('started',time.time())
    end=start+limits(job)['wall_seconds']
    return min(end,until) if until else end

def exhausted(job):
    u=read(job)
    return u['calls']>=limits(job)['calls'] or remaining(job,u)<1

def study_stop(job):
    """An unbound reference study belongs to the current request, never a paused production job."""
    import os,stop_guard,controller
    need(not (job/'plan.json').exists() and not (job/'candidate.json').exists(),'bound production job')
    session=os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SESSION_ID")
    if not session:return controller.stopped
    path=stop_guard.session_file(session)
    if not path.exists():return controller.stopped
    state=load(path)
    if state.get('mode')!='direct':return controller.stopped
    need(str(job.resolve()) not in state.get('jobs',{}).values(),'paused job')
    def stop():
        return not path.exists() or load(path)!=state or (job/'plan.json').exists() or (job/'candidate.json').exists()
    stop.study=job.resolve()
    return stop

@contextmanager
def reserve(job,role,timeout,*,stopped=None):
    import controller
    file=job/'usage.json'
    start=time.time()
    with _guard,release.lock(job/'usage.lock'):
        u=read(job)
        u.setdefault('started',start)
        schedule=job/'schedule.json'
        until=load(schedule).get('until') if schedule.exists() else None
        stop=stopped if role.startswith('wear-') and getattr(stopped,'study',None)==job.resolve() else controller.stopped
        need(not stop() and not (job/'superseded.json').exists(),'user control or superseded')
        if until:timeout=min(timeout,until-time.time())
        timeout=int(min(timeout,remaining(job,u)))
        need(u['calls']<limits(job)['calls'] and timeout>=1,'subscription budget or deadline reached')
        u['calls']+=1
        key=str(u['calls'])
        u['running'][key]=timeout
        u.setdefault('roles',{}).setdefault(role,0)
        u['roles'][role]+=1
        save(file,u)
    try:
        yield timeout
    finally:
        with _guard,release.lock(job/'usage.lock'):
            u=read(job)
            u['seconds']+=min(u['running'].pop(key),max(0,time.time()-start))
            save(file,u)
