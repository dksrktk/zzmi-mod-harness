"""Convert a selected skin or part to lab mm, or return solved positions in source vertex order."""
import argparse
import json
from pathlib import Path
import numpy as np

def read_obj(source):
    p, t = [], []
    for line in source.read_text('utf-8-sig').splitlines():
        fields = line.partition('#')[0].split()
        if fields[:1] == ['v']:
            p.append([float(x) for x in fields[1:4]])
        if fields[:1] == ['f']:
            row = [int(x.split('/')[0]) for x in fields[1:]]
            if len(row) != 3 or 0 in row:
                raise ValueError('Triangulate before exporting OBJ')
            t.append([x-1 if x>0 else len(p)+x for x in row])
    return np.asarray(p), np.asarray(t,dtype=int).reshape(-1,3), None

def load(args):
    source = args.source
    if source.suffix.lower()=='.obj':
        return read_obj(source)
    if source.suffix.lower()=='.npz':
        with np.load(source,allow_pickle=False) as z:
            p=z[args.vertices]
            t=z[args.faces] if args.faces in z else np.empty((0,3),int)
            return p,t,z.get('poses')
    if source.suffix.lower()=='.buf':
        if not args.ib or args.start is None or not args.count or not args.stride:
            raise ValueError('Specify --stride (float32 components) and --ib --start --count (indices)')
        p=np.fromfile(source,'<f4').reshape(-1,args.stride)
        idx=np.fromfile(args.ib,'<u'+str(args.bits//8))
        if args.start<0 or args.count<=0 or args.start+args.count>len(idx):
            raise ValueError('Draw exceeds IB')
        t=idx[args.start:args.start+args.count].astype(np.int64)+args.base
        return p,t.reshape(-1,3),None
    if source.suffix.lower() not in ('.js','.json'):
        raise ValueError('Use a triangulated OBJ, NPZ, BUF or lab JSON/JS data file')
    raw=source.read_text('utf-8-sig')
    data=json.loads(raw.split('=',1)[1] if source.suffix=='.js' else raw)
    return np.asarray(data['pos']),np.asarray(data.get('tri',[]),int).reshape(-1,3),data.get('poses')

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('source',type=Path)
    ap.add_argument('out',type=Path)
    ap.add_argument('--vertices',default='p')
    ap.add_argument('--faces',default='f')
    ap.add_argument('--scale',type=float)
    ap.add_argument('--axes',help='signed input components in lab order, e.g. x,z,-y')
    ap.add_argument('--flip',action='store_true')
    ap.add_argument('--ib',type=Path)
    ap.add_argument('--bits',type=int,choices=(16,32),default=32)
    for key in ['stride','start','count','base']:
        ap.add_argument('--'+key,type=int,default=0 if key=='base' else None)
    ap.add_argument('--from-result',type=Path,help='geometry.json, with source pointing to the original converted JSON')
    ap.add_argument('--part',help='omit to export body')
    args=ap.parse_args()
    if args.from_result:
        src=json.loads(args.source.read_text('utf8'))
        result=json.loads(args.from_result.read_text('utf8'))
        def select(row):
            if not args.part:return row['skin']
            return next(p['pos'] for p in row['parts'] if p['name']==args.part)
        p=np.asarray([select(f) for f in result['frames']])
        if p.shape[1:]!=(len(src['ids']),3) or not np.isfinite(p).all():
            raise ValueError('Mismatched output topology')
        with args.out.open('xb') as f:
            np.savez_compressed(f,ids=src['ids'],poses=p@np.asarray(src['rotation'])/src['scale'])
        return
    if not args.scale or not (0<args.scale<np.inf) or not args.axes:
        ap.error('Set --scale (mm per source unit) and --axes explicitly')
    axes=args.axes.split(',')
    if sorted(a.removeprefix('-') for a in axes)!=list('xyz'):
        raise ValueError('Each of x,y,z is required once')
    rot=np.array([np.eye(3)['xyz'.index(a[-1])]*(-1 if a.startswith('-') else 1) for a in axes])
    p,t,poses=load(args)
    if p.ndim!=2 or p.shape[1]<3 or not len(p) or not np.isfinite(p[:,:3]).all():
        raise ValueError('Invalid positions')
    if t.ndim!=2 or t.shape[1]!=3 or t.dtype.kind not in 'iu' or (len(t) and (t.min()<0 or t.max()>=len(p))):
        raise ValueError('Invalid triangles')
    ids=np.unique(t) if len(t) else np.arange(len(p))
    tri=np.searchsorted(ids,t)
    if (np.linalg.det(rot)<0)!=args.flip:tri=tri[:,::-1]
    result=dict(pos=(p[ids,:3]@rot.T*args.scale).tolist(),tri=tri.tolist(),ids=ids.tolist(),
                scale=args.scale,rotation=rot.tolist())
    if poses is not None:
        q=np.asarray(poses)
        if q.ndim!=3 or q.shape[1]!=len(p) or q.shape[2]<3:raise ValueError('poses must be frames x vertices x 3')
        result['poses']=(q[:,ids,:3]@rot.T*args.scale).tolist()
    with args.out.open('x',encoding='utf8') as f:
        json.dump(result,f,allow_nan=False,separators=(',',':'))
    print(args.out,len(ids),'vertices',len(t),'triangles')
if __name__=='__main__':main()
