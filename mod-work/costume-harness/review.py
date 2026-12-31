"""The blind reviewer gets only the request, reference media and candidate views."""
from html import escape
from pathlib import Path
import re
from PIL import Image
from common import digest, indexed, need, save, sha
from garment import image_size
import refine
import footwear


def packet_for(spec, shots, candidate):
    return dict(candidate=candidate, goal=spec["goal"], protect=spec["protect"],
                outfit=spec["outfit"], shots=shots, required=spec["review_items"])


def gallery(job, packet):
    rows = ['<!doctype html><meta charset="utf-8"><title>원본과 나히다 후보 대조</title>',
            '<style>body{background:#17191e;color:white;font:16px system-ui;margin:2rem}'
            'div{display:flex;gap:1%}img,svg{width:49%;height:80vh;object-fit:contain;background:#111}'
            'svg{height:40vh;overflow:hidden}</style>',
            '<h1>원본 · 개선 전 · 후보</h1>' if "refine" in packet else
            '<h1>왼쪽은 원본 · 오른쪽은 나히다 후보</h1>']
    for shot in packet["shots"]:
        rows.append("<h2>"+escape(shot["key"])+"</h2><div>")
        for k in (("reference","before","image") if "before" in shot else ("reference","image")):
            url = escape(Path(shot[k]).resolve().as_uri())
            width="32%" if "before" in shot else "49%"
            rows.append(f'<img style="width:{width}" alt="{k}" src="{url}">')
        rows.append("</div>")
        for region in shot.get("regions",[]):
            rows.append("<h3>"+escape(region["part"])+"</h3><div>")
            for k,field in (("reference","reference_box"),("image","box")):
                url=escape(Path(shot[k]).resolve().as_uri())
                x,y,r,b=region[field]
                w,h=shot[k+"_size"]
                rows.append(f'<svg viewBox="{x} {y} {r-x} {b-y}"><image href="{url}" '
                            f'width="{w}" height="{h}"/></svg>')
            rows.append("</div>")
    (job/"compare.html").write_text("\n".join(rows),encoding="utf8")
    save(job/"blind.json",packet)


# A finding can veto approval, but free text can never grant it.
DEFECT = re.compile(
    r"(?:뜬다|떠\s*있다|벌어진다|뚫린다|관통한다|튀어나온다|뾰족하다|찌그러졌다|납작하다|눌려\s*보인다|"
    r"누락됐다|빠져\s*있다|깨진다|흐릿하다|잘렸다|(?:원본|기준|참조)보다[^.。\n]{0,40}"
    r"(?:좁다|넓다|길다|짧다|작다|크다|두껍다|얇다|다르다))(?=[.。!?,\s]|$)|"
    r"\b(?:is missing|floats away|clips through|narrower than the (?:original|reference))\b",re.I)
OBSCURED = re.compile(r"가린다|가려져\s*있다|확인할\s*수\s*없|판단\s*불가|미확인|\boccluded\b",re.I)


def verdict(row):
    finding=row.get("finding","").strip()
    status=row.get("status")
    if status=="failed" or DEFECT.search(finding):
        return "failed"
    if status!="clear" or not finding or OBSCURED.search(finding):
        return "incomplete"
    return "clear"


def inside(box, bounds):
    if not isinstance(box,list) or len(box)!=4 or not all(type(n) is int for n in box):
        return False
    x,y,r,b=box
    return bounds[0]<=x<r<=bounds[2] and bounds[1]<=y<b<=bounds[3]


def visible_area(image,box):
    """Reject empty, fully transparent or single-colour regions, not judge aesthetics."""
    with image.crop(box) as area:
        return area.getbbox() is not None and area.getcolors(1) is None


def compare_regions(c,key,rows,required,ref,path,screen):
    regions=[]
    with Image.open(ref) as source, Image.open(path) as render:
        original=[0,0,*source.size]
        for part,row in indexed(rows,"part").items():
            ref_box,box=row.get("reference_box"),row.get("box")
            valid=(part in required and inside(ref_box,original) and ref_box!=original
                   and inside(screen,[0,0,*render.size]) and inside(box,screen) and box!=screen
                   and visible_area(render,box) and visible_area(source,ref_box))
            decision=verdict(row)
            if not valid and decision=="clear":
                decision="incomplete"
            c.mark("H13",key+"/"+part,decision,dict(finding=row.get("finding"),
                   reference_box=ref_box,box=box,invalid=[] if valid else ["part_or_crop"]))
            regions.append(dict(part=part,reference_box=ref_box,box=box))
    return regions


def board(c, spec, data, job, identity, sources, before=None, diagnostic=False):
    import wear
    from common import load
    record=load(job/'wear.json') if spec.get('direction') and (job/'wear.json').exists() else None
    shots = indexed(data["shots"],"key")
    required=set(spec["review_items"])
    if spec["scope"] in ("new","refine"):
        required.update(p["id"] for p in spec["parts"])
    need(required and set(spec["views"])<=shots.keys(),"missing required view")
    outfits=indexed(data["sources"],"name")
    packet = []
    seen = set()
    covered = set()
    for key,shot in shots.items():
        need(shot["candidate"]==identity,"stale view "+key)
        need(shot["reference"] in sources,"reference outside catalog")
        ref = wear.shot_image(job,spec['source'],shot,record)
        path = Path(shot["image"]).resolve()
        size = image_size(path)
        original = [0,0,*image_size(ref)]
        frame = [0,0,*size]
        photo,render = sha(ref),sha(path)
        camera=shot["camera"]
        checks = {"source":shot["outfit"]==spec["outfit"]==outfits[shot["reference"]]["outfit"]
                           and shot["viewer"]=="nahida",
                  "pose":bool(shot["pose"].strip()) and shot["pose"]==shot["reference_pose"],
                  "camera":isinstance(camera,dict) and bool(camera.get("model"))
                           and (camera.get("width"),camera.get("height"))==size
                           and all(type(camera.get(k)) in (int,float) for k in ("yaw","pitch","zoom"))
                           and camera["zoom"]>0,
                  "crop":inside(shot["box"],frame),
                  "distinct":photo!=render and render not in seen}
        seen.add(render)
        invalid=[k for k,v in checks.items() if not v]
        status=verdict(shot)
        if status!="clear":
            invalid.append("visual/"+status)
        if shot.get("image_sha")!=render or shot.get("reference_sha")!=photo:
            invalid.append("capture_hash")
        rows=shot.get("comparisons",[])
        if not rows:
            invalid.append("comparisons")
        if not all(checks.values()):
            status="failed"
        elif invalid and status=="clear":
            status="incomplete"
        c.mark("H13",key,status,dict(image=str(path),reference=str(ref),finding=shot.get("finding"),
               pose=shot["pose"],reference_pose=shot["reference_pose"],invalid=invalid))
        regions=compare_regions(c,key,rows,required,ref,path,shot["box"])
        for region in regions:
            state=wear.compare(record,shot,region['part'])
            if state:
                region['wear']=state
                c.test('H13',key+'/'+region['part']+' wearing state',
                       state['mode'] in ('compare','absence','interior'),state,'incomplete')
            if spec.get("blueprint"):
                if wear.baseline(outfits[shot["reference"]]):continue
                if spec.get("direction") and not state:continue
            if state.get('mode','compare') in ('compare','interior'):
                covered.add(region['part'])
        packet.append(dict(key=key,image=str(path),reference=str(ref),image_sha=render,
                           reference_sha=photo,pose=shot["pose"],camera=camera,box=shot["box"],
                           regions=regions,reference_size=original[2:],image_size=frame[2:]))
    c.test("H13","visual coverage",required<=covered,sorted(required-covered),"incomplete")
    shoes=footwear.required(spec)
    if shoes and not diagnostic:
        footwear.views(c,shoes,packet)
    if before and all(row["status"]=="clear" for row in c.rows["H13"]):
        refine.compare(c,spec,shots,before,packet)
    if diagnostic or any(row["status"]!="clear" for row in c.rows["H13"]):
        return None
    result = packet_for(spec,packet,identity)
    if shoes:
        result["footwear"]=sorted(shoes)
    if before:
        result["refine"]={k:spec["refine"][k] for k in ("targets","preserve")}
    result["required"]=sorted(required)
    result["comparison_digest"]=digest(shots)
    gallery(job,result)
    return result


def independent(c, packet, response, maker):
    need(packet and response["packet"]==digest(packet),"missing or stale review")
    need(response["reviewer"].strip() and response["reviewer"]!=maker,"self review")
    views = indexed(packet["shots"],"key")
    needed = set(packet["required"])
    need(needed,"no review scope")
    pairs={(s["key"],r["part"]) for s in packet["shots"] for r in s.get("regions",[])}
    targets={(t["view"],t["part"]) for t in packet.get("refine",{}).get("targets",[])}
    observed=set()
    covered = set()
    verified=set()
    for obs in response["observations"]:
        shot = views[obs["view"]]
        need(Path(shot["reference"]).name==obs["reference"] and obs["finding"].strip(),
             "no supporting view")
        if obs["view"] not in verified:
            for k in (("reference","image","before") if "before" in shot else ("reference","image")):
                need(sha(shot[k])==shot[k+"_sha"],"view changed")
            verified.add(obs["view"])
        part = obs["part"]
        need(part and obs["status"] in ("clear","failed","incomplete"),"unknown verdict")
        c.mark("H14",part,verdict(obs),obs)
        if "refine" in packet and "before" in shot:
            goal=(obs["view"],part) in targets
            outcome=obs.get("outcome")
            valid=outcome=="improved" or (not goal and outcome=="preserved")
            c.test("H14","before/"+obs["view"]+"/"+part,valid,outcome,
                   fail="failed" if outcome in ("regressed","preserved") else "incomplete")
        observed.add((obs["view"],part))
        covered.add(part)
    if pairs:
        c.test("H14","view coverage",pairs<=observed,sorted(pairs-observed),"incomplete")
    c.test("H14","coverage",needed<=covered,sorted(needed-covered),"incomplete")
    c.mark("H14","reviewer",response["status"] if response["status"]!="na" else "incomplete",
           response["reviewer"])
