"""Offline agent entry point. Search first, never edit an outfit here."""
import argparse
import json
import sys
from pathlib import Path
from tempfile import mkdtemp
from features import ROOT, SURFACE, SLOTS, VIEWS, directory, load, verify, signature
from selection import parse, rank, COLORS, MOTIFS

def arguments(argv):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('query',nargs='?',default='')
    src=p.add_mutually_exclusive_group()
    src.add_argument('--similar',metavar='ID')
    src.add_argument('--image',type=Path,help='reference fabric detail, not an entire outfit')
    p.add_argument('--crop',type=int,nargs=4,metavar=('LEFT','TOP','RIGHT','BOTTOM'))
    p.add_argument('--ignore-color',action='store_true')
    p.add_argument('--source-only',action='store_true',help='require approximate source colour')
    p.add_argument('--target',choices=['sweater','veil','sleeve'])
    p.add_argument('--native-flow',action='store_true')
    p.add_argument('--measured-size',action='store_true')
    for name in ('roughness','coverage'):
        p.add_argument('--'+name,nargs=2,type=float,metavar=('LOW','HIGH'))
    p.add_argument('--limit',type=int,default=5)
    p.add_argument('--json',action='store_true')
    p.add_argument('--no-sheet',action='store_true')
    args=p.parse_args(argv)
    if not 1<=args.limit<=20:p.error('limit 1..20')
    if args.crop and not args.image:p.error('--crop requires --image')
    if not (args.image or args.similar or args.query.strip() or args.roughness or args.coverage or args.native_flow or args.measured_size):
        p.error('검색어, 수치 조건, --similar 또는 --image 필요')
    for bounds in (args.roughness,args.coverage):
        if bounds and not 0<=bounds[0]<=bounds[1]<=1:p.error('expected 0 <= LOW <= HIGH <= 1')
    return args

def reference(a):
    if not a.image:return None
    from PIL import Image,ImageOps
    with Image.open(a.image) as src:
        im=ImageOps.exif_transpose(src)
        if a.crop:
            x,y,r,b=a.crop
            if not (0<=x<r<=im.width and 0<=y<b<=im.height):raise ValueError('참조 이미지 범위 밖의 자르기')
            im=im.crop(a.crop)
        if min(im.size)<24:raise ValueError('24픽셀 이상 원단 영역 필요')
        return signature(im)

def describe(row,score,intent,target):
    folder=directory(row['key'])
    detail=row['props']
    warning=[]
    if not row['mm']:warning.append('실측 크기 없음. 기존 UV 유지')
    if row['alpha']:warning.append('알파 마스크 연결 필요')
    if score['redye']:warning.append('원색과 다름. 목표색 염색은 별도 확인')
    if 'profile-roughness' in row['estimates']:warning.append('원본 거칠기 없음')
    if '방향성' in intent['traits'] and target!='sleeve':warning.append('기본 4맵에 방향성 패스 없음')
    if target=='sleeve' and not row['alpha']:warning.append('말기용 광택 후보. 소매용 레이스 별도 지정')
    route='mask-required' if row['alpha'] else 'opaque-four-map'
    action=None
    if target in ('sweater','veil'):
        action=[str(SURFACE/'apply_fabric.py'),target,row['key'],'NEW_NAME']
    if target=='sleeve':
        route='hanbok-lace' if row['alpha'] else 'hanbok-gloss'
        action=[str(SURFACE/'apply_fabric.py'),target,row['key'] if row['alpha'] else 'LACE_ID',
                'NEW_NAME','--satin','OPAQUE_ID' if row['alpha'] else row['key']]
    reasons=score['reasons']
    reasons.append('거칠기 %.2f · 요철 %.2f · 결 세밀도 %.2f'%(detail['roughness'],detail['relief'],detail['detail']))
    if row['alpha']:reasons.append('피복률 %.1f%%'%(row['coverage']*100))
    if 'distance' in score:reasons.append('유사도 거리 %.4f · %s'%(score['distance'],score['matched_view']))
    return dict(id=row['key'],title=row['title'],**score,**detail,alpha=row['alpha'],coverage=row['coverage'],
                tile_mm=row['mm'],motifs=MOTIFS.get(row['key'],[]),rgb=[round(c*255) for c in row['visual']['texture'][:3]],
                estimates=row['estimates'],warnings=warning,route=route,apply_args_template=action,
                maps={k:str(folder/(k+'.dds')) for k in SLOTS},
                evidence={v:str(folder/(v+'.json')) for v in ('check','gpu','replay')},
                images={v:str(folder/(v+'.jpg')) for v in VIEWS})

def search(a,rows=None,*,swatch=None):
    if rows is None:rows=load()
    index={r['key'].casefold():r for r in rows}
    other=None
    if a.similar:
        other=index.get(a.similar.casefold())
        if not other or other.get('review')!=[]:raise ValueError('검증된 참조 ID가 필요함')
        verify(other)
    img=reference(a) if swatch is None else swatch
    q=a.query.strip().casefold()
    exact=[r['key'] for r in rows if q and q in (r['key'].casefold(),r['key'].split('/')[-1].casefold(),r['title'].casefold())]
    intent=parse('' if exact else q)
    lexical=bool(q and not exact and not any(intent.values()) and q not in ('원단','천','소재','재질','fabric','cloth'))
    use={'sweater':'스웨터','veil':'베일'}.get(a.target)
    if use and use not in intent['uses'] and not exact:intent['uses'].insert(0,use)
    if a.source_only and '염색' in intent['traits']:raise ValueError('원색 유지와 염색 조건이 겹침')
    ranked=[]
    rejected={}
    invalid={}
    for r in rows:
        k=r['key']
        if exact and k not in exact:continue
        if lexical:
            text=' '.join([k,r['title'],*r['tags'],*r['keywords']]).casefold()
            if not all(w in text for w in q.split()):continue
        if r.get('review')!=[]:
            rejected[k]=r.get('review',['sbsrender'])
            continue
        if other and other['key']==k:continue
        if a.measured_size and not r['mm']:continue
        if a.native_flow and 'slope-flow' in r['estimates']:continue
        if a.roughness and ('profile-roughness' in r['estimates'] or not a.roughness[0]<=r['props']['roughness']<=a.roughness[1]):continue
        if a.coverage and not a.coverage[0]<=r['coverage']<=a.coverage[1]:continue
        score=rank(r,intent,other,img,a.ignore_color,a.source_only)
        if not score:continue
        if a.target in ('sweater','veil') and r['alpha']:
            rejected[k]=['requires-mask']
            continue
        ranked.append((score,r))
    ranked.sort(key=lambda pair:(-pair[0]['rank_score'],pair[1]['key']))
    results=[]
    for score,r in ranked:
        try:verify(r)
        except (OSError,ValueError) as exc:
            invalid[r['key']]=[str(exc)]
            continue
        item=describe(r,score,intent,a.target)
        if a.target in ('veil','sweater') and a.source_only:
            item['apply_args_template'].append('--source-color')
        results.append(item)
        if len(results)==a.limit:break
    reasons=[]
    if not results:
        if exact:reasons.extend(str(rejected[k]) for k in exact if k in rejected)
        if invalid:reasons.append('변경되거나 누락된 파일이 있어 후보에서 제외함')
        if lexical:reasons.append('이름과 태그가 일치하는 자료 없음')
        if a.target in ('sweater','veil') and any('requires-mask' in reason for reason in rejected.values()):
            reasons.append('이 대상의 기본 연결은 불투명 원단 전용')
        if not reasons:reasons.append('조건을 모두 충족하는 검증 후보 없음')
    return dict(query=a.query,intent=intent,target=a.target,similar=a.similar,image=str(a.image) if a.image else None,
                options=dict(crop=a.crop,ignore_color=a.ignore_color,source_only=a.source_only,
                             coverage=a.coverage,roughness=a.roughness,native_flow=a.native_flow,measured_size=a.measured_size),
                interpretation='두께·신축·용도는 소재명 기반 추정. 세밀도는 텍스처 상대값. 염색 시험 외에는 원색이며 인게임 확인 전.',
                results=results,notes=reasons,blocked_count=len(rejected)+len(invalid),
                blocked={**invalid,**{k:v for k,v in rejected.items() if k in exact}})

def sheet(report,path,*,swatch=None):
    from PIL import Image,ImageDraw,ImageFont,ImageOps
    rows=report['results']
    title,body,small=[ImageFont.truetype('C:/Windows/Fonts/'+font+'.ttf',size)
                      for font,size in [('malgunbd',24),('malgunbd',18),('malgun',16)]]
    size=176
    fourth={'sweater':('sweater-Body','스웨터'), 'veil':('veil-Hair','베일'), 'sleeve':('sleeve-Body','소매')}
    color=report['intent']['color']
    alt=('side','오른쪽 조명')
    if color and not report['options']['source_only']:
        from dye import previews
        previews(rows,COLORS[color][1],path.parent)
        report['dye_srgb']=COLORS[color][1]
        alt=('dye',color+' 염색 시험')
    views=[('Diffuse','원단 확대'),('fold','왼쪽 조명'),alt,fourth.get(report['target'],('sphere','구면'))]
    offset=132 if swatch is not None else 0
    board=Image.new('RGB',(1080,108+offset+len(rows)*(size+10)+40),'#f2f0eb')
    pen=ImageDraw.Draw(board)
    def label(x,y,text,font,color='#203431',width=330):
        if pen.textlength(text,font=font)>width:
            while pen.textlength(text+'…',font=font)>width:text=text[:-1]
            text+='…'
        pen.text((x,y),text,font=font,fill=color)
    pen.rectangle((0,0,1080,64),fill='#193d39')
    label(20,13,report['query'] or report['similar'] or '참조 이미지와 비슷한 원단',title,'white',1020)
    if swatch is not None:
        ref=report['reference']
        label(20,80,'검색에 사용한 원본 영역',body)
        label(20,115,ref['name'],small)
        label(20,145,str(ref['crop']),small)
        sample=ImageOps.contain(swatch.convert('RGB'),(710,122))
        board.paste(sample,(354,70))
    label(20,74+offset,'후보 · 원단 ID',body)
    for j,(_,name) in enumerate(views):label(358+j*179,74+offset,name,body)
    for i,r in enumerate(rows):
        y=108+offset+i*(size+10)
        pen.rectangle((12,y,1069,y+size-1),fill='#ffffff')
        label(22,y+10,str(i+1)+'   '+r['title'],body)
        label(22,y+41,r['id'],small,'#516260')
        label(22,y+72,'거칠기 %.2f    피복률 %.1f%%'%(r['roughness'],100*r['coverage']),small)
        label(22,y+98,'요철 %.2f    세밀도 %.2f'%(r['relief'],r['detail']),small)
        label(22,y+133,' · '.join([('마스크 필요' if r['alpha'] else '불투명'),
               ('실측 크기' if r['tile_mm'] else '기존 UV')]+(['재염색'] if r['redye'] else [])),small,'#894223')
        for j,(v,_) in enumerate(views):
            with Image.open(r['maps'][v] if j==0 else r['images'][v]) as im:
                if j==0:
                    crop=im.crop((256,256,768,768)).convert('RGBA')
                    im=Image.alpha_composite(Image.new('RGBA',crop.size,'#66696c'),crop)
                board.paste(im.convert('RGB').resize((size,size),Image.Resampling.LANCZOS),(354+j*179,y))
    label(20,board.height-34,'염색 시험 외에는 원단 고유색 기준  ·  의상은 벨리나 셰이더를 사용한 오프라인 비교',small,'#4e5756',1040)
    board.save(path)

def main(argv):
    a=arguments(argv)
    out=search(a)
    if out['results'] and not a.no_sheet:
        root=ROOT/'comparisons'
        root.mkdir(exist_ok=True)
        run=Path(mkdtemp(prefix='set-',dir=root))
        out.update(comparison=str(run/'compare.png'),manifest=str(run/'candidates.json'))
        sheet(out,Path(out['comparison']))
        Path(out['manifest']).write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding='utf8')
    if a.json:print(json.dumps(out,ensure_ascii=False))
    else:
        for n,r in enumerate(out['results'],1):
            print(n,r['id'],' / '.join(r['reasons']))
            if r['warnings']:print(' ', ' · '.join(r['warnings']))
        print(out['interpretation'])
        for key in ('comparison','manifest'):
            if key in out:print(out[key])
        for reason in out['notes']:print(reason)
    return 0 if out['results'] else 1

if __name__=='__main__':
    try:sys.exit(main(sys.argv[1:]))
    except (ValueError,OSError,KeyError) as exc:
        print(exc,file=sys.stderr)
        sys.exit(2)
