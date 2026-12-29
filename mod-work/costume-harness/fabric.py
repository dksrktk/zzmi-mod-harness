"""Transfer one opaque, repeating cloth surface into an existing ZZMI map set."""
from pathlib import Path
import re
import shutil
import struct
import zipfile
import numpy as np
from PIL import Image
from common import ROOT, child, load, need, read, save, sha, tree

LIB = ROOT.parents[1] / "asset-library/fabrics"
KINDS = ("Diffuse", "NormalMap", "LightMap", "MaterialMap")


def choose(rule):
    need(type(rule.get("specular_mask", False)) is bool, "expected boolean specular_mask")
    terms = rule["query"].casefold().split()
    need(terms, "empty fabric query")
    candidates = []
    for a in load(LIB / "catalog.json"):
        words = " ".join([a["id"], a["title"], *a["ko"], *a["keywords"]]).casefold()
        if not all(t in words for t in terms):
            continue
        m = a["maps"]
        normal = next((k for k in ("NormalDX", "NormalGL", "Normal") if k in m), None)
        if not normal or "Opacity" in m or "Mask" in m:
            continue
        roles = ["Color", "Roughness", normal]
        if normal == "Normal":
            roles.append("Height")
        if rule.get("specular_mask"):
            roles.append("SpecularIOR")
        files = {}
        for k in roles:
            options = [f for f in m.get(k, []) if f.lower().endswith((".png", ".jpg", ".jpeg"))]
            if options:
                files[k] = min(options, key=lambda f: not f.lower().endswith(".png"))
        if len(files) == len(roles):
            # Prefer explicit normal convention, physical scale and exact name.
            score = (rule["query"].casefold() == a["title"].casefold(), normal != "Normal",
                     bool(a["dimensions_mm"]), sum(t in a["id"].casefold() for t in terms))
            candidates.append((score, a["id"], files, a["dimensions_mm"]))
    candidates.sort(key=lambda r: r[0], reverse=True)
    need(candidates, "no opaque set with color, normals and roughness for query")
    picks = [c for c in candidates if "asset" not in rule or rule["asset"] == c[1]]
    need(picks, "requested asset not eligible for query")
    _, key, files, size = picks[0]
    return dict(asset=key, candidates=[c[1] for c in candidates], files=files, dimensions_mm=size)


def scalar(im, size):
    if im.mode.startswith("I;16"):
        return np.asarray(im.convert("F").resize(size, Image.Resampling.BOX)) / 65535
    need(im.mode in ("RGB","RGBA","L"), "unsupported data map depth")
    return np.asarray(im.getchannel(0).resize(size, Image.Resampling.BOX), np.float32) / 255


def source(selection, size):
    verified = load(LIB / "checked-ambient.json") | load(LIB / "checked-fabric.json")
    maps = {}
    fingerprints = {}
    for role, name in selection["files"].items():
        path = child(LIB / "materials", Path(name).relative_to("materials"))
        fingerprint = sha(path)
        if name in verified:
            need(verified[name]["sha256"] == fingerprint, "library hash mismatch: " + name)
        else:
            archive = next((k for k,v in verified.items() if name in v.get("files", {})), None)
            need(archive, "uncatalogued map: " + name)
            with zipfile.ZipFile(child(LIB, archive)) as z:
                need(z.read(path.name) == path.read_bytes(), "extracted map mismatch")
        fingerprints[role] = fingerprint
        with Image.open(path) as im:
            if role in ("Height", "Roughness", "SpecularIOR"):
                maps[role] = scalar(im, size)
            else:
                if role == "Color" and "A" in im.getbands():
                    need(im.getchannel("A").getextrema() == (255,255), "cutout source needs a mask profile")
                maps[role] = np.asarray(im.convert("RGB").resize(size, Image.Resampling.BOX), np.float32)/255
    selection["hashes"] = fingerprints
    normal = next(k for k in maps if k.startswith("Normal"))
    xy = maps[normal][:,:,:2]*2 - 1
    if normal == "Normal":
        # Compare both slopes in image coordinates against the signed height gradient.
        corr = []
        for j in (0,1):
            slope = np.gradient(maps["Height"],axis=1-j)
            need(slope.std()>0 and xy[:,:,j].std()>0, "flat height or normal")
            corr.append(float(np.corrcoef(slope.ravel(),xy[:,:,j].ravel())[0,1]))
        need(corr[0] < -.25 and abs(corr[1]) > .25, "ambiguous tangent convention")
        normal = "NormalGL" if corr[1]>0 else "NormalDX"
        selection["slope_correlations"] = corr
    if normal == "NormalGL":
        xy[:,:,1] *= -1
    selection["normal_input"] = normal
    # JPEG can put individual XY pairs outside the unit disk. Use the stored Z to repair them.
    length2 = np.sum(xy**2,axis=2)
    bad = length2 > .99
    need(bad.mean()<.005 and np.all(xy.std((0,1))>.001), "invalid tangent normals")
    selection["renormalized_pixels"] = int(bad.sum())
    if bad.any():
        z = maps[next(k for k in maps if k.startswith("Normal"))][:,:,2]*2-1
        need(np.all(z[bad]>0), "missing normal Z")
        xy[bad] /= np.sqrt(length2[bad]+z[bad]**2)[:,None]
        xy[bad] *= np.minimum(1,.993/np.linalg.norm(xy[bad],axis=1))[:,None]
    need(maps["Roughness"].std()>0.001, "flat source roughness")
    return maps["Color"], xy, maps["Roughness"], maps.get("SpecularIOR")


def bindings(mod, rule):
    """Accept explicit, adjacent SetTextures blocks. Refuse partial, shared or indirect writes."""
    name = rule["resource"].lower()
    need(re.fullmatch("[a-z0-9_]+",name), "invalid resource")
    text = re.sub(r";[^\n]*", "", read(child(mod,rule["ini"]))).lower().replace("\\","/")
    lines = [re.sub(r"\s*=\s*","=",s.strip()) for s in text.splitlines() if s.strip()]
    sections = {}
    section = ""
    for line in lines:
        if line.startswith("["):
            section = line.strip("[]")
            need(section not in sections,"duplicate INI section")
            sections[section] = {}
        elif "=" in line and section.startswith("resource"):
            k,v = line.split("=",1)
            need(k not in sections[section],"duplicate resource field")
            sections[section][k] = v
    def file(res):
        return child(mod,sections[res]["filename"])
    refs = {"resource"+name+k.lower():k for k in KINDS}
    targets = {kind:file(res) for res,kind in refs.items()}
    for path in targets.values():
        need(sum(file(k)==path for k,v in sections.items() if "filename" in v)==1,"aliased map")
    draws = []
    ib = None
    touched = set()
    for i,line in enumerate(lines):
        if line.startswith("["):
            ib = None
            section = line.strip("[]")
        if line.startswith("ib="):
            ib = line[3:]
        if not line.startswith("resource/zzmi/") or line.split()[-1] not in refs:
            continue
        if i in touched:
            continue
        slots = {"resource/zzmi/"+k.lower()+"=ref "+r for r,k in refs.items()}
        need(ib and set(lines[i:i+4])==slots and lines[i+4]=="run=commandlist/zzmi/settextures",
             "partial or unbound fabric block")
        touched.update(range(i,i+4))
        cmd = re.fullmatch(r"drawindexed=(\d+),\s*(\d+),\s*(-?\d+)",lines[i+5])
        need(cmd,"indirect fabric draw")
        count, first, base = map(int,cmd.groups())
        need(ib.startswith("resource") and ib.endswith("ib"), "unknown IB")
        prefix = ib[8:-2]
        need(section.startswith("textureoverride"+prefix),"unmatched draw section")
        uvres = "resource"+prefix+"texcoord"
        posres = "resource"+prefix+"position"
        need("vb1="+uvres in lines and "vb0="+posres in lines and sections[uvres]["stride"]=="20"
             and sections[posres]["stride"]=="40", "expected ZZMI 40/20 streams")
        fmt = sections[ib]["format"].removeprefix("dxgi_format_")
        need(fmt in ("r32_uint","r16_uint"), "invalid index format")
        indices = np.fromfile(file(ib),"<u4" if fmt=="r32_uint" else "<u2")
        ix = indices[first:first+count].astype(np.int64)+base
        uv = np.fromfile(file(uvres),"<f2").reshape(-1,10)[:,2:4].astype(float)
        pos = np.fromfile(file(posres),"<f4").reshape(-1,10)[:,:3].astype(float)
        need(len(pos)==len(uv) and count>0 and count%3==0 and len(ix)==count and ix.min()>=0
             and ix.max()<len(uv), "index range")
        u = uv[ix].reshape(-1,3,2)
        xyz = pos[ix].reshape(-1,3,3)
        need(np.isfinite(u).all() and np.isfinite(xyz).all(), "invalid geometry")
        area = np.abs(np.linalg.det(u[:,1:]-u[:,:1]))
        real = np.linalg.norm(np.cross(xyz[:,1]-xyz[:,0],xyz[:,2]-xyz[:,0]),axis=1)
        valid = (area>1e-12) & (real>1e-14)
        need(valid.mean()>.95,"collapsed UV or triangle: "+prefix+"/"+str(first))
        draws.append(dict(group=prefix, first=first, count=count, base=base,
                          uv_span=np.ptp(u.reshape(-1,2),axis=0).tolist(),
                          tile_mm=round(float(1000*np.sqrt(real[valid].sum()/area[valid].sum())),2),
                          valid_fraction=float(valid.mean())))
    for i,line in enumerate(lines):
        if not line.startswith("[") and i not in touched:
            need(not any(re.search(r"\b"+r+r"\b",line) for r in refs),"unsupported shared reference")
    actual = sorted((d["group"],d["first"],d["count"],d["base"]) for d in draws)
    need(draws and actual==sorted(tuple(d) for d in rule["draws"]), "shared map scope differs: "+str(actual))
    for prefix in {d["group"] for d in draws}:
        for typ in ("texcoord","position"):
            need(file("resource"+prefix+typ)==child(mod,prefix+typ+".buf"), "indirect vertex stream")
    return targets,draws


def srgb_to_linear(x):
    return np.where(x<=.04045,x/12.92,((x+.055)/1.055)**2.4)


def linear_to_srgb(x):
    x = np.clip(x,0,1)
    return np.where(x<=.0031308,x*12.92,1.055*x**(1/2.4)-.055)


def quant(x):
    return np.rint(np.clip(x,0,1)*255).astype(np.uint8)


def read_maps(paths):
    arrays = {}
    for k,p in paths.items():
        with Image.open(p) as im:
            need(im.format=="DDS" and im.mode=="RGBA","expected RGBA DDS")
            with p.open("rb") as f:
                header = f.read(128)
            need(struct.unpack_from("<8I",header,76)==(32,65,0,32,0xff0000,0xff00,255,0xff000000)
                 and struct.unpack_from("<I",header,28)[0]<=1 and p.stat().st_size==128+4*im.width*im.height,
                 "expected single-level legacy BGRA8 DDS")
            arrays[k] = np.array(im)
    need(len({a.shape for a in arrays.values()})==1,"map size mismatch")
    return arrays


def transfer(before, selection, rule):
    base = before["Diffuse"]
    need(np.all(base[:,:,3]==255),"cutout target needs separate treatment")
    rgb,xy,rough,mask = source(selection,base.shape[1::-1])
    result = {k:v.copy() for k,v in before.items()}
    need(rule["color"] in ("source","preserve"),"choose source or preserve dye")
    if rule["color"]=="preserve":
        # Dye an unpatterned cloth in linear light. Match the original contrast and leave headroom.
        old = srgb_to_linear(base[:,:,:3].astype(np.float32)/255)
        tone = srgb_to_linear(rgb) @ np.array([.2126,.7152,.0722],np.float32)
        need(tone.std()>1e-4,"flat source color")
        detail = (tone-tone.mean())/tone.std()
        lin = np.empty_like(old)
        signal = np.tanh(detail*.65)
        signal -= signal.mean()
        for j in range(3):
            channel = old[:,:,j]
            mean = channel.mean()
            need(.01<mean<.98 and channel.std()>.001,"insufficient reference dye range")
            scale = min(channel.std()/signal.std(),(1-mean)/signal.max(),mean/-signal.min())
            lin[:,:,j] = mean + scale*signal
        rgb = linear_to_srgb(lin)
    result["Diffuse"][:,:,:3] = quant(rgb)
    result["NormalMap"][:,:,:2] = quant(.5+.5*xy)
    # ZZMI smoothness is MaterialMap.g. Preserve the reference light ramp, shadow bias and emission.
    result["MaterialMap"][:,:,1] = quant(1-rough)
    if mask is not None:
        # Viewer approximation: specular level drives the lobe mask, never a material ID.
        need(mask.std()>.001, "flat specular input")
        result["LightMap"][:,:,2] = quant(mask)
    return result


def validate(before, expected, actual, specular=False):
    report = {}
    changed = {"Diffuse":(0,1,2),"NormalMap":(0,1),"MaterialMap":(1,),"LightMap":(2,) if specular else ()}
    for k,channels in changed.items():
        x,y = before[k],actual[k]
        need(x.shape==y.shape,"size drift: "+k)
        protected = sorted(set(range(4))-set(channels))
        need(np.array_equal(x[:,:,protected],y[:,:,protected]),"protected channel drift: "+k)
        need(np.array_equal(y,expected[k]),"conversion mismatch: "+k)
        if channels:
            need(np.any(y!=x) and all(np.ptp(y[:,:,c])>1 for c in channels),"flat or unchanged: "+k)
        report[k] = dict(changed_pixels=int(np.count_nonzero(np.any(x!=y,axis=2))),
                         protected="".join("RGBA"[j] for j in protected),
                         ranges=[[int(y[:,:,j].min()),int(y[:,:,j].max())] for j in range(4)])
    return report


def process(rule, out=None, *, mod=None, ini=None):
    base = Path(rule["base"]).resolve(strict=True)
    need((out is None)!=(mod is None),"choose conversion or verification")
    if out is not None:
        out = out.resolve()
        need(not out.exists() and not out.is_relative_to(base) and "mods" not in
             {x.lower() for x in out.parts},"need new output outside original and Mods")
    initial = tree(base)
    files, draws = bindings(base,rule)
    picked = choose(rule)
    old = read_maps(files)
    new = transfer(old,picked,rule)
    write_kinds = ["Diffuse","NormalMap","MaterialMap"]
    if rule.get("specular_mask"):
        write_kinds.append("LightMap")
    if out is not None:
        mod = out/"work"
        shutil.copytree(base,mod)
        for k in write_kinds:
            p = mod/files[k].relative_to(base)
            # Keep the exact header, masks and color-space convention, including legacy flags.
            with p.open("r+b") as stream:
                stream.seek(128)
                stream.write(new[k][:,:,[2,1,0,3]].tobytes())
    mod = mod.resolve()
    if ini is not None:
        need(ini.resolve()==child(mod,rule["ini"]),"fabric INI mismatch")
    paths, groups = bindings(mod,rule)
    need(draws==groups,"fabric geometry or UV drift")
    for group in {d["group"] for d in draws}:
        for ext in ("TexCoord.buf","Position.buf"):
            path = group+ext
            need(sha(mod/path)==sha(base/path), "fabric stream drift: "+path)
    for k in KINDS:
        need(paths[k].relative_to(mod)==files[k].relative_to(base),"map redirection")
        with paths[k].open("rb") as a, files[k].open("rb") as b:
            need(a.read(128)==b.read(128),"DDS header drift")
    stats = validate(old,new,read_maps(paths),rule.get("specular_mask",False))
    need(tree(base)==initial,"base changed during transfer")
    final = tree(mod)
    allowed = {p.relative_to(base).as_posix() for k,p in files.items() if k in write_kinds}
    delta = {f for f in initial.keys()|final.keys() if initial.get(f)!=final.get(f)}
    need(allowed.issubset(delta), "missing fabric changes")
    if out is not None:
        need(delta==allowed,"unrelated changes in copy")
    report = dict(selection=picked,draws=draws,channels=stats,changed=sorted(delta),
                  hashes={f:final[f] for f in sorted(allowed)},base_files=len(initial))
    if out is not None:
        save(out/"fabric-rule.json",rule | {"asset":picked["asset"],"base":str(base)})
        save(out/"fabric-report.json",report)
    return report
