"""Convert the local library to standalone swatches. Never writes to a mod."""
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor, as_completed
import argparse, hashlib, json, os, traceback, zipfile
from io import BytesIO
from PIL import Image
import numpy as np
import pack
from pack import HERE, LIB, N, bc, linear, resize, unit

OUT=HERE/'library'
CAT={x['id']:x for x in json.loads((LIB/'catalog.json').read_bytes())}
INDEX={k:v for f in ('checked-ambient','checked-fabric') for k,v in
       json.loads((LIB/(f+'.json')).read_bytes()).items() if v}
ARCHIVES={f:k for k,v in INDEX.items() for f in v.get('files',{})}

def digest(data):
    return hashlib.sha256(data).hexdigest()

def write(p,data):
    tmp=p.with_suffix('.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=1,allow_nan=False),encoding='utf8')
    tmp.replace(p)

def checked(name):
    f=(LIB/name).resolve()
    if not f.is_relative_to((LIB/'materials').resolve()):raise ValueError(name)
    raw=f.read_bytes()
    if name in INDEX:
        if digest(raw)!=INDEX[name]['sha256']:raise ValueError('hash '+name)
    else:
        archive=ARCHIVES[name]
        with zipfile.ZipFile(LIB/archive) as z:
            if z.read(f.name)!=raw:raise ValueError('archive '+name)
    return raw

def fast(q,k):
    if k in ('Weave','Occlusion'):return pack.encode(q,k)
    h,w=q.shape[:2]
    q=np.pad(q,((0,-h%4),(0,-w%4),(0,0)),mode='edge')
    surface=bc.RGBASurface(q.tobytes(),q.shape[1],q.shape[0],q.shape[1]*4)
    opaque=q[:,:,3].min()==255
    mode='ultrafast' if opaque else 'alpha_ultrafast'
    bits=bc.compress_blocks_bc7(surface,bc.BC7EncSettings.from_profile(mode))
    if opaque:
        # BC7 mode 6 shares one precision bit per endpoint across RGBA.
        # Opaque maps must decode to exactly 255, including the last 1x1 mip.
        blocks=np.frombuffer(bits,'u1').reshape(-1,16).copy()
        if not np.all((blocks[:,0]&127)==64):raise ValueError('expected BC7 mode 6')
        blocks[:,6]|=254
        blocks[:,7]|=255
        blocks[:,8]|=1
        if k=='LightMap' and q[:,:,0].min()>=170 and q[:,:,0].max()<=225:
            # The donor range belongs to class 3. Keep both R endpoints there
            # so interpolation cannot switch the material under strong gloss.
            words=blocks[:,:4].copy().view('<u4').ravel()
            for shift in (7,14):
                r=np.clip((words>>shift)&127,85,112)
                words=(words & np.uint32(0xffffffff ^ (127<<shift))) | (r<<shift)
            blocks[:,:4]=words.view('u1').reshape(-1,4)
        bits=blocks.tobytes()
    return bits

def refine_blocks(q):
    # Search endpoints independently for each scalar BC4 block in RG.
    h,w=q.shape[:2]
    q=np.pad(q,((0,-h%4),(0,-w%4),(0,0)),mode='edge')
    blocks=q.reshape(q.shape[0]//4,4,-1,4,q.shape[2]).transpose(0,2,4,1,3).reshape(-1,16).astype('i4')
    low=blocks.min(1)[:,None]
    high=blocks.max(1)[:,None]
    best=np.full(len(blocks),10000)
    out=np.zeros(len(blocks),'<u8')
    for a in (0,4,8,12):
        for b in (0,4,8,12):
            lo=low+a
            hi=high-b
            short=hi<=lo
            hi=np.where(short,high,hi)
            lo=np.where(short,low,lo)
            step=np.clip(np.rint((hi-blocks)*7/np.maximum(1,hi-lo)).astype('i4'),0,7)
            err=abs(blocks-(hi*(7-step)+lo*step)//7).sum(1)
            use=err<best
            idx=np.array([0,2,3,4,5,6,7,1],'<u8')[step[use]]
            code=(idx << np.arange(16,64,3,dtype='<u8')).sum(1)
            out[use]=code | (hi[use,0]+256*lo[use,0]).astype('<u8')
            best[use]=err[use]
    return out.tobytes()

def flow_from_slope(n):
    x,y=n[:,:,0],-n[:,:,1]
    def smooth(a):
        for axis in (0,1):
            a=sum(np.roll(a,i,axis) for i in range(-3,4))/7
        return a
    return np.stack((smooth(y*y-x*x),-2*smooth(x*y)),axis=2)/(smooth(x*x+y*y)[:,:,None]+.004)

def source(key,entry=None):
    a=entry or CAT[key]
    maps=a['maps']
    meta=dict(asset=key,inputs={},dimensions_mm=a['dimensions_mm'],estimates=[],review=[])
    def read(role,rgb=False):
        names=[p for p in maps[role] if p.lower().endswith(('.jpg','.jpeg','.png'))]
        name=min(names,key=lambda s:not s.lower().endswith('.png'))
        if entry is not None and not (OUT/'export'/name).resolve().is_relative_to((OUT/'export'/key).resolve()):
            raise ValueError('unexpected graph path')
        raw=checked(name) if entry is None else (OUT/'export'/name).read_bytes()
        with Image.open(BytesIO(raw)) as im:
            meta['inputs'][role]=dict(file=name,sha256=digest(raw),size=im.size)
            if rgb:
                if role=='Color' and 'A' in im.getbands() and im.getchannel('A').getextrema()!=(255,255):
                    meta['embedded_alpha']=True
                return np.array(im.convert('RGB'),'f')/255
            if im.mode.startswith('I;16'):return np.array(im,'f')/65535
            return np.array(im.getchannel(0),'f')/255
    col=read('Color',True)
    alpha_key='Opacity' if 'Opacity' in maps else None
    if not alpha_key and 'Mask' in maps and ('lace' in key or 'hessian' in key):alpha_key='Mask'
    if alpha_key:
        alpha=read(alpha_key)
        if alpha.shape!=col.shape[:2]:
            if 'Height' not in maps or alpha.shape[0]*col.shape[1]!=alpha.shape[1]*col.shape[0]:
                raise ValueError('opacity dimensions')
            alpha=np.asarray(Image.fromarray(alpha).resize(col.shape[1::-1],Image.Resampling.BILINEAR))
            height=read('Height')
            score=float(np.corrcoef(alpha.ravel(),height.ravel())[0,1])
            if not score>.5:raise ValueError('opacity alignment')
            meta['resampled_opacity_height_correlation']=score
    elif meta.get('embedded_alpha'):
        name=meta['inputs']['Color']['file']
        with Image.open(LIB/name if entry is None else OUT/'export'/name) as im:
            alpha=np.asarray(im.getchannel('A'),'f')/255
        alpha_key='Color.A'
    else:alpha=None
    meta['alpha']=alpha_key
    if 'Mask' in maps and not alpha_key:meta['review'].append('mask-role')
    rgb=linear(col)
    del col
    opacity=resize(alpha) if alpha is not None else np.ones((N,N),'f')
    def filtered(arr):
        if alpha is None or arr.shape[:2]==(N,N):return resize(arr)
        if arr.shape[:2]!=alpha.shape:return resize(arr)
        w=alpha if arr.ndim==2 else alpha[:,:,None]
        v=opacity if arr.ndim==2 else opacity[:,:,None]
        return np.where(v>1e-6,resize(arr*w)/np.maximum(v,1e-6),resize(arr))
    d=dict(rgb=filtered(rgb),alpha=opacity)
    del rgb
    nk=next(k for k in ('NormalDX','NormalGL','Normal') if k in maps)
    n=read(nk,True)*2-1
    height=read('Height') if 'Height' in maps and (nk=='Normal' or 'AO' not in maps) else None
    if nk=='Normal':
        corr=[]
        if height is not None and height.shape==n.shape[:2]:
            for i in [0,1]:
                x=np.gradient(height,axis=1-i)[::2,::2]
                y=n[::2,::2,i]
                x=x-x.mean();y=y-y.mean()
                corr.append(float((x*y).mean()/max(1e-10,x.std()*y.std())))
        meta['slope']=corr
        if corr and corr[0]<-.25 and abs(corr[1])>.25:
            nk='NormalGL' if corr[1]>0 else 'NormalDX'
        else:
            # For an integrable height field, mixed partials agree. GL flips Y.
            u=np.gradient(n[:,:,0],axis=0).ravel()
            v=np.gradient(n[:,:,1],axis=1).ravel()
            cross=float(np.corrcoef(u,v)[0,1]) if min(u.std(),v.std())>1e-6 else 0.
            meta['mixed_partial_correlation']=cross
            meta['estimates'].append('normal-axis')
            if abs(cross)>.3:
                nk='NormalGL' if cross<0 else 'NormalDX'
                if corr and (corr[0]>.25 or (abs(corr[1])>.25 and corr[1]*cross>0)):
                    meta['review'].append('height-normal-conflict')
            else:
                meta['review'].append('normal-axis')
                nk='NormalGL' if corr and corr[1]>0 else 'NormalDX'
    meta['normal_input']=nk
    if nk=='NormalGL':n[:,:,1]*=-1
    if alpha is not None:n[:,:,2]=1+np.maximum(n[:,:,2],0)
    d['normal']=unit(filtered(n))
    del n
    if 'Roughness' in maps:d['rough']=filtered(read('Roughness'))
    else:meta['estimates'].append('profile-roughness')
    if 'AO' in maps:d['ao']=resize(read('AO'))
    elif height is not None:
        h=resize(height)
        neigh=sum(np.roll(h,i,j) for i in (-3,3) for j in (0,1))*.25
        d['ao']=1-np.clip(neigh-h,0,1)
        meta['estimates'].append('height-ao')
    else:
        d['ao']=np.clip(d['normal'][:,:,2],0,1)
        meta['estimates'].append('slope-ao')
    if 'Metallic' in maps:d['metal']=filtered(read('Metallic'))
    if 'SpecularIOR' in maps:d['spec']=filtered(read('SpecularIOR'))
    elif 'Specular' in maps:d['spec']=filtered(read('Specular'))
    else:
        meta['estimates'].append('profile-reflection')
    if 'AnisotropyRotation' in maps and 'AnisotropyStrength' in maps:
        angle=read('AnisotropyRotation')*(4*np.pi)
        strength=read('AnisotropyStrength')
        d['dir']=filtered(np.stack((np.cos(angle)*strength,np.sin(angle)*strength),2))
    else:
        meta['estimates'].append('slope-flow')
        d['dir']=flow_from_slope(d['normal'])
        if 'Anisotropy' in maps:d['dir']*=filtered(read('Anisotropy'))[:,:,None]
    if not all(np.isfinite(v).all() for v in d.values()):raise ValueError('nonfinite')
    return d,meta

def convert(key,force=False):
    out=OUT/'dds'/key
    out.mkdir(parents=True,exist_ok=True)
    result=out/'check.json'
    try:
        if result.exists() and not force:
            meta=json.loads(result.read_bytes())
            if (meta['asset']==key and 'sbsar' not in CAT[key]['maps'] and
                all(v['file'] in CAT[key]['maps'].get(k,[]) and digest((LIB/v['file']).read_bytes())==v['sha256']
                    for k,v in meta['inputs'].items()) and
                all(digest((out/(k+'.dds')).read_bytes())==v['sha256'] for k,v in meta['textures'].items())):
                return 'cached'
        result.unlink(missing_ok=True)
        (out/'gpu.json').unlink(missing_ok=True)
        (out/'replay.json').unlink(missing_ok=True)
        entry=None
        if 'sbsar' in CAT[key]['maps']:
            name=CAT[key]['maps']['sbsar'][0]
            graph_hash=digest(checked(name))
            desc=OUT/'export'/key/'maps.json'
            if not desc.exists():return 'requires-sbsrender'
            entry=json.loads(desc.read_bytes())
            if entry['sbsar_sha256']!=graph_hash:raise ValueError('changed graph')
        d,meta=source(key,entry)
        quality=set()
        refined=set()
        def compress(q,k):
            if (k,len(q)) in refined:
                if k=='Diffuse':
                    # Mode 6 spends four bits per texel on the shared index.
                    size=max(4,len(q))
                    rgba=np.pad(q,((0,size-len(q)),(0,size-len(q)),(0,0)),mode='edge')
                    surf=bc.RGBASurface(rgba.tobytes(),size,size,size*4)
                    enc=bc.BC7EncSettings([False,False,False,True],[3]*8,False,12,8,3,3,4,4)
                    return bc.compress_blocks_bc7(surf,enc)
                return refine_blocks(q)
            return pack.encode(q,k) if k in quality else fast(q,k)
        while True:
            try:
                pack.build(key,source=(d,meta),out=out,encoder=compress,quiet=True)
                break
            except AssertionError as exc:
                details=exc.args[0] if exc.args else None
                if not isinstance(details,tuple) or len(details)<2:raise
                k=details[1] if isinstance(details[1],str) else 'Diffuse'
                if (k in ('Weave','Occlusion') or (k=='Diffuse' and meta['alpha'] and k in quality)) and (k,details[2]['size']) not in refined:
                    refined.add((k,details[2]['size']))
                    meta['refined_blocks']=sorted(refined)
                    continue
                if k in quality or k not in ('Diffuse','NormalMap','MaterialMap','LightMap'):raise
                quality.add(k)
                meta['quality_retry']=sorted(quality)
        (out/'error.txt').unlink(missing_ok=True)
        return 'review' if meta['review'] else 'converted'
    except Exception:
        (out/'error.txt').write_text(traceback.format_exc(),encoding='utf8')
        return 'failed'

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('ids',nargs='*',choices=None)
    ap.add_argument('--workers',type=int,default=4)
    ap.add_argument('--force',action='store_true')
    args=ap.parse_args()
    keys=args.ids or list(CAT)
    if not set(keys)<=CAT.keys() or len(set(keys))!=len(keys):ap.error('unknown or duplicate asset')
    if not __debug__:raise RuntimeError('checks require assertions')
    os.environ['OPENBLAS_NUM_THREADS']='1'
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        jobs={pool.submit(convert,k,args.force):k for k in keys}
        failures=[]
        for i,f in enumerate(as_completed(jobs),1):
            status=f.result()
            if status=='failed':failures.append(jobs[f])
            print(i,jobs[f],status,flush=True)
        if failures:raise SystemExit(str(failures))
