"""Numerical checks on resolved D3D11 pixels, without a game or installation."""
from pack import HERE,parse,decode,SAMPLES
from render import Renderer
import numpy as np
import json
from tempfile import TemporaryDirectory

def measure_axis(img):
    size=img.shape[0]
    y,x=np.mgrid[:size,:size]+.5-size/2
    weight=img[:,:,0].astype(float)**2
    xy=(weight*x*y).sum()
    values,vectors=np.linalg.eigh([[(weight*x*x).sum(),xy],[xy,(weight*y*y).sum()]])
    return float(np.degrees(np.arctan2(*vectors[::-1,1]))%180),float(values[1]/values[0])

def angular_delta(a,b):
    return abs((a-b+90)%180-90)

def direction(dev):
    options=dict(shape=2,mode=1,uv=.32,normals=1,light=(0,0,1),bg=(0,0,0))
    imgs=[dev.render(turn=t,**options) for t in (0,90,180)]
    angles,ratios=zip(*(measure_axis(x) for x in imgs))
    change=angular_delta(*angles[:2])
    assert change>75 and min(ratios)>1.12 and angular_delta(angles[2],angles[0])<1,(angles,ratios)
    assert np.abs(imgs[0]-imgs[2]).mean()<1e-5
    controls=[dev.render(turn=t,anis=0,**options) for t in (0,90)]
    assert np.max(abs(controls[0]-controls[1]))<1e-5
    # Fix yarn and rotate the light on a flat sample at fixed inclination.
    responses=[]
    for anis in [0,1]:
        row=[]
        for t in np.deg2rad(np.arange(0,180,15)):
            radiance=dev.render(shape=0,uv=1,mode=1,light=(np.cos(t),np.sin(t),.65),
                                anis=anis,normals=0)[:,:,0]
            row.append(float(radiance.mean()))
        responses.append(row)
    contrast=[float(np.ptp(v)/np.mean(v)) for v in responses]
    assert contrast[0]<.01 and contrast[1]>.1
    pile_delta=None
    if dev.tag=='velvet':
        reference=dev.render(shape=2,light=(.84,.21,.4))
        no_pile=dev.render(shape=2,light=(.84,.21,.4),pile=0)
        pile_delta=float(np.abs(reference-no_pile).mean())
        assert pile_delta>.001
    return dict(axes_degrees=angles,turn90_delta=change,anisotropic_ratios=ratios,
                rotation_illumination=responses,relative_span=contrast,pile_delta=pile_delta)

def alpha(dev,fmt,chain,require_both=True):
    ref=decode(fmt,chain[0])[:,:,3]/255
    args=dict(shape=0,uv=1,mip=0)
    black=dev.render(**args,bg=(0,0,0))
    white=dev.render(**args,bg=(1,1,1))
    a=black[:,:,3]
    # A card drawn later and farther away must contribute exactly the uncovered fraction.
    diff=abs((white[:,:,:3]-black[:,:,:3])-(1-a[:,:,None]))
    assert np.array_equal(a,white[:,:,3]) and diff.max()<.002
    assert np.max(abs(a-ref))<=.251
    holes,solid=ref<.02,ref>.98
    if require_both:assert holes.any() and solid.any()
    if holes.any():assert a[holes].max()<=.25
    if solid.any():assert a[solid].min()>=.75
    if require_both:assert a[holes].mean()<.025 and a[solid].mean()>.975
    return dict(background_max_error=float(diff.max()),open_pixels=int(holes.sum()),
                opaque_pixels=int(solid.sum()),open_mean=float(a[holes].mean()) if holes.any() else None,
                opaque_mean=float(a[solid].mean()) if solid.any() else None,coverage=float(a.mean()))

def test():
    full=Renderer(1024)
    dev=Renderer(256)
    report={}
    for tag in SAMPLES:
        dev.material(tag)
        folder=HERE/'dds'/tag
        audit=json.loads((folder/'check.json').read_bytes())
        fmt,chain=parse(folder/'Diffuse.dds')
        assert fmt==99 and len(chain)==11
        for k,r in audit['textures'].items():
            assert r['format']=={'Diffuse':99,'Weave':83,'Occlusion':80}.get(k,98)
            assert len(r['mips'])==11 and all(m['mae']<7 for m in r['mips'])
        source=audit['textures']['Diffuse']['mips'][0]['source']
        coverage=[float(dev.render(shape=0,uv=1,mip=i)[:,:,3].mean()) for i in range(11)]
        assert max(abs(value-source) for value in coverage)<.012,(tag,coverage)
        row=dict(coverage_at_mips=coverage,source=source)
        if source<1:
            full.material(tag)
            row.update(alpha=alpha(full,fmt,chain))
        else:
            assert min(coverage)==1
            row.update(direction=direction(dev))
        report[tag]=row
        print(tag,'OK',row.get('direction',{}).get('turn90_delta'),min(coverage),max(coverage),flush=True)
    with TemporaryDirectory(dir=HERE) as temp:
        p=HERE/'dds/lace/Diffuse.dds'
        data=p.read_bytes()
        trial=type(p)(temp)/'damaged.dds'
        for bad in [data[:-1],data+b'0',data[:128]+bytes(4)+data[132:]]:
            trial.write_bytes(bad)
            try:parse(trial)
            except ValueError:continue
            raise AssertionError('accepted a malformed mip chain')
    (HERE/'gpu-check.json').write_text(json.dumps(report,indent=2),encoding='utf8')
if __name__=='__main__':test()
