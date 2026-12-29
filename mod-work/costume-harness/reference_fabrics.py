"""H02 fabric retrieval from the planned outfit only. A hit is not an application verdict."""
import re
import sys
from pathlib import Path
from functools import lru_cache
from PIL import Image
from common import ROOT, digest, indexed, load, need, save, sha
import garment

LIB=ROOT.parents[1]/'asset-library/fabrics'
INPUT='reference-observations.json'

def enabled(spec):
    return spec['scope'] in ('new','refine','material')

@lru_cache(maxsize=1)
def library():
    sys.path.insert(0,str(LIB))
    try:
        import search, features, selection
        for mod in (search,features,selection):
            need(Path(mod.__file__).resolve().parent==LIB,'unexpected fabric module')
        return search,features,selection
    finally:
        sys.path.pop(0)

def manual(job):
    path=job/INPUT
    return load(path) if path.exists() else []

def observations(job):
    rows=manual(job)
    path=job/'fabric-analysis'/'decision.json'
    if path.exists():
        decision=load(path)
        need(decision['input']==digest([rows,load(job/'sources.json')]),'fabric inputs changed, rerun survey')
        rows=rows+decision['observations']
    return rows

def words(text):
    return re.sub(r'[_./-]+',' ',re.sub(r'([a-z])([A-Z])',r'\1 \2',text))

def request(spec,part,obs,selection):
    # Use the observed surface, not unrelated colours/materials in a full outfit prompt.
    explicit=obs.get('fabric_query') or part.get('fabric_query') or next(iter(obs.get('fabric_hypotheses',[])),None)
    if explicit:
        need(isinstance(explicit,str) and explicit.strip(),'empty fabric query')
        return explicit.strip()
    name=words(part['id'])
    finding=obs.get('finding','')
    if re.search(r'\b(skin|bodybase|hair|face|eyes?|teeth|metal|jewel|gold|buckle|gem|nails?)\b|피부|눈동자|금속|보석|머리카락',name,re.I):
        return None
    hint=words(str(part.get('fit_part','')))
    # Findings often mention the colour of a separate bow on a sleeve or sock.
    if not re.search('리본|ribbon',name,re.I):
        finding=re.sub(r'\S*\s*(?:리본|\bribbon\b)', ' ', finding,flags=re.I)
    subject=' '.join((name,finding))
    try:parsed=selection.parse(subject)
    except ValueError:
        # A mixed-colour prose description is ambiguous. Keep the photographed crop.
        subject=name
        parsed=selection.parse(subject)
    if not parsed['materials']:
        subject+=' '+' '.join(selection.parse(hint)['materials'])
    use=[k for k,(expr,_) in selection.USES.items() if selection.match(expr,words(spec['outfit']).lower())]
    if re.search('heels?|boots?|shoes?|구두|신발|부츠',name,re.I):
        use=['신발']
    if re.search('리본|ribbon',name,re.I):
        use=['장식']
    subject+=' '+' '.join(use)
    if any(selection.parse(subject).values()):return subject.strip()
    return '원단' if obs or part.get('cloth') or part.get('tension') else ''

def choose_observation(part,rows):
    # One detailed swatch per part. Do not average views with different lighting.
    def priority(o):
        return (bool(o.get('fabric_query') or o.get('fabric_id')),bool(o.get('fabric_hypotheses')),bool(o.get('fabric_crop')),
                Path(o['name']).suffix.lower() not in garment.VIDEO)
    return max((o for o in rows if o['part']==part),key=priority,default={})

def region(obs):
    if not obs:return None
    name=obs['name']
    if Path(name).suffix.lower() in garment.VIDEO:
        need('fabric_crop' not in obs,'video needs still image for a fabric crop')
        return None
    box=obs.get('fabric_crop',obs['crop'])
    x,y,w,h=box
    a,b,c,d=obs['crop']
    need(all(type(v) is int for v in box) and a<=x<w<=c and b<=y<h<=d,'fabric_crop outside observation')
    if min(w-x,h-y)<24:
        need('fabric_crop' not in obs,'fabric_crop must span at least 24 px')
        return None
    return list(box)

def validate(frozen,labels,observed):
    spec=frozen['spec']
    for o in observed:
        name=o['name']
        need(name in frozen['media'] and labels[name]['outfit']==spec['outfit'],'wrong outfit or reference '+name)
        need(o['part'] and o['view'] in spec['angles'] and o['finding'].strip(),'invalid fabric observation')
        if o.get('fabric_crop') is not None:
            region(o)
        if Path(name).suffix.lower() in garment.VIDEO:
            a,b=o['seconds']
            need(0<=a<b,'video time range')

def split_maps(spec,found):
    consumers={}
    for part in spec['parts']:
        name=part.get('maps',{}).get('diffuse')
        pid=part['id']
        row=found.get(pid,{})
        if name and row.get('selected'):
            consumers.setdefault(name.replace('\\','/').casefold(),{})[pid]=row['selected']
    return {name:items for name,items in consumers.items() if len(set(items.values()))>1}

def collect(job,frozen,data,*,preliminary=False,explore=False):
    spec=frozen['spec']
    if not enabled(spec):return {}
    observed=data.get('observations',[])
    labels=indexed(data['sources'],'name')
    validate(frozen,labels,observed)
    search,features,selection=library()
    catalog=features.load()
    stamp=digest([features.source_stamp(),sha(features.INDEX),sha(LIB/'index/motifs.json'),
                  *[sha(LIB/k) for k in ('selection.py','search.py','dye.py')],sha(Path(__file__))])
    result={}
    parts=indexed(spec['parts'],'id')
    for o in observed:
        if o['part'] in spec['review_items'] or o.get('fabric_query') or o.get('fabric_hypotheses'):
            parts.setdefault(o['part'],dict(id=o['part']))
    for part in parts.values():
        pid=part['id']
        obs=choose_observation(pid,observed)
        if explore and not obs:continue
        query=request(spec,part,obs,selection)
        if query is None:continue
        if not query or (not preliminary and not obs):
            result[pid]=dict(state='await_observation')
            continue
        box=region(obs)
        hypotheses=obs.get('fabric_hypotheses')
        if hypotheses and not obs.get('fabric_crop'):box=None
        evidence=dict(part=pid,query=query,name=obs.get('name'),view=obs.get('view'),crop=box,
                      seconds=obs.get('seconds'),mode='crop' if box else 'text',library=stamp,
                      media=frozen['media'].get(obs.get('name')),outfit=spec['outfit'])
        if hypotheses:
            evidence.update(hypotheses=hypotheses,analyst=obs['analyst'],selection=obs.get('fabric_pick'))
        key=digest(evidence)
        folder=job/'fabric-search'/key
        file=folder/'candidates.json'
        picture=folder/'compare.png'
        previous=load(file) if file.exists() else {}
        # Recompute the ranking and recheck library hashes, even on a cached sheet.
        sig=swatch=None
        if box:
            path=garment.reference_file(spec['source'],obs['name'],job)
            with Image.open(path) as im:
                x,y,w,h=obs['crop']
                need(0<=x<w<=im.width and 0<=y<h<=im.height,'invalid original crop')
                with im.crop(box) as patch:
                    # H02 boxes use encoded pixel coordinates, before EXIF rotation.
                    patch.info.pop('exif',None)
                    sig=features.signature(patch)
                    patch.thumbnail((710,320))
                    swatch=patch.copy()
        if hypotheses:
            import fabric_analysis
            packet=fabric_analysis.pool(search,selection,catalog,hypotheses,sig)
            pick=obs.get('fabric_pick')
            if pick:
                need(pick['pool']==digest(packet),'changed fabric pool, rerun survey')
                chosen=pick['asset']
                need(not chosen or any(x['id']==chosen for x in packet['results']),'unavailable fabric choice')
                packet['results'].sort(key=lambda x:x['id']!=chosen)
                packet['results']=packet['results'][:5]
                packet['notes'].append(pick['reason'])
        else:
            args=search.arguments(['--limit','5','--',query])
            packet=search.search(args,catalog,swatch=sig)
        pool_hash=digest(packet)
        if explore and spec.get('surface'):
            # Shuffle only the presentation. Keep the ranked pool fingerprint.
            packet['results'].sort(key=lambda row:digest([pid,row['id']]))
        packet['reference']=evidence
        ids=[r['id'] for r in packet['results']]
        fingerprint=digest(packet)
        sheet=None
        if ids:
            folder.mkdir(parents=True,exist_ok=True)
            if (previous.get('search')!=fingerprint or not picture.exists() or previous.get('preview')!=sha(picture)
                or (packet['intent']['color'] and not all((folder/('dye-%02d.png'%(i+1))).exists() for i in range(len(ids))))):
                old_path=sys.path.copy()
                sys.path.insert(0,str(LIB))
                try:
                    search.sheet(packet,picture,swatch=swatch)
                finally:
                    sys.path[:]=old_path
            elif packet['intent']['color']:
                packet['dye_srgb']=search.COLORS[packet['intent']['color']][1]
                for i,r in enumerate(packet['results'],1):
                    r['images']['dye']=str(folder/('dye-%02d.png'%i))
            sheet=str(picture)
        packet.update(search=fingerprint,preview=sha(picture) if sheet else None)
        save(file,packet)
        pinned={o['fabric_id'] for o in observed if o['part']==pid and o.get('fabric_id')}
        need(len(pinned)<=1 and pinned.issubset(ids),'fabric_id not in current shortlist: '+pid+' '+str(file))
        result[pid]=dict(state='candidates' if ids else 'no_match',mode=evidence['mode'],
                         query=query,ids=ids,selected=next(iter(pinned),None),
                         comparison=sheet,manifest=str(file),search=fingerprint,notes=packet['notes'])
        if hypotheses:
            result[pid].update(hypotheses=hypotheses,pool=pool_hash,recommended=(pick or {}).get('asset'))
            if pick:result[pid]['selected']=pick['asset']
            if pick and not pick['asset']:result[pid]['state']='no_match'
    if not explore:
        for name,items in split_maps(spec,result).items():
            for pid in items:result[pid]['split_required']=name
        save(job/('fabric-survey.json' if preliminary else 'fabric-search.json'),result)
    return result

def check(c,job,frozen,data):
    if (job/'fabric-analysis'/'decision.json').exists():
        for o in observations(job):
            if o.get('analyst'):
                need(o in data['observations'],'missing or stale subscription analysis: '+o['part'])
    found=collect(job,frozen,data)
    c.test('H02','fabric search',all(row['state']!='await_observation' for row in found.values()),
           {pid:row.get('search') for pid,row in found.items()},'incomplete')
    for pid,row in found.items():
        if row['state']=='no_match':
            reason=next((o.get('fabric_alternative') for o in data['observations']
                         if o['part']==pid and o.get('fabric_alternative')),None)
            c.test('H02','fabric alternative/'+pid,isinstance(reason,str) and bool(reason.strip()),row,'incomplete')
    return found

def selections(c,found,data,spec,changed,finished=()):
    actual=indexed(data.get('materials',[]),'id')
    replacing={p['id'] for p in spec['parts'] if spec['scope']=='new' or
               set(p.get('maps',{}).values()).intersection(changed)}
    c.test('H06','fabric selection coverage',all(not r.get('fabric_id') or pid in found
           for pid,r in actual.items()),fail='incomplete')
    for pid,row in found.items():
        choice=actual.get(pid,{}).get('fabric_id')
        if row.get('recommended') and not choice and pid not in replacing and pid not in finished:continue
        if row.get('split_required') and pid not in finished and (choice or pid in replacing):
            c.test('H06','fabric shared map/'+pid,False,row['split_required'],'incomplete')
        if row.get('selected') or choice:
            c.test('H06','fabric selection/'+pid,choice in row.get('ids',[]) and
                   (not row.get('selected') or choice==row['selected']),
                   dict(expected=row.get('selected'),actual=choice), 'incomplete')
