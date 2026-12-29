"""Exercise every available material through the same D3D11 pipeline."""
import json, traceback, sys
import numpy as np
from batch import OUT, HERE, CAT, write, digest
from pack import parse, N
from render import picture, Renderer
from verify import alpha, direction

ROOT=OUT/'dds'
VERSION=digest(b''.join((HERE/n).read_bytes() for n in ('cloth.hlsl','render.py','verify.py','gpu_batch.py')))

def current(p):
    if not (p/'gpu.json').is_file():return False
    report=json.loads((p/'gpu.json').read_bytes())
    return (report['version']==VERSION and report['check']==digest((p/'check.json').read_bytes())
            and all((p/n).exists() and digest((p/n).read_bytes())==v for n,v in report['images'].items()))

def test(dev,full,key):
    p=ROOT/key
    raw=(p/'check.json').read_bytes()
    meta=json.loads(raw)
    dev.material(key,ROOT)
    assert meta['asset']==key and all(len(t['mips'])==11 for t in meta['textures'].values())
    coverage=[float(dev.render(shape=0,uv=1,mip=i)[:,:,3].mean()) for i in range(11)]
    src=meta['textures']['Diffuse']['mips'][0]['source']
    result=dict(version=VERSION,check=digest(raw),coverage=coverage,images={})
    if meta['alpha']:
        full.material(key,ROOT)
        result['alpha']=alpha(full,*parse(p/'Diffuse.dds'),require_both=False)
        coverage[0]=result['alpha']['coverage']
        coverage[1]=float(full.render(shape=0,uv=1,mip=1)[:,:,3].mean())
    else:assert min(coverage)==1
    assert max(abs(c-src) for c in coverage)<.012,(key,coverage,src)
    options=dict(shape=2,mode=1,uv=.32,light=(0,0,1),bg=(0,0,0))
    a,b,c=[dev.render(turn=t,**options) for t in (0,90,180)]
    result['rotation_delta']=float(abs(a-b).mean())
    assert abs(a-c).mean()<1e-5
    off=[dev.render(turn=t,anis=0,**options) for t in (0,90)]
    assert abs(off[0]-off[1]).max()<1e-5
    if key in ('PolyHaven/crepe_satin','PolyHaven/velour_velvet'):
        result['direction']=direction(dev)
    views=[dev.render(shape=s,light=l,pile=1.15 if 'velvet' in key.lower() else 0)
           for s,l in [(1,(-.56,.48,.69)),(1,(.56,.48,.69)),(2,(.32,.14,.8))]]
    assert float(abs(views[0]-views[1]).mean())>0
    for name,v in zip(('fold.jpg','side.jpg','sphere.jpg'),views):
        picture(v).save(p/name,quality=92)
        result['images'][name]=digest((p/name).read_bytes())
    write(p/'gpu.json',result)
    (p/'gpu-error.txt').unlink(missing_ok=True)

if __name__=='__main__':
    if not __debug__:raise RuntimeError('checks require assertions')
    dev,full=Renderer(320),Renderer(N)
    errors=[]
    for key in sys.argv[1:] or CAT:
        if key not in CAT:raise ValueError(key)
        p=ROOT/key
        if not (p/'check.json').is_file() or current(p):continue
        try:
            test(dev,full,key)
            print(key,'ok',flush=True)
        except Exception:
            errors.append(key)
            (p/'gpu-error.txt').write_text(traceback.format_exc(),encoding='utf8')
            print(key,'failed',flush=True)
    if errors:sys.exit(str(errors))
