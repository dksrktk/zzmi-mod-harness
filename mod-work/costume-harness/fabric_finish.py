"""Second-pass material development for rejected direct matches. No mod writes."""
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont,ImageOps
from common import ROOT,digest,indexed,load,need,save,sha,tree
from direction import rows,choice
from fabric_analysis import SAFE,NUM,TEXT,BOX,ask,schema
import garment
import reference_fabrics as rf

PATHS=rows(kind=choice('polygon','stroke','dots','hole'),xy=BOX,width=NUM)
LAYERS=rows(row=NUM,label=TEXT,treatment=choice('thread','glint','film','sheer','cloth'),
            rgb=BOX,roughness=NUM,opacity=NUM,metal=NUM,grain=NUM,relief=NUM,
            isolate=choice('shape','color','bright','dark','peaks'),sample=BOX,tolerance=NUM,paths=PATHS)
FORM=schema(layers=LAYERS,reason=TEXT,limit=TEXT)
PROMPT=SAFE+"""Develop independent experimental swatches for zones the library could not match directly.
Image indices are 1-based. Each detail shows the ORIGINAL local reference region, not just the target.
Board rows are potential substrates ONLY. Choose by recoverable microstructure. The engine extracts real
fibre and optical fields from the donor and removes its large pattern. Specify a COMPLETE recipe per target.
Separate visible superimposed colours or materials into 1-3 layers, background first. Do not add foreign
objects or neighbouring garments. Return layers=[] only if no recoverable substrate or no usable evidence.
Each row is the 1-based number on this zone's board. Estimate neutral sRGB dye rgb=[r,g,b] bytes.
Use integer percentages: roughness 5..100, opacity of covered material 1..100, metal 0..100,
grain (retained texture strength) 0..100, relief (raised reference ridges) 0..100.
For unpatterned continuous surfaces choose film, sheer or cloth. Use isolate=shape, paths=[], sample=[].
Sheer means continuous transmission, not visible holes. Film removes large bumps for gloss.
For trims, motifs and embroidery use thread, for sparse reflective elements glint.
Trace their visible shape DIRECTLY on detail, including wave edges, using paths.
All xy are flat [x,y,x,y,...] integers in thousandths of THIS detail width and height, origin top left.
polygon is a filled outline, hole cuts out a polygon. stroke connects points and dots are isolated.
width is diameter in thousandths of the shorter dimension for strokes/dots, 0 for polygons.
Capture fine line paths, branches and irregular distribution if visible. Use up to 60 vertices per path.
Never invent missing areas. Include only visible evidence. For sparse lights use explicit dots or trace
a polygon enclosing ONLY the area where those highlights occur and isolate=peaks.
isolate=shape uses the exact traced paths, required for thin traces. For a roughly outlined polygon
you can refine it with color (sample=[r,g,b] actual pixel colour, tolerance RGB radius 1..255),
bright/dark (tolerance is luminance threshold 1..255), or peaks (tolerance is local luminance excess
in bytes 1..255). For other modes sample=[], tolerance=0 if unused. A tight polygon with shape mode
retains reference ridges automatically. Avoid rectangular photo cutouts and skin or hair in the mask.
If a previous render and critique are present, address the defects and return the full revised recipe.
Describe limitations of visible coverage and scale. Do not supply code or filenames.
"""

def prepare(job,frozen,found):
    items={}
    observations=rf.observations(job)
    for key,v in found.items():
        if v['state']!='no_match' or not v.get('ids'):continue
        o=rf.choose_observation(key,observations)
        if not o.get('analyst') or not o.get('fabric_pick') or o.get('fabric_alternative'):continue
        report=load(v['manifest'])
        board=Path(v['comparison'])
        need(report['reference']['part']==key and sha(board)==report['preview'] and
             [r['id'] for r in report['results']]==v['ids'],'stale substrate sheet')
        src=rf.photo(job,frozen['spec'],o)
        stamp=digest([key,sha(src),o['crop'],o['finding'],v['ids'],sha(board)])
        folder=job/'fabric-finish'/stamp[:20]
        folder.mkdir(parents=True,exist_ok=True)
        photo=folder/'detail.png'
        with Image.open(src) as im:
            patch=im.crop(o['crop']).convert('RGB')
            patch.save(photo)
            enlarged=ImageOps.contain(patch,(780,780))
            enlarged.save(folder/'focus.png')
        items[key]=dict(stamp=stamp,folder=folder,photo=photo,board=board,
                        data=dict(label=o.get('label',key),finding=o['finding'],rejection=o['fabric_pick']['reason'],
                                  rows=v['ids'],native=list(patch.size)))
    return items

def proposals(job,items,retry,previous=None):
    plans={}
    keys=list(items)
    for offset in range(0,len(keys),4):
        batch={}
        images=[]
        for key in keys[offset:offset+4]:
            t=items[key]
            images.extend([t['folder']/'focus.png',t['board']])
            batch[key]=dict(t['data'],detail=len(images)-1,board=len(images))
            if previous:
                before=previous[key]
                batch[key].update(previous=before['plan'],critique=before['reason'])
                if before.get('sheet'):
                    images.append(Path(before['sheet']))
                    batch[key]['previousRender']=len(images)
        a=ask(job,'develop',PROMPT,dict(parts=batch),images,FORM,retry)
        for record in a['parts']:
            plans[record['part']]=dict(record,analyst=a['reviewer'])
    return plans


def panel(path,photo,assets):
    # One aligned comparison per zone. Keep all donors visible when layers differ.
    page=Image.new('RGB',(1280,360),'#191922')
    draw=ImageDraw.Draw(page)
    font=ImageFont.truetype('C:/Windows/Fonts/malgunbd.ttf',19)
    for i,label in enumerate(('원본 영역','가공 전 원단','가공 후 · 왼쪽 조명','가공 후 · 오른쪽 조명')):
        draw.text((16+320*i,8),label,font=font,fill='#a9ddd8')
    def paste(file,x,y,w,h):
        with Image.open(file) as im:
            patch=ImageOps.contain(im.convert('RGB'),(w,h))
            page.paste(patch,(x+(w-patch.width)//2,y+(h-patch.height)//2))
    paste(photo,4,40,312,312)
    height=312//len(assets)
    for j in range(len(assets)):
        paste(path/('layer'+str(j))/'before.png',324,40+j*height,312,height)
    for j in range(2):paste(path/('light%d.png'%j),644+j*320,40,312,312)
    page.save(path/'panel.png')

def version():
    lab=ROOT.parent/'fabric-surface'
    return digest([sha(Path(__file__)),sha(ROOT/'fabric_bake.py'),
                   *[sha(lab/f) for f in ('pack.py','batch.py','gpu_batch.py','render.py','cloth.hlsl')]])

def build(t,plan,lab,stamp):
    import fabric_bake
    need(1<=len(plan['layers'])<=3,'missing or unsupported layers')
    ids=t['data']['rows']
    sources={}
    for layer in plan['layers']:
        need(1<=layer['row']<=len(ids),'unavailable substrate row')
        key=ids[layer['row']-1]
        need(key in fabric_bake.batch.CAT,'unregistered substrate')
        base=fabric_bake.library/key
        meta=load(base/'check.json')
        need(all(sha(base/(k+'.dds'))==v['sha256'] for k,v in meta['textures'].items()
                 if k in ('NormalMap','Diffuse','Weave','MaterialMap','LightMap','Occlusion')),'changed donor maps')
        sources[key]=[sha(base/'check.json'),sha(base/'gpu.json')]
    token=digest([stamp,t['stamp'],sha(t['photo']),plan,sources])
    folder=t['folder']/token[:20]
    seal=t['folder']/(token[:20]+'.json')
    if seal.exists():
        saved=load(seal)
        need(saved['token']==token and saved['files']==tree(folder),'changed developed swatch')
    else:
        folder.mkdir(exist_ok=True)
        layers=lab().run(folder,t['photo'],plan['layers'],ids)
        panel(folder,t['photo'],layers)
        saved=dict(token=token,files=tree(folder),layers=layers)
        save(seal,saved)
    return dict(plan=plan,sheet=str(folder/'panel.png'),layers=saved['layers'],
                files=saved['files'],token=token)

REVIEW=SAFE+"""You are a textile reviewer. One comparison image per key in the specified order.
Columns: reference region, raw donors, processed material under left and right lights.
Assess ONLY the named target layer, not nearby garments, pose or background. A sphere tests
the material only. A silhouette layer is shown on a neutral card. Compare colour, pattern,
weave scale, thickness cues, transmission, specular response and traced boundaries.
Reject skin/hair contamination, invented patterns, visible donor motifs, materially wrong
silhouettes, missing layers and incorrect sheen. Judge only photographed evidence.
'candidate' means usable as a MATERIAL SWATCH for the visible region only. 'revise' requires
a concrete feasible recipe correction. 'hold' means insufficient evidence or unsuitable donors.
No visual approval of a garment, UV placement or game rendering. Explain in Korean.
"""

def critique(job,items,results,retry):
    ready=[k for k,r in results.items() if r.get('sheet')]
    for offset in range(0,len(ready),5):
        batch=ready[offset:offset+5]
        parts={k:dict(image=i+1,label=items[k]['data']['label'],finding=items[k]['data']['finding'],
                      layers=[x['label'] for x in results[k]['plan']['layers']]) for i,k in enumerate(batch)}
        a=ask(job,'swatch-review',REVIEW,dict(parts=parts),[Path(results[k]['sheet']) for k in batch],
              schema(state=choice('candidate','revise','hold'),reason=TEXT),retry)
        for verdict in a['parts']:
            r=results[verdict['part']]
            need(verdict['reason'].strip() and verdict['state'] in ('candidate','revise','hold'),'missing swatch assessment')
            need(a['reviewer']!=r['plan']['analyst'],'same swatch planner and reviewer')
            r.update(state=verdict['state'],reason=verdict['reason'],reviewer=a['reviewer'])

def develop(job,frozen,found,retry=False):
    items=prepare(job,frozen,found)
    if not items:return {}
    from functools import lru_cache
    @lru_cache(maxsize=1)
    def lab():
        from fabric_bake import Lab
        return Lab()
    stamp=version()
    result={}
    pending=items
    for turn in range(2):
        plans=proposals(job,pending,retry,result if turn else None)
        current={}
        for k,t in pending.items():
            plan=plans[k]
            if not plan['layers']:
                current[k]=dict(plan=plan,state='hold',reason=plan['reason'])
                continue
            try:
                current[k]=build(t,plan,lab,stamp)
            except (ValueError,AssertionError,IndexError) as exc:
                import traceback
                frame=traceback.extract_tb(exc.__traceback__)[-1]
                detail=str(exc) or f'{Path(frame.filename).name} {frame.name} line {frame.lineno}'
                current[k]=dict(plan=plan,state='revise',reason='Material validation failed: '+detail)
        critique(job,pending,current,retry)
        for k,r in current.items():
            if turn:
                r['previous']=result[k]
                if r['state']=='revise':r['state']='hold'
            r['input']=items[k]['stamp']
            result[k]=r
        pending={k:items[k] for k,r in current.items() if r['state']=='revise'}
        if not pending:break
    need(garment.catalog(frozen['spec']['source'])==frozen['media'],'changed development inputs')
    save(job/'fabric-finish'/'results.json',dict(engine=stamp,inputs=digest(found),zones=result))
    return result

def recorded(job,found):
    # Local replay never launches a model, installs a swatch or approves its use.
    path=job/'fabric-finish'/'results.json'
    if not path.exists():return {}
    record=load(path)
    if record['inputs']!=digest(found) or record['engine']!=version():return {}
    result=record['zones']
    for key,row in result.items():
        need(found[key]['state']=='no_match','unexpected developed zone')
        if not row.get('sheet'):
            need(row['state']=='hold','missing material proof')
            continue
        folder=path.parent/row['input'][:20]/row['token'][:20]
        need(folder.resolve().is_relative_to(path.parent.resolve()) and
             Path(row['sheet'])==folder/'panel.png' and tree(folder)==row['files'],'stale material proof')
        need(row['reviewer']!=row['plan']['analyst'],'missing separate comparison')
    return result
