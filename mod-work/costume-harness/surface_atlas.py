"""Material-only transfer for indirect SetTextures draws sharing a DX10 atlas."""
import re
import struct
import shutil
from pathlib import Path

import numpy as np
from PIL import Image

import fabric
from common import child, digest, need, read, save, sha, tree


def crop_dds(path,kind,box):
    with path.open('rb') as f:
        header=f.read(148)
    need(header[:4]==b'DDS ' and header[84:88]==b'DX10','expected DX10 atlas')
    h,w=struct.unpack_from('<II',header,12)
    fmt,dim,misc,layers=struct.unpack_from('<4I',header,128)
    need((fmt,dim,misc,layers)==(29 if kind=='Diffuse' else 28,3,0,1),'unexpected atlas encoding')
    x,y,a,b=box or [0,0,w,h]
    need(0<=x<x+a<=w and 0<=y<y+b<=h and max(w,h)<=16384,'atlas region')
    raw=np.memmap(path,dtype='u1',mode='r',offset=148,shape=(h,w,4))
    return raw[y:y+b,x:x+a].copy(),np.array([w,h])


def dds(img,color):
    h,w=img.shape[:2]
    levels=min(h,w).bit_length()
    need(not (h&(h-1) or w&(w-1)),'power-of-two atlas tile required')
    fields=[124,0x2100f,h,w,w*4,0,levels]+[0]*11+[32,4,int.from_bytes(b'DX10','little')]+[0]*5
    fields.extend([0x401008,0,0,0,0,29 if color else 28,3,0,1,0])
    data=bytearray(b'DDS '+struct.pack('<36I',*fields))
    data.extend(img.tobytes())
    raw=img.astype('f')/255
    if color:raw[:,:,:3]=fabric.srgb_to_linear(raw[:,:,:3])
    for _ in range(1,levels):
        raw=(raw[::2,::2]+raw[1::2,::2]+raw[::2,1::2]+raw[1::2,1::2])*.25
        out=raw.copy()
        if color:out[:,:,:3]=fabric.linear_to_srgb(out[:,:,:3])
        data.extend(fabric.quant(out).tobytes())
    return data


def bind(slots):
    return ''.join('Resource\\ZZMI\\'+k+' = ref Resource'+slots[k]+'\n' for k in fabric.KINDS)+'run = CommandList\\ZZMI\\SetTextures\n'


def fields(text,name,*,preserve_case=False):
    matches=re.findall(r'(?ims)^\['+re.escape(name)+r'\]\s*\n(.*?)(?=^\[|\Z)',text)
    need(len(matches)==1,'ambiguous section '+name)
    lines=[s.split(';')[0].strip() for s in matches[0].splitlines() if s.split(';')[0].strip()]
    return lines if preserve_case else [s.lower() for s in lines]


def value(text,name,key):
    values=[s.split('=',1)[1].strip() for s in fields(text,'Resource'+name,preserve_case=key=='filename')
            if '=' in s and s.split('=',1)[0].strip().lower()==key]
    need(len(values)==1,'ambiguous field '+name+'/'+key)
    return values[0]


def locate(text,cmd,draw,slots):
    g,first,count,base=draw
    need(re.fullmatch(r'[A-Za-z0-9_]+',cmd) and re.fullmatch('[a-z0-9_]+',g),'bad command')
    lines=fields(text,cmd)
    need([s for s in lines if s.startswith(('run','draw','ps-','vb','ib','resource'))]==
         ['drawindexed = %d, %d, %d'%(count,first,base)],'unsupported shader '+cmd)
    call='run = '+cmd+'\n'
    need(text.count(call)==1,'ambiguous indirect draw '+cmd)
    before=text.split(call)[0].rsplit('\n[',1)[-1].lower()
    need(before.startswith('textureoverride'+g) and 'ib = resource'+g+'ib\n' in before,'wrong index stream')
    for k,resource in slots.items():
        refs=re.findall(r'(?m)^resource\\zzmi\\'+k.lower()+r' = ref resource(\w+)$',before)
        need(refs and refs[-1]==resource.lower(),'wrong source slot '+k+' for '+cmd)
    need(before.rfind('run = commandlist\\zzmi\\settextures')>before.rfind('resource\\zzmi\\'),'unbound texture')
    return call


def stream(base,text,group):
    def path(kind):
        return child(base,value(text,group+kind,'filename'))
    need(value(text,group+'position','stride')=='40','position stride')
    stride=int(value(text,group+'texcoord','stride'))
    need(stride in (20,24),'texcoord stride')
    fmt=value(text,group+'ib','format')
    need(fmt in ('dxgi_format_r32_uint','dxgi_format_r16_uint'),'index format')
    ib=np.fromfile(path('ib'),'<u4' if '32' in fmt else '<u2')
    pos=np.fromfile(path('position'),'<f4').reshape(-1,10)[:,:3]
    p=path('texcoord')
    uv=np.fromfile(p,'u1').reshape(-1,stride)
    need(len(uv)==len(pos) and re.search(r'(?im)^\s*vb1 = resource'+group+'texcoord$',text),'unbound UV')
    return ib,pos,p,uv


def measure(streams,draw,offset,factor):
    group,first,count,base=draw
    ib,pos,_,buf=streams[group]
    need(first>=0 and count>0 and first+count<=len(ib) and count%3==0 and base==0,'draw range')
    tri=ib[first:first+count].reshape(-1,3)
    ids=np.unique(tri)
    need(ids[-1]<len(pos) and not np.isin(ids,np.r_[ib[:first],ib[first+count:]]).any(),'shared vertices require a separate UV stream')
    uv=buf[:,4:8].view('<f2')
    coords=(uv[ids].astype(float)-offset)*factor
    need(coords.min()>=0 and coords.max()<=1,'UV outside mapped atlas rectangle')
    d=np.diff(uv[tri].astype(float)*factor,axis=1)
    p=np.diff(pos[tri],axis=1)
    good=(abs(np.linalg.det(d))>1e-12)&(np.linalg.norm(np.cross(p[:,0],p[:,1]),axis=1)>1e-14)
    need(good.mean()>.95,'collapsed atlas UV or triangle')
    mm=np.median(np.linalg.norm(np.linalg.inv(d[good])@p[good],axis=2),axis=0)*1000
    need(np.isfinite(mm).all() and min(mm)>0,'invalid UV scale')
    return ids,coords,mm,dict(group=group,first=first,count=count,base=base,valid_fraction=float(good.mean()))


def route_uv(text,g,stream):
    # The viewer associates colour draws with their component VB1 by resource name.
    # Preserve that name. Auxiliary passes must still sample the original atlas.
    name=g+'Texcoord'
    old='ResourceOriginal'+name
    need(old.lower() not in text.lower(),'existing original UV alias')
    filename=value(text,name,'filename')
    pattern=r'(?im)^(\[Resource'+name+r'\][^\[]*?^filename\s*=\s*)'+re.escape(filename)+r'$'
    text,n=re.subn(pattern,lambda m:m[1]+'Finish'+name+'.buf',text)
    need(n==1,'unresolved UV resource')
    def section(m):
        block=m[0]
        if not re.search(r'(?im)^ib = Resource'+g+r'IB$',block):return block
        def wrap(call):
            shader=fields(text,call[1])
            if not any(s.startswith('ps =') for s in shader):return call[0]
            need(not any(s.startswith('vb1') for s in shader),'indirect UV override')
            return f'vb1 = {old}\n'+call[0]+f'\nvb1 = Resource{name}'
        return re.sub(r'(?im)^run = (CustomShader\w+)$',wrap,block)
    text=re.sub(r'(?ims)^\[TextureOverride'+g+r'\w*\][^\[]*',section,text)
    return text+f'\n[{old}]\ntype = Buffer\nstride = {stream[-1].shape[1]}\nfilename = {filename}\n'



def process(frozen,plan,out,mod):
    from surface import relief
    spec=frozen['spec']
    base=Path(spec['baseline']).resolve()
    write=out is not None
    if write:
        out=Path(out).resolve()
        need(not out.exists() and not out.is_relative_to(base) and 'mods' not in {v.lower() for v in out.parts},'new isolated folder required')
        mod=out/'work'
    mod=Path(mod)
    ini=spec['ini']
    source=read(child(base,ini))
    resolved=source
    streams={}
    results={}
    tasks=[]
    used=set()
    for zone in plan['layout']['zones']:
        key=zone['id']
        prefix='Finish'+key
        need(re.fullmatch('[A-Za-z0-9_]+',key) and ('resource'+prefix).lower() not in resolved.lower(),'unsafe or duplicate resource')
        need(len(zone['draws'])==len(zone['commands'])>0 and 'panel' not in zone,'whole indirect draws required')
        slots=zone['slots']
        need(set(slots)==set(fabric.KINDS) and all(re.fullmatch('[A-Za-z0-9_]+',n) for n in slots.values()),'bad atlas slots')
        paths={k:child(base,value(source,n,'filename')) for k,n in slots.items()}
        names={k:prefix+k for k in fabric.KINDS}
        for cmd,d in zip(zone['commands'],zone['draws']):
            call=locate(source,cmd,d,slots)
            need(cmd not in used,'repeated command')
            used.add(cmd)
            g=d[0]
            if g not in streams:
                streams[g]=stream(base,source,g)
            resolved=resolved.replace(call,bind(names)+call+bind(slots))
        for n in names.values():
            need(not (base/(n+'.dds')).exists(),'existing atlas texture')
            resolved+='\n[Resource'+n+']\nfilename = '+n+'.dds\n'
        tasks.append((zone,prefix,paths))
    for group,stream_data in streams.items():
        resolved=route_uv(resolved,group,stream_data)
    if write:
        shutil.copytree(base,mod)
        child(mod,ini).write_text(resolved,encoding='utf8')
    need(read(child(mod,ini))==resolved,'unexpected draw or shader change')
    for z,prefix,paths in tasks:
        box=z.get('atlas')
        old={}
        sizes=[]
        for k,path in paths.items():
            old[k],size=crop_dds(path,k,box)
            sizes.append(size)
        need(not np.ptp(sizes,axis=0).any(),'mismatched atlas dimensions')
        h,w=old['Diffuse'].shape[:2]
        offset=np.array(box[:2] if box else [0,0])/size
        factor=size/[w,h]
        recipe=plan['zones'][z['id']]
        pick=fabric.choose(dict(query=recipe['asset'],asset=recipe['asset']))
        backing=z.get('preserve_right',0)
        need(0<=backing<w,'invalid protected region')
        before={k:v[:,:w-backing] for k,v in old.items()}
        maps=fabric.transfer(before,pick,dict(color='preserve'))
        draws=[]
        for d in z['draws']:
            ids,coords,scale,stats=measure(streams,d,offset,factor)
            repeat=np.ones(2)
            if not backing and pick['dimensions_mm'] and 'motif' not in recipe['details']:
                repeat=scale/np.asarray(pick['dimensions_mm'])
                need(np.isfinite(repeat).all() and (repeat>0).all() and max(repeat)<64,'invalid repeat scale')
            uv=streams[d[0]][3][:,4:8].view('<f2')
            uv[ids]=coords*repeat
            tile=scale/repeat*np.array([(w-backing)/w,1])
            stats.update(tile_mm=tile.tolist(),repeat=repeat.tolist(),uv_span=np.ptp(uv[ids].astype(float),axis=0).tolist())
            draws.append(stats)
        info={}
        if recipe['details']:
            tiles=np.array([d['tile_mm'] for d in draws])
            need(np.all(tiles.max(0)<tiles.min(0)*1.25),'different surface scales, separate draws')
            maps,info=relief(maps,recipe,z,np.median(tiles,0).tolist(),draws[0]['uv_span'][0])
        actual={}
        files={}
        for k,img in maps.items():
            complete=np.concatenate([img,old[k][:,w-backing:]],1) if backing else img
            path=mod/(prefix+k+'.dds')
            encoded=dds(complete,k=='Diffuse')
            if write:path.write_bytes(encoded)
            need(path.read_bytes()==encoded,'DDS or mip chain mismatch '+path.name)
            with Image.open(path) as im:
                decoded=np.array(im)
            need(np.array_equal(decoded,complete),'atlas decode mismatch')
            actual[k]=decoded[:,:w-backing]
            files[path.name]=sha(path)
        channels=fabric.validate(before,maps,actual)
        results[prefix]=dict(part=z['part'],asset=recipe['asset'],draws=draws,detail=info,channels=channels,
                             source=pick['hashes'],files=files)
    permitted={ini}|{k for r in results.values() for k in r['files']}
    for group,(_,_,path,data) in streams.items():
        name='Finish'+group+'Texcoord.buf'
        need(not (base/name).exists(),'UV filename collision')
        target=child(mod,name)
        if write:data.tofile(target)
        need(target.read_bytes()==data.tobytes(),'UV stream mismatch '+name)
        permitted.add(name)
    final=tree(mod)
    baseline=frozen['baseline']
    changed={k for k in final.keys()|baseline.keys() if final.get(k)!=baseline.get(k)}
    need(changed<=permitted and tree(base)==baseline,'unexpected atlas change')
    report=dict(plan=digest(plan),results=results,files=final)
    if write:save(out/'surface-report.json',report)
    return report
