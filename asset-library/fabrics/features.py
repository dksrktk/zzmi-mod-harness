"""Index local evidence once. Querying does not require Blender or a GPU."""
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from io import BytesIO

ROOT=Path(__file__).resolve().parent
SURFACE=ROOT.parents[1]/'mod-work/fabric-surface'
LIB=SURFACE/'library'
INDEX=ROOT/'index/surfaces.json'
SUMMARY=LIB/'summary.json'
SLOTS={'Diffuse':99,'NormalMap':98,'MaterialMap':98,'LightMap':98,'Weave':83,'Occlusion':80}
VIEWS=('fold','side','sphere','sweater-Body','sweater-Legs','veil-Hair','sleeve-Body')

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def directory(key):
    p=(LIB/'dds'/key).resolve()
    if not p.is_relative_to((LIB/'dds').resolve()):raise ValueError(key)
    return p

def verify(row):
    p=directory(row['key'])
    for name,expected in row['hashes'].items():
        if Path(name).name!=name or sha((p/name).read_bytes())!=expected:
            raise ValueError('검사 후 파일 변경 '+name)

def signature(im):
    """Colour distribution, multiscale contrast, orientation and spatial frequencies."""
    import numpy as np
    from PIL import Image,ImageOps
    im=ImageOps.exif_transpose(im).convert('RGBA').resize((192,192),Image.Resampling.LANCZOS)
    pix=np.asarray(im,'f')/255
    a=pix[:,:,3]
    if a.mean()<.0001:raise ValueError('empty reference')
    rgb=pix[:,:,:3]
    mean=(rgb*a[:,:,None]).sum((0,1))/a.sum()
    rgb=rgb*a[:,:,None]+mean*(1-a[:,:,None])
    grey=rgb@np.array([.213,.715,.072],'f')
    layer=grey-grey.mean()
    sigma=layer.std()
    y,x=np.ogrid[-96:96,-96:96]
    power=abs(np.fft.fftshift(np.fft.fft2(layer*np.outer(np.hanning(192),np.hanning(192)))))**2
    bins=np.histogram(np.hypot(x,y),bins=(0,2,4,8,16,32,64,100,140),weights=power)[0]
    spec=np.sqrt(bins/max(1e-7,bins.sum()))
    gy,gx=np.gradient(grey)
    weights=np.hypot(gy,gx)
    angles=np.histogram(np.arctan2(gy,gx)%np.pi,bins=8,range=(0,np.pi),weights=weights)[0]
    texture=[sigma,a.mean(),a.std()]
    for stride in (1,3,8,24):
        texture.extend([np.abs(grey[stride:]-grey[:-stride]).mean(),
                        np.abs(grey[:,stride:]-grey[:,:-stride]).mean()])
    vec=np.r_[mean,rgb.std((0,1)),texture,spec,angles/max(1e-6,angles.sum())]
    if not np.isfinite(vec).all():raise ValueError('invalid reference')
    return vec.astype(float).round(5).tolist()

def extract(args):
    import numpy as np
    from PIL import Image
    row,version=args
    key=row['key']
    if 'review' not in row:
        if row['state']!='렌더러 대기':raise ValueError(key)
        return row
    p=directory(key)
    hashes={}
    def read(name,expected=None):
        data=(p/name).read_bytes()
        hashes[name]=sha(data)
        if expected and hashes[name]!=expected:raise ValueError((key,name))
        return data
    check=json.loads(read('check.json'))
    gpu=json.loads(read('gpu.json'))
    replay=json.loads(read('replay.json'))
    if not (check['asset']==key and check['review']==row['review'] and check['alpha']==row['alpha']
            and hashes['check.json']==gpu['check']==replay['check'] and replay['version']==version
            and check['dimensions_mm']==row['mm'] and check['estimates']==row['estimates']):
        raise ValueError('stale report '+key)
    maps={}
    for role,fmt in SLOTS.items():
        meta=check['textures'][role]
        if meta['format']!=fmt or len(meta['mips'])!=11:raise ValueError(key)
        data=read(role+'.dds',meta['sha256'])
        if role in ('Diffuse','NormalMap','MaterialMap','LightMap'):
            with Image.open(BytesIO(data)) as im:
                maps[role]=np.asarray(im.convert('RGBA'))[::2,::2].copy()
                if role=='Diffuse':texture=signature(im)
    features={'texture':texture}
    # The original base colour can be separate from the opacity map.
    source=check['inputs']['Color']
    base=ROOT if (ROOT/source['file']).is_file() else LIB/'export'
    src=(base/source['file']).resolve()
    if not src.is_relative_to(base.resolve()):raise ValueError('unexpected colour path')
    raw=src.read_bytes()
    if sha(raw)!=source['sha256']:raise ValueError('source colour changed '+key)
    with Image.open(BytesIO(raw)) as im:features['source']=signature(im)
    for view in VIEWS:
        name=view+'.jpg'
        if '-' in view:
            target,group=view.split('-')
            expected=replay['draws'][target][group]['image']
        else:expected=gpu['images'][name]
        data=read(name,expected)
        if view in ('fold','side','sphere'):
            with Image.open(BytesIO(data)) as im:features[view]=signature(im)
    normal=maps['NormalMap'][:,:,:2].astype('f')/127.5-1
    w=maps['Diffuse'][:,:,3].astype('f')/255
    def avg(x):return round(float(np.average(x,weights=w)),5)
    slope=avg(np.linalg.norm(normal,axis=2))
    change=avg(np.linalg.norm(np.diff(normal,axis=0,prepend=normal[:1]),axis=2))
    props=dict(roughness=avg(1-maps['MaterialMap'][:,:,1]/255),
               reflection=avg(maps['LightMap'][:,:,2]/255),relief=slope,
               detail=round(change/max(.012,slope),4),contrast=texture[6],
               rotation_delta=round(gpu['rotation_delta'],8))
    return dict(row,hashes=hashes,visual=features,props=props)

def source_stamp():
    return sha(SUMMARY.read_bytes()+(LIB/'geometry.json').read_bytes()+(ROOT/'catalog.json').read_bytes()+Path(__file__).read_bytes())

def load():
    data=json.loads(INDEX.read_bytes())
    if data['stamp']!=source_stamp():raise ValueError('색인 갱신 필요. features.py 실행')
    return data['items']

def build():
    stamp=source_stamp()
    rows=json.loads(SUMMARY.read_bytes())['items']
    if {r['key'] for r in rows}!={a['id'] for a in json.loads((ROOT/'catalog.json').read_bytes())}:
        raise ValueError('catalog mismatch')
    version=json.loads((LIB/'geometry.json').read_bytes())['version']
    with ThreadPoolExecutor(max_workers=4) as pool:
        records=list(pool.map(extract,((r,version) for r in rows)))
    if stamp!=source_stamp():raise ValueError('library changed during indexing')
    tmp=INDEX.with_suffix('.tmp')
    tmp.write_text(json.dumps(dict(stamp=stamp,items=records),ensure_ascii=False,allow_nan=False),encoding='utf8')
    tmp.replace(INDEX)
    print(len(records),'indexed,',sum('props' in r for r in records),'with DDS and render evidence')

if __name__=='__main__':build()
