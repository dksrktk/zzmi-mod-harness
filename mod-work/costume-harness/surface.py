"""Post-selection relief and motif baking for explicit ZZMI fabric draws."""
import re
import shutil
from pathlib import Path
import numpy as np
from PIL import Image

import fabric
import fabric_analysis as vision
import garment
import reference_fabrics
from common import child,digest,indexed,load,need,number,read,save,sha,tree

DETAILS=('rib','cable','channel','diamond','twill','stitch','motif')

def identify(job,frozen,layout,found,retry=False,*,cached_only=False):
    spec=frozen['spec']
    need(garment.catalog(spec['source'])==frozen['media'],'changed references')
    obs=reference_fabrics.observations(job)
    zones=indexed(layout['zones'],'id')
    images=[]
    def picture(p):
        if p not in images:images.append(p)
        return images.index(p)+1
    inputs={}
    for name,z in zones.items():
        pid=reference_fabrics.material_key(z)
        need(pid in found,'map surface to a surveyed material zone: '+pid)
        row=found[pid]
        need(row.get('selected') and row['selected']==row['ids'][0],'need active material selection '+pid)
        o=reference_fabrics.choose_observation(pid,obs)
        inputs[name]=dict(part=pid,photo=picture(reference_fabrics.photo(job,spec,o)),
                          sheet=picture(Path(row['comparison'])),observed=o['finding'],
                          selection=row['selected'],comparison=row['notes'],geometry=z.get('geometry',''),
                          visible_width_mm=z.get('width_mm'),provided=z.get('provided',[]))
    kind=dict(type='string',enum=list(DETAILS))
    form=vision.schema(details=dict(type='array',items=kind),pitch_mm=vision.NUM,
                       cable_width_mm=vision.NUM,reason=vision.TEXT,unsupported=vision.TEXT)
    prompt=vision.SAFE+"""You are the surface construction analyst. Each part is a named UV zone.
Compare its reference photograph with the selected dyed textile in row 1 of its sheet.
Look for missing construction features on top of the actual fabric. Do not replace it.
Use rib for regular raised ribs, cable for twisted knit bands, channel for padded parallel
seams, diamond for diamond quilting, twill for fine diagonal ridges, stitch for a stitched
edge and motif for a distinctive print or embroidered design requiring a supplied mask.
Only request details visible in the reference and missing from the selected material.
Geometry notes describe existing construction. A shallow ripple is not a knitted rib.
Never duplicate provided features. Empty details means the base is sufficient.
Estimate pitch_mm of repeated ribs or pattern from visible size (integer 2..100),
and cable_width_mm (integer 6..60 if cable, else 0). Use pitch_mm=0 for no pattern.
Use unsupported='' when supported, otherwise name any essential unsupported feature.
Do not treat minor uncertainty or exact fibre composition as unsupported. Explain in Korean.
"""
    answer=vision.ask(job,'finish',prompt,dict(parts=inputs),images,form,retry,cached_only=cached_only)
    result={}
    for item in answer['parts']:
        name=item['part']
        zone=zones[name]
        need(not item['unsupported'].strip(),name+' requires '+item['unsupported'])
        details=list(dict.fromkeys(k for k in item['details'] if k not in zone.get('provided',[])))
        need(all(k in DETAILS for k in details) and item['reason'].strip(),'invalid surface plan')
        need(not set(details)-{'motif'} or 2<=number(item['pitch_mm'])<=100,'invalid surface pitch')
        need('cable' not in details or 6<=number(item['cable_width_mm'])<=60,'invalid cable width')
        result[name]=dict(item,details=details,asset=inputs[name]['selection'])
    plan=dict(analyst=answer['reviewer'],zones=result,layout=layout,base=digest(frozen['baseline']))
    return plan


def relief(base,recipe,zone,tile,span):
    """Compose a periodic height field in physical units over the donor's tangent normals."""
    kinds=set(recipe['details'])
    need(kinds<=set(DETAILS) and not kinds.intersection(zone.get('provided',[])),'unknown or duplicate relief')
    if not kinds:return base,{}
    h,w=base['Diffuse'].shape[:2]
    u=(np.arange(w,dtype='f')+.5)/w
    v=(np.arange(h,dtype='f')[:,None]+.5)/h
    pitch=number(recipe['pitch_mm']) if kinds-{'motif'} else max(tile)
    need((kinds=={'motif'} or 2<=pitch<=100) and min(w,h)>=64,'invalid pitch or resolution')
    width,height=tile
    closed=zone.get('closed',False)
    scale=span if closed else 1.
    need(not closed or 0<scale<=1.001,'closed panel needs one UV span')
    cycles=max(1,round(width*scale/pitch))
    rows=max(1,round(height/pitch))
    need(w*scale/cycles>=4 and h/rows>=4,'pattern too fine for DDS')
    x=u*cycles/scale
    y=v*rows
    orientation=zone.get('direction','diagonal' if '사선' in recipe.get('reason','') else 'vertical')
    need(orientation in ('vertical','horizontal','diagonal','reverse'),'unsupported grain')
    phase={'vertical':x,'horizontal':y,'diagonal':x+y,'reverse':x-y}[orientation]
    pi=np.pi
    z=np.zeros((h,w),'f')
    shade=np.zeros_like(z)
    if 'rib' in kinds:
        ridge=(.5+.5*np.cos(2*pi*phase))**.62
        z+=min(.95,pitch*.075)*ridge
        shade+=.23*(1-ridge)**2
    warp=None
    if 'cable' in kinds:
        warp=np.zeros_like(z)
        size=number(recipe['cable_width_mm'])
        need(6<=size<=60 and size<width*scale*.7,'cable width')
        repeat=max(1,round(height/(size*2.2)))
        angle=2*pi*repeat*v
        centers=zone.get('centers',[.5*scale])
        need(centers and all(0<=number(c)<=scale for c in centers),'cable placement')
        for center in centers:
            dx=((u-center+scale/2)%scale-scale/2)*width/size
            edge=np.clip((.64-abs(dx))/.13,0,1)
            # Opposite depth at successive crossings keeps the strand continuous.
            a=np.sin(angle)*.22
            left=(dx-a)/.255
            right=(dx+a)/.255
            def strand(d,order):
                arch=np.sqrt(np.clip(1-d*d,0,1))
                crown=(.75+.42*order*np.cos(angle))*arch
                return crown+.043*np.cos(5*pi*d)*arch
            l,r=strand(left,1),strand(right,-1)
            braid=np.maximum(l,r)
            # The near strand casts a contact shadow on the strand passing underneath.
            side=np.cos(angle)
            near=np.where(side>=0,left,right)
            far=np.where(side>=0,right,left)
            overlap=np.exp(-((abs(near)-1)/.23)**2)*np.clip((1.18-abs(far))*5,0,1)
            shadow=overlap*np.minimum(1,abs(side)*3)
            twist=np.where(l>r,1.,-1.)
            warp+=edge*np.clip(5*braid,0,1)*twist*a*size/width
            z=z*(1-edge)+edge*braid*min(2.3,size*.08)
            shade=shade*(1-edge)+edge*(.31*(1-np.clip(braid,0,1))**2+.55*shadow+.13*(1-np.clip(braid,0,1)))
    if kinds.intersection({'channel','diamond'}):
        cushion=np.abs(np.sin(pi*phase))
        if 'diamond' in kinds:cushion=np.abs(np.sin(pi*(x+y))*np.sin(pi*(x-y)))
        z+=min(pitch*.12,3)*cushion**.6
        shade+=.28*(1-cushion)**4
    if 'twill' in kinds:
        wave=np.cos(2*pi*(x-y))
        z+=min(.23,pitch*.038)*wave
        shade+=.06*(1-wave)
    if 'stitch' in kinds:
        need(zone.get('seams'),'stitch requires seam coordinates')
        for start in zone['seams']:
            need(0<=number(start)<=1,'seam UV')
            d=(u-start)*width
            thread=np.exp(-((d/.58)**2))*(.5+.5*np.tanh(4*(np.cos(2*pi*y)+.4)))
            z+=.43*thread-.28*np.exp(-(d/1.5)**2)
            shade+=.22*np.exp(-(d/1.5)**2)-.31*thread
    if 'motif' in kinds:
        mask=zone.get('mask')
        need(mask and sha(Path(mask['file']))==mask['sha256'],'verified motif mask required')
        with Image.open(mask['file']) as im:
            need(im.mode=='L','grayscale motif only')
            pattern=np.asarray(im.resize((w,h),Image.Resampling.LANCZOS),dtype='f')/255
        need(pattern.std()>.01,'flat motif')
        z+=np.clip(number(mask['height_mm']),.05,2)*pattern
        shade+=.18*pattern
    result={k:a.copy() for k,a in base.items()}
    if warp is not None:
        # Bend colour, packed XY and smoothness in lockstep. Leave shader payloads alone.
        idx=np.rint((u-warp)*w-.5).astype(int)%w
        for k,count in [('Diffuse',3),('NormalMap',2),('MaterialMap',2)]:
            start=1 if k=='MaterialMap' else 0
            result[k][:,:,start:count]=base[k][np.arange(h)[:,None],idx,start:count]
    slopes=np.stack([(np.roll(z,1,axis)-np.roll(z,-1,axis))*factor/2
                     for axis,factor in [(1,w/width),(0,h/height)]],axis=2)
    if closed and scale<1:
        end=round(w*scale)
        slopes[:,0,0]=(z[:,end-1]-z[:,1])*(w/width/2)
    xy=result['NormalMap'][:,:,:2].astype('f')/127.5-1
    xy=xy/np.sqrt(np.maximum(.015,1-(xy**2).sum(2,keepdims=True)))+slopes
    xy/=np.sqrt(1+(xy**2).sum(2,keepdims=True))
    result['NormalMap'][:,:,:2]=fabric.quant(.5+.5*xy)
    linear=fabric.srgb_to_linear(result['Diffuse'][:,:,:3].astype('f')/255)
    result['Diffuse'][:,:,:3]=fabric.quant(fabric.linear_to_srgb(linear*np.exp(-shade[:,:,None])))
    result['MaterialMap'][:,:,1]=np.rint(result['MaterialMap'][:,:,1]*np.exp(-.8*shade)).clip(0,255).astype('u1')
    info=dict(features=sorted(kinds),tile_mm=tile,cycles=cycles,rows=rows,orientation=orientation,
              relief_mm=round(float(np.ptp(z)),4),normal_delta=float(abs(slopes).mean()),
              affected=int(np.any(result['NormalMap']!=base['NormalMap'],axis=2).sum()))
    need(info['relief_mm']>.01 and info['affected']>0,'surface detail vanished')
    return result,info


def slices(zone,draw,prefix,trim):
    group,first,count,offset=draw
    start,length=zone.get('panel',[0,count])
    need(all(type(n) is int for n in (start,length,first,count,offset)) and
         start>=0 and length>0 and start+length<=count and not (start%3 or length%3),'bad panel span')
    return [(ref,[group,first+a,n,offset]) for ref,a,n in
            [(trim,0,start),(prefix,start,length),(trim,start+length,count-start-length)] if n]


def replace_block(text,resource,draw,segments):
    _,first,count,offset=draw
    pattern=(r'(?im)^(?P<head>(?:[ \t]*Resource\\ZZMI\\\w+[ \t]*=[ \t]*ref[ \t]+Resource'+
             re.escape(resource)+r'\w+[ \t]*\n){4}[ \t]*run[ \t]*=[ \t]*CommandList\\ZZMI\\SetTextures[ \t]*\n)'
             rf'(?P<indent>[ \t]*)drawindexed\s*=\s*{count},\s*{first},\s*{offset}[ \t]*$')
    def sub(m):
        return '\n'.join(re.sub(r'(?i)(ref\s+Resource)'+re.escape(resource),lambda x:x[1]+ref,m['head'])+
                         m['indent']+'drawindexed = %d, %d, %d'%(n,a,o) for ref,(_,a,n,o) in segments)
    text,n=re.subn(pattern,sub,text)
    need(n==1,'ambiguous or unsupported SetTextures block '+str(draw))
    return text


def process(frozen,plan,*,out=None,mod=None):
    """Generate a new copy or deterministically rebuild the expected maps for H06."""
    spec=frozen['spec']
    base=Path(spec['baseline']).resolve()
    ini=spec['ini']
    write=out is not None
    need(write!=(mod is not None),'select build or verify')
    need(plan['base']==digest(frozen['baseline']) and tree(base)==frozen['baseline'],'changed surface baseline')
    layout=spec['surface']
    need(plan['layout']==layout,'changed surface layout')
    zones=indexed(layout['zones'],'id')
    need(zones and zones.keys()==plan['zones'].keys(),'missing surface zone')
    if any('commands' in z for z in zones.values()):
        import surface_atlas
        return surface_atlas.process(frozen,plan,out,mod)
    source=read(child(base,ini))
    text=source
    resources={}
    bindings={}
    jobs={}
    for key,z in zones.items():
        res=z['resource']
        need(all(re.fullmatch('[A-Za-z0-9_]+',s) for s in (key,z['part'],res)) and z['draws'],'bad zone')
        resources.setdefault(res,[]).extend(z['draws'])
        for d in z['draws']:
            chunks=slices(z,d,'Finish'+key,'Finishbase'+z['part'])
            text=replace_block(text,res,d,chunks)
            for prefix,part in chunks:
                config=(res,z['part'],key if prefix=='Finish'+key else None)
                need(jobs.setdefault(prefix,config)==config,'resource collision')
                bindings.setdefault(prefix,[]).append(part)
    need(len({k.lower() for k in jobs})==len(jobs),'case collision')
    originals={}
    for res,draws in resources.items():
        files,_=fabric.bindings(base,dict(resource=res,ini=ini,draws=draws))
        originals[res]=(files,fabric.read_maps(files))
    if write:
        out=Path(out).resolve()
        need(not out.exists() and not out.is_relative_to(base) and 'mods' not in [s.lower() for s in out.parts],'new isolated folder required')
        mod=out/'work'
        shutil.copytree(base,mod)
    mod=Path(mod)
    for prefix in jobs:
        need(('resource'+prefix).lower() not in source.lower(),'existing finish resource')
        for k in fabric.KINDS:
            name=prefix+k+'.dds'
            need(not (base/name).exists(),'filename collision')
            text+='\n[Resource'+prefix+k+']\nfilename = '+name+'\n'
    path=child(mod,ini)
    if write:path.write_text(text,encoding='utf8')
    need(read(path)==text,'finish INI mismatch')
    cache={}
    results={}
    for prefix,(res,pid,key) in jobs.items():
        if key:
            recipe=plan['zones'][key]
        else:
            matches=[r for name,r in plan['zones'].items() if zones[name]['part']==pid]
            need(len({r['asset'] for r in matches})==1,'ambiguous material for unmapped panel '+pid)
            recipe=matches[0]
        asset=recipe['asset']
        files,original=originals[res]
        if (res,asset) not in cache:
            pick=fabric.choose(dict(query=asset,asset=asset))
            converted=fabric.transfer(original,pick,dict(color='preserve'))
            cache[res,asset]=converted,pick
        converted,pick=cache[res,asset]
        paths={k:mod/(prefix+k+'.dds') for k in fabric.KINDS}
        # Resolve every block against real buffers before inferring the repeat scale.
        if write:
            for k,p in paths.items():shutil.copyfile(files[k],p)
        resolved,draws=fabric.bindings(mod,dict(ini=ini,resource=prefix,draws=bindings[prefix]))
        need(paths==resolved,'wrong surface resources')
        maps,stats=converted,{}
        if key and recipe['details']:
            z=zones[key]
            scale=np.array([d['tile_mm'] for d in draws])
            span=np.array([d['uv_span'][0] for d in draws])
            need(max(scale)<1.25*min(scale) and min(span)>0,'separate draws with unequal UV scales')
            width=number(z.get('width_mm',np.median(scale*span)))
            need(width>0,'invalid panel width')
            if z.get('closed'):need(np.ptp(span)<.002,'different closed seams')
            tile=[width/float(np.median(span)),float(np.median(scale))]
            maps,stats=relief(converted,recipe,z,tile,float(np.median(span)))
        for k,p in paths.items():
            if write:
                with p.open('r+b') as f:
                    f.seek(128)
                    f.write(maps[k][:,:,[2,1,0,3]].tobytes())
            need(p.read_bytes()[:128]==files[k].read_bytes()[:128],'changed surface header')
        channels=fabric.validate(original,maps,fabric.read_maps(paths))
        results[prefix]=dict(part=pid,asset=asset,draws=draws,detail=stats,channels=channels,
                             source=pick['hashes'],files={p.name:sha(p) for p in paths.values()})
    baseline=frozen['baseline']
    final=tree(mod)
    need({k for k in final.keys()|baseline.keys() if final.get(k)!=baseline.get(k)}==
         {ini}|{f for r in results.values() for f in r['files']},'unexpected surface change')
    need(tree(base)==baseline,'changed surface source')
    report=dict(plan=digest(plan),results=results,files=final)
    if write:save(out/'surface-report.json',report)
    return report


def validate_plan(frozen,plan,found):
    layout=frozen['spec']['surface']
    for z in layout['zones']:
        row=found[reference_fabrics.material_key(z)]
        need(row['selected'] and row['selected']==plan['zones'][z['id']]['asset'],
             'stale finish selection '+z['part'])
        if row.get('split_required'):
            need(all(not r.get('split_required') or r['split_required']!=row['split_required']
                     or any(reference_fabrics.material_key(x)==p for x in layout['zones']) for p,r in found.items()),
                 'shared material missing draw mapping')


def prepare(job,frozen,found,retry=False):
    spec=frozen['spec']
    layout=spec['surface']
    if not layout.get('zones'):raise ValueError('surface zones required')
    plan=identify(job,frozen,layout,found,retry)
    validate_plan(frozen,plan,found)
    save(job/'finish-plan.json',plan)
    return {key:dict(asset=v['asset'],features=v['details'],reason=v['reason']) for key,v in plan['zones'].items()}


def checked_plan(job,frozen,found):
    plan=load(job/'finish-plan.json')
    validate_plan(frozen,plan,found)
    need(plan==identify(job,frozen,frozen['spec']['surface'],found,cached_only=True),'changed finish plan')
    return plan


def build(job,frozen,found,out):
    report=process(frozen,checked_plan(job,frozen,found),out=out)
    return dict(work=str(out/'work'),resources=list(report['results']))


def verify(c,job,frozen,found,mod):
    plan=checked_plan(job,frozen,found)
    report=process(frozen,plan,mod=mod)
    checked=set()
    for prefix,r in report['results'].items():
        c.test('H06','finished maps/'+prefix,True,dict(asset=r['asset'],draws=r['draws'],detail=r['detail'],files=r['files']))
        for z in plan['layout']['zones']:
            if prefix=='Finish'+z['id']:
                checked.add(reference_fabrics.material_key(z))
    save(job/'finish-verified.json',report)
    return checked
