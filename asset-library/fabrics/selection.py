"""Material names are constraints. Clothing uses and feel are ranking hints."""
import math
import json
import re
from features import ROOT

MOTIFS=json.loads((ROOT/'index/motifs.json').read_bytes())

# English descriptors come from names and catalogue tags, not the map filenames.
MATERIALS={
 '니트':('니트|편물|knit(?:ted)?', 'knit knitted jersey'),
 '가죽':('가죽|레더|leather','leather'),
 '벨벳':('벨벳|벨루어|velvet|velour','velvet velour'),
 '레이스':('레이스|lace','lace'),
 '망사':('망사|메쉬|메시원단|mesh|fishnet','mesh fishnet netting'),
 '새틴':('새틴|사틴|공단|satin','satin'),
 '실크':('실크|비단|견직물|silk','silk silky satin'),
 '울':('양모|모직|(?<![가-힣])울(?:원단|코트|혼방)?(?![가-힣])|wool','wool woolen woolly'),
 '면':('면직물|면원단|면 소재|면티|코튼|(?<![가-힣])면(?![가-힣])|cotton','cotton'),
 '플리스':('플리스|후리스|fleece','fleece'),
 '저지':('저지|져지|jersey','jersey'),
 '데님':('데님|청바지|청원단|denim|jeans','denim denmin jeans'),
 '리넨':('리넨|린넨|마직|linen','linen'),
 '스웨이드':('스웨이드|suede','suede microsuede alcantara'),
 '체크':('체크|타탄|check(?:ered)?|tartan','checker check plaid checkered tartan gingham'),
 '줄무늬':('스트라이프|줄무늬|stripe[sd]?','stripe stripes striped'),
 '자수':('자수|embroidery','embroidered embroidery'),
 '자카드':('자카드|자가드|jacquard','jacquard'),
 '꽃무늬':('꽃무늬|꽃\\s*무늬|꽃패턴|꽃레이스|플로럴|플라워|floral','floral flower'),
 '장미':('장미|rose','rose'),
 '하트':('하트|heart','heart'),
 '마름모':('마름모|다이아|아가일|diamond|argyle','diamond argyle'),
 '호피':('호피|레오파드|표범|leopard','leopard'),
 '격자':('격자|격자무늬|grid','grid check'),
 '벌집':('벌집|육각|honeycomb','honeycomb'),
 '물결':('물결|파도|wave','wave'),
 '부채꼴':('부채꼴|스캘럽|scallop','scallop'),
 '지그재그':('지그재그|셰브론|chevron','chevron'),
 '땡땡이':('땡땡이|물방울|도트|dots?','dots'),
 '위장무늬':('위장무늬|카모|밀리터리|camo','camo camouflage'),
 '해골':('해골|스컬|skull','skull'),
 '다마스크':('다마스크|damask','damask'),
 '골지':('골지|코듀로이|ribbed|corduroy','ribbed corduroy'),
 '헤링본':('헤링본|herringbone','herringbone'),
 '크레이프':('크레이프|크레프|crepe','crepe'),
 '조젯':('조젯|조제트|georgette','georgette'),
 '포플린':('포플린|poplin','poplin'),
 '나일론':('나일론|nylon','nylon'),
 '폴리에스터':('폴리에스[테터]르?|polyester','polyester'),
 '비닐':('비닐|에나멜|vinyl','vinyl plastisol'),
 '라텍스':('라텍스|latex','latex'),
 '시폰':('시폰|쉬폰|chiffon','chiffon'),
 '퀼팅':('퀼팅|누빔|quilt(?:ed)?','quilt quilted padded'),
 '리본':('리본|ribbon','ribbon satin silk'),
 '카펫':('카펫|카페트|carpet','carpet rug'),
 '털':('인조털|퍼원단|모피|fur','fur teddy shaggy'),
 '스팽글':('스팽글|반짝이|글리터|sequin|glitter','sequin glitter'),
}
# Route intent to a family of suitable fabrics, not to a fixed asset ID.
USES={
 '수녀복':('수녀|성직자|nun|habit','poplin terlenka wool herringbone crepe polyester georgette'),
 '정장':('정장|제복|교복|재킷|자켓|블레이저|suit|uniform','herringbone wool poplin terlenka twill polyester'),
 '스웨터':('스웨터|가디건|카디건|sweater|cardigan','knit knitted jersey wool fleece'),
 '드레스':('드레스|원피스|이브닝|dress|gown','satin silk velvet georgette jacquard crepe terlenka'),
 '한복':('한복|저고리|한복치마|hanbok','satin silk jacquard georgette crepe'),
 '셔츠':('셔츠|블라우스|와이셔츠|blouse|shirt','poplin cotton linen polyester'),
 '코트':('코트|외투|망토|coat|cloak','wool velvet caban fleece herringbone'),
 '운동복':('운동복|레깅스|바디슈트|수영복|sportswear|leggings','stretch nylon jersey polyester scuba'),
 '베일':('베일|면사포|시스루|시슬루|veil','lace georgette mesh gauzy sheer'),
 '신발':('구두|부츠|신발|펌프스|힐|로퍼|shoes?|boots?','leather vinyl suede'),
 '장갑':('장갑|gloves?','leather stretch jersey lace'),
 '벨트':('벨트|가방|가죽끈|belt|bag','leather suede'),
 '속옷':('속옷|란제리|lingerie','lace silk satin mesh jersey'),
 '몸판':('몸판|몸통|상의|보디스|bodice|torso','poplin wool jersey terlenka stretch cotton knit polyester'),
 '소매':('소매|sleeves?','lace poplin jersey silk georgette knit'),
 '칼라':('칼라|옷깃|카라|커프스|collar|cuffs?','poplin cotton terlenka polyester linen'),
 '치마':('치마|스커트|skirt','silk satin twill wool terlenka polyester jacquard'),
 '스타킹':('스타킹|양말|stockings?|socks?','nylon mesh knit jersey'),
 '장식':('장식|테두리|트리밍|프릴|러플|trim','lace ribbon embroidered jacquard satin'),
}
TRAITS={
 '무광':r'무광|매트|광택[이가]?\s*(?:없|적|낮)|반사[가]?\s*적|matte|low gloss',
 '유광':r'유광|고광택|광택[이가]?\s*(?:있|높|강)|반짝이는|윤기|glossy|shiny',
 '은은한 광택':r'은은|반광|부드러운 반사|부드러운 광택|semi.gloss',
 '매끈':r'매끈|매끄|부드러운 표면|smooth',
 '거친':r'거칠|거친|까슬|rough',
 '촘촘':r'촘촘|고밀도|미세|고운|세밀|fine|dense',
 '성긴':r'성긴|굵은|헐거운|coarse',
 '무지':r'무지|민무늬|단색|무늬\s*없|plain|solid color',
 '두꺼운':r'두꺼|두툼|도톰|두껍|두께감|thick|heavy',
 '얇은':r'얇|가벼운|하늘하늘|thin|lightweight',
 '신축':r'신축|늘어나|잘 늘어|스판|탄력|쫀쫀|elastic|stretch(?:y)?',
 '비신축':r'비신축|신축성?\s*없|안 늘어|non.stretch',
 '고급':r'고급|우아|격식|luxury|elegant',
 '방향성':r'방향성|이방성|비등방|anisotropic',
 '불투명':r'불투명|안\s*비치|비침\s*없|opaque',
 '투명':r'(?<!불)투명|시스루|시슬루|(?<!안 )(?<!안)비치는|구멍|sheer|transparent|cutout',
 '염색':r'염색|물들|원래색 유지|dye',
}
COLORS={
 '검정':('검은|검정|검게|검다|블랙|먹빛|흑색|black',(.1,.1,.11)),
 '흰색':('흰|하얀|하양|백색|화이트|white',(.91,.91,.9)),
 '회색':('회색|그레이|그레이[색]?|gr[ae]y',(.48,.48,.48)),
 '빨강':('빨간|빨강|붉은|적색|레드|red',(.68,.1,.12)),
 '보라':('보라|바이올렛|자주색|purple|violet',(.42,.18,.53)),
 '남색':('남색|네이비|감색|navy',(.1,.15,.28)),
 '파랑':('파랑|파란|청색|블루|blue',(.18,.36,.65)),
 '갈색':('갈색|브라운|brown',(.36,.21,.12)),
 '베이지':('베이지|아이보리|beige|ivory',(.8,.72,.6)),
 '분홍':('분홍|핑크|pink',(.88,.53,.68)),
 '녹색':('초록|녹색|그린|green',(.15,.43,.24)),
 '금색':('금색|황금|골드|gold',(.8,.61,.28)),
}

def match(pattern,text):
    # English terms use word boundaries. Korean terms may have attached particles.
    return bool(re.search(r'(?<![a-z])(?:'+pattern+r')(?![a-z])',text))

def parse(text):
    q=text.casefold().strip()
    excluded=[]
    for name,(expr,_) in MATERIALS.items():
        m=re.search(r'(?<![a-z])(?:'+expr+r')(?![a-z])(?:는|은|을|를|가|이)?\s*(?:제외|빼고|말고|없이|없는)',q)
        if m:
            excluded.append(name)
            q=q[:m.start()]+' '+q[m.end():]
    families=[k for k,(expr,_) in MATERIALS.items() if match(expr,q)]
    uses=[k for k,(expr,_) in USES.items() if match(expr,q)]
    traits=[k for k,expr in TRAITS.items() if match(expr,q)]
    if '광택' in q and not set(traits).intersection(('무광','은은한 광택','방향성')) and '유광' not in traits:
        traits.append('유광')
    colors=[k for k,(expr,_) in COLORS.items() if match(expr,q)]
    if '비신축' in traits and '신축' in traits:traits.remove('신축')
    if '은은한 광택' in traits and '유광' in traits:traits.remove('유광')
    for pair in [('유광','무광'),('투명','불투명'),('두꺼운','얇은'),('성긴','촘촘'),('매끈','거친')]:
        if all(k in traits for k in pair):raise ValueError('서로 모순되는 조건 '+', '.join(pair))
    if len(colors)>1:raise ValueError('부위별로 목표색을 하나씩 지정해 주세요')
    return dict(materials=families,exclude=excluded,uses=uses,traits=traits,color=next(iter(colors),None))

def words(row):
    text=' '.join([row['key'].split('/')[-1],row['title'],*row['keywords']]).lower()
    return set(re.findall('[a-z]+',text))|set(MOTIFS.get(row['key'],[]))

def guess(tags):
    # Typical fabric construction is not a measurement of these samples.
    if tags.intersection('lace sheer georgette gauze mesh silk satin gauzy'.split()):weight='얇은'
    elif tags.intersection('wool fleece caban teddy padded denim leather hessian corduroy boucle knitted thick'.split()):weight='두꺼운'
    elif tags.intersection('polyester stretch twill cotton woven poplin linen jersey'.split()):weight='중간'
    else:weight='미상'
    if tags.intersection('stretch elastic flexible latex jersey knit knitted'.split()):elastic='신축'
    elif tags.intersection('leather hessian burlap denim linen twill'.split()):elastic='비신축'
    else:elastic='미상'
    return weight,elastic

def visual_distance(a,b,ignore_color=False):
    # The visual index is scale-relative. Ignore average RGB for re-dyeing.
    diff=lambda i,j:math.dist(a[i:j],b[i:j])
    return ((0 if ignore_color else diff(0,3)*.7)+diff(3,6)+diff(6,9)*.8+
            diff(9,17)*1.25+diff(17,25)*.37+diff(25,33)*.8)

def similar(row,other,image,ignore_color):
    if image:
        value,view=min((visual_distance(image,v,ignore_color),n) for n,v in row['visual'].items())
        return value,view
    d=sum(visual_distance(v,other['visual'][n],ignore_color) for n,v in row['visual'].items())/len(row['visual'])
    a,b=row['props'],other['props']
    d+=.55*abs(a['roughness']-b['roughness'])+.65*abs(a['relief']-b['relief'])+.14*abs(a['detail']-b['detail'])
    d+=abs(row['coverage']-other['coverage'])
    # Keep samples with matching construction ahead of unrelated surfaces of similar colour.
    names=words(other)
    candidates=words(row)
    related=[set(group.split()) for group in (
        'knit knitted jersey','silk satin','velour velvet','denim jeans denmin','linen cotton',
        'suede alcantara','jacquard','wool caban','fleece','mesh lace','leather','nylon','corduroy')]
    groups=[f for f in related if names & f]
    if groups and not any(candidates & f for f in groups):d+=.78
    if bool(row['alpha'])!=bool(other['alpha']):d+=.32
    if ('leather' in candidates)!=('leather' in names):d+=.32
    d+=.10*abs(math.log10((1e-5+a['rotation_delta'])/(1e-5+b['rotation_delta'])))
    return d,'texture+renders+DDS'

def rank(r,intent,reference=None,image=None,ignore_color=False,source_only=False):
    p=r['props']
    m,u,t=intent['materials'],intent['uses'],intent['traits']
    tags=words(r)
    has=lambda names:bool(tags.intersection(names.split()))
    if any(not has(MATERIALS[k][1]) for k in m) or any(has(MATERIALS[k][1]) for k in intent['exclude']):return
    if (m or u or t or intent['color']) and '카펫' not in m and has('floor carpet rug tatami wall book'):return
    if '불투명' in t and r['alpha'] or '투명' in t and (not r['alpha'] or r['coverage']>.98):return
    if '무광' in t and p['roughness']<.65 or '유광' in t and p['roughness']>.58:return
    if ('무광' in t or '유광' in t) and 'profile-roughness' in r['estimates']:return
    weight,elastic=guess(tags)
    if any(k in t and k!=weight for k in ('얇은','두꺼운')):return
    if any(k in t and k!=elastic for k in ('신축','비신축')):return
    if '매끈' in t and p['relief']>.18 or '거친' in t and p['relief']<.13:return
    if '촘촘' in t and p['detail']<.85 or '성긴' in t and p['detail']>1:return
    if '무지' in t and (p['contrast']>.055 or has('pattern striped stripe floral jacquard plaid tartan checker check dots skull damask heart diamond leopard camo')):return
    if '방향성' in t and p['rotation_delta']<.0001:return
    notes=list(m)
    score=0
    for i,use in enumerate(u):
        shared=tags.intersection(USES[use][1].split())
        if shared:
            score+=(32+min(3,len(shared))*4)/(1+.35*i)
            notes.append(use+' 용도 추정 ('+', '.join(sorted(shared)[:3])+')')
    if not m and u and not notes:return
    if '신발' in u and not m and not has(USES['신발'][1]):return
    if not m and not (reference or image) and not set(u).intersection(('신발','장갑','벨트')) and has('leather vinyl latex'):score-=20
    if not m and u and not set(u).intersection(('신발','장갑','벨트')) and has('leather vinyl latex'):return
    if not set(m).intersection(('레이스','망사')) and not set(u).intersection(('베일','속옷','장식','스타킹')) and '투명' not in t and r['alpha']:
        score-=30
    if '베일' in u and '불투명' not in t and r['alpha'] and .12<r['coverage']<.85:score+=20
    if '스웨터' in u and has('knit knitted'):
        score+=23+15*p['roughness']-min(10,p['contrast']*60)
    if '신발' in u:
        if has('smooth even'):score+=6
        if has('armor sofa couch patch padded'):score-=10
    if '수녀복' in u and '베일' not in u and '장식' not in u:
        score+=15*p['roughness']-min(18,p['contrast']*105)
        if has('sheer gauzy'):score-=18
    if '무광' in t:score+=20*p['roughness']+3*has('matte')
    if '레이스' in m or '망사' in m or '베일' in u:
        if r['alpha']:score+=12-15*abs(r['coverage']-.48)
        else:score-=15
    if '유광' in t:score+=24*(1-p['roughness'])+8*min(1,p['reflection']*2)
    if '은은한 광택' in t:score+=18-45*abs(p['roughness']-.62)
    if '방향성' in t:score+=min(25,p['rotation_delta']*18000)
    if '촘촘' in t:score+=8*p['detail']
    if '성긴' in t:score-=9*p['detail']
    if '매끈' in t:score-=80*p['relief']
    if '거친' in t:score+=35*p['relief']
    if '고급' in t and has('luxury fine silk crepe wool velvet jacquard poplin'):score+=10
    if '무지' in t or '염색' in t:score-=120*p['contrast']
    color=intent['color']
    dye=False
    if color:
        rgb=r['visual']['texture'][:3]
        distance=math.dist(rgb,COLORS[color][1])/math.sqrt(3)
        dye=distance>.165
        if color in ('검정','흰색','회색') and max(rgb)-min(rgb)>.11:dye=True
        if color=='검정' and max(rgb)>.245:dye=True
        if source_only and dye:return
        if dye:
            notes.append(color+' 재염색 필요')
            score-=min(10,60*p['contrast'])
        else:notes.append('원색이 '+color+'에 가까움')
        score+=16*max(0,1-distance/.37)
    if r['mm']:score+=5
    if 'profile-roughness' in r['estimates']:score-=9
    if 'slope-flow' not in r['estimates']:score+=3
    if r['alpha'] and r['coverage']>.99:score-=12
    result=dict(reasons=notes,thickness_hint=weight,stretch_hint=elastic,redye=dye)
    if reference or image:
        if reference and not m and not u and not t and has('carpet tatami rug book wall floor') and not words(reference).intersection(('carpet','tatami','rug','book','wall','floor')):return
        d,view=similar(r,reference,image,ignore_color)
        score=score*(.32 if u or t else .01)-100*d
        result.update(distance=round(d,5),matched_view=view)
    result['rank_score']=round(score,4)
    return result
