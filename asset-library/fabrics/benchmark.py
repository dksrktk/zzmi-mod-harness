"""Retrieval check on cropped library images. Not an evaluation on outside photos."""
from collections import Counter
from pathlib import Path
from time import perf_counter
import json
from PIL import Image
from features import load, directory, ROOT, verify
from search import arguments, reference
from selection import parse,rank

def main():
    data=load()
    rows=[r for r in data if r.get('review')==[]]
    intent=parse('')
    counters={k:Counter() for k in ('base_color','fold')}
    misses={k:[] for k in counters}
    start=perf_counter()
    for r in rows:
        k=r['key']
        verify(r)
        folder=directory(k)
        color=json.loads((folder/'check.json').read_bytes())['inputs']['Color']['file']
        for kind,path in [('base_color',ROOT/color),('fold',folder/'fold.jpg')]:
            with Image.open(path) as im:w,h=im.size
            arg=arguments(['--image',str(path),'--crop',*map(str,(w//10,h//10,9*w//10,9*h//10))])
            image=reference(arg)
            ranked=sorted((-rank(item,intent,image=image)['rank_score'],item['key']) for item in rows)
            pos=next(i for i,(_,key) in enumerate(ranked,1) if key==k)
            counts=counters[kind]
            counts['images']+=1
            for n in (1,3,5):
                counts['top'+str(n)]+=int(pos<=n)
            if pos>5:misses[kind].append([k,pos])
    out=dict(crop='central 80% of each dimension',counts=counters,misses=misses)
    (ROOT/'index/retrieval.json').write_text(json.dumps(out,indent=1),encoding='utf8')
    print(counters,round(perf_counter()-start,1),'seconds')

if __name__=='__main__':main()
