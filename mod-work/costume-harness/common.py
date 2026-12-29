"""Local-only inputs, fingerprints and stage verdicts."""
from pathlib import Path
import hashlib
import json
import math
import os
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent
LAB = ROOT.parent / "gel-lab"
SKILLS = Path.home() / ".codex/skills"
XXMI = SKILLS / "xxmi-modding/scripts"
PANEL = SKILLS / "zzmi-panel/scripts"
sys.path.insert(0, str(XXMI))
STAGES = [f"H{i:02}" for i in range(1, 16)]
DESIGN_FILES = ('product.json','supplement.json','construction.json','body-plan.json','body-reference.json')
RANK = ["na", "clear", "incomplete", "invalid_reference", "failed"]


def need(test, reason):
    if not test:
        raise ValueError(reason)


def number(x):
    need(type(x) in (int, float) and math.isfinite(x), "finite number required")
    return x


def unique(pairs):
    out = {}
    for k, v in pairs:
        need(k not in out, f"duplicate key {k}")
        out[k] = v
    return out


def read(path):
    return Path(path).read_text(encoding="utf-8-sig")


def load(path):
    return json.loads(read(path), object_pairs_hook=unique,
                      parse_constant=lambda x: number(x))


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf8") as f:
        f.write(data + "\n")
    # Windows readers can momentarily deny delete sharing during an atomic replace.
    for attempt in range(8):
        try:
            os.replace(f.name,path)
            break
        except PermissionError as exc:
            if getattr(exc,'winerror',None) not in (5,32,33) or attempt==7:raise
            time.sleep(.025*2**attempt)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def sha(p):
    with Path(p).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def child(folder, name):
    base = Path(folder).resolve()
    p = (base / name).resolve()
    need(base in p.parents and ":" not in str(name) and not Path(name).is_absolute(), f"unsafe path {name}")
    return p


def tree(root):
    root = Path(root)
    need(root.is_dir() and not root.is_symlink() and not root.is_junction(), f"missing/linked folder {root}")
    out = {}
    for p in sorted(root.rglob("*")):
        need(not p.is_symlink() and not p.is_junction(), f"linked entry {p}")
        if p.is_file():
            out[p.relative_to(root).as_posix()] = sha(p)
    return out


def indexed(rows, key):
    return unique((row[key], row) for row in rows)


class Checks:
    def __init__(self, applicable=STAGES):
        self.rows = {h: [] for h in STAGES}
        self.active = set(applicable)

    def mark(self, h, label, status, evidence=None):
        if h not in self.active:
            return
        if status not in RANK:
            status = "incomplete"
        row = {"check": label, "status": status}
        if evidence is not None:
            row["evidence"] = evidence
        self.rows[h].append(row)

    def test(self, h, label, passed, evidence=None, fail="failed"):
        self.mark(h, label, "clear" if passed else fail, evidence)

    def attempt(self, h, fn, *args):
        if h not in self.active:
            return
        n = len(self.rows[h])
        try:
            result = fn(self, *args)
            need(len(self.rows[h]) > n, "no results")
            return result
        except Exception as e:
            self.mark(h, fn.__name__, "incomplete", f"{type(e).__name__}: {e}")

    def result(self):
        summary = {}
        for h, rows in self.rows.items():
            summary[h] = max((r["status"] for r in rows), key=RANK.index,
                             default="incomplete" if h in self.active else "na")
        blocked = [h for h in summary if summary[h] not in ("clear", "na")]
        return dict(summary=summary, allowed=not blocked, resume=blocked[0] if blocked else None,
                    blockers=blocked, checks=self.rows)
