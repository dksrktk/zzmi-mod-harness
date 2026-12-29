"""Recheck files and publish a local, searchable gallery without a server."""
from collections import Counter
import json
from PIL import Image
from batch import CAT, OUT, digest, write, HERE, checked
from outfit import material, TARGETS
import gallery

def build():
    rows=[]
    counts=Counter()
    geom=json.loads((OUT/'geometry.json').read_bytes())
    for key,a in CAT.items():
        p=OUT/'dds'/key
        row=dict(key=key,tags=a['ko'],title=a['title'],keywords=a['keywords'],mm=a['dimensions_mm'])
        rows.append(row)
        if not (p/'check.json').exists():
            if 'sbsar' in a['maps']:
                checked(a['maps']['sbsar'][0])
                row.update(state='렌더러 대기')
                counts['sbsar']+=1
                continue
            raise ValueError('missing '+key)
        p,m=material(key,trial=True)
        counts['gpu']+=1
        counts['dds']+=len(m['textures'])
        counts['levels']+=sum(len(t['mips']) for t in m['textures'].values())
        counts['mm']+=bool(m['dimensions_mm'])
        counts['alpha']+=bool(m['alpha'])
        counts['flow_native']+='slope-flow' not in m['estimates']
        counts['review']+=bool(m['review'])
        row.update(state='검토 필요' if m['review'] else '검사 통과',review=m['review'],alpha=m['alpha'],
                   coverage=m['textures']['Diffuse']['mips'][0]['coverage'],estimates=m['estimates'])
        if not (p/'replay.json').exists():raise ValueError('missing replay '+key)
        r=json.loads((p/'replay.json').read_bytes())
        assert r['check']==digest((p/'check.json').read_bytes()) and r['version']==geom['version']
        assert r['draws'].keys()==TARGETS.keys()
        for target,groups in r['draws'].items():
            assert groups.keys()==geom['meshes'][target]['buffers'].keys()
            for g,result in groups.items():
                assert digest((p/(target+'-'+g+'.jpg')).read_bytes())==result['image'] and result['pixels']>0
                counts['groups']+=1
                if result['max_added']==0:counts['zero_added']+=1
            counts['outfit_trials']+=1
        counts['replayed']+=1
    report=dict(counts=dict(counts),items=rows)
    write(OUT/'summary.json',report)
    template=(HERE/'shelf.html').read_text(encoding='utf8')
    data=json.dumps(report,ensure_ascii=False).replace('<',r'\u003c')
    (OUT/'index.html').write_text(template.replace('__DATA__',data),encoding='utf8')
    gallery.HERE=OUT
    picks=['PolyHaven/knitted_fleece','PolyHaven/wool_boucle','PolyHaven/crepe_georgette',
           'PolyHaven/crepe_satin','PolyHaven/velour_velvet','3DTextures/fabric-lace-020']
    names=['니트 플리스','울 부클레','크레이프 조젯','크레이프 새틴','벨루어 벨벳','레이스 020']
    gallery.board([(Image.open(OUT/'dds'/k/'fold.jpg'),n) for k,n in zip(picks,names)],3,255,'samples')
    print(counts)

if __name__=='__main__':
    if not __debug__:raise RuntimeError('checks require assertions')
    build()
