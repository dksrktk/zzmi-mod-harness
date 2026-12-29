"""Bake constrained material recipes to isolated DDS swatches and replay on D3D11."""
from pathlib import Path
import sys
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps
from common import ROOT, load, need, sha, save

LAB=ROOT.parent/'fabric-surface'
sys.path.insert(0,str(LAB))
try:
    import batch,pack,render,gpu_batch
finally:
    sys.path.remove(str(LAB))
library=LAB/'library/dds'

class MotifRenderer(render.Renderer):
    def render(self,**options):
        options.setdefault('uv',1.)
        return super().render(**options)

class CoverageRenderer(render.Renderer):
    """Measure transmission without subtracting bright FP16 specular peaks."""
    def render(self,**options):
        # Albedo mode changes only the RGB calculation. The alpha, coverage
        # and depth code is shared with the full lighting pass.
        return super().render(**dict(options,mode=2))

    def lit_error(self):
        opts=dict(shape=0,uv=1,mip=0,bg=(0,0,0))
        isolated=self.render(**opts)
        lit=super().render(**opts)
        white=super().render(**dict(opts,bg=(1,1,1)))
        need(np.array_equal(isolated[:,:,3],lit[:,:,3]),'lit coverage changed')
        need(np.array_equal(white[:,:,3],lit[:,:,3]),'coverage depends on background')
        rgb=lit[:,:,:3]
        error=abs(white[:,:,:3]-rgb-(1-lit[:,:,3:]))
        ulp=np.spacing(np.maximum(white[:,:,:3],rgb).astype('f2')).astype('f')
        need(np.all(error<=ulp+.00001),'lit transmission exceeds FP16 precision')
        return float(error.max())

def clipped(a):
    return np.clip(a,0,1)

def blur(a,r):
    return np.asarray(Image.fromarray(np.uint8(clipped(a)*255+.5)).filter(ImageFilter.GaussianBlur(r)),'f')/255

def pattern(image,rule):
    projected=rule['treatment'] in ('thread','glint')
    if not projected:
        need(not rule['paths'] and rule['isolate']=='shape','continuous substrate must not contain a cutout')
        return np.ones((1024,1024),'f'),np.zeros((1024,1024),'f')
    need(0<len(rule['paths'])<=128,'motif needs visible paths')
    w,h=ImageOps.contain(image,(992,992)).size
    mask=Image.new('L',(w,h))
    draw=ImageDraw.Draw(mask)
    for path in rule['paths']:
        xy=path['xy']
        need(len(xy)%2==0 and 2<=len(xy)<=256 and all(0<=v<=1000 for v in xy),'invalid trace coordinates')
        points=[(round(x*(w-1)/1000),round(y*(h-1)/1000)) for x,y in zip(xy[::2],xy[1::2])]
        kind=path['kind']
        if kind in ('polygon','hole'):
            need(len(points)>=3,'short polygon')
            draw.polygon(points,fill=0 if kind=='hole' else 255)
        else:
            need(0<path['width']<=1000,'bad trace width')
            width=max(1,round(path['width']*min(w,h)/1000))
            if kind=='stroke':
                need(len(points)>=2,'short stroke')
                draw.line(points,fill=255,width=width,joint='curve')
            else:
                need(kind=='dots','unknown trace')
                for x,y in points:
                    r=width/2
                    draw.ellipse((x-r,y-r,x+r,y+r),fill=255)
    rgb=np.asarray(image.convert('RGB'),'f')
    lum=rgb@np.array([.25,.5,.25],'f')/255
    high=lum-blur(lum,1.7)
    mode,t=rule['isolate'],rule['tolerance']
    if mode=='shape':
        weight=np.ones_like(lum)
    else:
        need(1<=t<=255,'bad separation threshold')
        if mode=='color':
            need(len(rule['sample'])==3 and all(0<=n<=255 for n in rule['sample']),'bad reference colour')
            signal=t-np.linalg.norm(rgb-rule['sample'],axis=2)
        elif mode=='peaks':signal=high*255-t
        elif mode=='bright':signal=lum*255-t
        elif mode=='dark':signal=t-lum*255
        else:raise ValueError('unknown separation mode')
        weight=clipped(.5+signal/16)
    def project(v):
        dst=Image.new('F',(1024,1024))
        dst.paste(Image.fromarray(v.astype('f')).resize((w,h),Image.Resampling.BICUBIC),((1024-w)//2,(1024-h)//2))
        return clipped(np.asarray(dst))
    alpha=project(weight)*project(np.asarray(mask,'f')/255)
    need((alpha>.5).sum()>=12 and alpha.mean()<.97,'empty or unisolated reference motif')
    return blur(alpha,.65),project(clipped(.5+high*4.5))

def donor_patch(color,normal,treatment):
    # Estimate a reusable patch from aligned source maps, favouring covered
    # fibres with little large-scale colour variation. No asset-specific coordinates.
    size=64
    def tiles(a):
        return a.reshape(16,size,16,size).transpose(0,2,1,3)
    alpha=tiles(color[:,:,3]/255)
    light=tiles(color[:,:,:3].mean(2)/255)
    texture=tiles(normal[:,:,0]/255).std((2,3))
    coarse=light.reshape(16,16,4,16,4,16).mean((3,5)).std((2,3))
    score=2*alpha.mean((2,3))-coarse*2+texture*(-.55 if treatment=='film' else .55)
    y,x=np.unravel_index(np.argmax(score),score.shape)
    need(alpha[y,x].mean()>.04,'donor has no covered patch')
    return int(x)*size,int(y)*size,size,size

def fields(key,treatment):
    need(key in batch.CAT,'unregistered donor')
    base=library/key
    info=load(base/'check.json')
    need(info['asset']==key and not info.get('review') and load(base/'gpu.json')['check']==sha(base/'check.json'),'unchecked donor')
    def read(k):
        p=base/(k+'.dds')
        need(sha(p)==info['textures'][k]['sha256'],'changed substrate')
        fmt,levels=pack.parse(p)
        return pack.decode(fmt,levels[0])
    color,normal=read('Diffuse'),read('NormalMap')
    patch=donor_patch(color,normal,treatment)
    x,y,w,h=patch
    yy,xx=np.indices((1024,1024))
    X=np.where(xx//w%2,-1,1).astype('f')
    Y=np.where(yy//h%2,-1,1).astype('f')
    u=x+np.where(X>0,xx%w,w-1-xx%w)
    v=y+np.where(Y>0,yy%h,h-1-yy%h)
    def tile(a):
        return a[v,u].astype('f')/255
    n=(tile(normal)[:,:,:2]*2-1)*np.stack([X,Y],2)
    flow=tile(read('Weave'))[:,:,:2]*2-1
    flow[:,:,1]*=X*Y
    c=tile(color)
    return patch,n,flow,c[:,:,:3].mean(2),1-tile(read('MaterialMap'))[:,:,1],tile(read('LightMap'))[:,:,2],c[:,:,3]


def compress(q,kind):
    raw=batch.fast(q,kind)
    if kind!='Diffuse' or len(q)<4:return raw
    # In BC7 mode 6 endpoint precision bits affect alpha even on empty blocks.
    blocks=np.frombuffer(raw,'u1').reshape(-1,16).copy()
    empty=q[:,:,3].reshape(len(q)//4,4,-1,4).max(axis=(1,3)).ravel()==0
    pick=empty&((blocks[:,0]&127)==64)
    blocks[pick,6]&=1
    blocks[pick,7]=0
    blocks[pick,8]&=254
    return blocks.tobytes()

def bake(folder,tag,photo,rule,key):
    mode=rule['treatment']
    need(mode in ('film','sheer','cloth','thread','glint'),'unknown finish')
    need(len(rule['rgb'])==3 and all(0<=v<=255 for v in rule['rgb']),'bad dye')
    need(5<=rule['roughness']<=100 and 1<=rule['opacity']<=100 and
         all(0<=rule[k]<=100 for k in ('metal','grain','relief')),'bad optical values')
    with Image.open(photo) as im:
        a,h=pattern(im,rule)
    patch,n,flow,l,r,s,coverage=fields(key,mode)
    micro=(l-blur(l,1.8))*coverage
    grain=rule['grain']/100
    metal=rule['metal']/100
    if mode in ('thread','glint'):
        height=blur(a,3)*.68+blur(a*h,1.4)*(2.35-1.75*metal)
        dy,dx=np.gradient(height)
        n=np.stack([v-2*blur(v*.5+.5,1.1)+1 for v in n.transpose(2,0,1)],2)
        n=n*.26*grain+np.stack([-dx,-dy],2)*rule['relief']*.033
        tangent=np.stack([dy**2-dx**2,-2*dx*dy],2)/((dx**2+dy**2)[:,:,None]+.001)
        flow=.19*flow+.72*tangent
        tone=clipped(.53+.81*h+micro*grain)
    else:
        n*=grain*(.2 if mode=='film' else .6)
        flow*=.1 if mode=='film' else .45
        if mode=='sheer':
            flow[:,:,0]+=.55
            a=clipped(a+micro*grain*.18)
        tone=clipped(.94+micro*grain)
    normal=pack.unit(np.dstack([n,np.ones_like(a)]))
    alpha=a*rule['opacity']/100
    tint=pack.linear(np.array(rule['rgb'],'f')/255)
    rough=np.clip(rule['roughness']/100+(r-blur(r,3))*.15-micro*grain*.12,.05,.98)
    spec=clipped((.74 if mode=='film' else .48)+.18*(s-s.mean())+.20*micro*grain)
    data=dict(rgb=tint*tone[:,:,None],alpha=alpha,rough=rough,normal=normal,dir=flow,
              spec=spec,metal=clipped(metal*(.92+.13*h+.12*micro)),ao=clipped(.84+.13*h+micro*.28))
    meta=dict(asset=tag,alpha=bool(alpha.min()<1),substrate=key,patch=patch,recipe=rule,
              donor_checksum=sha(library/key/'check.json'),reference=sha(photo))
    dest=folder/tag
    try:
        pack.build(tag,out=dest,source=(data,meta),encoder=compress,quiet=True)
    except AssertionError:
        def quality(q,k):
            if k=='Diffuse' and q[:,:,3].min()<255 and len(q)<=128:return pack.encode(q,k)
            if k in ('Weave','Occlusion'):return batch.refine_blocks(q)
            return compress(q,k)
        pack.build(tag,out=dest,source=(data,meta),encoder=quality,quiet=True)
    decoded=pack.decode(99,pack.parse(dest/'Diffuse.dds')[1][0])[:,:,3]/255
    if mode in ('thread','glint'):
        threshold=rule['opacity']*.0045
        test,truth=decoded>threshold,alpha>threshold
        need(truth.any() and (truth&test).sum()>.90*(truth|test).sum(),'motif lost in DDS')
        empty=alpha.reshape(256,4,256,4).max(axis=(1,3))==0
        need(not decoded.reshape(256,4,256,4).max(axis=(1,3))[empty].any(),'stray coverage')
    else:
        need(decoded.min()>0 and (mode!='sheer' or decoded.mean()<.99),'invalid continuous coverage')
    return dict(asset=key,patch=patch,coverage=float(decoded.mean()),alpha_error=float(abs(decoded-alpha).mean()))

class Lab:
    def __init__(self):
        self.dev=MotifRenderer(512)
        self.full=CoverageRenderer(1024)

    def run(self,folder,photo,rules,ids):
        need(1<=len(rules)<=3,'unsupported layer count')
        flat=any(r['treatment'] in ('thread','glint') for r in rules)
        lights=[(-.44,.38,.84),(.48,.22,.88)]
        bg=(.09,.09,.11) if np.mean(rules[0]['rgb'])>120 else (.44,.33,.3)
        args=dict(shape=0 if flat else 2,uv=1.)
        frames=[]
        layers=[]
        for index,rule in enumerate(rules):
            row=rule['row']
            need(1<=row<=len(ids),'donor outside candidate board')
            key=ids[row-1]
            tag='layer'+str(index)
            stats=bake(folder,tag,photo,rule,key)
            old=gpu_batch.ROOT
            try:
                gpu_batch.ROOT=folder
                gpu_batch.test(self.dev,self.full,tag)
            finally:
                gpu_batch.ROOT=old
            gpu=load(folder/tag/'gpu.json')
            if 'alpha' in gpu:stats['lit_background_max_error']=self.full.lit_error()
            need(gpu['check']==sha(folder/tag/'check.json'),'GPU check does not match output')
            stats.update(mips=len(gpu['coverage']),alpha=gpu.get('alpha'))
            layers.append(stats)
            self.dev.material(key,library)
            render.picture(self.dev.render(**args,light=lights[0],bg=bg)).save(folder/tag/'before.png')
            self.dev.material(tag,folder)
            for j,light in enumerate(lights):
                image=self.dev.render(**args,light=light,bg=(0,0,0) if index else bg)
                if index:frames[j]=frames[j]*(1-image[:,:,3:])+image
                else:frames.append(image)
        need(float(abs(frames[0]-frames[1]).mean())>0,'no lighting response')
        for i,frame in enumerate(frames):
            render.picture(frame).save(folder/('light%d.png'%i))
        return layers
