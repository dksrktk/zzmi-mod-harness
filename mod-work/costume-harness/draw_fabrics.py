"""Check independently mapped ZZMI fabric zones on direct SetTextures draws."""
import re
import numpy as np
from PIL import Image
from common import child, indexed, load, need, number, sha
import mesh_checks
import panel

MAPS=("Diffuse","NormalMap","LightMap","MaterialMap")


def pixels(file,size):
    with Image.open(file) as image:
        return np.asarray(image.convert("RGBA").resize(size))


def verify(c,found,materials,layout,mod,ini):
    table=panel.sections(ini)
    expected={pid for pid,row in found.items() if row.get("split_required")}
    selected={}
    for key,row in found.items():
        if row.get("selected"):
            assets=indexed(load(row["manifest"])["results"],"id")
            selected[key]=assets[row["selected"]]["maps"]
    verified=set()
    used=set()
    diffuse={}
    for material in materials:
        for entry in material.get("fabric_draws",[]):
            pid=entry["zone"]
            row=found[pid]
            need(pid in expected and row["part"]==material["id"] and
                 entry["selection"]==row["selected"],"wrong part or fabric for "+pid)
            command=entry["draw"].lower()
            draws=[d for d in layout["draws"] if d["part"]==row["part"] and
                   command==f"drawindexed = {d['count']}, {d['first']}, {d['base']}"]
            need(len(draws)==1,"unresolved or ambiguous zone draw")
            draw=draws[0]
            section=draw["section"].lower()
            lines=table[section]
            need(lines.count(command)==1 and (section,command) not in used,"duplicate fabric draw")
            used.add((section,command))
            pos=lines.index(command)
            need(pos>=5 and lines[pos-1]==r"run = commandlist\zzmi\settextures","missing SetTextures")
            block=lines[pos-5:pos-1]
            for kind in MAPS:
                prefix="resource\\zzmi\\"+kind.lower()+" = ref "
                refs=[s[len(prefix):] for s in block if s.startswith(prefix)]
                need(len(refs)==1,"unexpected texture binding")
                record=entry["maps"][kind]
                name=record["name"]
                need([s for s in table[refs[0]] if s.startswith("filename")]==
                     ["filename = "+name.lower()],"texture reference mismatch")
                path=child(mod,name)
                need(sha(path)==record["sha"],"texture changed")
                with Image.open(path) as im:
                    image=np.asarray(im.convert("RGBA"))
                    size=im.size
                need(np.ptp(image,axis=(0,1)).any(),"constant zone map")
                if kind=="Diffuse":
                    need(diffuse.setdefault(record["sha"],row["selected"])==row["selected"],
                         "distinct fabrics still share diffuse")
                    continue
                original=pixels(selected[pid][kind],size).astype("f")
                if "blend" in entry:
                    other=entry["blend"]
                    fraction=number(other["weight"])
                    need(0<fraction<1,"invalid blend")
                    original=(1-fraction)*original+fraction*pixels(selected[other["zone"]][kind],size)
                need(np.array_equal(original.astype("uint8"),image),"fabric channel mismatch: "+pid+"/"+kind)
            resource=entry["uv_resource"].lower()
            need(any("vb1 = "+resource in section_lines for section_lines in table.values()),"unbound UV stream")
            filename=child(mod,entry["uv_file"])
            stream=table[resource]
            need("filename = "+filename.name.lower() in stream and "stride = 24" in stream,
                 "expected 24-byte ZZMI texcoord stream")
            ids,_,_=mesh_checks.geometry(mod,draw,1)
            uv=np.memmap(filename,"u1",mode="r").reshape(-1,24)[ids,4:8].copy().view("<f2").astype(float)
            need(np.isfinite(uv).all() and np.linalg.matrix_rank(uv-uv[0])==2,"degenerate zone UV")
            verified.add(pid)
            c.test("H06","direct fabric/"+pid,True,dict(section=section,draw=command,maps=entry["maps"]))
    need(verified==expected,"missing material draws: "+str(sorted(expected-verified)))
    return verified
