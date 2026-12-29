"""Sequential video measurements and time-ordered evidence for garment interpretation."""
from pathlib import Path
import sys
import time
import numpy as np
from common import ROOT,child,digest,load,need,save,sha

RATE=15
SHEET=30
VERSION=1

def backend():
    try:
        import cv2
    except ImportError:
        sys.path.append(str(ROOT.parent/'remiel-hanbok/mongyu/.video-deps'))
        try:
            import cv2
        except ImportError as exc:
            raise ValueError('OpenCV required for continuous video evidence') from exc
    return cv2

def motion(cv,old,new):
    """Estimate the dominant 2D transform. Residuals include parallax and tracking error."""
    pts=cv.goodFeaturesToTrack(old,240,.008,6)
    if pts is None or len(pts)<8:return None
    nxt,status,_=cv.calcOpticalFlowPyrLK(old,new,pts,None,winSize=(17,17),maxLevel=2)
    a,b=[p[status.ravel()>0].reshape(-1,2) for p in (pts,nxt)]
    if len(a)<8:return None
    mat,inliers=cv.estimateAffinePartial2D(a,b,ransacReprojThreshold=2)
    if mat is None or inliers.sum()<6:return None
    residual=np.linalg.norm(a@mat[:,:2].T+mat[:,2]-b,axis=1)
    center=np.array(old.shape[::-1])*.5
    move=mat[:,:2]@center+mat[:,2]-center
    return dict(tracks=len(a),inliers=int(inliers.sum()),dx=round(float(move[0]),2),
                dy=round(float(move[1]),2),scale=round(float(np.linalg.norm(mat[0,:2])),4),
                local90=round(float(np.percentile(residual,90)),2))

def check(options):
    _,_,until,stopped=options
    need(not stopped() and (not until or time.time()<until),'interrupted or deadline')

def scan(path,folder,options):
    """Decode to EOF. Even between flow ticks test each frame for transient changes."""
    cv=backend()
    cv.setNumThreads(2)
    video=cv.VideoCapture(str(path),cv.CAP_FFMPEG)
    need(video.isOpened(),'video decoder unavailable: '+path.name)
    folder.mkdir(exist_ok=True,parents=True)
    rows=[]
    sheets=[]
    tiles=[]
    previous=last=None
    epoch=None
    next_sample=next_coarse=0
    last_index=-1
    def flush():
        if not tiles:return
        n=len(sheets)
        w,h=tiles[0].shape[1],tiles[0].shape[0]
        cols=6 if h>w else 5
        board=np.zeros((((len(tiles)+cols-1)//cols)*h,cols*w,3),np.uint8)
        for j,tile in enumerate(tiles):
            y,x=divmod(j,cols)
            board[y*h:(y+1)*h,x*w:(x+1)*w]=tile
        dest=folder/f'time-{n:04}.jpg'
        need(cv.imwrite(str(dest),board,[cv.IMWRITE_JPEG_QUALITY,91]),'cannot write timeline')
        sheets.append(dict(name=dest.name,sha=sha(dest),count=len(tiles)))
        tiles.clear()
    def sample(i,frame,gray):
        nonlocal last,last_index
        if i<=last_index:return
        r=rows[i]
        if last is not None and not r['cut']:
            r['flow']=motion(cv,last,gray)
        last,last_index=gray,i
        r['sheet']=len(sheets)
        r['cell']=len(tiles)
        h,w=frame.shape[:2]
        ratio=min(300/w,320/h)
        thumb=cv.resize(frame,(max(2,round(w*ratio)),max(2,round(h*ratio))),interpolation=cv.INTER_AREA)
        thumb=cv.copyMakeBorder(thumb,22,0,0,0,cv.BORDER_CONSTANT)
        cv.putText(thumb,f"#{i} {r['seconds']:.3f}s",(2,16),cv.FONT_HERSHEY_SIMPLEX,.46,(80,245,255),1,cv.LINE_AA)
        tiles.append(thumb)
        if len(tiles)==SHEET:flush()
    try:
        fps=video.get(cv.CAP_PROP_FPS)
        count=round(video.get(cv.CAP_PROP_FRAME_COUNT))
        need(0<fps<1000,'invalid video rate')
        while True:
            if len(rows)%60==0:check(options)
            ok,frame=video.read()
            if not ok:break
            i=len(rows)
            pts=video.get(cv.CAP_PROP_POS_MSEC)/1000
            if epoch is None:epoch=pts
            t=pts-epoch
            fallback=not np.isfinite(t) or (i and t<=rows[-1]['seconds'])
            if fallback:t=max(i/fps,rows[-1]['seconds']+1/fps if i else 0)
            h,w=frame.shape[:2]
            scale=320/max(h,w)
            color=cv.resize(frame,(max(2,round(w*scale)),max(2,round(h*scale))),interpolation=cv.INTER_AREA)
            gray=cv.cvtColor(color,cv.COLOR_BGR2GRAY)
            delta=local=0.
            if previous is not None:
                change=cv.absdiff(color,previous)
                delta=float(change.mean())
                local=float(cv.resize(change,(12,16),interpolation=cv.INTER_AREA).mean(axis=2).max())
            cut=delta>38
            transient=cut or local>62 or delta>12
            coarse=t+1e-6>=next_coarse/4
            if coarse:next_coarse=int(t*4+1e-5)+1
            rows.append(dict(frame=i,seconds=round(t,6),delta=round(delta,3),peak=round(local,2),
                             coarse=coarse,cut=cut,transient=transient,estimatedTime=bool(fallback)))
            if transient and i>0:sample(i-1,prior_frame,prior_gray)
            if t+1e-6>=next_sample/RATE or transient or (i and rows[-2]['transient']):
                sample(i,frame,gray)
                next_sample=int(t*RATE+1e-5)+1
            previous,prior_frame,prior_gray=color,frame,gray
        need(rows and (count<=0 or len(rows)>=count),f'incomplete decode: {len(rows)} of {count}')
        sample(len(rows)-1,prior_frame,prior_gray)
        flush()
    finally:
        video.release()
    detail=[r for r in rows if 'sheet' in r]
    summary=dict(fps=fps,reported=count,decoded=len(rows),seconds=round(rows[-1]['seconds']+1/fps,6),
                 resolution=[w,h],trackingSize=list(gray.shape[::-1]),overview=sum(r['coarse'] for r in rows),
                 detail=len(detail),tracked=sum(bool(r.get('flow')) for r in detail),
                 estimatedTimes=sum(r['estimatedTime'] for r in rows),transients=sum(r['transient'] for r in rows),
                 cuts=[r['frame'] for r in rows if r['cut']])
    return dict(summary=summary,frames=rows,sheets=sheets)

def timeline(job,path,options):
    key=sha(path)
    folder=job/'wear-frames'/key
    manifest=folder/'timeline.json'
    if not manifest.exists():
        need(options[0],'run survey for video analysis')
        doc=scan(path,folder,options)
        need(sha(path)==key,'video changed during decoding')
        save(manifest,dict(source=key,version=VERSION,seal=digest(doc),data=doc))
    saved=load(manifest)
    doc=saved['data']
    need(saved['source']==key and saved['version']==VERSION and saved['seal']==digest(doc),'changed video timeline')
    need(len(doc['frames'])==doc['summary']['decoded']>=doc['summary']['reported'],'incomplete video timeline')
    for sheet in doc['sheets']:
        need(sha(child(folder,sheet['name']))==sheet['sha'],'changed video evidence')
    return folder,doc


TEMPORAL="""의상 제작용 동영상 시간축 분석이다. 같은 클립의 순차 영상과 추적 측정값을 시간 순으로 전부 읽는다.
각 판은 왼쪽부터 행 순이며 번호는 원본 프레임이다. context는 직전 판으로 연결만 확인한다.
각 구간별로 시작→중간→끝 자세, 소품·가림·탈착, 실루엣과 보이는 내부 구조의 변화를 적는다.
핵심 장면은 frames에서 실제로 확인한 원본 번호로 하나 이상 고른다. 짧게 보이는 구조와 상태 전환 전후도 모두 남긴다.
카메라·전신 이동과 국소 천의 뒤따름·처짐·주름·장력 변화, 반사광 이동과 안팎 원단색을 구분한다.
cuts는 급변 후보, flow는 축소 화면의 전역 변환과 그 잔차다. 컷·가림·프레임 밖을 탈착이나 물리 반응으로 오인하지 않는다.
서로 다른 컷 사이 동작을 이어붙이지 않는다. 신축률·재질 계수·실측 길이를 추측하지 않는다. 근거가 부족하면 미확인으로 쓴다.
설명은 부위와 변화 중심, 구간당 두 문장 이내. 마지막에 이 구간 전체의 물리와 원단 관찰, 한계를 각각 요약한다."""

def windows(folder,doc,parts,goal):
    import direction as d
    grouped=[[] for _ in doc['sheets']]
    for r in doc['frames']:
        if 'sheet' in r:grouped[r['sheet']].append(r)
    for start in range(0,len(grouped),10):
        panels={}
        fields={}
        stop=min(start+10,len(grouped))
        pictures=[child(folder,s['name']) for s in doc['sheets'][max(0,start-1):stop]]
        for j in range(start,stop):
            rows=grouped[j]
            keys=[str(r['frame']) for r in rows]
            k=f'panel_{j+1}'
            tracked=[r for r in rows if r.get('flow')]
            peak=max(tracked,key=lambda r:r['flow']['local90']) if tracked else None
            panels[k]=dict(frames=keys,seconds=[rows[0]['seconds'],rows[-1]['seconds']],
                           cuts=[r['frame'] for r in rows if r['cut']],
                           flow=dict(frame=peak['frame'],**peak['flow']) if peak else None)
            fields[k]=d.obj(change=d.TEXT,frames=dict(type='array',minItems=1,items=d.choice(*keys)))
        data=dict(goal=goal,parts=parts,overview=doc['summary'],context='first image' if start else 'none',
                  orderedPanels=list(panels),panels=panels)
        schema=d.obj(**fields,motion=d.TEXT,fabric=d.TEXT,limitations=d.TEXT)
        yield data,pictures,schema

def temporal(job,clips,parts,goal,options):
    from concurrent.futures import ThreadPoolExecutor
    import direction as d
    work=[(name,*w) for name,(folder,doc) in clips.items() for w in windows(folder,doc,parts,goal)]
    def interpret(task):
        name,data,pictures,schema=task
        def validate(answer):
            for key in data['orderedPanels']:
                need(answer[key]['frames'],'no temporal evidence')
        answer=d.request(job,'wear-time',TEMPORAL,data,pictures,schema,validate,*options)
        observations=[]
        for k in data['orderedPanels']:
            segment=data['panels'][k]
            observations.append(dict(seconds=segment['seconds'],frames=sorted(set(map(int,answer[k]['frames']))),
                                     change=answer[k]['change']))
        return name,dict(observations=observations,**{k:answer[k] for k in ('motion','fabric','limitations','reviewer')})
    result={name:[] for name in clips}
    if options[0]:
        with ThreadPoolExecutor(max_workers=3) as pool:
            for name,record in pool.map(interpret,work):result[name].append(record)
    else:
        for name,record in map(interpret,work):result[name].append(record)
    return result


def landmarks(doc,records):
    """Retain temporal evidence separately. Select clear pixels for fabric and pose comparisons."""
    rows=doc['frames']
    selected={0,len(rows)-1}
    for cut in doc['summary']['cuts']:
        selected.update([cut-1,cut])
    for chunk in records:
        for obs in chunk['observations']:
            group=[]
            for i in obs['frames']:
                # Keep different poses within a panel when the accumulated change is large.
                if group and sum(x['delta'] for x in rows[group[0]+1:i+1])>145:
                    selected.add(min(group,key=lambda k:rows[k]['delta']))
                    group=[]
                group.append(i)
            selected.add(min(group,key=lambda k:rows[k]['delta']))
    return sorted(selected)

def extract(path,folder,doc,ids,options):
    """Material samples come from the original video, never the contact sheets."""
    manifest=folder/'frames.json'
    if not manifest.exists() or [r.get('index') for r in load(manifest)]!=ids:
        need(options[0],'missing or stale video keyframes')
        cv=backend()
        v=cv.VideoCapture(str(path),cv.CAP_FFMPEG)
        frames=[]
        try:
            current=-1
            for i in ids:
                check(options)
                while current<i:
                    need(v.grab(),'cannot decode frame '+str(i))
                    current+=1
                ok,frame=v.retrieve()
                need(ok,'cannot retrieve frame '+str(i))
                file=folder/f'frame-{i}.png'
                need(cv.imwrite(str(file),frame,[cv.IMWRITE_PNG_COMPRESSION,1]),'cannot save frame')
                frames.append(dict(index=i,name=file.name,seconds=doc['frames'][i]['seconds'],sha=sha(file)))
        finally:
            v.release()
        save(manifest,frames)
    result=load(manifest)
    for row in result:
        need(row['seconds']==doc['frames'][row['index']]['seconds'] and
             sha(child(folder,row['name']))==row['sha'],'changed reference frame')
    return result

def profile(doc):
    """Pool tracked motion by quarter second. Skip cuts and untracked intervals."""
    out=[]
    prev=None
    for row in doc['frames']:
        if row['coarse']:out.append(dict(seconds=row['seconds'],cut=False,globalPx=0.,localPx=0.,pairs=0))
        point=out[-1]
        point['cut']|=row['cut']
        flow=row.get('flow')
        if flow and prev is not None:
            dt=row['seconds']-prev
            if dt>0:
                point['globalPx']+=float(np.hypot(flow['dx'],flow['dy']))
                point['localPx']+=flow['local90']
                point['pairs']+=1
        if 'sheet' in row:prev=row['seconds']
    for point in out:
        for key in ('globalPx','localPx'):
            point[key]=round(point[key],2) if point['pairs'] and not point['cut'] else None
    return out

def prepare(job,spec,videos,parts,options):
    import garment
    paths={row['name']:garment.reference_file(spec['source'],row['name'],job) for row in videos}
    clips={n:timeline(job,p,options) for n,p in paths.items()}
    readings=temporal(job,clips,parts,spec['goal'],options)
    output={}
    for name,(folder,doc) in clips.items():
        windows=readings[name]
        keys=landmarks(doc,windows)
        records=extract(paths[name],folder,doc,keys,options)
        output[name]=dict(summary=doc['summary'],timeline=digest(doc),windows=windows,profile=profile(doc),
                          landmarks=[row['index'] for row in records])
    return output

def brief(record):
    return {n:[dict(seconds=[w['observations'][0]['seconds'][0],w['observations'][-1]['seconds'][1]],
                    motion=w['motion'],fabric=w['fabric'],limitations=w['limitations']) for w in entry['windows']]
            for n,entry in record.get('videos',{}).items()}


def boards(job,images,execute):
    from PIL import Image,ImageDraw
    pictures=[]
    for start in range(0,len(images),8):
        group=images[start:start+8]
        key=digest([start,[sha(file) for file in group]])
        folder=job/'wear-frames'/'boards'
        file=folder/(key+'.jpg')
        seal=file.with_suffix('.json')
        if not seal.exists():
            need(execute,'missing comparison board')
            folder.mkdir(exist_ok=True,parents=True)
            board=Image.new('RGB',(1600,1440),(20,20,20))
            draw=ImageDraw.Draw(board)
            for j,path in enumerate(group):
                with Image.open(path) as im:
                    im.thumbnail((398,680),Image.Resampling.LANCZOS)
                    x,y=(j%4)*400,(j//4)*720
                    board.paste(im,(x+(400-im.width)//2,y+38))
                    draw.text((x+8,y+2),f'#{start+j+1}',fill='#ffeb66',font_size=28)
            board.save(file,quality=94)
            save(seal,sha(file))
        need(sha(file)==load(seal),'changed comparison board')
        pictures.append(file)
    return pictures


def chart(series,duration):
    peak=max([.01]+[r[k] or 0 for r in series for k in ('globalPx','localPx')])
    svg=['<svg viewBox="0 0 500 74" width="100%" role="img" aria-label="영상 시각별 움직임">']
    for row in series:
        x=round(500*row['seconds']/duration,2)
        if row['cut']:
            svg.append(f'<path stroke="#e27878" d="M{x} 0V74"/>')
        for key,c in [('globalPx','#ac9de5'),('localPx','#eac08b')]:
            if row[key] is not None:
                y=round(71-68*row[key]/peak,2)
                svg.append(f'<circle cx="{x}" cy="{y}" r="1.6" fill="{c}"/>')
    svg.append('</svg><small>0.25초 단위 · <span style="color:#ac9de5">전역 이동</span> · <strong>국소 잔차</strong> · <span style="color:#e27878">급변 후보</span><br>영상별 상대 크기이며 실제 변형량과 다릅니다.</small>')
    return ''.join(svg)

def report(job,source,record):
    """Keep source footage seekable next to the exact intervals used as evidence."""
    from html import escape
    import garment
    if not record.get('videos'):return
    out=['''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>의상 동작 관찰</title><style>
body{background:#19191f;color:#f8f6f9;font:16px/1.65 system-ui;margin:3vw auto;padding:0 4vw;max-width:1140px;word-break:keep-all}
h1,h2{letter-spacing:-.04em}h1{margin-bottom:0}h2{font-size:22px}p{color:#cbc7d8;margin:.5em 0}strong,time{color:#eac08b}
nav{display:flex;gap:1em;flex-wrap:wrap}a{color:#d9c6ff}section{display:grid;grid-template-columns:38% 1fr;gap:3vw;margin:3em 0;border-top:1px solid #505061}
aside{position:sticky;top:1em;align-self:start}video{width:100%;max-height:54vh;background:#09090c;border-radius:10px}
article{margin-top:1.4em}button{display:block;width:100%;border:0;border-bottom:1px solid #44404f;background:transparent;padding:13px;text-align:left;color:inherit;cursor:pointer;font:inherit}
button:hover,button.active{background:#373044}time{display:block;font:600 14px/2 monospace}small{color:#b8b0c8}
@media(max-width:740px){section{display:block}aside{position:static}video{max-height:55vh}}
</style><h1>의상 동작 관찰</h1><p>시각을 누르면 원본 영상에서 해당 구간을 재생합니다. 화면 변화와 원단의 물성을 구분해 보세요.</p>''']
    out.append('<nav>'+''.join(f'<a href="#v{i}">영상 {i}</a>' for i in range(1,len(record['videos'])+1))+'</nav>')
    for i,(name,item) in enumerate(record['videos'].items(),1):
        url=escape(garment.reference_file(source,name,job).resolve().as_uri())
        s=item['summary']
        out.append(f"""<section id="v{i}"><aside><h2>영상 {i}　<small>{s['seconds']:.2f}초</small></h2>
<video controls playsinline muted preload="metadata" src="{url}"></video>
<p>전체 {s['decoded']:,}프레임 · 연속 판독 {s['detail']:,}프레임</p>
{chart(item['profile'],s['seconds'])}</aside><div>""")
        for w in item['windows']:
            out.append('<article><strong>움직임</strong><p>'+escape(w['motion'])+'</p><strong>소재</strong><p>'+
                       escape(w['fabric'])+'</p><small>'+escape(w['limitations'])+'</small>')
            for obs in w['observations']:
                a,b=obs['seconds']
                out.append(f'<button data-start="{a}" data-end="{b}"><time>{a:.2f}–{b:.2f}초</time>'+
                           escape(obs['change'])+'</button>')
            out.append('</article>')
        out.append('</div></section>')
    out.append("""<script>
for(const s of document.querySelectorAll('section')){
 const v=s.querySelector('video');let end=null;
 v.addEventListener('play',()=>document.querySelectorAll('video').forEach(o=>{if(o!==v)o.pause()}));
 v.addEventListener('timeupdate',()=>{if(end!==null && v.currentTime>=end){end=null;v.pause()}});
 for(const b of s.querySelectorAll('button'))b.onclick=()=>{
  document.querySelectorAll('.active').forEach(o=>o.classList.remove('active'));
  b.classList.add('active');v.currentTime=Math.max(0,Number(b.dataset.start)-.2);
  end=Number(b.dataset.end)+.25;v.play();
 };
}
</script></html>""")
    (job/'video-report.html').write_text('\n'.join(out),encoding='utf8')
