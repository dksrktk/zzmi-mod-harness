"""Fit footwear in the target character's stance. Coordinates are game XYZ in mm."""
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import numpy as np
from common import ROOT, Checks, child, load, need, number, save, sha, tree
import footwear
import mesh_checks
import shoe_surface

lab=footwear.body_sections


def smooth(x,sigma):
    radius=int(3*sigma)
    weights=np.exp(-.5*(np.arange(-radius,radius+1)/sigma)**2)
    padded=np.pad(x,((radius,radius),(0,0)),mode="edge")
    return np.column_stack([np.convolve(row,weights/weights.sum(),"valid") for row in padded.T])


def ease(v):
    t=np.clip(v,0,1)
    return t*t*(3-2*t)


def bounds(cuts):
    return np.array([[x.min(),x.max(),z.min(),z.max()] for x,z in [p.T for p in cuts]])


def loft(foot,donor,old,rule,margin):
    # Refit the existing seam-to-seam rings as a last, with a separate curved sole.
    x,f=foot
    ref,rf=donor
    ground=number(rule["sole_z_mm"])
    extra=number(rule["extension_mm"])
    toe=x[:,1].min()
    heel=x[:,1].max()
    length=heel-toe
    need(0<extra<rule["toe_limit_mm"] and ground<x[:,2].min(),"invalid toe or ground")
    front=toe-extra
    # Scale the donor profile to the new length, reserving room for the actual forefoot.
    levels=np.linspace(toe+.5,heel-.5,100)
    skin=lab.edge_sets(x,f)
    cuts=bounds([np.vstack(lab.sections(skin,y)) for y in levels])
    width=cuts[:,1]-cuts[:,0]
    ball=levels[np.argmax(width[:55])]
    rear=heel+margin+3
    donor_length=np.ptp(ref[:,1])
    scale=(rear-front)/donor_length
    edge=lab.edge_sets(ref,rf)
    ys=ref[:,1].min()+np.linspace(.005,.53,58)*donor_length
    last=bounds([np.vstack(lab.sections(edge,y)) for y in ys])
    ry=front+(ys-ref[:,1].min())*scale
    dz=(last[:,3]-last[:,2])*scale
    sole=smooth(cuts[:,2:3],3)[:,0]-margin-3
    sole=np.maximum(ground,sole)
    sole[levels<ball]=ground
    sole=smooth(sole[:,None],3)[:,0]
    # Upturned toe clears the ground, the ball and heel are the load points.
    def bottom(y):
        return np.interp(y,levels,sole)+ease((ball-y)/(ball-front))**3*margin
    rows,cols=old.shape[:2]
    rim=old[-1].copy()
    center=rim[:-1,0].mean()
    ang=np.linspace(-np.pi,np.pi,cols)[None,:]
    rim[:,0]=center+(rim[:,0]-center)*.58+np.sin(ang[0])*.42*np.ptp(rim[:,0])/2
    t=np.linspace(0,1,rows)[:,None]
    # Anchor the heel counter, vamp and fastening to the existing ankle opening.
    gap=rim[:,2]-bottom(rim[:,1])
    h=t*gap[None,:]
    rise=np.maximum.accumulate(dz)
    need(rise.max()>0 and gap[cols//2]>rise.max(),"donor exceeds the ankle opening")
    fy=np.interp(h[:,cols//2],np.r_[0,rise],np.r_[front,ry])
    maxh=gap[cols//2]
    s=np.minimum(1,h[:,cols//2]/rise.max())
    fy=(1-ease((s-.68)/.32))*fy+ease((s-.68)/.32)*(front+(ball-front)*s)
    fy+=np.maximum(0,(h[:,cols//2]-rise.max())/(maxh-rise.max()))*(rim[cols//2,1]-ball)
    fy=smooth(fy[:,None],1.6)
    fy+=t**4*(rim[cols//2,1]-fy[-1,0])
    by=rear+(rim[0,1]-rear)*t**2
    y=(fy+by)/2-(by-fy)*np.cos(ang)/2
    # Lateral arc length follows the actual footprint and narrows towards the tip.
    fore=np.interp(y,ry,(last[:,1]-last[:,0])*scale)
    wx=np.clip(fore,width.max()+3*margin,width.max()+3.5*margin)
    w=wx*.5+margin*.56
    w=w*(1-.15*ease((y-ball)/(.47*length)))
    taper=1-.16*ease((ball-y)/(ball-front))
    xx=center+w*np.sin(ang)*taper*(1+.14*np.cos(ang)**2)
    weight=ease((t-.58)/.42)
    # The toe/heel endpoints already reach the opening. Blend its non-elliptical contour only.
    last_y=(rim[cols//2,1]+rim[0,1])/2-(rim[0,1]-rim[cols//2,1])*np.cos(ang)/2
    y=y+weight*(rim[:,1]-last_y)
    xx=xx*(1-weight)+rim[:,0]*weight
    z=bottom(y)+h
    return np.stack((xx,y,z),axis=2),bottom

def diffuse(points,delta,r):
    # Normalized Gaussian smoothing in the same spatial field for split seams and trims.
    xyz=points/r
    cells,group=np.unique(np.rint(xyz).astype(int),axis=0,return_inverse=True)
    n=len(cells)
    group=group.ravel()
    total=np.zeros((n,3))
    np.add.at(total,group,delta)
    counts=np.bincount(group)
    avg=total/counts[:,None]
    delta2=np.empty_like(points)
    for i in range(0,len(points),512):
        u=xyz[i:i+512]
        dist=(u*u).sum(1)[:,None]+(cells*cells).sum(1)-2*(u@cells.T)
        weights=np.exp(-.5*dist)
        delta2[i:i+512]=(weights@avg)/weights.sum(1)[:,None]
    return delta2


def correct(foot,grid,bottom,margin):
    p,f=foot
    pos=p[:,[0,2,1]].copy()
    pos[:,1]-=bottom(p[:,1])
    h=grid[:,:,2]-bottom(grid[:,:,1])
    lv=np.arange(pos[:,1].min()+.3,pos[:,1].max()-.2,1.5)
    edges=lab.edge_sets(pos,f)
    a=np.arange(72)*np.pi/36
    dirs=np.stack((np.cos(a),np.sin(a)),axis=1)
    support=smooth(np.stack([(np.vstack(lab.sections(edges,val))@dirs.T).max(0) for val in lv]),2)
    u=grid.copy()
    pts=grid.reshape(-1,3)
    limits=np.array([np.interp(h.ravel(),lv,row) for row in support.T]).T
    for i in range(8):
        y=u.reshape(-1,3)
        gaps=y[:,:2]@dirs.T-limits
        best=gaps.max(1)
        weight=ease((h.ravel()-1)/6)
        diff=np.maximum(margin-best,0)*weight
        if diff.max()<.15:break
        direction=dirs[gaps.argmax(1)]
        delta=np.c_[direction*diff[:,None],np.zeros(len(y))]
        y+=diffuse(pts,delta,max(4,10-i))*1.4
        y[:,2]=bottom(y[:,1])+h.ravel()
    return u

def unit(v):
    return v/np.maximum(1e-12,np.linalg.norm(v,axis=-1,keepdims=True))


def ribbon(edge,original,radius):
    # Parallel transport along the new upper/lower seam. Match the original winding.
    tangent=unit(np.gradient(edge,axis=0))
    tangent[0]=tangent[-1]=unit(edge[1]-edge[-2])
    v=np.empty_like(tangent)
    v[0]=unit(np.cross(tangent[0],np.eye(3)[np.argmin(abs(tangent[0]))]))
    for i,d in enumerate(tangent[1:],1):
        v[i]=unit(v[i-1]-d*(d@v[i-1]))
    u=np.cross(tangent,v)
    # Distribute the residual rotation along the loop so both UV seams meet.
    twist=np.arctan2(u[-1]@v[0],v[-1]@v[0])
    a=np.linspace(0,2*np.pi,original.shape[1])[None,:,None]+np.linspace(0,twist,len(edge))[:,None,None]
    ring=edge[:,None]+radius*(v[:,None]*np.cos(a)+u[:,None]*np.sin(a))
    ring[-1]=ring[0]
    ring[:,-1]=ring[:,0]
    return ring


def patch(grid,uv):
    a,b=uv.T*(np.array(grid.shape[:2])-1)[:,None]
    i=np.minimum(a.astype(int),len(grid)-2)
    j=np.minimum(b.astype(int),grid.shape[1]-2)
    s,t=(a-i)[:,None],(b-j)[:,None]
    return ((1-s)*((1-t)*grid[i,j]+t*grid[i,j+1])+
            s*((1-t)*grid[i+1,j]+t*grid[i+1,j+1]))


def anchor_strip(grid,old,strip):
    # Locate the source decoration on its host grid; do not project it onto the foot.
    # Iterative closest parameter search keeps duplicate tip vertices together.
    cols=strip.shape[1]
    strip=strip.reshape(-1,3)
    d=old.reshape(-1,3)
    nearest=np.argmin(((strip[:,None]-d)**2).sum(2),axis=1)
    uv=np.stack(np.unravel_index(nearest,old.shape[:2]),1)/(np.array(old.shape[:2])-1)
    for _ in range(7):
        p=patch(old,uv)
        jac=np.stack([(patch(old,np.clip(uv+b,0,1))-patch(old,np.clip(uv-b,0,1)))/.0002
                      for b in np.eye(2)*1.e-4],axis=2)
        uv=np.clip(uv+(np.linalg.pinv(jac)@(strip-p)[:,:,None])[:,:,0],0,1)
    gap=np.linalg.norm(strip-patch(old,uv),axis=1)
    need(gap.max()<5,"decoration not attached to source")
    # Reconstruct interior samples across each ribbon between its two edges.
    # Independent projections can swap the last two vertices at a pointed end.
    rows_uv=uv.reshape(-1,cols,2)
    uv=np.linspace(rows_uv[:,0],rows_uv[:,-1],cols,axis=1).reshape(-1,2)
    gap=np.repeat(gap.reshape(-1,cols).mean(1),cols)
    dv,du=np.gradient(grid,axis=(0,1))
    return patch(grid,uv)+unit(patch(unit(np.cross(du,dv)),uv))*np.maximum(gap,.6)[:,None]


def sole_height(p,tri,xy):
    # Vertical intersection with the real triangulated insole, including its curved arch.
    a,b,c=p[tri].transpose(1,0,2)
    axes=np.stack((b-a,c-a),axis=2)
    good=abs(np.linalg.det(axes[:,:2]))>1.e-7
    inv=np.linalg.inv(axes[good,:2])
    a=a[good]
    out=[]
    for pt in xy:
        uv=np.einsum("ijk,ik->ij",inv,pt-a[:,:2])
        ids=np.flatnonzero((uv.min(1)>=-1.e-5)&(uv.sum(1)<=1.00001))
        need(len(ids),"heel extends outside the sole")
        i=ids[0]
        out.append(a[i,2]+axes[good][i,2]@uv[i])
    return np.array(out)


def rows(binding):
    first,n,m=binding
    need(first>=0 and n>0 and m>1,"invalid patch layout")
    return np.arange(first,first+n*m).reshape(n,m)


def faces_in(f,ids):
    part=np.isin(f,ids)
    need(not np.any(part.any(1)!=part.all(1)),"patch splits a connected face")
    faces=f[part.all(1)]
    need(len(faces)>0,"absent shoe patch")
    return faces


def fit_side(p,f,foot,donor,parts,rule,margin):
    upper,sole,heel=(rows(parts[k]) for k in ("upper","sole","heel"))
    need(upper.shape[1]==sole.shape[1] and upper.shape[1]%2==1,"expected seam-duplicated rings")
    old=p[upper]
    need(np.allclose(old[:,0],old[:,-1],atol=.001) and
         np.allclose(old[0],p[sole[-1]],atol=.001),"wrong sole or opening seam")
    need(old[0,0,1]>old[0,upper.shape[1]//2,1],"ring must start at back")
    grid,bottom=loft(foot,donor,old,rule,margin)
    grid=correct(foot,grid,bottom,margin)
    grid[:,-1]=grid[:,0]
    p[upper]=grid
    g=np.linspace(0,1,len(sole))[:,None,None]
    base=g*grid[0]+(1-g)*grid[0,:-1].mean(0)
    base[:,:,2]=bottom(base[:,:,1])
    p[sole]=base
    p[sole[-1]]=grid[0]
    counter=p[heel]
    h0=counter[0,:,2].mean()
    h1=counter[-1,:,2].mean()
    need(h1>h0 and np.ptp(counter[-1,:,2])<.01,"heel ring not level")
    seat=sole_height(p,faces_in(f,sole),counter[-1,:,:2])
    need((seat>h0).all(),"invalid heel seat")
    p[heel,2]=h0+(counter[:,:,2]-h0)/(h1-h0)*(seat-h0)
    if "band" in parts:
        band=rows(parts["band"])
        p[band]+=grid[-len(band):]-old[-len(band):]
    for key,index in (("piping",-1),("welt",0)):
        if key in parts:
            ids=rows(parts[key])
            radius=np.median(np.linalg.norm(p[ids]-old[index,:,None,:],axis=2))
            need(.05<radius<10,"invalid piping radius")
            if key=="welt":
                radius=min(radius,number(rule["welt_mm"]))
            p[ids]=ribbon(grid[index],p[ids],radius)
    for strip in parts.get("strips",[]):
        ids=rows(strip)
        p[ids]=anchor_strip(grid,old,p[ids]).reshape(*ids.shape,3)
    return grid


BLEND=np.dtype([("w","<4f"),("i","<4I")])


def update_frame(pos,uv,ids,faces):
    # Same tangent convention as the ZZMI exporter. Weld UV splits within a patch only.
    p=pos[ids,:3].astype(float)
    f=np.searchsorted(ids,faces)
    ab,ac=(p[f[:,1:]]-p[f[:,:1]]).transpose(1,0,2)
    normal=np.cross(ab,ac)
    need(np.linalg.norm(normal,axis=1).min()>1.e-12,"collapsed triangle")
    st=uv[ids,4:8].copy().view("<f2").astype(float)
    a,b=(st[f[:,1:]]-st[f[:,:1]]).transpose(1,0,2)
    t=ab*b[:,1:]-ac*a[:,1:]
    t*=np.sign(a[:,0:1]*b[:,1:]-a[:,1:]*b[:,0:1])
    _,weld=np.unique(np.round(p,7),axis=0,return_inverse=True)
    weld=weld.ravel()
    def avg(values):
        result=np.zeros_like(p)
        np.add.at(result,weld[f].ravel(),np.repeat(unit(values),3,axis=0))
        return unit(result[weld])
    n=avg(normal)
    t=avg(t)
    t=unit(t-n*(n*t).sum(1)[:,None])
    used=np.unique(f)
    need(np.min(np.linalg.norm(n[used],axis=1))>.99 and
         np.min(np.linalg.norm(t[used],axis=1))>.99,"invalid tangent basis")
    facing=(n[f].mean(axis=1)*unit(normal)).sum(axis=1)
    need(facing.min()>0,"inconsistent face normals "+str(int(ids[0]))+" "+str(facing.min()))
    packed=uv.shape[1]==24 and np.allclose(uv[ids[used],8:14].copy().view("<f2"),
                                           pos[ids[used],3:6],atol=.001)
    pos[ids[used],3:6]=n[used]
    pos[ids[used],6:9]=t[used]
    if packed:
        uv[ids[used],8:14]=n[used].astype("<f2").view("u1")


def rig(points,skin,weights):
    # Derive joints from this foot's loaded palette. Keep the heel rigid and blend at the ball.
    def main(mask):
        need(mask.any(),"incomplete foot rig")
        return np.bincount(weights["i"][mask].ravel().astype(int),weights["w"][mask].ravel()).argmax()
    x,y,z=skin.T
    toe=main(y<np.quantile(y,.12))
    ankle=main((y>np.quantile(y,.8))&(z<np.quantile(z,.85)))
    leg=main(z>np.quantile(z,.98))
    need(len({toe,ankle,leg})==3,"expected separate ankle, toe and calf bones")
    def center(joint):
        w=(weights["w"]*(weights["i"]==joint)).sum(1)
        transition=abs(w-.5)<.15
        need(transition.any(),"missing joint transition")
        return np.median(skin[transition],axis=0)
    ball,pivot=center(toe),center(leg)
    t=ease(.5+(ball[1]-points[:,1])/(np.ptp(y)*.18))
    l=ease(.5+(points[:,2]-pivot[2])/(np.ptp(z)*.86))
    result=np.zeros(len(points),dtype=BLEND)
    result["w"][:,:3]=np.stack(((1-t)*(1-l),t,(1-t)*l),axis=1)
    result["i"][:,:3]=[ankle,toe,leg]
    return result,(ball,pivot,int(toe),int(leg))


def inspect_motion(foot,skin_w,shoe,shoe_w,rigging):
    ball,pivot,toe,leg=rigging
    def move(points,w,flex,bend):
        def influence(joint):
            return (w["w"]*(w["i"]==joint)).sum(1)[:,None]
        rotated=footwear.rotate(points,pivot,bend)
        bent=footwear.rotate(footwear.rotate(points,ball,flex),pivot,bend)
        return rotated+(bent-rotated)*influence(toe)+(points-rotated)*influence(leg)
    poses=[]
    for flex,bend in [(0,0),(15,0),(-15,0),(30,0),(0,15),(0,-15),(20,-15),(-10,15)]:
        a,f=foot
        b,g=shoe
        hits,_,_=mesh_checks.crossings(move(b,shoe_w,flex,bend),g,move(a,skin_w,flex,bend),f)
        poses.append(dict(toe=flex,ankle=bend,crossings=hits))
    return dict(pivots_mm=[ball.tolist(),pivot.tolist()],joints=[toe,leg],synthetic=poses)


def patch_list(parts):
    for name in ("upper","sole","heel","band","piping","welt"):
        if name in parts:
            yield rows(parts[name]).ravel()
    for strip in parts.get("strips",[]):
        yield rows(strip).ravel()


def inspect_upper(grid):
    # The old shoe can already fold through itself. Test outward orientation on the new last.
    angle=np.linspace(-np.pi,np.pi,grid.shape[1])
    mid=(angle[1:]+angle[:-1])/2
    outward=np.stack((np.sin(mid),-np.cos(mid)),1)
    a,b,c,d=grid[:-1,:-1],grid[:-1,1:],grid[1:,:-1],grid[1:,1:]
    faces=[unit(np.cross(b-a,c-a)),unit(np.cross(c-d,b-d))]
    return min(float((n[:,:,:2]*outward).sum(2).min()) for n in faces)


LIBRARY=ROOT.parent/"footwear-checks/library"


def library(rule):
    key=rule["library"]
    profile=load(LIBRARY/"lasts.json")[key]
    path=child(LIBRARY,key.replace("/","--")+".npz")
    need(sha(path)==profile["sha256"],"changed library shoe")
    with np.load(path,allow_pickle=False) as data:
        need(str(data["library"])==key,"shoe identity mismatch")
        p=data["p"].astype(float)*1000
        f=data["f"].reshape(-1,3)
    need(p.shape[1]==3 and np.isfinite(p).all() and f.dtype.kind in "iu" and f.min()>=0
         and f.max()<len(p) and np.all(np.ptp(np.sign(p[f,0]),axis=1)==0),"invalid library geometry")
    need(rule.get("coverage",profile["coverage"])==profile["coverage"],"wrong upper type")
    # A verified internal fan can seal the leg opening in donors that hide the calf.
    # The source indices stay intact. Never infer removable faces from collisions.
    for cap in profile.get("lining_caps",[]):
        hub=cap["center"]
        take=(f==hub).any(1)
        a,b,c=p[f[take]].transpose(1,0,2)
        ring=f[take]
        _,counts=np.unique(ring[ring!=hub],return_counts=True)
        need(take.sum()==cap["faces"] and np.all(counts==2) and p[hub,2]>0 and
             np.all(unit(np.cross(b-a,c-a))[:,2]>.7),"unverified lining cap")
        f=f[~take]
    need(rule.get("library_sha256",profile["sha256"])==profile["sha256"],"changed library binding")
    return (p,f),{**profile,**rule,"library_sha256":profile["sha256"]}


def skin_rig(p,foot,weights,base,shaft_start=None):
    # Skin barycentrics only for contact areas. Keep the remote sole and heel rigid.
    ac=mesh_checks.accelerator()
    x,f=foot
    mesh=ac.tree(ac.vec(x),f)
    _,idx,uv=ac.nearest(mesh,ac.vec(p))
    need((idx>=0).all(),"unmapped shoe rig")
    tri=f[idx]
    bary=np.c_[uv,1-uv.sum(1)]
    near=np.einsum("ij,ijk->ik",bary,x[tri])
    influence=1-shoe_surface.blend((np.linalg.norm(p-near,axis=1)-5)/17)
    new=base.copy()
    for channel in (1,2):
        joint=base["i"][0,channel]
        w=(weights["w"]*(weights["i"]==joint)).sum(1)
        contact=np.clip((w[tri]*bary).sum(1),0,1)
        new["w"][:,channel]+=(contact-base["w"][:,channel])*influence
    new["w"][:,0]=np.maximum(0,1-new["w"][:,1:3].sum(1))
    if shaft_start is not None:
        # Carry the calf's actual twist/knee palette up the boot shaft.
        t=shoe_surface.blend((p[:,2]-shaft_start)/36)
        active=np.flatnonzero(t>0)
        joints,remap=np.unique(weights["i"],return_inverse=True)
        palette=np.zeros((len(weights),len(joints)))
        np.add.at(palette,(np.arange(len(weights))[:,None],remap.reshape(-1,4)),weights["w"])
        transfer=np.einsum("ij,ijk->ik",bary[active],palette[tri[active]])
        mix=transfer*t[active,None]
        np.add.at(mix,(np.arange(len(active))[:,None],np.searchsorted(joints,new["i"][active,:3])),
                  new["w"][active,:3]*(1-t[active,None]))
        slots=np.argsort(-mix,axis=1)[:,:4]
        values=np.maximum(0,np.take_along_axis(mix,slots,axis=1))
        new[active]=np.zeros(len(active),BLEND)
        new["i"][active,:slots.shape[1]]=joints[slots]
        new["w"][active,:slots.shape[1]]=values/values.sum(1)[:,None]
    return new


def surface(foot,skin_w,shoe,rule,margin,contact=None,contact_w=None):
    raw,tri=shoe
    p=shoe_surface.solve(foot,shoe,rule,margin,contact)
    need(np.isfinite(p).all() and np.all(p[:,0]*raw[:,0]>0),"invalid fitted shoe")
    w,rigging=rig(p,foot[0],skin_w)
    if contact_w is not None and ("shaft" in rule or number(rule.get("support_z_mm",0))>rule["ankle_z_mm"]+80):
        return p,skin_rig(p,contact,contact_w,w,rigging[1][2]+25),rigging
    return p,skin_rig(p,foot,skin_w,w),rigging


def shape(raw,p,f):
    def normals(v):
        a,b,c=v[f].transpose(1,0,2)
        return np.cross(b-a,c-a)
    original,current=normals(raw),normals(p)
    ratio=np.linalg.norm(current,axis=1)/np.maximum(np.linalg.norm(original,axis=1),1e-12)
    return dict(inverted=int(((original*current).sum(1)<=0).sum()),
                min_area_ratio=float(ratio.min()),max_area_ratio=float(ratio.max()))


def acceptable(metrics):
    return metrics["inverted"]==0 and metrics["min_area_ratio"]>.05 and metrics["max_area_ratio"]<8


def stance(foot,weights,rule,extra=None):
    """Match loaded heel rise by rotating the ankle and counter-rotating the forefoot."""
    p,f=foot
    _,(ball,pivot,toe,leg)=rig(p,p,weights)
    if "rise" not in rule:
        return foot,0.
    def turn(x,c,angles):
        y,z=(x-c)[:,1:].T
        sn,cs=np.sin(angles),np.cos(angles)
        return np.c_[x[:,0],y*cs-z*sn+c[1],y*sn+z*cs+c[2]]
    def pose(deg,points=p,wt=weights):
        a=np.radians(deg)
        tip=(wt["w"]*(wt["i"]==toe)).sum(1)
        shin=(wt["w"]*(wt["i"]==leg)).sum(1)
        return turn(turn(points,ball,-a*tip),pivot,a*(1-shin))
    def error(deg):
        q=pose(deg)
        start=q[:,1].min()
        size=np.ptp(q[:,1])
        heel=q[q[:,1]>start+size*.78,2].min()
        front=q[q[:,1]<start+size*.38,2].min()
        return heel-front-number(rule["rise"])*size
    lo,hi=-42.,15.
    need(error(lo)<=0<=error(hi),"unsupported heel angle")
    for _ in range(16):
        mid=(lo+hi)*.5
        if error(mid)>0:hi=mid
        else:lo=mid
    if extra is not None:
        points,faces,wt=extra
        return (pose(mid,points,wt),faces),mid
    return (pose(mid),f),mid


def fit_library(rule,out):
    """Pre-assembly geometry, keeping donor order for the original UVs and material groups."""
    out=Path(out).resolve()
    need(not out.exists() and ROOT.parents[1] in out.parents and "mods" not in
         {p.lower() for p in out.parts},"new work folder required")
    (p,f),rule=library(rule)
    ref=footwear.reference(rule,out)
    with np.load(rule["reference"],allow_pickle=False) as data:
        w=data["b"].copy().view(BLEND).ravel()
    need(len(w)==len(ref[0]),"missing foot weights")
    attempts=[]
    for margin in (3.,4.,5.,7.):
        pos=p.copy()
        weights=np.zeros(len(p),BLEND)
        posed={}
        checks=Checks({"H07"})
        sides={}
        for sign,key in ((-1,"-X"),(1,"+X")):
            foot=footwear.foot_for(ref,rule,sign,key)
            k=footwear.isolate(ref[0],ref[1],(ref[0][:,0]*sign>0)&(ref[0][:,2]<=rule["ankle_z_mm"]))[2]
            source=foot
            foot,angle=stance(source,w[k],rule)
            contact,idx=foot,k
            if "rise" in rule:
                limit=number(rule["support_z_mm"])
                a,b,idx=footwear.isolate(ref[0],ref[1],(ref[0][:,0]*sign>0)&(ref[0][:,2]<=limit))
                contact,_=stance(source,w[k],rule,(a,b,w[idx]))
            posed[key+"p"]=(contact[0]/1000).astype("f4")
            posed[key+"f"]=contact[1]
            posed[key+"ids"]=idx
            contact=(posed[key+"p"].astype(float)*1000,contact[1])
            foot=(contact[0][np.searchsorted(idx,k)],foot[1])
            raw,g,ids=footwear.isolate(p,f,p[:,0]*sign>0)
            v,weights[ids],rigging=surface(foot,w[k],(raw,g),rule,margin,contact,w[idx])
            pos[ids]=(v/1000).astype("f4").astype(float)*1000
            pair=(pos[ids],g)
            footwear.compare(checks,key,foot,pair,rule)
            data=inspect_motion(contact,w[idx],pair,weights[ids],rigging)
            data["ankle_adjustment_deg"]=float(angle)
            data.update(shape(raw,pos[ids],g))
            sides[key]=data
        passed=checks.result()["allowed"] and all(acceptable(s) and
               not any(r["crossings"] for r in s["synthetic"]) for s in sides.values())
        attempts.append(dict(margin_mm=margin,passed=passed,checks=sides,footwear=checks.rows["H07"]))
        if passed:break
    out.mkdir(parents=True)
    if passed:
        used,tri=np.unique(f,return_inverse=True)
        np.savez(out/"shoe.npz",p=(pos[used]/1000).astype("f4"),f=tri.reshape(-1,3),source_indices=used,
                 b=weights[used].view("u1").reshape(-1,32))
        np.savez(out/"stance.npz",**posed)
    report=dict(passed=passed,rule=rule,attempts=attempts,
                output_sha256=sha(out/"shoe.npz") if passed else None,
                stance_sha256=sha(out/"stance.npz") if passed else None)
    save(out/"shoe-fit.json",report)
    return report


def build(src,rule,out,margin):
    layout=src["mesh"]
    mod=Path(src["mod"])
    ref=footwear.reference(rule,mod)
    rings="sides" in rule
    if rings:
        path=Path(rule["donor"])
        need(path.is_absolute() and sha(path)==rule["donor_sha256"],"changed library shoe")
        with np.load(path,allow_pickle=False) as template:
            donor=template["p"][:,:3]*number(rule["donor_scale_mm"])
            df=template["f"].reshape(-1,3)
        need(df.dtype.kind in "iu" and 0<=df.min() and df.max()<len(donor)
             and np.isfinite(donor).all() and rule["donor_scale_mm"]>0,"invalid donor mesh")
    with np.load(rule["reference"],allow_pickle=False) as raw:
        weights=raw["b"].copy().view(BLEND).ravel()
    draws=[d for d in layout["draws"] if d["part"]==rule["part"]]
    need(draws and all(d["stride"]==40 and d["format"]=="R32_UINT" and d["base"]==0 and
                       d["vb"]==draws[0]["vb"] and d["ib"]==draws[0]["ib"] for d in draws),
         "need a shared ZZMI position stream and absolute triangle indices")
    vb=draws[0]["vb"]
    ib=draws[0]["ib"]
    def stream(kind):
        if kind in rule:return rule[kind]
        name=vb.lower().removesuffix("position.buf")+kind+".buf"
        matches=[k for k in src["files"] if k.lower()==name]
        need(len(matches)==1,"specify shoe "+kind+" stream")
        return matches[0]
    uvname,blend=stream("texcoord"),stream("blend")
    scale=number(layout["scale_mm"])
    pos=np.fromfile(child(mod,vb),"10f")
    p=pos[:,:3].astype(float)*scale
    faces=np.fromfile(child(mod,ib),"3I")
    uv=np.fromfile(child(mod,uvname),"u1").reshape(len(p),-1)
    need(uv.shape[1] in (20,24),"unknown ZZMI TexCoord format")
    w=np.fromfile(child(mod,blend),BLEND)
    skin=np.unique(ref[1])
    need(scale>0 and len(p)==len(uv)==len(w) and len(ref[0])==len(weights) and skin.max()<len(p)
         and np.array_equal(w[skin],weights[skin]) and np.allclose(p[skin],ref[0][skin],atol=.001),
         "reference skin or bone palette differs from the target")
    expected=np.unique(np.concatenate([mesh_checks.geometry(mod,d,scale)[0] for d in draws]))
    if not rings:
        need(not np.intersect1d(expected,skin).size,"shoe shares skin vertices")
        for d in layout["draws"]:
            if d["part"]!=rule["part"] and d["vb"]==vb:
                need(not np.intersect1d(expected,mesh_checks.geometry(mod,d,scale)[0]).size,
                     "shoe vertices shared with "+d["part"])
        if "library" in rule:
            (donor,df),rule=library(rule)
            source,indices=np.unique(df,return_inverse=True)
            need(len(source)==len(expected) and np.array_equal(
                 np.searchsorted(expected,faces_in(faces,expected)),indices.reshape(-1,3)),
                 "library template must match shoe topology")
            if not np.allclose(p[expected],donor[source],atol=.001):
                # Already assembled in the target stance. Do not apply the donor warp twice.
                rule={k:v for k,v in rule.items() if k not in ("insole","extension_mm")}
            elif "rise" in rule:
                need(False,"run fit-library and assemble the matched stance before bind")
    used=set()
    checks={}
    for sign,key in ((-1,"-X"),(1,"+X")):
        foot=footwear.foot_for(ref,rule,sign,key)
        k=footwear.isolate(ref[0],ref[1],(ref[0][:,0]*sign>0)&(ref[0][:,2]<=rule["ankle_z_mm"]))[2]
        if not rings:
            ids=expected[p[expected,0]*sign>0]
            local=faces_in(faces,ids)
            sub=np.searchsorted(ids,local)
            raw=p[ids]
            contact=foot
            idx=k
            if "support_z_mm" in rule:
                limit=number(rule["support_z_mm"])
                need(limit>=rule["ankle_z_mm"],"support must cover the ankle")
                a,b,idx=footwear.isolate(ref[0],ref[1],(ref[0][:,0]*sign>0)&(ref[0][:,2]<=limit))
                contact=(a,b)
            p[ids],w[ids],rigging=surface(foot,weights[k],(raw,sub),rule,margin,contact,weights[idx])
            pos[ids,:3]=p[ids]/scale
            if not np.array_equal(pos[ids,:3].astype(float)*scale,raw):
                update_frame(pos,uv,ids,local)
            metrics=shape(raw,pos[ids,:3].astype(float)*scale,sub)
            need(acceptable(metrics),"invalid shoe deformation "+str(metrics))
            used.update(ids)
            checks[key]=dict(vertices=len(ids),indices=ids,tri=sub,base=idx,rig=rigging,contact=contact,**metrics)
            continue
        sample=footwear.isolate(donor,df,donor[:,0]*sign>0)[:2]
        parts=rule["sides"][key]
        patches=list(patch_list(parts))
        ids=np.sort(np.concatenate(patches))
        need(len(np.unique(ids))==len(ids) and ids.min()>=len(weights) and ids.max()<len(p) and
             np.all(p[ids,0]*sign>0) and not used.intersection(ids),"wrong or overlapping shoe patches")
        main=np.concatenate([rows(parts[name]).ravel() for name in ("upper","sole","heel")])
        need(np.isin(faces_in(faces,main),expected).all(),"shoe outside the mapped draw")
        used.update(ids)
        grid=fit_side(p,faces,foot,sample,parts,rule,margin)
        facing=inspect_upper(grid)
        need(facing>0,"folded or inward upper")
        pos[ids,:3]=p[ids]/scale
        for patch_ids in patches:
            update_frame(pos,uv,patch_ids,faces_in(faces,patch_ids))
        w[ids],rigging=rig(p[ids],foot[0],weights[k])
        sub=np.searchsorted(ids,faces_in(faces,ids))
        checks[key]=dict(vertices=len(ids),outward=facing,indices=ids,tri=sub,base=k,rig=rigging)
    need(set(expected)<=used,"incomplete shoe map")
    # Only these three streams change. Generate a pre-export snapshot and check the actual copy.
    pre=out/"geometry"
    pre.mkdir()
    for d in layout["draws"]:
        for name in (d["vb"],d["ib"]):
            dst=child(pre,name)
            if not dst.exists():
                dst.parent.mkdir(exist_ok=True,parents=True)
                shutil.copyfile(child(layout["root"],name),dst)
    original=np.fromfile(child(pre,vb),"10f")
    need(len(original)==len(pos),"pre-export vertex order differs")
    selected=sorted(used)
    original[selected]=pos[selected]
    original.tofile(child(pre,vb))
    dest=out/"mod"
    shutil.copytree(mod,dest)
    pos.tofile(child(dest,vb))
    uv.tofile(child(dest,uvname))
    w.tofile(child(dest,blend))
    mesh=Checks({"H05"})
    mesh_checks.inspect_mesh(mesh,dict(layout,root=str(pre)),dest,dict(parts=[dict(id=rule["part"])]))
    need(mesh.result()["allowed"],"exported mesh failed H05")
    saved=np.fromfile(child(dest,vb),"10f")[:,:3].astype(float)*scale
    loaded=np.fromfile(child(dest,blend),BLEND)
    for sign,key in ((-1,"-X"),(1,"+X")):
        side=checks[key]
        ids=side.pop("indices")
        foot=side.pop("contact",None) or footwear.foot_for(ref,rule,sign,key)
        data=inspect_motion(foot,weights[side.pop("base")],(saved[ids],side.pop("tri")),
                            loaded[ids],side.pop("rig"))
        side.update(data)
    c=Checks({"H07"})
    footwear.audit(c,rule["part"],layout,dest,dict(footwear={rule["part"]:rule}))
    result=c.result()
    files=tree(dest)
    changed=[k for k,v in files.items() if src["files"].get(k)!=v]
    need(set(changed)<={vb,blend,uvname} and files.keys()==src["files"].keys(),"unexpected file edits")
    clear=result["allowed"] and not any(a["crossings"] for d in checks.values() for a in d["synthetic"])
    return dict(passed=clear,margin_mm=margin,checks=checks,changed=changed,files=files,
                footwear=result["checks"]["H07"],geometry=mesh.rows["H05"])


def fit(src,rule,out):
    out=Path(out).resolve()
    mod=Path(src["mod"]).resolve()
    need(not out.exists() and ROOT.parents[1] in out.parents and mod not in out.parents
         and "mods" not in {p.lower() for p in out.parts},"use a new working folder outside Mods")
    need(rule["candidate"]==src["id"] and tree(mod)==src["files"],"wrong or modified input candidate")
    need(mesh_checks.fingerprint(src["mesh"],mod)==src["reference"],"changed reference geometry")
    need(not rule.get("pose"),"bind the target skin in its actual stance")
    if "sides" in rule:
        need(rule["coverage"]=="closed" and rule["sides"].keys()=={"-X","+X"},"both closed pumps required")
    attempts=[]
    for margin in ((4.,5.,6.) if "sides" in rule else (3.,5.,7.)):
        with TemporaryDirectory(dir=out.parent) as tmp:
            stage=Path(tmp)
            result=build(src,rule,stage,margin)
            attempts.append(dict(clear=result["passed"],margin_mm=margin))
            if result["passed"]:
                need(tree(mod)==src["files"],"source changed during fitting")
                result.update(attempts=attempts,source=src["id"],rule=rule)
                save(stage/"shoe-fit.json",result)
                save(stage/"mesh.json",dict(src["mesh"],root=str(out/"geometry")))
                stage.rename(out)
                return dict(source=src["id"],work=str(out/"mod"),mesh=str(out/"mesh.json"),
                            evidence=str(out/"shoe-fit.json"),attempts=attempts)
    raise ValueError("no collision-free shoe fit: "+str(result["checks"]))
