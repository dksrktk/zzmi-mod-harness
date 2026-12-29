"""Read-only contour inspection of an isolated upright skin. Lab mm, X lateral, Y up, Z front."""
import argparse
import json
from pathlib import Path
import numpy as np
from mesh import read_obj


def load(path):
    if path.suffix.lower()=='.obj':
        return read_obj(path)[:2]
    if path.suffix.lower()=='.npz':
        with np.load(path,allow_pickle=False) as data:
            return data['p'],data['f']
    raw=path.read_text('utf-8-sig')
    if path.suffix.lower()=='.js':
        data=json.JSONDecoder().raw_decode(raw.split('=',1)[1].lstrip())[0]
    else:
        data=json.loads(raw)
    if data.get('units','mm')!='mm' or data.get('axes','Y-up')!='Y-up':
        raise ValueError('Convert to lab mm, Y-up first')
    body=data.get('body',data)
    if 'file' in body:
        return load(path.parent/body['file'])
    if body.get('groups') and not body.get('skinFaces'):
        raise ValueError('Isolate the skin before measuring')
    return np.asarray(body['pos'],float),np.asarray(body['tri'][:body.get('skinFaces')])


def edge_sets(pos,tri):
    if (pos.ndim!=2 or pos.shape[1]!=3 or not np.isfinite(pos).all()
            or tri.ndim!=2 or tri.shape[1]!=3 or tri.dtype.kind not in 'iu' or not len(tri)
            or tri.min()<0 or tri.max()>=len(pos)):
        raise ValueError('Expected finite vertices in mm and valid triangle indices')
    v=pos[tri]
    return v,v[:,:,1].min(1),v[:,:,1].max(1)


def sections(edges,height):
    v,lo,hi=edges
    f=v[(lo<=height)&(hi>height)]
    if not len(f):return []
    a,b=f,np.roll(f,1,axis=1)
    crosses=(a[:,:,1]<=height)!=(b[:,:,1]<=height)
    a,b=a[crosses],b[crosses]
    u=(height-a[:,1])/(b[:,1]-a[:,1])
    pts=(a+u[:,None]*(b-a))[:,[0,2]]
    # Only connect segment ends at the same cut position, including UV splits.
    keys=np.rint(pts*1000).astype(np.int64)
    adj={}
    for i,key in enumerate(map(tuple,keys)):
        adj.setdefault(key,[]).append(i)
    components=[]
    while adj:
        stack=[next(iter(adj))]
        group=[]
        while stack:
            for i in adj.pop(stack.pop(),()):
                group.append(i)
                stack.append(tuple(keys[i^1]))
        q=pts[group]
        if np.ptp(q,axis=0).max()>1.e-4:components.append(q)
    return components


VIEWS={'front':(1.,0.),'side':(0.,1.),'oblique_a':(2**-.5,2**-.5),'oblique_b':(2**-.5,-2**-.5)}


def sample(pos,tri,levels,strip,center=0.,count=240):
    lower,upper=levels[0],levels[-1]
    if not (len(levels) in (2,4) and (np.diff(levels)>0).all() and strip>0 and
            np.isfinite([*levels,strip,center]).all() and 40<=count<=2000):
        raise ValueError('Check height interval, center and selection strip')
    edges=edge_sets(pos,tri)
    heights=np.linspace(lower,upper,count+1)
    curves={k:[] for k in VIEWS}
    components=[]
    for y in heights:
        selected=[q for q in sections(edges,y) if q[:,0].min()<=center+strip and q[:,0].max()>=center-strip]
        if not selected:
            raise ValueError(f'Missing section at {y:g} mm. Check skin coverage and center strip')
        components.append(len(selected))
        q=np.vstack(selected)-[center,0]
        for key,axis in VIEWS.items():
            s=q@axis
            curves[key].append([s.min(),s.max()])
    coords={k:np.array(v) for k,v in curves.items()}
    if len(levels)==2:
        return dict(heights=heights,curves=coords,marks={},components=components)
    waist_start,waist_end=levels[1:3]
    width=np.diff(coords['front'],axis=1).ravel()
    rear,front=coords['side'].T
    def extreme(values,mask):
        ids=np.flatnonzero(mask)
        if not len(ids):raise ValueError('Search interval is too small')
        i=ids[values[ids].argmax()]
        if i==ids[0] or i==ids[-1]:
            raise ValueError(f'Peak at search boundary {heights[i]:g} mm. Check height limits and arm separation')
        return int(i)
    waist=extreme(-width,(heights>=waist_start)&(heights<=waist_end))
    hip=extreme(width,heights<waist_start)
    back=extreme(-rear,heights<waist_start)
    chest=extreme(front,heights>waist_end)
    if np.any(width<=0):raise ValueError('Collapsed section')
    marks=dict(waist=waist,outer=hip,rear=back,chest=chest)
    return dict(heights=heights,curves=coords,marks=marks,components=components)


def describe(s):
    y,c,m=s['heights'],s['curves'],s['marks']
    if not m:
        return {k+'_span':float(np.ptp(c[k],axis=1).max()) for k in c}
    w,h,b,t=(m[k] for k in ('waist','outer','rear','chest'))
    width=np.diff(c['front'],axis=1).ravel()
    depth=np.diff(c['side'],axis=1).ravel()
    return dict(waist_width=width[w],waist_depth=depth[w],max_lower_width=width[h],
                width_ratio=width[w]/width[h],rear_above_widest=y[b]-y[h],
                chest_above_waist=y[t]-y[w],front_gain=c['side'][t,1]-c['side'][w,1])


def compare(src,dst):
    # Compare at the same physical heights. Do not align away intended volume changes.
    y=src['heights']
    if not np.array_equal(y,dst['heights']):raise ValueError('Mismatched height samples')
    step=max(1,round(len(y)/60))
    def turn(x):
        angle=np.arctan((x[step:]-x[:-step])/(y[step:]-y[:-step]))
        return np.degrees(angle[step:]-angle[:-step])
    result={}
    for view in VIEWS:
        for j,key in enumerate(('min','max')):
            a,b=(s['curves'][view][:,j] for s in (src,dst))
            i=np.abs(b-a).argmax()
            added=np.abs(turn(b))-np.abs(turn(a))
            k=added.argmax()
            result[view+'_'+key]=dict(peak_delta_mm=b[i]-a[i],height_mm=y[i],
                extra_turn_deg=max(0.,added[k]),turn_height_mm=y[k+step] if added[k]>0 else None)
    return result


def serial(s):
    return dict(summary=describe(s),marks=s['marks'],heights=s['heights'].tolist(),
                curves={k:v.tolist() for k,v in s['curves'].items()},components=s['components'])


def paired(before,after):
    # Caller confirms vertex identity. Free-standing detail may move within an unchanged outline.
    if before.shape!=after.shape:
        raise ValueError('Paired inspection requires identical vertex correspondence')
    delta=np.linalg.norm(after-before,axis=1)
    i=int(delta.argmax())
    return dict(peak_index=i,peak_mm=float(delta[i]),before=before[i].tolist(),after=after[i].tolist(),
                p95_mm=float(np.percentile(delta,95)))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('skin',type=Path)
    parser.add_argument('output',type=Path)
    band=parser.add_mutually_exclusive_group(required=True)
    band.add_argument('--levels',type=float,nargs=4,metavar=('LOW','WAIST_LOW','WAIST_HIGH','HIGH'))
    band.add_argument('--range',dest='interval',type=float,nargs=2,metavar=('LOW','HIGH'),
                      help='Local scan without trunk landmarks, e.g. an isolated forearm')
    parser.add_argument('--strip',type=float,required=True,help='Half-width of the central selection strip in mm')
    parser.add_argument('--center',type=float,default=0.)
    parser.add_argument('--after',type=Path)
    parser.add_argument('--paired',action='store_true',help='Also inspect whole-skin displacement. Confirm matching vertex order first.')
    parser.add_argument('--chart',type=Path,help='New PNG file with front, side and oblique contour plots')
    args=parser.parse_args()
    args.levels=args.levels or args.interval
    if args.paired and not args.after:parser.error('--paired requires --after')
    if args.output.exists() or (args.chart and (args.chart.exists() or args.chart.resolve()==args.output.resolve())):
        parser.error('Choose fresh, distinct output paths')
    before=load(args.skin)
    orig=sample(*before,args.levels,args.strip,args.center)
    plots=[('기준',orig)]
    report=dict(units='mm',levels=args.levels,strip=args.strip,center=args.center,original=serial(orig))
    if args.after:
        after=load(args.after)
        changed=sample(*after,args.levels,args.strip,args.center)
        plots.append(('변경',changed))
        report.update(after=serial(changed),changes=compare(orig,changed))
        if args.paired:report['paired']=paired(before[0],after[0])
    if args.chart:
        from body_chart import chart
        chart(plots,args.chart)
    with args.output.open('x',encoding='utf8') as f:
        json.dump(report,f,allow_nan=False)
    print(json.dumps(describe(orig),indent=2))
