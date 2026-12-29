"""Build the offline catalogue from verified files. Reads only local assets."""
import json, re, html, struct
from pathlib import Path
from collections import Counter
from urllib.parse import quote

root=Path(__file__).resolve().parent
def read(name):
    return json.loads((root/name).read_bytes())

def write(name,data):
    (root/name).write_text(json.dumps(data,ensure_ascii=False,indent=1),encoding='utf8')

def channel(name):
    f=Path(name)
    if f.suffix.lower() not in ('.png','.jpg','.jpeg','.exr'):return f.suffix[1:]
    word=re.sub(r'_2k$|[ _]\(\d+\)$','',f.stem.lower())
    for expr,label in [
        ('nor_gl|normalgl','NormalGL'),('nor_dx|normaldx','NormalDX'),
        ('anisotropy_rotation','AnisotropyRotation'),('anisotropy_strength','AnisotropyStrength'),
        ('ambient.?occlusion|occ|_ao','AO'),('diff|color|albedo|_coll?(?:_?[0-9]+)?$','Color'),('normal|_nrm|_norm','Normal'),
        ('rough','Roughness'),('height|disp','Height'),('opacity|alpha','Opacity'),
        ('metal','Metallic'),('mask','Mask'),('spec_ior','SpecularIOR'),('spec','Specular'),
        ('aniso','Anisotropy'),('_arm','ARM')]:
        if re.search(expr,word):return label
    return 'Preview'

KOREAN={'레이스':'lace','가죽':'leather','새틴':'satin','공단':'satin','실크':'silk','데님':'denim','청바지':'denim',
'면':'cotton','니트':'knit','스웨터':'knit','벨벳':'velvet|velour','양모':'wool','울':'wool','면직물':'cotton','체크':'check|gingham',
'원단':'fabric','자수':'embroider','저지':'jersey','플리스':'fleece','린넨':'linen','코듀로이':'corduroy','스웨이드':'suede',
'직물':'woven|weave','자카드':'jacquard','투명도':'opacity','망사':'fishnet|mesh|netting','나일론':'nylon','리본':'ribbon','모직':'wool','비닐':'vinyl','폴리에스터':'polyester','비단':'silk','능직':'twill','코튼':'cotton','브로케이드':'brocade','플란넬':'flannel','골지':'ribbed','태피터':'taffeta','헤링본':'herringbone',
'검정':'black','흰색':'white','금색':'gold','광택':'gloss|shiny','줄무늬':'stripe','시폰':'chiffon','크레이프':'crepe'}

def build():
    checked=read('checked-ambient.json')
    if (root/'checked-fabric.json').exists():checked.update(read('checked-fabric.json'))
    assets=[]
    def add(key,src,title,tags,paths,dimensions=None):
        maps={}
        for path in sorted(paths):
            maps.setdefault(channel(path),[]).append(path)
        preview=next((f for k in ('Color','Preview','Opacity','Height') for f in maps.get(k,[]) if f.lower().endswith(('.jpg','.jpeg','.png'))),None)
        words=' '.join([title,key,*tags,*maps]).lower()
        assets.append(dict(id=src+'/'+key,title=title,source=src,keywords=tags,
                           ko=[k for k,v in KOREAN.items() if re.search(v,words)],
                           maps=maps,preview=preview,dimensions_mm=dimensions))
    poly=read('index/poly.json')
    for folder in sorted((root/'materials/PolyHaven').iterdir()):
        key=folder.name
        p=poly[key]
        paths=[f for f,r in checked.items() if r and f.startswith('materials/PolyHaven/'+key+'/')]
        if paths:add(key,'PolyHaven',p['name'],p.get('tags',[]),paths,p.get('dimensions'))
    ac={x['assetId']:x for name in ('ambient','ambient2','leather') for x in read('index/'+name+'.json')['foundAssets']}
    for name,url,size in read('requests/ambient.json'):
        if not checked.get(name):continue
        key=Path(name).name.split('_')[0]
        a=ac[key]
        add(key,'ambientCG',a['displayName'],a['tags'],[name,*checked[name].get('files',{})])
    for folder in sorted((root/'materials/3DTextures').iterdir()):
        paths=[x for x,r in checked.items() if r and x.startswith('materials/3DTextures/'+folder.name+'/')]
        if paths:add(folder.name,'3DTextures',folder.name.replace('-free-seamless-pbr-texture','').replace('-',' ').title(),[],paths)
    priority=['crepe_satin','Lace010','denim_fabric','velour_velvet','knitted_fleece','Fabric083','floral_jacquard','scuba_suede','wool_boucle']
    def order(a):
        k=a['id'].split('/')[1]
        return priority.index(k) if k in priority else len(priority)
    assets.sort(key=order)
    assert len(assets)==len({a['id'] for a in assets})
    write('catalog.json',assets)
    print('assets',Counter(a['source'] for a in assets),'maps',Counter(c for a in assets for c in a['maps']))
    print('without preview',[a['id'] for a in assets if not a['preview'] and 'sbsar' not in a['maps']][:15])
    terms=read('index/fabric-links.json')
    data=json.dumps([assets,terms,KOREAN],ensure_ascii=False).replace('<','\\u003c')
    template=(root/'shelf.template').read_text(encoding='utf8')
    (root/'index.html').write_text(template.replace('/*CATALOG*/',data),encoding='utf8')

def research():
    records=[]
    for file,url in read('requests/bonn.json'):
        p=root/file
        if not p.exists():continue
        with p.open('rb') as f:head=f.read(48)
        if head[:8]!=b'\x89HDF\r\n\x1a\n' or head[9]!=8 or head[8] not in (2,3) or struct.unpack_from('<Q',head,28)[0]!=p.stat().st_size:
            print('check AxF header',file)
            continue
        records.append(dict(type=p.parent.name,split=url.split('/')[-3],path=file,bytes=p.stat().st_size))
    write('research/bonn/index.json',records)
    print('Bonn AxF',len(records),len(set(r['type'] for r in records)))

if __name__=='__main__':
    build()
    research()
