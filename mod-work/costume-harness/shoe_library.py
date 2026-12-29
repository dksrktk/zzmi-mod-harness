"""Cache actual library meshes via the shared Blender queue. Arguments are entry/module then optional part IDs."""
import sys
from pathlib import Path
import json
import numpy as np
import bpy

here=Path(__file__).resolve().parent
entry,module=sys.argv[sys.argv.index("--")+1].split("/")
folder=here.parents[1]/"asset-library/reusable-parts/entries"/entry
manifest=json.loads((folder/"manifest.json").read_text("utf-8-sig"))
record=next(x for x in manifest["modules"] if x["id"]==module and x["category"]=="신발")
ids=sys.argv[sys.argv.index("--")+2:] or record["parts"]
if not ids or not set(ids)<=set(record["parts"]):
    raise ValueError("unknown shoe part")
names=[next(x for x in manifest["parts"] if x["id"]==k)["object"] for k in ids]
with bpy.data.libraries.load(str(folder/manifest["blend"]),link=False) as (src,dst):
    if not all(n and n in src.objects for n in names):
        raise ValueError("indexed only, use the actual source draws")
    dst.objects=names
points=[]
faces=[]
for obj in dst.objects:
    mesh=obj.data
    mesh.calc_loop_triangles()
    faces.extend(np.asarray([list(t.vertices) for t in mesh.loop_triangles])+len(points))
    points.extend([list(obj.matrix_world@p.co) for p in mesh.vertices])
p=np.asarray(points)
f=np.asarray(faces)
if "X 반전" in manifest["coordinates"] or "X reflected" in manifest["coordinates"]:
    p[:,0]*=-1
    f=f[:,::-1]
out=here.parent/"footwear-checks/library"
out.mkdir(exist_ok=True,parents=True)
name=out/(entry+"--"+module+".npz")
with name.open("xb") as stream:
    np.savez(stream,p=p,f=f,parts=ids,library=entry+"/"+module)
print(name,p.shape,f.shape,p.min(0),p.max(0))
