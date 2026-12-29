"""Fixed topology Blender deformation. Input and output are confined to a queue staging directory."""
import json
from pathlib import Path
import sys
import numpy as np


def deform(xyz,op):
    from mathutils import Euler
    shift=np.asarray(op["shift"])/1000
    pivot=np.asarray(op["pivot"])/1000
    radius=op["radius"]/1000
    linear=np.array(Euler(tuple(np.deg2rad(op["rotate"])),"XYZ").to_matrix()) @ np.diag(op["scale"])
    relative=xyz-pivot
    displacement=relative@(linear-np.eye(3)).T+shift
    weight=np.ones(len(xyz))
    grad=np.zeros_like(xyz)
    if radius:
        t=np.maximum(0,1-np.sum(relative**2,axis=1)/radius**2)
        weight=t**3
        grad=-6*relative*t[:,None]**2/radius**2
    jac=(np.eye(3)+weight[:,None,None]*(linear-np.eye(3))
         +displacement[:,:,None]*grad[:,None,:])
    if np.linalg.det(jac).min()<.35:
        raise ValueError("brush locally folds or excessively compresses mesh")
    return xyz+displacement*weight[:,None],jac


def main(folder):
    import bpy
    request=json.loads((folder/"brush.json").read_text(encoding="utf8"))
    with np.load(folder/"input.npz",allow_pickle=False) as data:
        vertices=data["vertices"]
        tri=data["triangles"]
    xyz=vertices[:,:3].astype(float)
    target,jac=deform(xyz,request["op"])
    for item in request["op"]["pendants"]:
        anchor=np.array([item["anchor"]])/1000
        moved,_=deform(anchor,request["op"])
        group=item["ids"]
        target[group]=xyz[group]+(moved-anchor)
        jac[group]=np.eye(3)
    mesh=bpy.data.meshes.new("ZZMI source")
    mesh.from_pydata(xyz.tolist(),[],tri.tolist())
    mesh.update()
    obj=bpy.data.objects.new("Sculpt",mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.shape_key_add(name="Basis")
    key=obj.shape_key_add(name="Proportional correction")
    key.data.foreach_set("co",target.astype("f").ravel())
    key.value=1
    deps=bpy.context.evaluated_depsgraph_get()
    evaluated=obj.evaluated_get(deps)
    result=evaluated.to_mesh()
    if len(result.vertices)!=len(xyz) or len(result.polygons)!=len(tri):
        raise ValueError("topology changed")
    pos=np.empty_like(vertices[:,:3],order="C")
    result.vertices.foreach_get("co",pos.ravel())
    evaluated.to_mesh_clear()
    def unit(v):
        return v/np.maximum(1e-12,np.linalg.norm(v,axis=1,keepdims=True))
    moved=np.any(pos!=xyz,axis=1)
    vertices[:,:3]=pos
    if vertices.shape[1]==10:
        n=unit(np.einsum("nji,nj->ni",np.linalg.inv(jac),vertices[:,3:6]))
        t=np.einsum("nij,nj->ni",jac,vertices[:,6:9])
        t=unit(t-n*(n*t).sum(1,keepdims=True))
        vertices[moved,3:6]=n[moved]
        vertices[moved,6:9]=t[moved]
    np.save(folder/"edited.npy",vertices,allow_pickle=False)
    (folder/"blender.json").write_text(json.dumps(dict(version=bpy.app.version_string,
        vertices=len(vertices),triangles=len(tri),moved=int(moved.sum()),key=key.name)),encoding="utf8")


if __name__=="__main__":
    main(Path(sys.argv[sys.argv.index("--")+1]))
