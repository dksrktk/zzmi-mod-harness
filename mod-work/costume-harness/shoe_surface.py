"""Continuous deformation of triangulated footwear in game coordinates, in millimetres."""
import numpy as np
from common import need, number
import footwear


def blend(t):
    u=np.clip(t,0,1)
    return u*u*(3-2*u)


def align(p,foot,rule,contact=None):
    # Optional measured insole marks from a different last. X is distance from midline.
    x,f=foot
    toe=x[:,1].min()
    length=np.ptp(x[:,1])
    out=p.copy()
    extra=rule.get("extension_mm")
    if "insole" not in rule:
        if extra is not None or toe-p[:,1].min()>rule["toe_limit_mm"]:
            gap=number(extra if extra is not None else rule["toe_limit_mm"]*.9)
            need(0<=gap<=rule["toe_limit_mm"],"invalid toe extension")
            delta=toe-gap-p[:,1].min()
            span=length*.52+delta
            need(span>0,"invalid toe span")
            out[:,1]+=delta*np.clip((toe+.52*length-p[:,1])/span,0,1)
        return out
    a=np.asarray(rule["insole"],float)
    need(a.ndim==2 and a.shape[1]==4 and len(a)>=3 and np.isfinite(a).all()
         and np.all(np.diff(a[:,0])>0) and np.all(np.diff(a[:,1])>0)
         and a[0,0]==0 and a[-1,0]==1,"expected increasing fraction, Y, |X|, Z marks")
    lab=footwear.body_sections
    edges=lab.edge_sets(x,f)
    levels=toe+length*np.linspace(.06,.94,48)
    spans=np.array([footwear.spans(edges,y) for y in levels])
    cx=(spans[:,0]+spans[:,1])/2
    # Limit centre-line drift at toe and heel to keep the tip and back seam aligned.
    cx=np.convolve(np.pad(cx,(4,4),mode="edge"),np.ones(9)/9,"valid")
    low=np.convolve(np.pad(spans[:,2],(3,3),mode="edge"),np.ones(7)/7,"valid")
    target=toe+length*a[:,0]
    front=toe-number(extra)
    need(0<=extra<=rule["toe_limit_mm"] and p[:,1].min()<a[0,1] and extra>0,"invalid tip")
    y=p[:,1]
    scale=length/(a[-1,1]-a[0,1])
    new_y=np.interp(y,np.r_[y.min(),a[:,1]],np.r_[front,target])+np.maximum(0,y-a[-1,1])*scale
    out[:,1]=new_y
    sx=((spans[:,1]-spans[:,0]).max()+4)/number(rule["inner_width_mm"])
    need(.55<sx<1.65,"implausible width ratio")
    mid=np.interp(new_y,levels,np.interp(np.clip(levels,levels[9],levels[-9]),levels,cx))
    out[:,0]=mid+sx*(p[:,0]-np.sign(x[:,0].mean())*np.interp(y,a[:,1],a[:,2]))
    seat=np.interp(y,a[:,1],a[:,3])
    base=np.interp(new_y,levels,low)-4
    dz=p[:,2]-seat
    # Keep sole and heel on one ground plane when the target stance changes.
    floor=p[:,2].min()
    ground=low.min()-4-(a[1,3]-floor)*sx
    depth=np.maximum(seat-floor,1e-6)
    out[:,2]=base+dz*np.where(dz<0,(base-ground)/depth,sx)
    if rule["coverage"]=="closed":
        # Closed shoes need room for the instep before local contact projection.
        # Align the shaft about the target ankle rather than the rear of the insole.
        ankle=x[x[:,2]>np.quantile(x[:,2],.93)]
        back=number(rule["heel_counter_mm"])
        front=number(rule["tongue_mm"])
        need(front<back,"invalid ankle opening")
        lower=max(ankle[:,1].min()-17,x[:,1].max()-length*.50)
        upper=x[:,1].max()+12
        u=blend((dz-2)/49)
        shaft=upper+(y-back)*max(sx,(upper-lower)/(back-front))
        # Keep the toe box in the insole frame, even on feet with a tall instep.
        need(a[1,1]<front,"tongue must start behind forefoot")
        rear=blend((y-a[1,1])/(front-a[1,1]))
        out[:,1]=new_y+(shaft-new_y)*u*rear
        top=low.min()+length*rule["rise"]+12+(p[:,2]-a[-1,3])*sx
        out[:,2]+=u*(top-out[:,2])
        lift=number(rule.get("toe_lift_mm",0))
        if lift:
            # Platform outsole and embedded sockliner move together, including long triangles.
            counter=blend((y-front)/(back-front))
            out[:,1]=new_y+(shaft-new_y)*np.maximum(blend((p[:,2]-15)/105)*rear,counter)
            out[:,2]=low.min()-9+(p[:,2]-a[1,3])*sx+lift*blend((dz+1)/16)
            return out
        # Preserve the low tread as the foot changes from a pump to a flatter stance.
        weight=1-blend((dz+22)/19)
        rest=ground+(p[:,2]-floor)*sx
        out[:,2]+=weight*(rest-out[:,2])-4*(1-blend(dz/14))
        if contact and "shaft" in rule:
            # Follow the actual calf centre and radius through the boot lining.
            shin,tri=contact
            rings=np.array(rule["shaft"])
            source_z=p[:,2]
            levels=np.linspace(max(ankle[:,2].min(),low.min()+86),out[:,2].max(),22)
            curves=lab.edge_sets(shin[:,[0,2,1]],tri)
            bounds=np.array([footwear.spans(curves,z) for z in levels])
            t=blend((source_z-30)/65)
            for axis in (0,1):
                lo,hi=bounds[:,2*axis:2*axis+2].T
                mid=np.interp(out[:,2],levels,(lo+hi)/2)
                radius=np.interp(out[:,2],levels,(hi-lo)/2)+7
                origin=np.interp(source_z,rings[:,0],rings[:,1+axis])
                if axis==0:origin*=np.sign(x[:,0].mean())
                width=np.interp(source_z,rings[:,0],rings[:,3+axis])
                anchored=mid+(p[:,axis]-origin)*np.maximum(sx,radius/width)
                out[:,axis]+=t*(anchored-out[:,axis])
    return out


def field(points,delta,vertices,radius):
    # Gaussian smoothing on a regular lattice. UV splits and adjacent trims share one field.
    origin=np.minimum(points.min(0),vertices.min(0))
    step=radius*.62
    q=(points-origin)/step+1
    v=(vertices-origin)/step+1
    shape=np.maximum(q.max(0),v.max(0)).astype(int)+3
    need(np.prod(shape.astype(float))<3e6,"check footwear units")
    grid=np.zeros((*shape,4))
    pressure=.05+np.linalg.norm(delta,axis=1)**2
    np.add.at(grid,tuple(np.rint(q).astype(int).T),np.c_[delta,np.ones(len(delta))]*pressure[:,None])
    for axis in range(3):
        src=np.moveaxis(grid,axis,0)
        out=src.copy()
        for i in range(1,6):
            weight=np.exp(-.5*(i*.62)**2)
            out[i:]+=weight*src[:-i]
            out[:-i]+=weight*src[i:]
        src[:]=out
    d=v.astype(int)
    frac=v-d
    res=np.zeros((len(v),4))
    for offset in np.ndindex(2,2,2):
        w=np.prod(np.where(offset,frac,1-frac),axis=1)
        res+=grid[tuple((d+offset).T)]*w[:,None]
    return res[:,:3]/np.maximum(res[:,3:],1.)


def oriented(raw,p,faces):
    # Keep a positive projected area on narrow triangles. Share the constraint across UV cuts.
    _,first,inverse=np.unique(raw,axis=0,return_index=True,return_inverse=True)
    inverse=inverse.ravel()
    tri=inverse[faces]
    q=p[first].copy()
    a,b,c=raw[faces].transpose(1,0,2)
    normals=np.cross(b-a,c-a)
    area=np.linalg.norm(normals,axis=1)
    need(np.all(area>1.e-9),"degenerate library triangle")
    normals/=area[:,None]
    for _ in range(35):
        a,b,c=q[tri].transpose(1,0,2)
        gap=.085*area-(normals*np.cross(b-a,c-a)).sum(1)
        bad=gap>1.e-6
        if not bad.any():break
        pts=q[tri[bad]]
        grad=np.cross(np.roll(pts,-1,axis=1)-np.roll(pts,1,axis=1),normals[bad,None])
        delta=grad*(gap[bad]/np.maximum((grad**2).sum((1,2)),1e-12))[:,None,None]
        idx=tri[bad].ravel()
        np.add.at(q,idx,delta.reshape(-1,3)/np.bincount(idx)[idx,None])
    return q[inverse]


def solve(foot,shoe,rule,margin,contact=None):
    x,f=contact or foot
    raw,faces=shoe
    p=align(raw,foot,rule,contact)
    if "insole" in rule:
        p[:,2]-=(margin-3)*blend((x[:,2].min()+10-p[:,2])/10)
    # Oblique sections follow the forefoot, arch and ankle, including hidden toes.
    axis=np.array([0.,1.,.72])
    axis/=np.linalg.norm(axis)
    frame=np.stack(([1.,0.,0.],axis,np.cross([1.,0.,0.],axis)),1)
    body=x@frame
    levels=np.arange(body[:,1].min()+.1,body[:,1].max()-.1,1.5)
    edges=footwear.body_sections.edge_sets(body,f)
    a=np.arange(48)*np.pi/24
    dirs=np.stack((np.cos(a),np.sin(a)),axis=1)
    support=np.array([(np.vstack(footwear.body_sections.sections(edges,y))@dirs.T).max(0)
                      for y in levels])
    sides=np.sort(np.vstack([faces[:,[i,i-1]] for i in range(3)]),axis=1)
    sides=np.unique(sides,axis=0)
    sides=sides[np.linalg.norm(p[sides[:,0]]-p[sides[:,1]],axis=1)>6]
    long_edges=sides[np.linalg.norm(p[sides[:,0]]-p[sides[:,1]],axis=1)>17]
    anchors=np.repeat(long_edges,4,axis=0)
    fractions=np.tile([.18,.34,.66,.82],len(long_edges))[:,None]
    for i in range(16):
        centers=p[faces].mean(1)
        extra=p[anchors[:,0]]*(1-fractions)+p[anchors[:,1]]*fractions
        query=np.vstack((p,centers,p[sides].mean(1),extra))
        z=query@frame
        active=(z[:,1]>=levels[0]-margin)&(z[:,1]<=levels[-1]+margin)
        z=z[active]
        need(len(z),"shoe not near foot")
        # Accumulate directional support one direction at a time to bound memory.
        gap=np.full(len(z),-np.inf)
        side=np.zeros(len(z),int)
        for j,(dx,dz) in enumerate(dirs):
            g=z[:,0]*dx+z[:,2]*dz-np.interp(z[:,1],levels,support[:,j])
            side[g>gap]=j
            np.maximum(gap,g,out=gap)
        push=np.maximum(0,margin-gap)
        if push.max()<.15:
            break
        delta=dirs[side]*np.minimum(push,3.5)[:,None]
        force=np.zeros_like(query)
        force[active]=delta@frame[:,[0,2]].T
        # A long chord can cut through a toe while both endpoints clear it.
        # Transport contact back to the actual endpoints, keeping split seams together.
        if len(anchors):
            impulse=force[-len(anchors):]
            close=np.linalg.norm(impulse,axis=1)>.1
            target=anchors[close].ravel()
            share=np.c_[1-fractions[close],fractions[close]]
            shift=(impulse[close,None]*share[:,:,None]*1.6).reshape(-1,3)
            query=np.vstack((query,p[target]))
            force=np.vstack((force,shift))
        p+=field(query,force,p,max(5,11-i))*.84
    return oriented(raw,p,faces)
