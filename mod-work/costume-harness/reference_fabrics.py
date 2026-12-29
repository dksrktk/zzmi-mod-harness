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
        for row in rows:
            zone=decision.get('manual_zones',{}).get(row['part'])
            if zone and not row.get('zone') and manual_choice(row):
                row['zone']=zone
        rows=rows+decision['observations']
    return rows

def manual_choice(row):
    return any(row.get(k) for k in ('fabric_query','fabric_id','fabric_alternative'))

def words(text):
    return re.sub(r'[_./-]+',' ',re.sub(r'([a-z])([A-Z])',r'\1 \2',text))

def request(spec,part,obs,selection):
    # Use the observed surface, not unrelated colours/materials in a full outfit prompt.
    explicit=obs.get('fabric_query') or next(iter(obs.get('fabric_hypotheses',[])),None) or part.get('fabric_query')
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

def material_key(row):
    pid=row['part']
    zone=row.get('zone')
    need(isinstance(pid,str) and pid and '::' not in pid and
         ('zone' not in row or isinstance(zone,str) and re.fullmatch('[a-z][a-z0-9_]{0,63}',zone)),
         'invalid material key')
    return pid+'::'+zone if zone else pid

def choose_observation(key,rows):
    # Multiple views of one material compete only with one another.
    def priority(o):
        return (bool(o.get('fabric_query') or o.get('fabric_id')),bool(o.get('fabric_hypotheses')),bool(o.get('fabric_crop')),
                Path(o['name']).suffix.lower() not in garment.VIDEO)
    return max((o for o in rows if material_key(o)==key),key=priority,default={})

def photo(job,spec,obs):
    import wear
    record=load(job/'wear.json') if (job/'wear.json').exists() else None
    return wear.shot_image(job,spec['source'],dict(reference=obs['name'],**({'frame':obs['frame']} if 'frame' in obs else {})),record)

def region(obs):
    if not obs:return None
    name=obs['name']
    if Path(name).suffix.lower() in garment.VIDEO and 'frame' not in obs:
        need('fabric_crop' not in obs,'video needs still image for a fabric crop')
        return None
    if 'sample' in obs and 'fabric_crop' not in obs:return None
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
        material_key(o)
        if o.get('fabric_crop') is not None:
            region(o)
        if Path(name).suffix.lower() in garment.VIDEO:
            a,b=o['seconds']
            need(0<=a<b,'video time range')

def split_maps(spec,found):
    consumers={}
    parts=indexed(spec['parts'],'id')
    for pid,row in found.items():
        part=parts.get(row.get('part',pid),{})
        name=part.get('maps',{}).get('diffuse')
        if name and row.get('selected'):
            consumers.setdefault(name.replace('\\','/').casefold(),{})[pid]=row['selected']
    return {name:items for name,items in consumers.items() if len(set(items.values()))>1}

def collect(job,frozen,data,*,preliminary=False,explore=False):
    spec=frozen['spec']
    if not enabled(spec):return {}
    observed=data.get('observations',[])
    labels=indexed(data['sources'],'name')
    validate(frozen,labels,observed)
    if spec.get('direction') and (job/'wear.json').exists():
        import wear
        record=load(job/'wear.json')
        observed=[o for o in observed if wear.eligible(record,o['part'],o.get('frame',o['name']))]
    search,features,selection=library()
    catalog=features.load()
    stamp=digest([features.source_stamp(),sha(features.INDEX),sha(LIB/'index/motifs.json'),
                  *[sha(LIB/k) for k in ('selection.py','search.py','dye.py')],sha(Path(__file__))])
    result={}
    parts=indexed(spec['parts'],'id')
    decision=job/'fabric-analysis'/'decision.json'
    if not explore and decision.is_file():
        for row in load(decision).get('skipped',[]):
            pid=row['part']
            if not parts.get(pid,{}).get('fabric_query') and not any(o['part']==pid for o in observed):
                parts.pop(pid,None)
    for o in observed:
        if o.get('zone') or o.get('fabric_query') or o.get('fabric_hypotheses') or o['part'] in spec['review_items']:
            parts.setdefault(o['part'],dict(id=o['part']))
    by_part={}
    for o in observed:
        if o.get('zone'):
            by_part.setdefault(o['part'],{})[material_key(o)]=None
    targets=[(part,key) for name,part in parts.items() for key in by_part.get(name,[name])]
    for part,pid in targets:
        obs=choose_observation(pid,observed)
        if explore and not obs:continue
        query=request(spec,part,obs,selection)
        if query is None:continue
        if not query or (not preliminary and not obs):
            result[pid]=dict(state='await_observation')
            continue
        hypotheses=obs.get('fabric_hypotheses')
        box=None if hypotheses and not obs.get('fabric_crop') else region(obs)
        evidence=dict(part=pid,query=query,name=obs.get('name'),view=obs.get('view'),crop=box,
                      seconds=obs.get('seconds'),mode='crop' if box else 'text',library=stamp,
                      media=frozen['media'].get(obs.get('name')),outfit=spec['outfit'])
        if obs.get('zone'):
            evidence.update(parent=part['id'],zone=obs['zone'],label=obs.get('label',obs['zone']))
        if hypotheses:
            evidence.update(sample=obs.get('sample'),finding=obs['finding'])
            evidence.update(hypotheses=hypotheses,analyst=obs['analyst'],selection=obs.get('fabric_pick'))
        key=digest(evidence)
        folder=job/'fabric-search'/key
        file=folder/'candidates.json'
        picture=folder/'compare.png'
        previous=load(file) if file.exists() else {}
        # Recompute the ranking and recheck library hashes, even on a cached sheet.
        sig=swatch=detail=None
        sample=box or obs.get('sample')
        if sample:
            path=photo(job,spec,obs)
            with Image.open(path) as im:
                x,y,w,h=obs['crop']
                need(0<=x<w<=im.width and 0<=y<h<=im.height,'invalid original crop')
                a,b,r,t=sample
                need(x<=a<r<=w and y<=b<t<=h,'invalid fabric sample')
                with im.crop(sample) as patch:
                    # H02 boxes use encoded pixel coordinates, before EXIF rotation.
                    patch.info.pop('exif',None)
                    if box:
                        sig=features.signature(patch)
                        patch.thumbnail((710,320))
                        swatch=patch.copy()
                    else:
                        folder.mkdir(parents=True,exist_ok=True)
                        detail=str(folder/'sample.png')
                        patch.convert('RGB').save(detail)
        if hypotheses:
            import fabric_analysis
            packet=fabric_analysis.pool(search,selection,catalog,hypotheses,sig)
            pool_hash=digest([pid,obs['name'],obs.get('sample'),packet]) if obs.get('zone') else digest(packet)
            pick=obs.get('fabric_pick')
            if pick:
                need(pick['pool']==pool_hash,'changed fabric pool, rerun survey')
                chosen=pick['asset']
                need(not chosen or any(x['id']==chosen for x in packet['results']),'unavailable fabric choice')
                packet['results'].sort(key=lambda x:x['id']!=chosen)
                packet['results']=packet['results'][:5]
                packet['notes'].append(pick['reason'])
        else:
            args=search.arguments(['--limit','5','--',query])
            packet=search.search(args,catalog,swatch=sig)
        if explore and (spec.get('surface') or obs.get('zone')):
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
        pinned={o['fabric_id'] for o in observed if material_key(o)==pid and o.get('fabric_id')}
        need(len(pinned)<=1 and pinned.issubset(ids),'fabric_id not in current shortlist: '+pid+' '+str(file))
        result[pid]=dict(state='candidates' if ids else 'no_match',mode=evidence['mode'],part=part['id'],
                         query=query,ids=ids,selected=next(iter(pinned),None),
                         comparison=sheet,manifest=str(file),search=fingerprint,notes=packet['notes'])
        if obs.get('zone'):
            result[pid].update(zone=obs['zone'],label=obs.get('label',obs['zone']))
        if hypotheses:
            result[pid].update(photo=obs['name'],sample=obs.get('sample',[]),detail=detail)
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
                         if material_key(o)==pid and o.get('fabric_alternative')),None)
            c.test('H02','fabric alternative/'+pid,isinstance(reason,str) and bool(reason.strip()),row,'incomplete')
    return found

def selections(c,found,data,spec,changed,finished=()):
    actual=indexed(data.get('materials',[]),'id')
    replacing={p['id'] for p in spec['parts'] if spec['scope']=='new' or
               set(p.get('maps',{}).values()).intersection(changed)}
    choices={}
    for pid,material in actual.items():
        if material.get('fabric_id'):choices[pid]=material['fabric_id']
        for zone,asset in material.get('fabric_ids',{}).items():
            choices[material_key(dict(part=pid,zone=zone))]=asset
    c.test('H06','fabric selection coverage',choices.keys()<=found.keys(),fail='incomplete')
    for pid,row in found.items():
        choice=choices.get(pid)
        changed_part=row.get('part',pid) in replacing
        if row.get('recommended') and not choice and not changed_part and pid not in finished:continue
        if row.get('split_required') and pid not in finished and (choice or changed_part):
            c.test('H06','fabric shared map/'+pid,False,row['split_required'],'incomplete')
        if row.get('selected') or choice:
            c.test('H06','fabric selection/'+pid,choice in row.get('ids',[]) and
                   (not row.get('selected') or choice==row['selected']),
                   dict(expected=row.get('selected'),actual=choice), 'incomplete')
