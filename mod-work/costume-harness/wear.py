"""Evidence about a garment's construction and each photographed wearing state."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from common import digest, indexed, load, need, read, save, sha
import direction as d
import garment

STATES=('visible','occluded','revealed','removed','displaced','optional','unknown')
LAYERS=('inner','main','outer','trim','accessory','prop','unknown')
DEFAULTS=('worn','optional','absent','unknown')
VERSIONS=('main','other','unknown')
def vector(values):
    return dict(type='array',items=d.choice(*values))
PART=dict(part=d.TEXT,layer=d.choice(*LAYERS),default=d.choice(*DEFAULTS),states=vector(STATES),
          structure=d.TEXT,evidence=d.TEXT)
FORM=d.obj(versions=vector(VERSIONS),parts=d.rows(**PART),extra=d.TEXT)
FOCI=('재단·안팎·겹침과 고정 관계','포즈·가림·탈착·소품 및 연속 장면의 변화','배색·광택·무늬·좌우 반전과 실제 버전 차이')
READ="""모든 사진에 공통인 옷의 구조와 사진별 착용 상태를 구분한다. 사용자 지정이 최우선이다.
versions와 각 parts[].states는 반드시 이미지 순번대로 한 장당 값 하나씩 채운다. parts의 모든 ID를 한 번씩 쓴다.
versions는 첫 사진 또는 사용자가 정한 목표 착장과 같은 디자인이면 main, 명백히 다른 재단·문양이면 other,
근거 부족은 unknown. 탈착·자세·가림·거울 반전·조명 차이만으로 버전을 나누지 않는다.
visible 직접 보임, occluded 존재 근거가 있으나 가림, revealed 포즈나 겉옷 이동으로 드러난 안감·속옷 등
내부 구조, removed 확인 가능한 미착용·벗음, displaced 걷힘·젖힘 등 착용 중 이동, optional 선택 소품이 보임,
unknown 화면 밖 또는 판단 불가. 한 부위가 이동하고 안감도 보이면 각각의 사실을 evidence에 기록한다.
안 보인다는 사실만으로 removed 처리하지 않는다. 탈착된 사진에 맞춰 기본 의상을 삭제하지 않는다.
default는 부품의 기본 착용 여부다. 한 장뿐인 분명한 내부 구조도 보존한다. 구조·겹침·연결·가림 관계와
추가 내부 부품은 structure에, 사진 번호와 구체적 시각 근거는 evidence에 짧게 적는다. 목록에 없는 부품과
버전 차이는 extra에 근거 번호와 함께 적는다. 없으면 '없음'. 서로 다른 영상의 프레임을 연속 동작으로 보지 않는다.
"""
JUDGE="""서로 독립적인 관찰 기록과 원본을 대조해 차이가 있는 항목만 중재한다. 투표 수로 정하지 않는다.
최신 사용자 지시, 동일 영상의 연속 변화, 선명한 직접 관찰, 여러 각도의 일관성, 추론 순으로 본다.
다른 사진에서 보이지 않아도 한 장에서 직접 보이는 내부 구조는 보존한다. 특정 사진의 보조 소품이나
부분 탈착을 기본 착장으로 강제하지 않는다. 확인 불가하면 unknown. evidence에 근거 사진 번호와 이유를 쓴다.
"""

def baseline(row):
    return 'baseline' in row.get('role','').lower() or row['name'].lower().startswith('before-')

def source_rows(job,frozen):
    spec=frozen['spec']
    labels=indexed(load(job/'sources.json'),'name')
    need(labels.keys()==frozen['media'].keys() and garment.catalog(spec['source'])==frozen['media'],'changed source labels or media')
    rows=[r for r in labels.values() if r['outfit']==spec['outfit'] and not baseline(r) and not r.get('duplicate_of')]
    return sorted(rows,key=lambda r:not r.get('primary',False))

def parts(spec):
    return list(dict.fromkeys([p['id'] for p in spec['parts']]+list(spec['review_items'])))

def packet(job,frozen,rows):
    spec=frozen['spec']
    latest=job/'direction-feedback.txt'
    info=dict(parts=parts(spec),goal=spec['goal'],latest=read(latest) if latest.exists() else '',
              images=[dict(index=i,role=r.get('role','reference'),primary=bool(r.get('primary'))) for i,r in enumerate(rows,1)])
    if spec.get('blueprint'):
        plan=spec['blueprint']
        info['productionParts']=plan['owners']
        info['unitShapes']={u['id']:u['shape'] for u in plan['units'] if u['id'] in plan['owners']}
    images=[r['file'] if 'file' in r and r.get('_frame') else garment.reference_file(spec['source'],r['name'],job) for r in rows]
    return info,images

def validate(answer,keys,count):
    need(len(answer['versions'])==count,'version coverage')
    need(set(indexed(answer['parts'],'part'))==set(keys),'wear part coverage')
    need(all(len(p['states'])==count for p in answer['parts']),'wear image coverage')

def form(info):
    if 'layout' not in info:return FORM
    from copy import deepcopy
    fields=deepcopy(FORM)
    props=fields['properties']
    n=len(info['images'])
    for v in (props['versions'],props['parts']['items']['properties']['states']):
        v.update(minItems=n,maxItems=n)
    return fields

def independent(job,info,images,options):
    def observe(i):
        return d.request(job,'wear-'+str(i+1),READ+'이번 독립 관찰의 중점은 '+FOCI[i]+'이다.',
                         info,images,form(info),lambda a:validate(a,info['parts'],len(info['images'])),*options)
    if options[0]:
        with ThreadPoolExecutor(max_workers=3) as pool:
            answers=list(pool.map(observe,range(3)))
    else:answers=[observe(i) for i in range(3)]
    need(len({a['reviewer'] for a in answers})==3,'non-independent wear observers')
    return answers


def resolve(job,info,images,answers,options,sequence=None):
    tables=[indexed(a['parts'],'part') for a in answers]
    def disputed(key):
        obs=[t[key] for t in tables]
        return any(len({o[f] for o in obs})>1 for f in ('default','layer')) or any(
            len(set(states))>1 for states in zip(*(o['states'] for o in obs)))
    issues=[k for k in info['parts'] if disputed(k)]
    version_dispute=any(len(set(v))>1 for v in zip(*(a['versions'] for a in answers)))
    # Synthesize descriptions even when the state codes agree. A clear minority
    # observation of an inner layer must not be erased by repeated occluded views.
    packet=dict(info,conflicts=issues,versionConflict=version_dispute,
                readings=[{k:a[k] for k in ('parts','versions','extra')} for a in answers])
    if sequence:packet['timeEvidence']=sequence
    judge=d.request(job,'wear-resolve',READ+JUDGE,packet,images,form(info),
                    lambda a:validate(a,info['parts'],len(info['images'])),*options)
    need(judge['reviewer'] not in {a['reviewer'] for a in answers},'same wear adjudicator')
    def locked(values,v):
        return values[0] if len(set(values))==1 else v
    result={}
    for item in judge['parts']:
        k=item['part']
        row=dict(item)
        for f in ('default','layer'):
            row[f]=locked([t[k][f] for t in tables],item[f])
        row['states']=[locked([t[k]['states'][i] for t in tables],s) for i,s in enumerate(item['states'])]
        result[k]=row
    versions=[locked([a['versions'][i] for a in answers],v) for i,v in enumerate(judge['versions'])]
    return result,versions,dict(conflicts=issues,versionConflict=version_dispute,extra=judge['extra'],
                                readers=[a['reviewer'] for a in answers],judge=judge['reviewer'])

def frames(job,source,row,execute,analysis=None):
    import video_evidence as video
    options=(execute,False,None,lambda:False)
    name=row['name']
    path=garment.reference_file(source,name,job)
    folder,doc=video.timeline(job,path,options)
    if analysis:
        ids=analysis['landmarks']
    else:
        # Standalone inspection without a model uses the entire overview grid.
        ids=sorted({r['frame'] for r in doc['frames'] if r['coarse'] or r['transient']}|{len(doc['frames'])-1})
        if (folder/'frames.json').exists() and all('index' in r for r in load(folder/'frames.json')):
            ids=[r['index'] for r in load(folder/'frames.json')]
    for record in video.extract(path,folder,doc,ids,options):
        t=record['seconds']
        idx=record['index']
        yield dict(name=name+'@'+str(t),role=f'clip {digest(name)[:8]} frame {idx} at {t}s',
                   file=folder/record['name'],_frame=True,video=name,seconds=t,index=idx,
                   primary=bool(row.get('primary') and idx==ids[0]))

def media(job,frozen,options):
    import video_evidence as video
    spec=frozen['spec']
    rows=source_rows(job,frozen)
    videos=[r for r in rows if Path(r['name']).suffix.lower() in garment.VIDEO]
    hints=[] if spec.get('scope')=='reference' else parts(spec)
    analysis=video.prepare(job,spec,videos,hints,options) if videos else {}
    out=[]
    for row in rows:
        if row['name'] in analysis:
            out.extend(frames(job,spec['source'],row,options[0],analysis[row['name']]))
        else:
            out.append({k:row[k] for k in ('name','role','primary') if k in row})
    indexed(out,'name')
    return out,analysis

def batches(refs):
    anchor=refs[0]
    if len(refs)==1:
        yield refs
        return
    i=1
    while i<len(refs):
        clip=refs[i].get('video')
        j=i
        while j<len(refs) and refs[j].get('video')==clip and j-i<(31 if clip or len(refs)>16 else 7):
            j+=1
        yield [anchor,*refs[i:j]]
        i=j

def photo_roles(job,source,refs,options):
    """Catalog pages retain structural context but must not stand in for a clean photograph."""
    import video_evidence as video
    stills=[r['name'] for r in refs if not r.get('_frame')]
    roles={}
    if len(stills)<2:return roles
    for start in range(0,len(stills),64):
        names=stills[start:start+64]
        pictures=video.boards(job,[garment.reference_file(source,n,job) for n in names],options[0])
        form=d.obj(roles=dict(type='array',items=d.choice('photo','cover','collage','unclear'),
                              minItems=len(names),maxItems=len(names)))
        prompt="""자료별로 표지·편집본과 단일 원본을 구별한다. 노란 번호 하나가 한 자료다.
전체 비교판 자체는 분류하지 않는다. 각 번호 내부만 보고 순서대로 값 하나씩 쓴다. 빈 칸은 제외한다.
한 장의 사진은 작은 워터마크가 있어도 photo, 광고 문구와 제목 중심 표지는 cover,
여러 각도나 썸네일·목록을 한 장에 편집했으면 collage, 판독 불가는 unclear다."""
        def check(answer):
            need(len(answer['roles'])==len(names),'incomplete source layout coverage')
        answer=d.request(job,'wear-layout',prompt,dict(count=len(names)),pictures,form,check,*options)
        roles.update(zip(names,answer['roles']))
    return roles

def merge_batches(job,frozen,refs,result,readings,options):
    """Only a cross-batch disagreement supplies evidence for a second hearing."""
    anchor=result['images'][refs[0]['name']]
    conflicts={}
    def merge(key,field,values):
        values.discard('unknown')
        if len(values)>1:conflicts.setdefault(key,[]).append(field)
        return next(iter(values)) if len(values)==1 else 'unknown'
    for key,part in result['parts'].items():
        for field in ('layer','default'):
            part[field]=merge(key,field,{p[key][field] for p,_ in readings})
        anchor['states'][key]=merge(key,'state',{p[key]['states'][0] for p,_ in readings})
    anchor['version']=merge('','version',{v[0] for _,v in readings})
    if not conflicts:return
    selected=[refs[0]['name']]
    keys=[k for k in conflicts if k] or list(result['parts'])
    def relevance(n):
        return sum(observable(result['images'][n]['states'][k]) for k in keys)
    for batch in result['batches'][:7]:
        selected.append(max(batch['images'][1:],key=relevance))
    index=indexed(refs,'name')
    info,images=packet(job,frozen,[index[n] for n in selected])
    info.update(parts=keys,conflicts=conflicts,photos=selected,
                batches=[dict(images=b['images'],observations={k:p[k] for k in keys},versions=v)
                         for b,(p,v) in zip(result['batches'],readings)])
    instruction=READ+JUDGE+'묶음 사이 충돌만 재심한다. states와 versions는 이번 첨부 photos 순서대로 쓴다.'
    answer=d.request(job,'wear-reconcile',instruction,info,images,FORM,lambda a:validate(a,keys,len(images)),*options)
    need(all(answer['reviewer'] not in b['readers']+[b['judge']] for b in result['batches']),'reused adjudicator')
    for item in answer['parts']:
        k=item['part']
        for field in conflicts.get(k,[]):
            if field=='state':anchor['states'][k]=item['states'][0]
            else:result['parts'][k][field]=item[field]
    if '' in conflicts:anchor['version']=answer['versions'][0]
    result['reconciliation']=dict(images=selected,conflicts=conflicts,answer=answer)

def analyze(job,frozen,execute=False,retry=False,until=None,stopped=lambda:False):
    import video_evidence as video
    options=execute,retry,until,stopped
    before=d.inputs(job)
    refs,videos=media(job,frozen,options)
    if not refs:return None
    result=dict(images={},parts={},batches=[])
    if videos:result['videos']=videos
    def observe_batch(rows):
        info,images=packet(job,frozen,rows)
        sequence=None
        clip=rows[-1].get('video')
        if clip:
            times=[r['seconds'] for r in rows[1:] or rows if r.get('video')==clip]
            sequence=[obs for window in videos[clip]['windows'] for obs in window['observations']
                      if obs['seconds'][1]>=min(times) and obs['seconds'][0]<=max(times)]
            info['layout']=f"한 파일에 여러 컷이 있다. #1부터 #{len(rows)}까지 노란 번호가 이미지 순번이다. 빈 칸은 제외한다. 첫 컷은 기준이며 나머지만 시간순이다. 컷 전환 후보 원본 프레임 번호 {videos[clip]['summary']['cuts']} 사이를 연속 동작으로 간주하지 않는다."
        if not clip and len(rows)>8:
            info['layout']=f"사진 판의 노란 #1부터 #{len(rows)}까지가 사진 순번이다. 각 칸이 별도 원본이다. 빈 칸은 제외한다."
        pictures=video.boards(job,images,execute) if 'layout' in info else images
        answers=independent(job,info,pictures,options)
        return rows,images,(job,info,pictures,answers,options,sequence)
    def judgments():
        if not videos or not execute:
            for rows,images,args in map(observe_batch,batches(refs)):
                yield rows,images,resolve(*args)
            return
        with ThreadPoolExecutor(max_workers=1) as judge:
            pending=None
            for rows,images,args in map(observe_batch,batches(refs)):
                if pending:yield pending[0],pending[1],pending[2].result()
                pending=rows,images,judge.submit(resolve,*args)
            if pending:yield pending[0],pending[1],pending[2].result()
    readings=[]
    for rows,images,(parts_map,versions,notes) in judgments():
        readings.append((parts_map,versions))
        result['batches'].append(dict(notes,images=[r['name'] for r in rows]))
        for i,row in enumerate(rows):
            name=row['name']
            states={k:p['states'][i] for k,p in parts_map.items()}
            frame=dict(version=versions[i],states=states,sha=sha(images[i]),role=row.get('role','reference'))
            if row.get('_frame'):frame.update(video=row['video'],seconds=row['seconds'],index=row['index'])
            result['images'][name]=frame
        for k,p in parts_map.items():
            item=result['parts'].setdefault(k,dict(layer=p['layer'],default=p['default'],observations=[]))
            item['observations'].append(dict(batch=len(result['batches']),structure=p['structure'],evidence=p['evidence']))
    if len(readings)>1:merge_batches(job,frozen,refs,result,readings,options)
    if (job/'intake.json').exists():
        for name,role in photo_roles(job,frozen['spec']['source'],refs,options).items():
            result['images'][name]['role']=role
        for row in refs:
            if row.get('primary'):result['images'][row['name']]['primary']=True
    for k,item in result['parts'].items():
        states={name:[] for name in STATES}
        for n,r in result['images'].items():
            if r['version']=='main':states[r['states'][k]].append(n)
        item['evidenceByState']={state:names for state,names in states.items() if names}
        item['detachable']=True if states['removed'] and any(states[s] for s in STATES if observable(s)) else None
    need(before==d.inputs(job) and garment.catalog(frozen['spec']['source'])==frozen['media'],'changed wear inputs')
    if execute:
        video.report(job,frozen['spec']['source'],result)
        save(job/'wear.json',result)
    else:need(load(job/'wear.json')==result,'changed wear record')
    return result

def observable(state):
    return state in ('visible','revealed','displaced','optional')

def compare(record,shot,part):
    """A hidden reference cannot supply evidence. A different state needs a different capture."""
    if not record:return {}
    ref=record['images'].get(shot.get('frame',shot['reference']))
    if not ref:return {}  # baseline comparisons have no inferred wearing state
    state=ref['states'].get(part,'unknown')
    default=record['parts'].get(part,{}).get('default','unknown')
    actual=shot.get('wear',{}).get(part)
    if actual is None and state=='visible' and default=='worn':actual='visible'
    target='visible' if state=='optional' else state
    if ref['version']!='main':mode='different_version'
    elif not clean(ref) or state in ('unknown','occluded'):mode='unobservable'
    elif actual!=target:mode='recapture'
    elif state=='removed':mode='absence'
    elif state=='revealed':mode='interior'
    else:mode='compare'
    answer=dict(referenceState=state,captureState=actual,expectedState=target,mode=mode)
    if mode in ('different_version','recapture','unobservable'):
        answer['alternatives']=[n for n,r in record['images'].items() if r['version']=='main' and clean(r)
            and r['states'].get(part)==(actual or 'visible') and observable(r['states'].get(part))][:3]
    return answer

def clean(row):
    return row.get('role') not in ('cover','collage','unclear')

def photo_names(record,manual=(),count=8):
    # Cover a rare revealed layer before filling slots with common full views.
    names=[n for n,r in record['images'].items() if r['version']=='main']
    primary=[n for n in names if record['images'][n].get('primary')]
    names=[n for n in names if clean(record['images'][n]) or n in primary] or names
    selected=list(dict.fromkeys(n for n in [*primary,*manual] if n in names))[:count]
    def facts(name):
        return {(k,s) for k,s in record['images'][name]['states'].items() if observable(s)}
    seen=set().union(*(facts(n) for n in selected))
    while len(selected)<min(count,len(names)):
        best=max((n for n in names if n not in selected),
                 key=lambda n:sum(3 if s=='revealed' else 1 for _,s in facts(n)-seen))
        selected.append(best)
        seen.update(facts(best))
    return selected

def brief_data(record):
    import video_evidence as video
    return dict(parts=record['parts'],temporal=video.brief(record),versions={n:r['version'] for n,r in record['images'].items()},
                evidence=[dict(images=b['images'],extra=b['extra']) for b in record['batches']],
                states={n:r['states'] for n,r in record['images'].items() if r['version']=='main'})


def image(job,source,name,record):
    row=record['images'].get(name,{}) if record else {}
    if 'video' in row:
        clip=garment.reference_file(source,row['video'],job)
        folder=job/'wear-frames'/sha(clip)
        from common import child
        snapshots=load(folder/'frames.json')
        shot=next((x for x in snapshots if x['seconds']==row['seconds']),None)
        need(shot,'missing sampled frame')
        file=child(folder,shot['name'])
    else:
        file=garment.reference_file(source,name,job)
    need(not row or sha(file)==row['sha'],'changed wear reference')
    return file

def shot_image(job,source,shot,record):
    ref=shot['reference']
    name=shot.get('frame',ref)
    if 'frame' in shot:
        need(record and record['images'].get(name,{}).get('video')==ref,'wrong clip for frame')
    return image(job,source,name,record)

def eligible(record,part,name):
    if not record:return True
    row=record['images'].get(name)
    return bool(row and clean(row) and row['version']=='main' and observable(row['states'].get(part)))
