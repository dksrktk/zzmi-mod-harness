"""Regional checks against a plan frozen before the candidate is evaluated."""
from pathlib import Path
from functools import lru_cache
import shutil
import subprocess
import tempfile
import zlib
from zipfile import ZipFile
import numpy as np
from PIL import Image
from common import child, digest, indexed, need, number, read, sha
import draw_range_audit
import fit_intent_audit

VIDEO = {".mp4",".mov",".avi",".webm",".mkv",".gif"}
MEDIA = VIDEO | {".png",".jpg",".jpeg",".webp",".bmp"}
OTHER_ARCHIVES={".7z",".rar"}

def seven_zip():
    installed=Path("C:/Program Files")
    exe=shutil.which('7z') or next((p for p in [installed/'7-Zip/7z.exe',
        *sorted(installed.glob('HoYoPlay/*/7z.exe'),reverse=True)] if p.is_file()),None)
    need(exe,'7-Zip is required to read this archive')
    return str(exe)

def archive_entries(source):
    listing=subprocess.run([seven_zip(),'l','-ba','-slt','-sccUTF-8','-p-','--',str(source)],
                           stdin=subprocess.DEVNULL,capture_output=True,timeout=120,encoding='utf8')
    need(listing.returncode==0,'cannot list archive or password required')
    for block in listing.stdout.split('\n\n'):
        row=dict(line.split(' = ',1) for line in block.splitlines() if ' = ' in line)
        name=row.get('Path','')
        if row.get('Folder')=='+' or Path(name).suffix.lower() not in MEDIA:continue
        need(not name.startswith('@') and not Path(name).is_absolute() and '..' not in Path(name).parts
             and ':' not in name and not row.get('Symbolic Link') and not row.get('Hard Link'),'invalid member')
        need(row.get('Encrypted')!='+','encrypted media')
        yield dict(name=name,size=int(row['Size']),crc=int(row['CRC'],16) if row.get('CRC') else None)

@lru_cache(maxsize=8)
def archive_index(source,mtime_ns,size):
    return indexed(list(archive_entries(source)),'name')

def archive_media(source,name,job):
    # Write a single member to a generated name. Never extract paths supplied by an archive.
    entry=catalog(source)[name]
    suffix=Path(name).suffix.lower()
    need(0<entry['size']<=(2048 if suffix in VIDEO else 128)*1024*1024,'invalid member size')
    path=job/'media'/(digest(entry)+suffix)
    path.parent.mkdir(exist_ok=True)
    def matches(p):
        if not p.is_file() or p.stat().st_size!=entry['size']:return False
        crc=0
        with p.open('rb') as f:
            while chunk:=f.read(1024*1024):crc=zlib.crc32(chunk,crc)
        return entry['crc'] is None or crc==entry['crc']
    if entry['crc'] is not None and matches(path):return path
    with tempfile.TemporaryDirectory(dir=path.parent) as stage:
        tmp=Path(stage)/path.name
        with tmp.open('wb') as dest:
            result=subprocess.run([seven_zip(),'x','-so','-spd','-p-','--',str(source),name],
                                  stdin=subprocess.DEVNULL,stdout=dest,stderr=subprocess.PIPE,timeout=300)
        need(result.returncode==0 and matches(tmp),'archive extraction failed: '+name)
        tmp.replace(path)
    return path


def catalog(source):
    source = Path(source)
    if source.is_file() and source.suffix.lower() in OTHER_ARCHIVES:
        st=source.stat()
        return archive_index(source.resolve(),st.st_mtime_ns,st.st_size)
    if source.is_file() and source.suffix.lower() == ".zip":
        with ZipFile(source) as z:
            return indexed([dict(name=f.filename, size=f.file_size, crc=f.CRC)
                            for f in z.infolist() if Path(f.filename).suffix.lower() in MEDIA], "name")
    if source.is_file():
        need(source.suffix.lower() in MEDIA, "unsupported reference file")
        return {source.name: sha(source)}
    return {p.relative_to(source).as_posix(): sha(p) for p in source.rglob("*")
            if p.suffix.lower() in MEDIA and p.is_file()}


def reference_file(source, name, job):
    source = Path(source)
    if source.is_file() and source.suffix.lower() in OTHER_ARCHIVES:
        return archive_media(source,name,job)
    if not source.is_file() or source.suffix.lower() != ".zip":
        need(source.is_dir() or source.name==name,"reference outside planned file")
        return child(source if source.is_dir() else source.parent, name)
    with ZipFile(source) as z:
        item = z.getinfo(name)
        suffix=Path(name).suffix.lower()
        limit=2048 if suffix in VIDEO else 128
        need(item.file_size <= limit*1024*1024 and suffix in MEDIA, "invalid media")
        path = job/"media"/(digest([name, item.CRC])+Path(name).suffix)
        path.parent.mkdir(exist_ok=True)
        if suffix in VIDEO:
            if path.exists() and path.stat().st_size==item.file_size:
                crc=0
                with path.open('rb') as f:
                    while chunk:=f.read(1024*1024):crc=zlib.crc32(chunk,crc)
                if crc==item.CRC:return path
            with tempfile.TemporaryDirectory(dir=path.parent) as staging:
                tmp=Path(staging)/path.name
                with z.open(item) as src,tmp.open("wb") as dest:
                    shutil.copyfileobj(src,dest,1024*1024)
                tmp.replace(path)
            return path
        path.write_bytes(z.read(item))
        return path


def image_size(path):
    with Image.open(path) as im:
        im.verify()
        return im.size


def references(c, spec, data, job):
    from common import load
    import wear
    record=load(job/'wear.json') if spec.get('direction') and (job/'wear.json').exists() else None
    source = spec["source"]
    actual = catalog(source)
    rows = indexed(data["sources"], "name")
    c.test("H02","all media classified", bool(actual) and actual.keys()==rows.keys()
           and all(r.get("outfit") for r in rows.values()), len(actual), "incomplete")
    covered = set()
    for o in data["observations"]:
        name = o["name"]
        need(name in actual and rows[name]["outfit"] == spec["outfit"], "other outfit: "+name)
        need(o["finding"].strip() and o["view"] in spec["angles"], "observation/view missing")
        if Path(name).suffix.lower() in VIDEO:
            a,b = o["seconds"]
            need(number(b)>number(a)>=0, "video time range")
        else:
            w,h = image_size(reference_file(source,name,job))
            x,y,r,b = o["crop"]
            need(0<=x<r<=w and 0<=y<b<=h, "invalid original crop")
        ref=o.get('frame',name)
        if spec.get("blueprint") and wear.baseline(rows[name]):continue
        if record and not wear.baseline(rows[name]):
            if 'frame' in o:wear.shot_image(job,source,dict(reference=name,frame=ref),record)
            if not wear.eligible(record,o['part'],ref):continue
        covered.add((o["part"],o["view"]))
    expected = {(p["id"],v) for p in spec["parts"] for v in p.get("views",spec["angles"])}
    for unit in spec.get("blueprint",{}).get("owners",{}):
        c.test("H02","blueprint/"+unit,any(part==unit for part,_ in covered),fail="incomplete")
    c.test("H02","observed original details", bool(expected) and expected<=covered,
           {"missing": sorted(expected-covered), "examined": len({o["name"] for o in data["observations"]})},
           "incomplete")


def interval(c, stage, label, measure, bounds):
    a,b = map(number,bounds)
    need(a<=b, "invalid limits")
    c.test(stage,label,a<=number(measure)<=b,{"actual":measure,"range":[a,b]})


def body(c, spec, data, mod):
    b = data["body"]
    need(b["assets"] and b["selection"].strip(), "asset comparison missing")
    for path in b["assets"]:
        need(Path(path).is_file() and Path(path).stat().st_size, "asset reference unavailable")
    need(spec["body_mm"] and b["units"]=="mm", "body landmarks/units missing")
    for k,bounds in spec["body_mm"].items():
        interval(c,"H03",k,b["measurements"][k],bounds)
    for k,rule in spec.get("body_sections",{}).items():
        need(k in spec["body_mm"], "body section has no target bounds")
        value = section(mod,rule["draw"],rule["plane"])[rule["axis"]]
        c.test("H03",k+"/buffer",abs(value-number(b["measurements"][k]))<.01,value)
    for k in ("neck","ears","hands","feet","joints"):
        c.test("H03",k,number(b["regions"][k])>0)
    if spec.get("body_approval"):
        c.test("H03","body consent",b.get("approval")==spec["body_approval"],fail="incomplete")


def structure(c, spec, data):
    panels = indexed(data["construction"],"id")
    ids = {p["id"] for p in spec["parts"]}
    c.test("H04","cut list",panels.keys()==ids,sorted(panels.keys() ^ ids))
    for part in spec["parts"]:
        name = part["id"]
        cut,required = panels[name],part["construction"]
        need(required.get("supports") and required.get("shape"),"support/shape unspecified")
        for key in ("supports","seams","free","shape"):
            c.test("H04",name+"/"+key,required[key]==cut[key],cut[key])
        need(cut["basis"].strip(),"missing construction evidence")
        if part.get("cloth") or part.get("tension"):
            need(len(cut["pattern_mm"])==2 and all(number(n)>0 for n in cut["pattern_mm"]),
                 "pattern dimensions missing")


def layers(c, spec, data, mod):
    checks = indexed(data["layers"],"id")
    order = [p["id"] for p in spec["parts"]]
    c.test("H05","dress/undress",data["sequence"]==order+order[::-1])
    for name in order:
        row = checks[name]
        for key in ("gaps","reversed","missing_faces","duplicate_faces"):
            if key in row:
                c.test("H05",name+"/"+key,number(row[key])==0,row[key])
        d = row["draw"]
        result = draw_range_audit.audit(child(mod,d["ib"]),vb=child(mod,d["vb"]),
            format=d["format"],stride=d["stride"],count=d["count"],first=d["first"],base=d["base"])
        c.test("H05",name+"/indices",result["status"]=="RANGE_CHECKS_PASSED",result["issues"])
        normals = np.array(row["normals"],dtype=float)
        outward = np.array(row["outward"],dtype=float)
        need(normals.shape==outward.shape and normals.ndim==2 and normals.shape[1]==3
             and len(normals),"normal sample coverage")
        c.test("H05",name+"/orientation",bool(np.all((normals*outward).sum(1)>0)))


def materials(c, spec, data, mod, ini):
    if "fabric" in spec:
        import fabric
        rule = spec["fabric"]
        need("asset" in rule, "pin the selected fabric in the plan")
        result = fabric.process(rule, mod=mod, ini=ini)
        c.test("H06","fabric/"+rule["asset"],bool(result["draws"]),result["hashes"])
    text = read(ini).lower().replace("\\","/")
    actual = indexed(data["materials"],"id")
    for p in spec["parts"]:
        row = actual[p["id"]]
        need(p["maps"],"required maps empty")
        for kind,name in p["maps"].items():
            with Image.open(child(mod,name)) as im:
                limits = im.convert("RGBA").getextrema()
                c.test("H06",p["id"]+"/"+kind,name.lower() in text and
                       any(a!=b for a,b in limits),limits)
                if kind=="diffuse" and p.get("alpha"):
                    c.test("H06",name+"/alpha",limits[-1][0]<limits[-1][1])
        c.test("H06",p["id"]+"/space",row["space"]==p["space"])
        uv = np.asarray(row["uv"],dtype=float)
        need(uv.ndim==2 and uv.shape[1]==2 and len(uv)>=3 and np.isfinite(uv).all(),"UV samples")
        c.test("H06",p["id"]+"/UV",bool(np.linalg.matrix_rank(uv-uv[0])==2))
        need(row["pass"].strip() and row["lighting"].strip(),"shader evidence missing")


def section(mod, draw, plane):
    """Intersect indexed triangles with an anatomical plane. Use an explicit local ROI."""
    ib = child(mod, draw["ib"])
    vb = child(mod, draw["vb"])
    info = draw_range_audit.audit(ib, vb=vb, **{k:draw[k] for k in ("format","stride","count","first","base")})
    need(not info["issues"], "invalid section draw")
    fmt = "<u4" if draw["format"] == "R32_UINT" else "<u2"
    f = np.fromfile(ib,fmt,count=draw["count"],offset=draw["first"]*np.dtype(fmt).itemsize)
    ix = f.astype(np.int64).reshape(-1,3) + draw["base"]
    stride = draw["stride"]
    need(stride>=12 and stride%4==0,"xyz stream required")
    xyz = np.fromfile(vb,"<f4").reshape(-1,stride//4)[:,:3].astype(float)*number(plane["scale_mm"])
    basis = np.array(plane["axes"],dtype=float)
    need(basis.shape==(3,3) and np.allclose(basis@basis.T,np.eye(3),atol=1e-5),"plane axes")
    tris = ((xyz-np.asarray(plane["origin_mm"]))@basis.T)[ix]
    adjacent = np.roll(tris,-1,axis=1)
    mask = (tris[:,:,2]<0) != (adjacent[:,:,2]<0)
    a,b = tris[mask],adjacent[mask]
    points = a[:,:2]+(b[:,:2]-a[:,:2])*(a[:,2:]/(a[:,2:]-b[:,2:]))
    points = points[(np.abs(points)<=plane["half_size_mm"]).all(axis=1)]
    need(len(points)>=3 and np.isfinite(points).all(),"empty or invalid section")
    return dict(zip(("width_mm","depth_mm"),np.ptp(points,axis=0).tolist()))


def fit(c, spec, data, mod):
    need(data["units"]=="mm","expected mm")
    rules = spec["regions"]
    need(rules,"no fit regions")
    samples = indexed(data["regions"],"name")
    c.test("H07","region coverage",set(rules)==set(samples),fail="incomplete")
    for name,rule in rules.items():
        x = samples[name]
        need(rule["basis"].strip(),"no fit basis")
        if "plane" in rule:
            measured = section(mod,rule["draw"],rule["plane"])
            previous = section(spec["baseline"],rule.get("before_draw",rule["draw"]),rule["plane"])
            for axis,value in measured.items():
                c.test("H07",name+"/buffer/"+axis,abs(value-number(x[axis]))<.01,measured)
                c.test("H07",name+"/before/"+axis,abs(previous[axis]-number(x["before_"+axis]))<.01,previous)
            x = dict(x,**measured)
        c.test("H07",name+"/crossings",number(x["crossings"])==0)
        if rule["role"]=="FREE":
            interval(c,"H07",name+"/drape",x["drop_mm"],rule["drop_mm"])
        else:
            values = dict(rule,name=name,units="mm",distances=x["distances"],
                          distance_kind=x["distance_kind"],orientation_evidence=x.get("orientation_evidence"))
            r = fit_intent_audit.gap_report(values,"mm")
            status = {"CHECK_FAILURES":"failed","SAMPLES_WITHIN_BOUNDS":"clear"}.get(r["status"],"incomplete")
            c.mark("H07",name+"/gap",status,r)
        for axis in ("width_mm","depth_mm"):
            interval(c,"H07",name+"/"+axis,x[axis],rule[axis])
            interval(c,"H07",name+"/delta_"+axis,x[axis]-number(x["before_"+axis]),rule["delta_mm"])
