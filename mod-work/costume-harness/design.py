"""Test competing garment constructions before fitting, then independently inspect the actual candidate."""
from pathlib import Path
from common import digest, indexed, load, need, save, sha
import direction as d
import figure

BODY_POLICY="""신규 제작·이식·종합 개선에서는 체형 재설계가 기본 작업 범위다. 얼굴·고유 인상·피부 특성·작화 스타일은 유지한다.
원본의 매력과 전신 균형을 살리도록 가슴·흉곽·허리·골반·엉덩이·허벅지의 비율, 위치, 깊이와 곡선을 적극적으로 설계한다.
가슴 확대 전 흉골과 명치의 중앙선을 고정하고 양쪽 부착선에서 확대량을 부드럽게 줄인다. H03에서 확대 전 독립 피부와 대조한다.
기준 바디는 변경 전 비교 자료다. 기준 파일이 있다는 이유, 캐릭터 이름, 작업자가 작성한 초안만으로 체형을 고정하지 않는다.
사용자가 직접 확정하거나 유지하도록 지정한 바디와 부위만 고정한다. 최신 지시가 우선이며 부분 수정은 요청 범위를 지킨다.
자세·렌즈·옷의 착시와 실제 체형 차이를 구분한다. 실제 비율 차이가 실루엣을 해치면 옷으로 덮지 말고 독립 바디부터
조형한 뒤 옷을 재피팅한다. 일괄 확대나 다른 캐릭터의 치수 복사를 피하고 인체 연결과 관절 동작을 검증한다.
"""

def constraints(info):
    return dict(latest=info.get('latest',''),preserve=info.get('refine',{}).get('preserve',''))


def native_body(root,spec):
    """Read unambiguous ZZMI Body draws independently of hair and accessory resource naming."""
    import panel,mesh_checks,re
    from common import child
    table=panel.sections(child(root,spec['ini']))
    out=[]
    for section,lines in table.items():
        if not re.fullmatch(r'textureoverride\w*body[a-z]',section):continue
        if not any(s.startswith('ib = ') for s in lines):continue
        need(not any(s.startswith(('if ','else','endif')) for s in lines),'conditional body, specify active draws')
        ib=mesh_checks.assignment(lines,'ib')
        vb=ib[:-3]+'position'
        need(ib.endswith('ib') and vb in table,'custom body position resource')
        file=mesh_checks.assignment(table[ib],'filename')
        fmt=mesh_checks.assignment(table[ib],'format').upper().removeprefix('DXGI_FORMAT_')
        ranges=[s.split('=',1)[1].strip() for s in lines if s.startswith('drawindexed = ')]
        if not ranges and 'drawindexed = auto' in table.get(section[:-1]+'ib',[]):ranges=['auto']
        need(ranges,'inactive body draw')
        for r in ranges:
            if r=='auto':
                count=child(root,file).stat().st_size//{'R16_UINT':2,'R32_UINT':4}[fmt]
                first=base=0
            else:count,first,base=map(int,r.split(','))
            out.append(dict(section=section,part='skin',ib=file,vb=mesh_checks.assignment(table[vb],'filename'),
                stride=int(mesh_checks.assignment(table[vb],'stride')),format=fmt,count=count,first=first,base=base))
    need(out,'no standard body ranges')
    return dict(root=str(root),scale_mm=spec.get('scale_mm',1000),draws=out)

def production(job,spec,info,images,options):
    context={k:info[k] for k in ('latest','refine','parts')}
    if "blueprint" in info:context["blueprint"]=info["blueprint"]
    if 'wear' in info:context['wear']=info['wear']
    plan,refs=prepare(job,spec['goal'],images,options,spec.get('product_url'),context)
    if "blueprint" in info:plan["blueprint"]=info["blueprint"]
    images[:]=refs
    info['construction']=plan
    plan_body(job,spec,info,images,options)

def body_reference(job,spec):
    import mesh_checks
    body_file=job/'body-reference.json'
    baseline=spec.get('body_reference') or (load(body_file) if body_file.exists() else None)
    if not baseline:
        try:
            baseline=native_body(Path(spec['baseline']),spec)
        except (ValueError,KeyError,OSError):
            try:baseline=mesh_checks.from_reference(spec['baseline'],spec)
            except (ValueError,KeyError,OSError):baseline=None
    return baseline

def plan_body(job,spec,info,images,options):
    plan=info['construction']
    baseline=body_reference(job,spec)
    if baseline:
        try:
            chart=silhouette(job,baseline,Path(baseline['root']),options[0])
        except ValueError:
            if spec.get('body_reference') or (job/'body-reference.json').exists():raise
        else:
            images.append(chart)
            info['baselineChart']=len(images)
            info['baselineSha']=sha(chart)
            form=d.obj(proportion=d.TEXT,thorax=d.TEXT,pelvis=d.TEXT,legs=d.TEXT,feet=d.TEXT,
                       preserve=d.TEXT,adjust=d.TEXT,verification=d.TEXT)
            info['bodyPlan']=d.request(job,'wear-body-plan',BODY+' 제작 전 기준 피부와 목표를 대조하고 피팅 전에 보존할 선과 조정할 부분을 지정한다. 기준 Body 드로우에 의상이나 신발이 섞였거나 발이 잘린 경우 해당 위치를 명시하고 그 범위를 신체 치수로 쓰지 않는다.',
                dict(plan=plan,chart=len(images),**constraints(info)),images,form,lambda a:None,*options)
    if 'bodyPlan' not in info:
        info['bodyPlan']={'missing':'기준 피부 단면 미확보. 독립 드로우를 body_reference로 지정해 체형 변경 전 재검토.'}
    if options[0]:save(job/'body-plan.json',info['bodyPlan'])

def integrate(opinion,decision,report):
    """An omitted comparison region cannot silence a separate whole-body or construction finding."""
    decision['bodyPreserve']={k:r for k,r in report['body'].items() if k!='reviewer' and r['status']=='preserve'}
    if not report['issues']:return
    for row in report['issues']:
        pair=dict(part='design/'+row['area'],view='design/'+row.get('source','construction'))
        uncertain=row['status'] in ('uncertain','recapture')
        opinion['checks'].append(dict(**pair,observation=row['evidence'],progress='unknown',
                                      verdict='uncertain' if uncertain else 'defect'))
        decision['tasks'].append(dict(**pair,change=row['change'],verify=row['verify'],
             alternative='구조 가설을 폐기하고 원본의 다른 각도와 고정 관계부터 다시 대조' if row['status']=='replan'
             else '같은 자세의 전신과 인접 부위를 포함한 근접 시점을 다시 대조',stage=row['status']))
    decision['action']='revise' if any(r['verdict']=='defect' for r in opinion['checks']) else 'recapture'
    decision['reason']='구조·체형 독립 검수에서 미해결 항목 발견. design-review.json 참조'


def study(job,url,goal,captures,mesh=None,retry=False):
    import run_limits
    from glob import glob
    job.mkdir(exist_ok=True,parents=True)
    need(not (job/'plan.json').exists() and not (job/'origin.json').exists(),'use a separate design study')
    options=True,retry,run_limits.deadline(job,None),run_limits.study_stop(job)
    if retry:run_limits.resume_study(job)
    index=figure.collect(job,url,options,True)
    photos=sorted(job/'catalog'/i['name'] for i in index['images'])
    plan,refs=prepare(job,goal,photos,options,url)
    if not captures:return plan
    paths=sorted({Path(p).resolve() for mask in captures for p in glob(mask,recursive=True)
                  if Path(p).suffix.lower() in ('.jpg','.jpeg','.webp','.png')})
    shots=retain_views(job,paths)
    layout=load(mesh) if mesh else None
    for name in ('design-review.json','views.json'):
        if (job/name).exists():
            prior=load(job/name)
            save(job/'design-reviews'/(digest(prior)+'.json'),prior)
    report=assess(job,plan,refs,shots,options,layout,Path(layout['root']) if layout else None)
    save(job/'views.json',{k:str(v) for k,v in shots.items()})
    return dict(views=len(shots),additional=plan['accepted'],issues=len(report['issues']),
                result=str(job/'design-review.json'),usage=run_limits.read(job))

def retain_views(job,paths):
    """Keep standalone study evidence independent of cleanup in the production job."""
    import shutil
    folder=job/'captures'
    folder.mkdir(exist_ok=True)
    shots={}
    for i,source in enumerate(paths,1):
        key=sha(source)
        target=folder/(key+source.suffix.lower())
        if not target.exists():shutil.copyfile(source,target)
        need(sha(target)==key,'study capture changed')
        shots[f'view{i}']=target
    return shots

def skin_draws(layout):
    import re
    return [r for r in layout['draws'] if r['part'].lower() in ('skin','body')
            and not re.search('hair|tail|face|brow|lash|outfit',r['section'],re.I)]

def skin_geometry(layout,root):
    import mesh_checks
    import numpy as np
    pos,faces=[],[]
    offset=0
    for draw in skin_draws(layout):
        _,v,f=mesh_checks.geometry(root,draw,layout['scale_mm'])
        pos.append(v[:,[0,2,1]]*[1,1,-1])
        faces.append(f+offset)
        offset+=len(v)
    need(pos,'no independent skin geometry for body inspection')
    return np.vstack(pos),np.vstack(faces)

def silhouette(job,layout,root,execute):
    """Orthographic skin sections from actual draw ranges, including disconnected feet."""
    import numpy as np
    from PIL import Image,ImageDraw
    from common import child
    from footwear import body_sections as lab
    draws=skin_draws(layout)
    need(draws,'no independent skin geometry for body inspection')
    key=digest(['auto-fit-v2',layout['scale_mm'],draws,[(sha(child(root,r['ib'])),sha(child(root,r['vb']))) for r in draws]])
    path=job/'contours'/(key+'.png')
    record=path.with_suffix('.json')
    if record.exists():
        a=load(record)
        need(sha(path)==a['sha'],'skin chart changed')
        return path
    need(execute,'generate skin contours first')
    v,faces=skin_geometry(layout,root)
    edges=lab.edge_sets(v,faces)
    bottom,top=v[:,1].min(),v[:,1].max()
    height=top-bottom
    need(height>0,'empty skin height')
    # Each row is a real cross section. Keep gaps and left/right limbs separate.
    im=Image.new('RGB',(2460,1240),'white')
    draw=ImageDraw.Draw(im)
    samples=[]
    panels=[]
    for label,left,right,axis,zoom in [('front',0,900,0,1),('side',900,1300,2,1),
            ('lower front',1300,2010,0,2.5),('lower side',2010,2460,2,2.5)]:
        coords=v[v[:,1]<=bottom+height/zoom,axis]
        scale=min(1160*zoom/height,(right-left-30)/max(1,np.ptp(coords)))
        x=(left+right-(coords.min()+coords.max())*scale)/2
        panels.append((0 if axis==0 else 1,x,scale,bottom+height/zoom))
        draw.text((left+12,5),label+'  %.2f px/mm'%scale,fill='black',font_size=22)
    for z in np.linspace(bottom+.01,top-.01,720):
        groups=lab.sections(edges,z)
        row=[]
        for q in groups:
            row.append(np.r_[q.min(0),q.max(0)].round(2).tolist())
            for axis,x,scale,upper in panels:
                if z>upper:continue
                y=1203-(z-bottom)*scale
                l,r=x+q[:,axis].min()*scale,x+q[:,axis].max()*scale
                width=int(height*scale/719)+1
                draw.line((l,y,r,y),fill='#bed4e6',width=width)
                for u in (l,r):
                    draw.line((u,y-width/2,u,y+width/2),fill='#162944',width=2)
        samples.append([round(float(z),2),row])
    path.parent.mkdir(exist_ok=True)
    im.save(path)
    save(record,dict(sha=sha(path),units='mm',columns='height, groups of [left, rear, right, front]',sections=samples))
    return path

BODY=BODY_POLICY+"""독립 인체 조형 검수자다. 원본과 후보를 먼저 전신으로, 다음에 인접 부위까지 이어서 본다.
해부학 기준과 게임의 데포르메를 함께 적용한다. 정면 폭, 측면 깊이·중심축, 사선에서 곡선의 흐름을 확인한다.
체형 목표와의 차이와 인체 자체의 결함을 구분한다. 실루엣 차이의 방향과 정도를 명확히 적는다.
보존 지시가 없는 부위에서 조형 수정이 필요하면 defect로 지정하고 변경 부위와 방향, 인접부의 연결과 재피팅 방법을 적는다.
확정된 체형은 그대로 두고 착장만 조정한다. 확정본과 달라졌다면 원래 형태로 복구하도록 지시한다.
흉곽과 가슴의 볼륨·위치·돌출·하부 곡선과 의복 지지, 복부·골반과 허벅지, 무릎에서 종아리·복사뼈·아킬레스건·
뒤꿈치·발등·아치·발볼·발끝으로 흐르는 선을 검사한다. 피부 경계, 잘림·납작해짐·중복 굴곡·단차도 확인한다.
chart가 있으면 피부 드로우 단면을 정면과 측면, 하단 확대에서 본다. 우측이 앞인 측면도다. 투영 중첩과
숨김용 절단을 구별하고 차트만으로 피부색이나 보이지 않는 내부를 판정하지 않는다.
기준 바디가 없거나 의복·원근·포즈 때문에 구분이 안 되면 필요한 시점과 한계를 명시한다.
피부색을 제외한 윤곽만으로도 별도 판정한다. 관절 위아래의 좁아지는 속도, 중심선, 갑자기 꺾이거나
일자로 길게 이어지다 다시 넓어지는 곳, 뼈와 근육의 중복된 봉우리가 있는지 좌우·측후면을 연결해 확인한다.
실제 결함은 defect, 필수 근거 누락은 uncertain, 사용자가 고정한 부위의 의도적 차이는 preserve, 일치 또는 조정 불필요는 match.
lock 필드가 있으면 preserve일 때만 goal·latest·preserve에서 해당 부위의 확정 또는 유지 지시 원문을 그대로 인용하고 그 외에는 none.
근거에 이미지 번호, 고칠 범위와 재검증 방법을 제시한다. 모든 출력은 한국어."""
VERDICT=d.choice('match','preserve','defect','uncertain')
FINDING=d.obj(status=VERDICT,evidence=d.TEXT,change=d.TEXT,verify=d.TEXT)
ANATOMY=d.obj(**{k:d.obj(**FINDING['properties'],lock=d.TEXT)
                 for k in ('proportion','thorax','pelvis','legs','feet','junctions')})
RECHECK=BODY_POLICY+"""완성 착장을 원본과 각도별로 대조해 최초 해석을 다시 검증한다. 작업자의 설명 없이 판단한다.
원본 1~originals를 우선하고 보충 자료 중 accepted 번호만 근거로 쓴다.
의상 요청에서 전시 받침대·거치물·배경·손에 든 별도 장비는 명시적으로 요청되지 않으면
추가를 지시하거나 누락 결함으로 잡지 않는다. 일체형과 분리형이 모두 가능하면 의상만 비교한다.
partCharts는 후보 부위별 중립 메시의 정면·측면·윗면 정투영이다. 각 행 내부는 동일 배율이며 점 사이 공백은 구멍이 아니다.
단단한 부품은 표면 장식이나 색과 별도로 중심선·외곽·두께·굴곡·모서리와 안쪽 받침을 비교한다.
신체 밀착으로 판재가 휘거나 평평해졌는지 측면과 윗면에서 확인하고, 곡률 방향과 고정 위치를 구분한다.
형상 변형이 있으면 원인 단정 없이 원래의 면을 복원하고 부착 간격을 어디서 조정할지 쓴다.
구조 가설을 맹신하지 말고 후보에서 고정 위치, 재단, 재질 강성, 자세에 따른 변위를 구별한다.
가설이 틀리면 replan, 가설은 맞는데 제작이 다르면 revise, 필수 근거 부족은 recapture, 검증된 일치는 match.
원본에서 반증하는 각도와 후보 번호를 명시하고 보존할 부분, 수정 방법과 다시 찍을 자세를 적는다.
보이지 않는 곳은 검증했다고 쓰지 않는다. area는 conclusions의 표기를 그대로 쓴다."""
REVIEW=d.obj(checks=d.rows(area=d.TEXT,status=d.choice('match','replan','revise','recapture'),
             evidence=d.TEXT,change=d.TEXT,verify=d.TEXT),other=FINDING)

def part_charts(job,layout,root,execute):
    """Plot all costume groups, regardless of material naming, in their local rest pose."""
    import mesh_checks
    import numpy as np
    from PIL import Image,ImageDraw
    from common import child
    groups={}
    for row in layout['draws']:
        if row['part'].lower() not in ('body','skin','hair','face','tail'):
            groups.setdefault(row['part'],[]).append(row)
    sheets=[]
    for start in range(0,len(groups),4):
        batch=list(groups.items())[start:start+4]
        key=digest(['parts-v1',layout['scale_mm'],batch,[(sha(child(root,r['ib'])),sha(child(root,r['vb'])))
                      for _,rows in batch for r in rows]])
        path=job/'contours'/(key+'.png')
        sheets.append(path)
        if path.exists():
            need(sha(path)==load(path.with_suffix('.json'))['sha'],'changed part chart')
            continue
        need(execute,'generate part charts first')
        board=Image.new('RGB',(1500,525*len(batch)),'white')
        draw=ImageDraw.Draw(board)
        for i,(name,rows) in enumerate(batch):
            p=np.vstack([mesh_checks.geometry(root,r,layout['scale_mm'])[1] for r in rows])
            p-=.5*(p.max(0)+p.min(0))
            p*=470/max(1,np.ptp(p,axis=0).max())
            for col,(label,x,y) in enumerate([('front',p[:,0],-p[:,2]),('side',-p[:,1],-p[:,2]),('top',p[:,0],-p[:,1])]):
                draw.text((500*col+15,i*525+4),name+' / '+label,fill='black',font_size=20)
                xy=np.column_stack((x+250+500*col,y+275+i*525)).astype(int)
                draw.point(xy.reshape(-1).tolist(),fill='#102d4e')
        path.parent.mkdir(exist_ok=True)
        board.save(path)
        save(path.with_suffix('.json'),dict(sha=sha(path)))
    return sheets

def anatomy(job,inputs,photos,options):
    plan=inputs['plan']
    def check(a):
        for k in ANATOMY['properties']:
            if a[k]['status']=='preserve':
                quote=a[k]['lock'].strip()
                need(quote.lower()!='none' and any(quote in plan.get(key,'') for key in ('goal','latest','preserve')),
                     'missing user body constraint: '+k)
    return d.request(job,'wear-anatomy',BODY,inputs,photos,ANATOMY,check,*options)

def assess(job,plan,refs,shots,options,layout=None,root=None,baseline=None):
    need(shots,'candidate views required')
    photos=list(refs)
    inputs=dict(plan=plan,views={})
    for k,p in shots.items():
        photos.append(p)
        inputs['views'][k]=len(photos)
    if layout and any(r['part'].lower() in ('skin','body') for r in layout['draws']):
        photos.append(silhouette(job,layout,root,options[0]))
        inputs['chart']=len(photos)
    if baseline:
        photos.append(silhouette(job,baseline,Path(baseline['root']),options[0]))
        inputs['baselineChart']=len(photos)
    def coverage(a):
        need(indexed(a['checks'],'area').keys()==indexed(plan['design']['conclusions'],'area').keys(),
             'partial construction recheck')
    body=anatomy(job,inputs,photos,options)
    if layout:
        inputs['partCharts']=[]
        for path in part_charts(job,layout,root,options[0]):
            photos.append(path)
            inputs['partCharts'].append(len(photos))
    check=d.request(job,'wear-recheck',RECHECK,inputs,photos,REVIEW,coverage,*options)
    result=dict(body=body,structure=check,inputs=inputs,hashes=[sha(p) for p in photos])
    result['issues']=issues(result)
    if options[0]:
        save(job/'design-reviews'/(digest(result)+'.json'),result)
        save(job/'design-review.json',result)
    return result

def issues(result):
    shape=result['structure']
    rows={**{k:v for k,v in result['body'].items() if k!='reviewer'},'other':shape['other']}
    all_rows=[dict(v,area=k,source='anatomy' if k!='other' else 'other') for k,v in rows.items()]+shape['checks']
    findings=[r for r in all_rows if r['status'] not in ('match','preserve')]
    if 'missing' in result['inputs']['plan'].get('bodyPlan',{}):
        findings.append(dict(area='body_reference',source='anatomy',status='recapture',
            evidence='체형 보존 기준 미확인',change='기준 피부 드로우를 지정하고 독립 바디를 재검사',
            verify='기준 바디와 후보의 동일 각도·배율 단면 비교'))
    if 'bodyPlan' in result['inputs']['plan'] and 'chart' not in result['inputs']:
        findings.append(dict(area='candidate_skin',source='anatomy',status='recapture',
            evidence='후보 피부 단면 미확인',change='실제 후보 피부 드로우를 skin으로 연결하고 재측정',
            verify='동일 자세의 전신 및 관절 연결 단면 확인'))
    return findings

BUILD=BODY_POLICY+"""의상 패턴 설계자다. 원본 전 각도와 보충 이미지 자체를 대조한다. 웹 설명은 가설이다.
다른 스킨·광고·배경·연출은 제외하고 일치하는 원화·설정화로 가린 곳을 복원한다. 사용자가 준 원본과 지시 우선.
핵심 실루엣과 정체성을 만드는 구조, 뒤·옆에서 감춰진 연결, 단단한 장식과 지지대, 시점별 자세로
이동하거나 접히는 천, 겹침·여밈을 추적한다. 중립 자세에서 양면이 어떻게 이어지는가?
중요 쟁점마다 서로 다른 재단 또는 부착 가설 두 개, 이미지 번호별 관찰과 각 가설을 반증할 관찰을 제시한다.
추정과 직접 확인을 분리한다. 체형도 의상과 별도로 목표의 전후좌우 비율, 볼륨과 곡선을 기록한다.
몸·재단·자세 중 어디서 조정할지 근거를 들어 판단한다."""
CHALLENGE=BODY_POLICY+"""독립 패턴 검수자다. 이미지에 근거해 초안을 반박하고 앞·옆·뒤, 다른 포즈에서 모두 성립하는지 확인한다.
원본이 우선이다. 추가 자료는 실제 이미지에서 동일 디자인인지 확인한 뒤에만 사용한다. 모든 보충 번호를 판정한다.
쟁점별 결론, 가설을 기각한 시각 근거와 재검증 자세·카메라·합격 조건을 쓴다. 둘 다 틀렸으면 대안을 제시한다.
다른 자세의 이동을 재단선으로 만들지 않는다. 관찰 부족은 unknown으로 두고 필요한 근거를 쓴다.
초안이 누락한 고정점과 몸·옷의 착시도 찾아라. 체형 목표에는 바꿀 수 있는 영역과 보존 영역을 구분한다."""
PROPOSAL=d.obj(shape=d.TEXT,questions=d.rows(area=d.TEXT,seen=d.TEXT,first=d.TEXT,second=d.TEXT,falsify=d.TEXT))
RULING=d.obj(resources=d.rows(image=d.TEXT,match=d.choice('yes','no','unknown'),why=d.TEXT),
    conclusions=d.rows(area=d.TEXT,certainty=d.choice('observed','inferred','unknown'),construction=d.TEXT,
                       rebuttal=d.TEXT,verify=d.TEXT),omissions=d.TEXT,body_target=d.TEXT)

def prepare(job,goal,photos,options,url=None,context=None):
    pictures=list(photos)
    need(pictures,'original reference required')
    inputs=dict(goal=goal,original=list(range(1,len(pictures)+1)),context=context or {},additional={})
    if url:
        index=figure.collect(job,url,options)
        inputs['product']=index['identity']
        for item in index['images']:
            pictures.append(job/'supplement'/item['name'])
            inputs['additional'][str(len(pictures))]=item['kind']
    def questions(a):
        need(indexed(a['questions'],'area'),'missing structural hypotheses')
        need(all(x['first']!=x['second'] for x in a['questions']),'duplicate hypothesis')
    draft=d.request(job,'wear-construction',BUILD,inputs,pictures,PROPOSAL,questions,*options)
    def verdict(a):
        need(indexed(a['resources'],'image').keys()==inputs['additional'].keys(),'unexamined research')
        need(indexed(a['conclusions'],'area').keys()==indexed(draft['questions'],'area').keys(),'missing rebuttal')
    ruling=d.request(job,'wear-challenge',CHALLENGE+' area는 초안 표기를 그대로 복사한다. image는 추가 번호 숫자만 쓴다.',
        dict(inputs,draft=draft),pictures,RULING,verdict,*options)
    accepted=[int(i) for i,r in indexed(ruling['resources'],'image').items() if r['match']=='yes']
    plan=dict(originals=len(photos),accepted=accepted,design=ruling,goal=goal,**constraints(context or {}))
    if options[0]:
        save(job/'construction.json',dict(plan,proposal=draft,hashes=[sha(p) for p in pictures]))
    return plan,pictures
