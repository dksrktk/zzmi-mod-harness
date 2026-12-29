"""Read originals and indexed geometry. Never infer visual approval from file metadata."""
from html import escape
from pathlib import Path
from zipfile import BadZipFile
from PIL import Image

from common import child, indexed, load, need, save, sha, tree
import garment
import reference_fabrics


def survey(job, frozen, *, subscription=False, retry_fabric=False):
    job=job.resolve()
    spec = frozen["spec"]
    media = frozen["media"]
    need(garment.catalog(spec["source"]) == media, "source inventory changed")
    labels = indexed(load(job/"sources.json"), "name")
    need(labels.keys() == media.keys(), "source rows differ from plan")
    rows, seen, errors = [], {}, {}
    html = ['<!doctype html><meta charset="utf-8"><title>원본 조사</title>',
            '<style>body{background:#17191e;color:white;font:15px system-ui;margin:2rem}'
            'main{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:1rem}'
            'figure{background:#252931;margin:0;padding:1rem;overflow-wrap:anywhere}'
            'img,video{width:100%;height:320px;object-fit:contain}a{color:#abdaff}</style>',
            f'<h1>{escape(spec["outfit"])} · 원본 {len(media)}개</h1><main>']
    for name in sorted(media):
        row = dict(name=name, outfit=labels[name]["outfit"])
        rows.append(row)
        caption = escape(name + " · " + (row["outfit"] or "미분류"))
        try:
            path = garment.reference_file(spec["source"],name,job)
            url = escape(path.as_uri())
            key = sha(path) if isinstance(media[name],dict) else media[name]
            row.update(path=str(path), sha256=key)
            if key in seen:
                row["duplicate_of"] = seen[key]
                caption += " · 동일 파일 " + escape(seen[key])
            seen.setdefault(key,name)
            if path.suffix.lower() in garment.VIDEO:
                preview = f'<video controls preload="none" src="{url}"></video>'
                row["kind"] = "video"
            else:
                w,h = garment.image_size(path)
                row.update(kind="image",width=w,height=h)
                caption += f" · {w}×{h}"
                preview = f'<img loading="lazy" src="{url}" alt="{escape(name)}">'
            html.append(f'<figure>{preview}<figcaption><a href="{url}">{caption}</a></figcaption></figure>')
        except (ValueError,OSError,RuntimeError,BadZipFile) as exc:
            errors[name] = str(exc)
            html.append(f'<figure>{caption} · 읽기 실패</figure>')
    html.append('</main>')
    fabrics={}
    developed={}
    if reference_fabrics.enabled(spec):
        try:
            if subscription and not errors and (not spec.get('direction') or all(r['outfit'] for r in rows)):
                import fabric_analysis
                if spec.get('direction'):
                    import wear,controller
                    until=load(job/'schedule.json')['until'] if (job/'schedule.json').exists() else None
                    record=wear.analyze(job,frozen,True,False,until,controller.stopped)
                    if record and record.get('videos'):
                        html.append('<p><a href="video-report.html">원본 영상 구간별 동작·소재 관찰</a></p>')
                fabric_analysis.analyze(job,frozen,labels,retry_fabric)
            fabrics=reference_fabrics.collect(job,frozen,dict(sources=list(labels.values()),
                observations=reference_fabrics.observations(job)),preliminary=True)
            if not errors:
                import fabric_finish
                developed=(fabric_finish.develop(job,frozen,fabrics,retry_fabric) if subscription
                           else fabric_finish.recorded(job,fabrics))
            if spec.get('surface') and subscription and not errors and any(x['outfit']==spec['outfit'] for x in rows):
                import surface
                details=surface.prepare(job,frozen,fabrics,retry_fabric)
                html.append('<h2>표면 가공 계획</h2>')
                for name,info in details.items():
                    html.append('<p>'+escape(name+' · '+', '.join(info['features'])+' · '+info['reason'])+'</p>')
            html.append('<h2>부위별 원단 후보</h2>')
            for pid,row in fabrics.items():
                title=pid+(' · '+row['label'] if row.get('label') else '')
                html.append('<h3>'+escape(title)+'</h3>')
                if pid in developed:
                    trial=developed[pid]
                    state='가공 표본 후보' if trial['state']=='candidate' else '가공 보류'
                    html.append('<h4>'+state+'</h4><p>'+escape(trial['reason'])+'</p>')
                    if trial.get('sheet'):
                        url=escape(Path(trial['sheet']).as_uri())
                        html.append(f'<a href="{url}"><img style="height:auto;max-width:100%" src="{url}" alt="원본과 가공 전후 대조"></a>')
                    html.append('<p>직접 일치 검색 결과</p>')
                if row.get('photo'):
                    html.append('<p>'+escape(row['photo']+' · '+str(row['sample'])+' · '+
                        ('표본과 검색어 대조' if row['mode']=='crop' else '표본 부족으로 검색어만 사용'))+'</p>')
                    if row.get('detail'):
                        url=escape(Path(row['detail']).as_uri())
                        html.append(f'<img style="width:140px;height:110px;object-fit:contain" src="{url}" alt="미세 표본">')
                if row.get('hypotheses'):
                    html.append('<p>'+escape(' · '.join(row['hypotheses']))+'</p>')
                    html.append('<p>'+escape(row.get('recommended') or '선정 보류')+' — '+escape(' '.join(row['notes']))+'</p>')
                if row.get('split_required'):
                    html.append('<p>공유 맵 분리 필요 · '+escape(row['split_required'])+'</p>')
                if row.get('comparison'):
                    url=escape(Path(row['comparison']).as_uri())
                    html.append(f'<a href="{url}"><img style="height:auto;max-width:1080px" src="{url}" alt="원단 후보 비교"></a>')
                else:
                    html.append('<p>'+('원본 관찰 필요' if row['state']=='await_observation' else '조건에 맞는 원단 없음')+'</p>')
        except (ValueError,KeyError,TypeError,IndexError,OSError,RuntimeError,ImportError) as exc:
            errors['fabric-search']=str(exc)
    (job/"survey.html").write_text("\n".join(html),encoding="utf8")
    save(job/"survey.json",dict(media=rows,errors=errors,fabrics=fabrics,developed=developed))
    return dict(total=len(rows),distinct=len(seen),unclassified=sum(not x["outfit"] for x in rows),
                errors=errors, gallery=str(job/"survey.html"),fabrics=fabrics,developed=developed)


def changed_files(old, new):
    return sorted(p for p in old.keys() | new.keys() if old.get(p) != new.get(p))


def sections(before, after, rules):
    samples, errors = [], {}
    for name,rule in rules.items():
        row = dict(name=name)
        samples.append(row)
        if "plane" not in rule:
            errors[name] = "no plane specified"
            continue
        for folder,prefix in ((after,""),(before,"before_")):
            try:
                draw = rule["before_draw"] if prefix and "before_draw" in rule else rule["draw"]
                values = garment.section(folder,draw,rule["plane"])
                row.update({prefix+k:v for k,v in values.items()})
            except (KeyError,ValueError,TypeError,IndexError,OSError) as exc:
                errors[prefix+name] = str(exc)
    return samples, errors


def diff(before, after, allow, rules):
    """Optional, read-only change check. No prior job, reviewer, or release required."""
    need(before.resolve()!=after.resolve(),"provide separate before and after copies")
    old, new = tree(before),tree(after)
    need(old and new,"empty comparison folder")
    changed = changed_files(old,new)
    unexpected = sorted(set(changed)-{Path(p).as_posix() for p in allow}) if allow else []
    samples,errors = sections(before,after,rules)
    for row in samples:
        for k in ("width_mm","depth_mm"):
            if k in row and "before_"+k in row:
                row["delta_"+k] = row[k]-row["before_"+k]
    return dict(changed=changed,unexpected=unexpected,regions=samples,errors=errors)


def measure(job, frozen, src):
    spec = frozen["spec"]
    mod = Path(src["mod"])
    before = Path(spec["baseline"])
    need(tree(before)==frozen["baseline"] and tree(mod)==src["files"],"inputs changed, recheck baseline or bind")
    regions,errors = sections(before,mod,spec.get("regions",{}))
    body = {}
    for name,rule in spec.get("body_sections",{}).items():
        try:
            body[name] = garment.section(mod,rule["draw"],rule["plane"])[rule["axis"]]
        except (KeyError,ValueError,TypeError,IndexError,OSError) as exc:
            errors["body/"+name] = str(exc)
    maps = {}
    for part in spec["parts"]:
        for name in part.get("maps",{}).values():
            try:
                with Image.open(child(mod,name)) as im:
                    maps[name] = dict(size=im.size,mode=im.mode,rgba=im.convert("RGBA").getextrema())
            except (ValueError,OSError) as exc:
                errors["map/"+name] = str(exc)
    draft = dict(candidate=src["id"],sources=load(job/"sources.json"),units="mm",regions=regions,
                 body=dict(units="mm",measurements=body),observations=reference_fabrics.observations(job),shots=[])
    if reference_fabrics.enabled(spec) and (job/"fabric-survey.json").exists():
        draft["fabric_candidates"]=load(job/"fabric-survey.json")
        if (job/'fabric-finish'/'results.json').is_file():
            import fabric_finish
            draft['developed_swatches']=fabric_finish.recorded(job,draft['fabric_candidates'])
    save(job/"measurements.draft.json",draft)
    save(job/"measured.json",dict(candidate=src["id"],maps=maps,errors=errors,
         changed=changed_files(frozen["baseline"],src["files"])))
    return dict(draft=str(job/"measurements.draft.json"),maps=len(maps),body=len(body),
                regions=len(regions),errors=errors)
