"""Offline colour, anisotropic and TTL passes on real meshes. No game changes."""
import sys, json, traceback
import numpy as np
from outfit import Outfit, TARGETS, material, HERE, OUT, CAT, digest, CHANNELS
from batch import write
from render import picture, call, P, U, parse
sys.path.insert(0,str(HERE/'game'))
from probe import Probe, COLOR, MASK, FRAME, compile_src, VS

PS=COLOR.read_bytes()
SILK=(HERE/'game/SilkPS.hlsl').read_bytes()
VERSION=digest(b''.join(p.read_bytes() for p in [HERE/'replay.py',HERE/'game/probe.py',HERE/'outfit.py',MASK])+PS+SILK)

def run(d,code,targets,key):
    folder,m=material(key,trial=True)
    mm=m['dimensions_mm']
    report=dict(check=digest((folder/'check.json').read_bytes()),version=VERSION,draws={},
                scale='source-mm' if mm else 'existing-UV')
    refs={}
    for k in CHANNELS+('Weave',):
        fmt,chain=parse(folder/(k+'.dds'))
        tex=d.tex(fmt,1,8,1,levels=chain)
        refs[k]=d.create(7,[P,P],[tex,None])
    for slot,k in zip((3,4,6,7),CHANNELS):d.bind(8,slot,[refs[k]])
    d.bind(8,88,[refs[k] for k in ('Weave','MaterialMap','LightMap','NormalMap')])
    d.cache['Fabric/LaceMask']=refs['Diffuse']
    for target,t in targets.items():
        rows=report['draws'][target]={}
        for g in t.groups:
            buf,mesh=t.mesh(g,mm)
            d.geometry(False,mesh=mesh)
            base=d.draw(PS)
            out=d.draw(code,True)
            if not np.isfinite(out).all() or not np.isfinite(base).all():raise ValueError('nonfinite')
            inside=base[0,:,:,3]>.5
            assert inside.any() and base[0,:,:,:3][inside].max()>0,(key,target,g,'no pixels')
            assert np.array_equal(base[1:],out[1:]) and np.array_equal(base[0,:,:,3],out[0,:,:,3])
            assert np.array_equal(base[0][~inside],out[0][~inside])
            delta=out[0,:,:,:3]-base[0,:,:,:3]
            assert delta.min()>=0
            row=rows[g]=dict(pixels=int(inside.sum()),uv_hash=digest(buf.tobytes()),max_added=float(delta.max()))
            preview=out[0].copy()
            preview[~inside,:3]=[.035,.04,.055]
            if m['alpha']:
                mask=d.coverage(True)
                inv=d.coverage(False)
                active=mask[:,:,3]>.5
                assert active.any() and np.array_equal(active,inside)
                assert np.max(abs(mask[:,:,0][active]+inv[:,:,0][active]-1))<.0011
                row['coverage']=float(mask[:,:,0][active].mean())
                if target=='sleeve':
                    black,white,hidden=d.composite(out[0],mask)
                    err=float(abs((white-black)[:,:,:3]-(1-mask[:,:,:1])).max())
                    assert err<.001 and abs(hidden-1).max()<.0001
                    row['ttl_error']=err
                    preview=black+.16*(white-black)
                    d.program(compile_src(VS,b'vs'),True)
                else:
                    preview[:,:,:3]=.1+(preview[:,:,:3]-.1)*mask[:,:,0:1]
            path=folder/(target+'-'+g+'.jpg')
            picture(preview).save(path,quality=92)
            row['image']=digest(path.read_bytes())
    write(folder/'replay.json',report)
    (folder/'replay-error.txt').unlink(missing_ok=True)

def main():
    if not __debug__:raise RuntimeError('checks require assertions')
    targets={n:Outfit(*params) for n,params in TARGETS.items()}
    write(OUT/'geometry.json',dict(version=VERSION,program=COLOR.name,frame=FRAME.name,
            meshes={n:dict(parts=t.parts,ini=digest(t.path.read_bytes()),
            buffers={g:digest(b''.join(x.tobytes() for x in data)) for g,data in t.groups.items()}) for n,t in targets.items()}))
    d=Probe(320)
    code=compile_src(SILK)
    start=len(d.owned)
    errors=[]
    for key in sys.argv[1:] or CAT:
        if key not in CAT:raise ValueError(key)
        folder=OUT/'dds'/key
        if not (folder/'gpu.json').exists():continue
        (folder/'replay.json').unlink(missing_ok=True)
        try:
            run(d,code,targets,key)
            print(key,'ok',flush=True)
        except Exception:
            errors.append(key)
            (folder/'replay-error.txt').write_text(traceback.format_exc(),encoding='utf8')
            print(key,'failed',flush=True)
            if len(errors)>=10:break
        finally:
            d.cache.clear()
            for obj in reversed(d.owned[start:]):call(obj,2,U,[])
            del d.owned[start:]
    if errors:sys.exit(str(errors))

if __name__=='__main__':main()
