"""Standalone cloth swatches. No installed files or harness state are read or modified."""
from pathlib import Path
from io import BytesIO
import sys, struct, hashlib, json
import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
LIB = HERE.parents[1]/"asset-library/fabrics"
TEMPLATE = HERE.parent/"refine-velina-sweater/combined/work"
sys.path.insert(0,str(HERE.parent/"remiel-hanbok/mongyu/halfup/codec"))
import ispc_texcomp as bc

SAMPLES = {"lace":"3DTextures/fabric-lace-020","mesh":"3DTextures/fabric-lace-024",
           "fan":"3DTextures/fabric-lace-046","satin":"PolyHaven/crepe_satin",
           "velvet":"PolyHaven/velour_velvet"}
N = 1024
def linear(c):
    return np.where(c<=.04045,c/12.92,((c+.055)/1.055)**2.4)

def srgb(c):
    c = np.clip(c,0,1)
    return np.where(c<=.0031308,c*12.92,1.055*c**(1/2.4)-.055)

def u8(x):
    return np.rint(np.clip(x,0,1)*255).astype('u1')

def resize(x):
    if x.shape[:2]==(N,N):
        return x
    if x.ndim==3:
        return np.stack([resize(a) for a in x.transpose(2,0,1)],axis=2)
    return np.asarray(Image.fromarray(x.astype('f')).resize((N,N),Image.Resampling.BOX))

def unit(x):
    return x/np.maximum(np.linalg.norm(x,axis=-1,keepdims=True),1e-6)

def library(key):
    a = next(a for a in json.loads((LIB/'catalog.json').read_bytes()) if a['id']==key)
    hashes = json.loads((LIB/('checked-ambient.json' if key.startswith('Poly') else 'checked-fabric.json')).read_bytes())
    found = {}
    def channel(role,colour=False):
        files = [p for p in a['maps'][role] if p.lower().endswith(('.png','.jpg','.jpeg'))]
        name = min(files,key=lambda f:not f.lower().endswith('.png'))
        p=(LIB/name).resolve()
        if not p.is_relative_to((LIB/'materials').resolve()):raise ValueError(name)
        digest=hashlib.sha256(p.read_bytes()).hexdigest()
        if hashes[name]['sha256']!=digest:raise ValueError(name)
        found[role]=dict(file=name,sha256=digest)
        with Image.open(p) as im:
            if colour:
                return np.array(im.convert('RGB'),'f')/255
            if im.mode.startswith('I;16'):
                return np.array(im,'f')/65535
            return np.array(im.getchannel(0),'f')/255
    rgb = linear(channel('Color',True))
    lace='Opacity' in a['maps']
    alpha=channel('Opacity') if lace else np.ones(rgb.shape[:2],'f')
    if alpha.shape!=rgb.shape[:2]:raise ValueError("unaligned opacity")
    if lace and not ((alpha<.1).mean()>.03 and (alpha>.8).mean()>.03):raise ValueError("missing openings or yarn")
    n=channel('NormalDX' if 'NormalDX' in a['maps'] else 'Normal',True)*2-1
    meta=dict(asset=key,inputs=found,dimensions_mm=a['dimensions_mm'])
    if lace:
        h=channel('Height')
        corr=[float(np.corrcoef(np.gradient(h,axis=1-i).ravel(),n[:,:,i].ravel())[0,1]) for i in (0,1)]
        if not (corr[0]<-.25 and abs(corr[1])>.25):raise ValueError('ambiguous normal convention')
        if corr[1]>0:n[:,:,1]*=-1
        meta['normal_correlations']=corr
        # RG reconstruction only has the forward hemisphere. Halve the tilt of tall lace relief.
        meta['backward_normals']=int((n[:,:,2]<0).sum())
        n[:,:,2]=1+np.maximum(0,n[:,:,2])
    data=dict(rgb=resize(rgb),alpha=resize(alpha),normal=unit(resize(n)),
              rough=resize(channel('Roughness')),ao=resize(channel('AO')))
    if not lace:
        angle=channel('AnisotropyRotation')*(4*np.pi)
        strength=channel('AnisotropyStrength')
        if angle.shape!=strength.shape:raise ValueError('direction maps')
        # A full turn is 1. Double angles encode an unoriented fibre axis.
        data['dir']=resize(np.stack([np.cos(angle)*strength,np.sin(angle)*strength],axis=2))
        data['spec']=resize(channel('SpecularIOR'))
    else:
        # Local yarn tangent from the normal slope structure tensor.
        x,y=n[:,:,0],-n[:,:,1]
        def smooth(q):
            for axis in [0,1]:
                q=sum(np.roll(q,i,axis) for i in range(-3,4))/7
            return q
        d=np.stack([smooth(y*y-x*x),-2*smooth(x*y)],axis=2)
        data['dir']=resize(d/(smooth(x*x+y*y)[:,:,None]+.004))
    return data,meta

def mean2(a):
    return (a[0::2,0::2]+a[1::2,0::2]+a[0::2,1::2]+a[1::2,1::2])*.25

def mip(d):
    a=d['alpha']
    reduced={'alpha':mean2(a)}
    for k,v in d.items():
        if k=='alpha':continue
        w=a if v.ndim==2 else a[:,:,None]
        total=mean2(w)
        out=np.where(total>1e-6,mean2(v*w)/np.maximum(total,1e-6),mean2(v))
        if k=='normal':out=unit(out)
        reduced[k]=out
    return reduced

def packed(data, donor):
    # Unchanged game channels use the original cloth profile, not PBR placeholders.
    n,l,m=[v.copy() for v in donor]
    n[:,:,:2]=data['normal'][:,:,:2]*.5+.5
    if 'spec' in data:l[:,:,2]=data['spec']
    if 'metal' in data:l[:,:,1]=data['metal']
    if 'rough' in data:m[:,:,1]=1-data['rough']
    flow=data["dir"]*.5+.5
    return {'Diffuse':u8(np.dstack((srgb(data['rgb']),data['alpha']))),
            'NormalMap':u8(n),'LightMap':u8(l),'MaterialMap':u8(m),'Weave':u8(flow),'Occlusion':u8(data['ao'][:,:,None])}

def header(w,h,levels,fmt):
    size=((w+3)//4)*((h+3)//4)*(8 if fmt==80 else 16)
    caps=0x401008 if levels>1 else 0x1000
    words=[124,0x81007|(0x20000 if levels>1 else 0),h,w,size,0,levels]+[0]*11
    words += [32,4,int.from_bytes(b'DX10','little'),0,0,0,0,0,caps,0,0,0,0,fmt,3,0,1,1 if fmt==99 else 3]
    return b'DDS '+struct.pack('<36I',*words)

def encode(q,kind):
    h,w=q.shape[:2]
    q=np.pad(q,((0,-h%4),(0,-w%4),(0,0)),mode='edge')
    c=q.shape[2]
    surface=bc.RGBASurface(q.tobytes(),q.shape[1],q.shape[0],q.shape[1]*c)
    if kind=='Weave':return bc.compress_blocks_bc5(surface)
    if kind=='Occlusion':return bc.compress_blocks_bc4(surface)
    # BC7 mode 6 shares a precision bit with alpha and can turn 255 into 254.
    enc=(bc.BC7EncSettings.from_profile('alpha_basic') if q[:,:,3].min()!=255 else
         bc.BC7EncSettings([False,False,True,False] if kind=="LightMap" else [True,True,True,False],[2]*8,False,12,8,0,0,2,3))
    bits=bc.compress_blocks_bc7(surface,enc)
    if len(bits)!=q.shape[0]*q.shape[1]:raise ValueError('BC7 size')
    return bits

def parse(p):
    binary=p.read_bytes()
    if binary[:4]!=b'DDS ' or binary[84:88]!=b'DX10':raise ValueError('not DX10 DDS')
    h,w=struct.unpack_from('<2I',binary,12)
    count=struct.unpack_from('<I',binary,28)[0]
    fmt=struct.unpack_from('<I',binary,128)[0]
    if fmt not in (80,83,98,99) or not (0<w<=16384 and 0<h<=16384) or count!=max(w,h).bit_length():
        raise ValueError('format or mip count')
    if binary[:148]!=header(w,h,count,fmt):raise ValueError('invalid DDS header')
    offset=148
    levels=[]
    for j in range(count):
        length=((w+3)//4)*((h+3)//4)*(8 if fmt==80 else 16)
        levels.append((w,h,binary[offset:offset+length]))
        offset+=length
        w,h=max(1,w//2),max(1,h//2)
    if offset!=len(binary):raise ValueError('truncated or trailing data')
    return fmt,levels

def decode(fmt,level):
    w,h,raw=level
    with Image.open(BytesIO(header(w,h,1,fmt)+raw)) as im:
        return np.array(im.convert('RGBA'))

def build(tag, *, out=None, source=None, encoder=encode, quiet=False):
    out=out or HERE/'dds'/tag
    out.mkdir(exist_ok=True,parents=True)
    data,meta=source if source is not None else library(SAMPLES[tag])
    donor=[]
    for k in ('NormalMap','LightMap','MaterialMap'):
        with Image.open(TEMPLATE/('Knit'+k+'.dds')) as im:
            if im.size!=(N,N):raise ValueError('profile size mismatch')
            donor.append(np.array(im,'f')/255)
    originals={}
    for level in range(N.bit_length()):
        for k,q in packed(data,donor).items():
            originals.setdefault(k,[]).append(q)
        if level+1<N.bit_length():
            data=mip(data)
            donor=[mean2(v) for v in donor]
    meta['textures']={}
    for k,refs in originals.items():
        fmt={'Diffuse':99,'Weave':83,'Occlusion':80}.get(k,98)
        p=out/(k+'.dds')
        p.write_bytes(header(N,N,len(refs),fmt)+b''.join(encoder(q,k) for q in refs))
        f,chain=parse(p)
        assert f==fmt and len(refs)==len(chain)
        stats=[]
        for j,(level,reference) in enumerate(zip(chain,refs)):
            q=decode(fmt,level)[:,:,:reference.shape[2]]
            err=abs(q.astype('i2')-reference)
            bins=np.bincount(err.ravel(),minlength=256)
            row=dict(size=level[0],mae=round(float(err.mean()),4),p99=int(bins.cumsum().searchsorted(.99*err.size)),max=int(err.max()))
            if k=='Diffuse':
                a=q[:,:,3]/255
                row.update(coverage=round(float(a.mean()),6),source=round(float(reference[:,:,3].mean()/255),6),
                           alpha_mae=round(float(err[:,:,3].mean()),4))
                assert abs(row['coverage']-row['source'])<.008 and row['alpha_mae']<6, (tag,k,row)
                if j==0 and reference[:,:,3].min()<255:
                    for mask,limit in [(reference[:,:,3]<8,40),(reference[:,:,3]>247,215)]:
                        if mask.any():
                            assert (a[mask]<limit/255 if limit==40 else a[mask]>limit/255).mean()>.98,(tag,k,row)
            elif fmt==98:
                assert (q[:,:,3]==255).all(),(tag,k,row)
            if k=='LightMap':
                assert np.array_equal(np.floor(q[:,:,0].astype(float)*4.5/255),np.floor(reference[:,:,0].astype(float)*4.5/255)),(tag,k,row)
            if k=='MaterialMap':
                assert np.array_equal(q[:,:,2]>51,reference[:,:,2]>51),(tag,k,row)
            if k=='Weave':
                v=(q[:,:,:2].astype('f')-127.5)/127.5
                b=(reference[:,:,:2].astype('f')-127.5)/127.5
                mask=np.linalg.norm(b,axis=2)>.25
                if mask.any():
                    deg=np.rad2deg(np.arccos(np.clip((unit(v)*unit(b)).sum(2),-1,1)))/2
                    row['axis_mean_deg']=round(float(deg[mask].mean()),3)
                    assert row['axis_mean_deg']<6, (tag,k,row)
            assert row['mae']<7,(tag,k,row)
            stats.append(row)
        meta['textures'][k]=dict(format=f,sha256=hashlib.sha256(p.read_bytes()).hexdigest(),mips=stats)
        if not quiet:print(tag,k,stats[0],flush=True)
    (out/'check.json').write_text(json.dumps(meta,indent=2),encoding='utf8')

if __name__=='__main__':
    for tag in sys.argv[1:] or SAMPLES:
        build(tag)
