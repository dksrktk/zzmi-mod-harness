"""Re-evaluate archived work without writing to the labs or starting Blender."""
import json
from common import ROOT, LAB, Checks, digest, load, need, save, sha
import garment
import physics
import review

OUT = ROOT/"evidence"
MEDIA = OUT/"blind"


def measure_sleeve(mod):
    # Planes use the source model's arm-local axes. These are not universal thresholds.
    rows = []
    for side in [-1,1]:
        for offset in [208,315]:
            plane = dict(scale_mm=1000, origin_mm=[(150+.6*offset)*side,52,1340-.8*offset],
                         axes=[[.8*side,0,.6],[0,1,0],[.6*side,0,-.8]],half_size_mm=[85,85])
            row = dict(side=side,offset_mm=offset)
            for k,first,count in [("skin",0,54450),("fabric",63414 if side<0 else 201798,
                                                         124464 if side<0 else 39069)]:
                draw = dict(ib="BodyA.ib",vb="BodyPosition.buf",first=first,count=count,base=0,
                            stride=40,format="R32_UINT")
                row[k] = garment.section(mod,draw,plane)
            rows.append(row)
    return rows


def blind():
    # Replay the real independent review on the exact archived cuts. The shots are not
    # pose-aligned, so this is diagnostic evidence only and cannot serve as a release.
    shots = [dict(key=p.name,image=str(p),reference=str(MEDIA/"001.jpg"),image_sha=sha(p),
                  reference_sha=sha(MEDIA/"001.jpg"),pose="archived") for p in sorted(MEDIA.glob("see*.jpg"))]
    need(len(shots)==4, "archived views missing")
    packet = review.packet_for(dict(goal="원본 세일러복 재현",outfit="Velina",protect=["캐릭터 외형"],
        review_items=["목선","치마 주름","빨간 스카프 매듭과 자락","소매 부피"]),shots,digest(shots))
    review.gallery(OUT,packet)
    response = load(OUT/"observations.json")
    c = Checks(["H14"])
    review.independent(c,packet,dict(response,packet=digest(packet)),"root")
    need(c.result()["summary"]["H14"]=="failed","blind verdict not blocked")
    return c.result()


def archived():
    results = {}
    for case,parts in {
        "build-c_5orjvo":[("28-PleatDiffuse","textureoverridelegsblend",1,False)],
        "build-8nxfegcu":[("7-KnitDiffuse","textureoverridebodyblend",0,True),
                          ("11-KnitDiffuse","textureoverridebodyblend",0,True)],
        "build-u9_t4iy6":[],
    }.items():
        path = LAB/"game-builds"/case
        checks = Checks(["H08","H09","H10"])
        expected = [dict(id=name,fit_part=name,cloth=dict(section=s,index=i,name=name,linings=l,sleeve=arm))
                    for i,(name,s,l,arm) in enumerate(parts)]
        if not parts:
            expected = [dict(id="body",fit_part="3-detail-0",no_cloth_reason="fixed swimwear test")]
        jobs = physics.inspect(checks,path,expected)
        r = checks.result()
        need(not r["allowed"] and r["summary"]["H08"]=="failed",case)
        need(r["summary"]["H09"]==("incomplete" if parts else "na"),case+"/cloth")
        if parts:
            need(any("auditError" in x["check"] for x in r["checks"]["H09"])
                 or any(j["state"] in ("failed","queued","running") for j in jobs.values()),
                 case+"/missing evidence")
        r["clothJobs"]=jobs
        results[case]=r
    return results


if __name__=="__main__":
    report = dict(blind=blind(),builds=archived(),sections=measure_sleeve(LAB/"game-builds/build-c_5orjvo/mod"))
    save(OUT/"acceptance.json",report)
    print(json.dumps(report["sections"],indent=2))
    for name,data in report["builds"].items():
        print(name,data["blockers"],data["summary"]["H09"])
