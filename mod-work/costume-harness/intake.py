"""Discover the reference set from media, without requiring an existing mod or hand-labelled shots."""
from pathlib import Path
import re
from common import indexed,load,need,save,sha,read
import direction as d
import garment
import video_evidence as video
import wear

GOAL='제공된 전체 자료에서 주된 의상을 찾고 제작 기준을 정한다. 구조·착장·원단·동작의 직접 관찰과 추정을 구분한다.'
SELECT="""입력 전체에서 사용자가 지정한 의상, 지정이 없으면 촬영의 주된 디자인을 정한다.
파일명·표지·빈도만으로 정하지 말고 실제 실루엣, 재단, 고정점, 장식, 시간축을 본다.
번호는 파일 ID다. photos의 #는 사진 판의 노란 번호, clips는 그 뒤에 이어지는 영상별 한 판과 시간순 분석이다.
기준 사진은 기본 착장의 연결과 실루엣이 잘 보이는 원본을 우선한다. 지시된 primary와 이미 정한 분류는 유지한다.
target 같은 의상, variant 실제 다른 디자인, unrelated 무관한 자료, uncertain 추가 확인 필요.
가림·탈착·움직임·다른 촬영 장소·좌우반전·안감 노출·소품 유무·부분 근접은 같은 의상일 수 있다.
옷이 일부만 보이는 장면도 증거로 보존한다. 같은 의상이 일부 포함된 영상도 target으로 분류한다.
각 번호를 순서대로 한 번씩 분류한다. primary는 target의 ID 하나. parts에는 실제로 구분되는 제작 단위를
서로 다른 짧은 영문 ID로 나열한다. 내부 착장, 분리 부품, 소품도 확인되면 포함한다. 소재별 영역은 같은 부품에 묶는다.
근거가 부족한 항목은 reason에 번호와 한계를 남긴다. 한국어로 쓴다."""
SUMMARY="""원본과 판독 결과에서 제작자에게 전달할 기준을 작성한다. 모든 부위 ID를 한 번씩 쓴다.
대표 사진은 보조 근거이며 전체 시간축과 다른 각도의 관찰을 버리지 않는다. 기본 착장, 탈착, 내부가 노출되는 조건과 가림 관계,
선택 소품, 버전 차이를 구분한다. 각 부위의 겉감·안감·장식처럼 표면 특성이 다른 영역은 materials에 각각 적는다.
구조·재단·고정점, 원단의 결·반사·투명도와 실제 동작에서 확인한 처짐·시차·회복을 구체적으로 적는다.
사진 파일명 또는 영상명과 시각을 evidence에 쓴다. 재질 추정과 관찰을 구분하고 미확인은 그대로 둔다.
작업자가 할 일은 구체적으로, 근거보다 강한 결론은 내리지 않는다."""

def inventory(job,source,rows):
    unique={}
    aliases={}
    for r in sorted(rows,key=lambda x:(not x.get('primary'),not bool(x.get('outfit')),x['name'])):
        name=r['name']
        path=garment.reference_file(source,name,job)
        if path.suffix.lower() not in garment.VIDEO:garment.image_size(path)
        key=sha(path)
        if key in unique:
            aliases[name]=unique[key]['name']
        else:
            unique[key]=r
    return list(unique.values()),aliases

def select(job,spec,rows,options):
    source=spec['source']
    unique,aliases=inventory(job,source,rows)
    candidates=[r for r in unique if not wear.baseline(r) and r.get('outfit') in ('',spec['outfit'])]
    need(candidates,'no eligible reference media')
    photos=[r for r in candidates if Path(r['name']).suffix.lower() not in garment.VIDEO]
    clips=[r for r in candidates if r not in photos]
    ids={f'm{i+1}':r for i,r in enumerate(photos+clips)}
    hints=wear.parts(spec)
    temporal=video.prepare(job,spec,clips,hints,options) if clips else {}
    pictures=video.boards(job,[garment.reference_file(source,r['name'],job) for r in photos],options[0])
    info=dict(goal=spec['goal'],target=spec['outfit'],parts=hints,photos={},clips={},assigned=[],primary=[])
    latest=job/'direction-feedback.txt'
    if latest.is_file():info['latest']=read(latest)
    notes=video.brief(dict(videos=temporal))
    for i,(key,r) in enumerate(ids.items(),1):
        n=r['name']
        if r.get('outfit'):info['assigned'].append(key)
        if r.get('primary'):info['primary'].append(key)
        if n not in temporal:
            info['photos'][key]=i
        else:
            path=garment.reference_file(source,n,job)
            folder=job/'wear-frames'/sha(path)
            frames=load(folder/'frames.json')
            indexes=sorted({round(i*(len(frames)-1)/7) for i in range(8)})
            pictures.extend(video.boards(job,[folder/frames[j]['name'] for j in indexes],options[0]))
            info['clips'][key]=dict(sheet=len(pictures),time=notes[n])
    need(len(info['primary'])<=1,'multiple explicit primary references')
    labels=dict(type='array',items=d.choice('target','variant','unrelated','uncertain'),minItems=len(ids),maxItems=len(ids))
    form=d.obj(design=d.TEXT,primary=d.choice(*ids),labels=labels,reason=d.TEXT,
               parts=dict(type='array',items=d.TEXT,minItems=1))
    info['order']=list(ids)
    def check(a):
        need(len(a['labels'])==len(ids) and a['primary'] in ids,'incomplete reference classification')
        need(a['labels'][list(ids).index(a['primary'])]=='target','wrong primary reference')
        need(not info['primary'] or a['primary'] in info['primary'],'primary reference changed')
        need(a['parts'] and len(set(a['parts']))==len(a['parts']) and all(
             re.fullmatch('[A-Za-z][A-Za-z0-9_]{0,47}',k) for k in a['parts']),'invalid discovered parts')
    answer=d.request(job,'wear-intake',SELECT,info,pictures,form,check,*options)
    decisions={r['name']:(key,label) for (key,r),label in zip(ids.items(),answer['labels'])}
    result=[]
    for row in rows:
        r=dict(row)
        name=r['name']
        original=aliases.get(name,name)
        if original in decisions:
            key,label=decisions[original]
            if not r['outfit']:r['outfit']=spec['outfit'] if label in ('target','uncertain') else label
            r['classification']=label
            r.setdefault('role','video' if Path(name).suffix.lower() in garment.VIDEO else 'photo')
            if key==answer['primary'] and name==original:r['primary']=True
        elif not r['outfit'] and wear.baseline(r):
            r.update(outfit=spec['outfit'],role='baseline viewer')
        if name in aliases:
            r['duplicate_of']=original
            if not r['outfit']:r['outfit']=next(x['outfit'] for x in unique if x['name']==original)
        need(r.get('outfit'),'unclassified source '+name)
        result.append(r)
    return result,dict(answer=answer,ids={k:r['name'] for k,r in ids.items()},aliases=aliases)

def classify(job,frozen,options):
    path=job/'sources.json'
    rows=load(path)
    need(indexed(rows,'name').keys()==frozen['media'].keys(),'different source inventory')
    if all(r['outfit'] for r in rows):return
    need(garment.catalog(frozen['spec']['source'])==frozen['media'],'changed reference set')
    result,proof=select(job,frozen['spec'],rows,options)
    need(rows==load(path) and not options[3]() and garment.catalog(frozen['spec']['source'])==frozen['media'],
         'sources changed during automatic classification')
    save(job/'intake.json',proof)
    save(path,result)

def report(job,answer,record,proof):
    from collections import Counter
    from html import escape
    rows=load(job/'sources.json')
    photos=sum(Path(r['name']).suffix.lower() not in garment.VIDEO for r in rows)
    anchor=next(r['name'] for r in rows if r.get('primary'))
    out=['''<!doctype html><html lang="ko"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>원본 의상 분석</title><style>
body{font:16px/1.7 system-ui;max-width:1000px;background:#19191f;color:#e8e5ee;margin:3rem auto;padding:0 5vw;word-break:keep-all}
h1,h2{line-height:1.3;letter-spacing:-.04em}h1{font-size:1.6rem}h2{font-size:1.25rem;color:#eac08b}
header,article,details{border-bottom:1px solid #4c4956;padding:1rem 0}
strong,a{color:#ddcaff}small{display:block;color:#c3bdcf;overflow-wrap:anywhere}
summary{cursor:pointer}p,ul{margin:.5rem 0}li{margin-top:.4rem}</style>''',
         f'<header>사진 {photos}장 · 영상 {len(rows)-photos}개 · 중복 {len(proof["aliases"])}개',
         '<h1>'+escape(answer['design'])+'</h1><strong>기준 원본　'+escape(anchor)+'</strong>',
         '<p>'+escape(proof['answer']['reason'])+'</p>']
    if record.get('videos'):out.append('<a href="video-report.html">영상 구간별 움직임과 원단 관찰 보기</a>')
    out.append('</header><article><h2>기본 착장과 차이</h2>')
    for key in ('layers','versions','uncertainties'):out.append('<p>'+escape(answer[key])+'</p>')
    out.append('</article>')
    for item in answer['parts']:
        out.append('<article><h2>'+escape(item['part'])+'</h2><p>'+escape(item['structure'])+'</p><ul>')
        for m in item['materials']:
            out.append('<li><strong>'+escape(m['zone'])+'</strong>　'+escape(m['appearance'])+'</li>')
        out.append('</ul><p>'+escape(item['motion'])+'</p><small>'+escape(item['evidence'])+'</small></article>')
    out.append('<details><summary>부위 목록 밖의 추가 관찰과 판독 근거</summary>')
    for i,batch in enumerate(record['batches'],1):
        out.append(f'<strong>묶음 {i}</strong><p>'+escape(batch['extra'])+'</p>')
        out.append('<small>'+escape(' · '.join(f'#{j} {n}' for j,n in enumerate(batch['images'],1)))+'</small>')
    out.append('</details>')
    labels={'target':'대상','variant':'다른 버전','unrelated':'무관','uncertain':'확인 필요'}
    counts=Counter(labels.get(r.get('classification'),'미지정') for r in rows)
    out.append('<details><summary>전체 매체 판정　'+escape(' · '.join(f'{k} {v}' for k,v in counts.items()))+'</summary>')
    for key,name in proof['ids'].items():
        row=next(r for r in rows if r['name']==name)
        role=record['images'].get(name,row).get('role','')
        out.append('<small>'+escape(key+'　'+labels.get(row.get('classification'),'미지정')+'　'+role+'　'+name)+'</small>')
    out.append('</details></html>')
    (job/'analysis.html').write_text('\n'.join(out),encoding='utf8')

def study(job,source,retry=False,goal=None,product_url=None):
    import run_limits
    source=source.resolve()
    need(source.exists() and not job.is_relative_to(source),'separate source and analysis folders required')
    seed=dict(source=str(source),goal=goal or GOAL,outfit='target',parts=[],review_items=[],scope='reference')
    if product_url:seed['product_url']=product_url
    manifest=dict(spec=seed,media=dict(sorted(garment.catalog(source).items())))
    need(manifest['media'],'no supported media in source')
    job.mkdir(exist_ok=True,parents=True)
    origin=job/'origin.json'
    if origin.exists():
        need(load(origin)==manifest,'source changed, use a new study folder')
    else:
        need(not any(job.iterdir()),'use a new study folder')
        save(origin,manifest)
        save(job/'sources.json',[dict(name=n,outfit='') for n in manifest['media']])
    options=True,retry,run_limits.deadline(job,None),run_limits.study_stop(job)
    if retry:run_limits.resume_study(job)
    classify(job,manifest,options)
    proof=load(job/'intake.json')
    parts=proof['answer']['parts']
    spec=dict(seed,parts=[dict(id=k) for k in parts],review_items=parts)
    frozen=dict(manifest,spec=spec)
    save(job/'inputs.json',frozen)
    record=wear.analyze(job,frozen,*options)
    need(record,'no reference interpretation')
    names=wear.photo_names(record)
    need(names,'no target version confirmed')
    images=[wear.image(job,spec['source'],n,record) for n in names]
    info=dict(goal=spec['goal'],design=proof['answer']['design'],parts=parts,photos=names,wear=wear.brief_data(record))
    if product_url:
        import design
        info['construction'],images=design.prepare(job,spec['goal'],images,options,product_url,dict(wear=info['wear']))
    form=d.obj(design=d.TEXT,layers=d.TEXT,versions=d.TEXT,uncertainties=d.TEXT,parts=d.rows(
        part=d.TEXT,structure=d.TEXT,materials=d.rows(zone=d.TEXT,appearance=d.TEXT),motion=d.TEXT,evidence=d.TEXT))
    def validate(a):
        need(set(indexed(a['parts'],'part'))==set(parts),'incomplete interpretation')
    answer=d.request(job,'wear-summary',SUMMARY,info,images,form,validate,*options)
    need(garment.catalog(source)==manifest['media'] and not options[3](),'study inputs changed')
    save(job/'analysis.json',answer)
    report(job,answer,record,proof)
    return dict(design=answer['design'],files=len(manifest['media']),duplicates=len(proof['aliases']),
                parts=parts,videos=len(record.get('videos',{})),reviewed=len(record['images']),usage=run_limits.read(job))
