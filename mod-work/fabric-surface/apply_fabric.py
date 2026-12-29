"""Build an isolated ZZMI copy. Never write the source or launch the viewer UI."""
import argparse, re, shutil, sys, subprocess, struct
from pathlib import Path
from PIL import Image
import numpy as np
from outfit import Outfit, TARGETS, material, HERE, OUT, CHANNELS, digest
from pack import u8, srgb, linear, mean2, N
from batch import write

def snapshot(root):
    return {str(p.relative_to(root)):digest(p.read_bytes()) for p in root.rglob('*') if p.is_file()}

def write_lossless(path,rgba,color,original):
    # Exact packed channels take priority over recompressing an outfit atlas.
    count=N.bit_length()
    source=original.read_bytes()[:148]
    legacy=source[84:88]==bytes(4)
    if legacy:
        if struct.unpack_from('<5I',source,88)!=(32,0xff0000,0xff00,0xff,0xff000000):
            raise ValueError('unsupported legacy packing')
        fmt=struct.unpack_from('<8I',source,76)
        extension=[]
    else:
        if source[84:88]!=b'DX10' or int.from_bytes(source[128:132],'little')!=(29 if color else 28):
            raise ValueError('unsupported donor colour space')
        fmt=struct.unpack_from('<8I',source,76)
        extension=list(struct.unpack_from('<5I',source,128))
    header=[124,0x2100f,N,N,N*4,0,count]+[0]*11+list(fmt)+[0x401008,0,0,0,0]+extension
    x=rgba.astype('f')/255
    if color:x[:,:,:3]=linear(x[:,:,:3])
    with path.open('wb') as f:
        f.write(b'DDS '+struct.pack('<%dI'%len(header),*header))
        for i in range(count):
            q=x.copy()
            if color:q[:,:,:3]=srgb(q[:,:,:3])
            f.write(u8(q[:,:,[2,1,0,3]] if legacy else q).tobytes())
            if i+1<count:x=mean2(x)
    with Image.open(path) as im:assert np.array_equal(np.asarray(im),rgba)
    assert path.stat().st_size==4+4*len(header)+sum(4*(N>>i)**2 for i in range(count))

def prepare(t,asset,mm,original_color):
    folder,m=material(asset)
    if m['alpha'] or any(p['ttl'] for p in t.parts):raise ValueError('needs a transmission profile')
    if mm is None:mm=m['dimensions_mm']
    buffers={g:t.mesh(g,mm)[0] for g in t.groups}
    base=t.ini
    if 'resourcefabrictrial' in base.lower():raise ValueError('binding collision')
    files={}
    for k in CHANNELS:
        name=t.prefix+k
        if t.file(name)!=t.files[k]:raise ValueError('shared atlas input '+k)
        with Image.open(t.files[k]) as im:
            if im.size!=(N,N):raise ValueError('atlas size')
            old=np.array(im.convert('RGBA'))
        with Image.open(folder/(k+'.dds')) as im:raw=np.array(im.convert('RGBA'))
        if old[:,:,3].min()!=255:raise ValueError('packed alpha needs a separate profile')
        tex=old.copy()
        target={'Diffuse':[0,1,2],'NormalMap':[0,1],'MaterialMap':[1],'LightMap':[2]}[k]
        if k=='LightMap' and 'Metallic' in m['inputs']:target=[1,2]
        tex[:,:,target]=raw[:,:,target]
        if k=='Diffuse' and original_color:
            dye=linear(old[:,:,:3].astype('f')/255).mean((0,1))
            lum=linear(raw[:,:,:3].astype('f')/255)@np.array([.2126,.7152,.0722],'f')
            if lum.mean()<1e-6:raise ValueError('no albedo detail')
            tex[:,:,:3]=u8(srgb(dye*(lum/lum.mean())[:,:,None]))
        protected=[c for c in range(4) if c not in target]
        assert np.array_equal(tex[:,:,protected],old[:,:,protected])
        files[k]=tex
        pattern=r'(?im)^([ \t]*Resource\\ZZMI\\'+k+r' = ref Resource)'+re.escape(name)+r'([ \t]*)$'
        base,n=re.subn(pattern,r'\g<1>FabricTrial'+k+r'\g<2>',base)
        if n!=len(t.parts):raise ValueError('ambiguous slots '+k)
        base+='\n[ResourceFabricTrial'+k+']\nfilename = FabricTrial'+k+'.dds\n'
    return buffers,base,files,mm

def check_viewer(dest,parts,special=False):
    exe=HERE/'vow-compare/check.exe'
    rows=subprocess.check_output([exe,dest],encoding='utf-8',timeout=180).splitlines()
    if special:
        masks=[l for l in rows if 'cutout_map::Fabric/LaceMask.dds' in l]
        assert len(masks)==1 and 'normal_map::Fabric/LaceNormal.dds' in masks[0]
        found=[l for l in rows if 'normal_map::Fabric/SatinNormalMap.dds' in l]
        assert len(found)==2
        return masks+found
    found=[l for l in rows if '::FabricTrial' in l]
    assert sorted(int(l.split()[2]) for l in found)==sorted(r['count'] for r in parts),found
    for l in found:
        assert all('::FabricTrial'+k+'.dds' in l for k in CHANNELS),l
    return found

def build(t,asset,path,mm=None,original_color=True,satin=None):
    before=snapshot(t.root)
    dest=path/'copy'
    if path.exists() or path.is_symlink() or path.resolve().parent!=(OUT/'outfits').resolve() or path.resolve().is_relative_to(t.root):
        raise ValueError('choose a new output under library/outfits')
    if any(p.is_symlink() or getattr(p,'is_junction',lambda:False)() for p in t.root.rglob('*')):
        raise ValueError('linked input needs a standalone copy')
    changed=set()
    if satin:
        if t.path!=TARGETS['sleeve'][0].resolve() or mm is not None:raise ValueError('hanbok profile only, original motif layout')
        if not material(asset)[1]['alpha'] or material(satin)[1]['alpha']:raise ValueError('lace and opaque satin required')
        sys.path.insert(0,str(HERE/'game'))
        import stage,probe
        path.mkdir(parents=True)
        stage.build(dest,OUT/'dds',asset,satin)
        probe.OUT=dest
        probe.verify(path,asset.split('/')[-1],satin.split('/')[-1])
        profile='TTL + SilkPS, original UV and dye'
    else:
        buffers,ini,files,mm=prepare(t,asset,mm,original_color)
        path.mkdir(parents=True)
        shutil.copytree(t.root,dest)
        for g,buf in buffers.items():
            rel=t.file(g+'TexCoord').relative_to(t.root)
            buf.tofile(dest/rel)
            result=np.fromfile(dest/rel,'u1').reshape(buf.shape)
            previous=t.groups[g][1]
            assert np.array_equal(result,buf) and np.array_equal(result[:,:4],previous[:,:4]) and np.array_equal(result[:,8:],previous[:,8:])
            changed.add(str(rel))
        for k,pix in files.items():
            f=dest/('FabricTrial'+k+'.dds')
            if f.exists():raise ValueError('file collision')
            write_lossless(f,pix,k=='Diffuse',t.files[k])
        (dest/t.path.name).write_text(ini,encoding='utf8')
        rebound=Outfit(dest/t.path.name,'FabricTrial')
        assert [(p['group'],p['start'],p['count']) for p in rebound.parts]==[(p['group'],p['start'],p['count']) for p in t.parts]
        profile='ZZMI SetTextures, four base maps'
    loaded=check_viewer(dest,t.parts,bool(satin))
    changed.add(t.path.name)
    after=snapshot(dest)
    assert before==snapshot(t.root) and all(k in changed or after.get(k)==v for k,v in before.items())
    write(path/'audit.json',dict(source=str(t.path),asset=asset,reflection=satin,profile=profile,
          tile_mm=mm,preserve_dye=original_color,draws=t.parts,viewer=loaded,source_hashes=before,output=after))
    print(path,len(loaded),'viewer bindings verified')

if __name__=='__main__':
    if not __debug__:raise RuntimeError('checks require assertions')
    ap=argparse.ArgumentParser()
    ap.add_argument('target',help='sweater, veil, sleeve, or an explicit INI with --resource')
    ap.add_argument('asset')
    ap.add_argument('name')
    ap.add_argument('--resource')
    ap.add_argument('--tile-mm',nargs=2,type=float)
    ap.add_argument('--source-color',action='store_true')
    ap.add_argument('--satin')
    args=ap.parse_args()
    if not re.fullmatch('[a-zA-Z0-9_-]+',args.name):ap.error('invalid copy name')
    if args.satin and args.source_color:ap.error('satin profile keeps original dye')
    if args.target in TARGETS:t=Outfit(*TARGETS[args.target])
    elif args.resource and re.fullmatch(r'\w+',args.resource):t=Outfit(args.target,args.resource)
    else:ap.error('unknown target or missing --resource')
    build(t,args.asset,OUT/'outfits'/args.name,args.tile_mm,not args.source_color,args.satin)
