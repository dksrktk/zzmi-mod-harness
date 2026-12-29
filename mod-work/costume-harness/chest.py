"""H03. Compare the exposed midline with the skin before breast enlargement."""
from pathlib import Path
import numpy as np
from common import child, digest, need, sha
from design import body_reference, skin_draws, skin_geometry
from footwear import body_sections as lab


def fingerprint(layout):
    files = {r[k] for r in skin_draws(layout) for k in ('ib','vb')}
    return digest([layout,{f:sha(child(layout['root'],f)) for f in files}])


def inspect_chest(c, job, spec, src, mod):
    reference = body_reference(job,spec)
    if 'body_reference' in src or (job/'body-reference.json').exists():
        need(fingerprint(reference) == src.get('body_reference'), 'body-reference changed since bind')
    check(c,reference,src['mesh'],mod)


def sections(body, levels, height):
    # Intersect each triangle with the horizontal plane, then interpolate at
    # the midline. A nearest vertex can belong to either breast across a seam.
    tri, low, high = lab.edge_sets(*body)
    rows = []
    for z in levels:
        a = tri[(low <= z) & (z < high)]
        b = np.roll(a, 1, axis=1)
        cut = (a[:,:,1] <= z) != (b[:,:,1] <= z)
        a, b = a[cut], b[cut]
        pts = a + (b-a) * ((z-a[:,1]) / (b[:,1]-a[:,1]))[:,None]
        x, depth = pts[:,0], pts[:,2]
        u, v = pts[::2], pts[1::2]
        mid = (u[:,0] <= 0) != (v[:,0] <= 0)
        u, v = u[mid], v[mid]
        d = u[:,2] - u[:,0] * (v[:,2]-u[:,2]) / (v[:,0]-u[:,0])
        sides = [depth[(x*s > .018*height) & (x*s < .105*height)] for s in (-1,1)]
        need(len(d) >= 2 and np.ptp(d) > .025*height and all(len(q) for q in sides),
             f'흉부 피부 단면 부족 Z={z:.1f} mm. 중립 자세와 독립 피부 범위 확인')
        rows.append([d.min(), d.max(), *(q.max() for q in sides)])
    return np.array(rows)


def check(c, reference, layout, mod):
    need(reference, '확대 전 독립 피부를 body-reference.json에 지정')
    old = skin_geometry(reference, Path(reference['root']))
    new = skin_geometry(layout, mod)
    v = old[0]
    center = v[np.abs(v[:,0]) < 10,1]
    need(len(center), '기준 피부 중앙을 X=0에 맞춰 재측정')
    neck = center.max()
    height = neck - v[:,1].min()
    need(height > 0, '기준 피부의 목과 발 높이 확인')
    # Locate the paired peaks on the reference only. Never let an enlarged
    # candidate move the inspection planes away from a bulge.
    limit = .002*height
    levels = neck + np.arange(-120,-14) * limit
    before = sections(old, levels, height)
    after = sections(new, levels, height)
    # Reserve one extra plane below the lowest abdominal cut for the median.
    peak = 33 + np.argmax(before[33:-20,2:].min(axis=1))
    shift = np.median(after[:,0]-before[:,0])
    delta = after[:,1] - before[:,1] - shift
    lobes = slice(peak-20,peak+21)
    growth = after[lobes,2:].max(axis=0) - before[lobes,2:].max(axis=0) - shift
    for region, start, end in [('흉골',-10,20), ('명치',-32,-10)]:
        # A median over three adjacent cuts suppresses isolated seam noise.
        indices = np.arange(peak+start,peak+end)
        samples = np.median(delta[indices[:,None]+[-1,0,1]],axis=1)
        i = samples.argmax()
        c.test('H03','chest/'+region, bool(growth.max() <= limit or samples[i] <= limit),
               dict(peak_z_mm=round(float(levels[peak]),2), z_mm=round(float(levels[indices[i]]),2),
                    forward_mm=round(float(samples[i]),2), limit_mm=round(float(limit),2),
                    growth_mm=growth.round(2).tolist()))
