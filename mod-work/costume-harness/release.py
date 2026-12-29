"""Only job-local verified trees can be deployed. Keep rollback copies outside Mods."""
from contextlib import contextmanager
from pathlib import Path
import os
import hashlib
import shutil
from tempfile import mkdtemp
from zipfile import ZipFile, ZIP_DEFLATED
from common import ROOT, child, digest, load, need, read, save, sha, tree
import package_audit

ZZMI = ROOT.parents[1]/"xxmi/ZZMI"


def resolve_calls(calls):
    """Follow active local includes only. Never execute shaders or mod code."""
    definitions = {}
    seen = set()
    def visit(path, chain):
        if path in seen:
            return
        seen.add(path)
        chain = chain+[path.relative_to(ZZMI).as_posix()]
        sections = {}
        name = namespace = ""
        for raw in read(path).splitlines():
            line = raw.partition(";")[0].strip()
            if line.startswith("[") and line.endswith("]"):
                name = line[1:-1].strip().lower()
                sections.setdefault(name,[])
            elif line:
                key,_,value = map(str.strip,line.partition("="))
                if not name and key.lower()=="namespace":
                    namespace=value.lower()
                if name.startswith("include") and key.lower()=="include":
                    target=(path.parent/value.replace("\\","/")).resolve()
                    if (ZZMI/"Core").resolve() in target.parents and target.is_file():
                        visit(target,chain)
                if name:
                    sections[name].append(line)
        for name,body in sections.items():
            if namespace and name.startswith("commandlist") and body:
                call = "commandlist\\"+namespace+"\\"+name[len("commandlist"):]
                definitions.setdefault(call,[]).append(dict(chain=chain,sha256=sha(path)))
    if calls and (ZZMI/"d3dx.ini").is_file():
        visit(ZZMI/"d3dx.ini",[])
    return {name:definitions.get(name.lower(),[]) for name in calls}


def package(c, mod):
    report = package_audit.audit(mod)
    calls = resolve_calls(report["qualified_calls_to_verify"])
    unresolved = [name for name,defs in calls.items() if len(defs)!=1]
    passed = report["status"]=="STATIC_CHECKS_PASSED" or (
        report["status"]=="REVIEW_NEEDED" and bool(calls) and not unresolved and not report["review"])
    details = {k:report[k] for k in ("status","issues","review","literal_references","resolved")}
    c.test("H15","package",passed and report["ini_files"]>0 and not report["issues"],
           dict(details,external=calls,unresolved=unresolved),
           "failed" if report["issues"] or not report["ini_files"] else "incomplete")


def archive(job, report):
    """Publish a verified ZIP only after reading back every member."""
    need(report["allowed"] and not report["blockers"],"blocked candidate")
    key = report["candidate"]
    src = child(job/"verified",key)
    target = child(job/"packages",key+".zip")
    need(tree(src)==report["files"],"changed verified copy")
    target.parent.mkdir(exist_ok=True)
    def check(path):
        with ZipFile(path) as z:
            need(sorted(z.namelist())==sorted(report["files"]),"different ZIP contents")
            for name,expected in report["files"].items():
                with z.open(name) as stream:
                    need(hashlib.file_digest(stream,"sha256").hexdigest()==expected,"ZIP mismatch "+name)
    if not target.exists():
        from tempfile import TemporaryDirectory
        with TemporaryDirectory(dir=target.parent) as d:
            temp=Path(d)/"candidate.zip"
            with ZipFile(temp,"x",ZIP_DEFLATED) as z:
                for name in report["files"]:
                    z.write(child(src,name),name)
            check(temp)
            temp.rename(target)
    else:
        check(target)
    return target


@contextmanager
def lock(file):
    file.parent.mkdir(exist_ok=True,parents=True)
    with file.open("x") as stream:
        stream.write(str(os.getpid()))
    try:
        yield
    finally:
        file.unlink()


def promote(job, mod, report):
    need(report["allowed"] and not report["blockers"], "blocked candidate")
    folder = job/"verified"
    folder.mkdir(exist_ok=True)
    dest = child(folder, report["candidate"])
    if dest.exists():
        need(tree(dest)==report["files"],"changed verified copy")
        return dest
    scratch = Path(mkdtemp(dir=folder))
    try:
        shutil.copytree(mod,scratch,dirs_exist_ok=True)
        need(tree(scratch)==report["files"]==tree(mod),"candidate changed during promotion")
        scratch.rename(dest)
    finally:
        if scratch.exists():
            shutil.rmtree(scratch)
    return dest


def safe_target(root, name):
    need(root.is_dir() and not root.is_junction() and not root.is_symlink(),"invalid install root")
    need(Path(name).name==name and name not in ("",".",".."),"single mod folder required")
    target = root/name
    need(not target.is_symlink() and not target.is_junction(),"linked destination")
    return child(root,name)


def swap(source, target, current, expected):
    """Stage on the same volume, keep previous directory until post-copy verification."""
    scratch = Path(mkdtemp(dir=target.parent,prefix="DISABLED staging-"))
    old = scratch/"DISABLED previous"
    new = scratch/"DISABLED new"
    try:
        if source:
            shutil.copytree(source,new)
            need(tree(new)==expected, "staged bytes differ")
        need((tree(target) if target.exists() else None)==current,"concurrent modification")
        if target.exists():
            target.rename(old)
        try:
            if source:
                new.rename(target)
                need(tree(target)==expected,"readback failed")
        except BaseException:
            if target.exists() and not new.exists():
                target.rename(new)
            if old.exists():
                old.rename(target)
            raise
        if old.exists():
            shutil.rmtree(old)
    finally:
        if not old.exists() and scratch.exists():
            shutil.rmtree(scratch)


def observe(job, target, record):
    """Store a user's game observation against the installed bytes, without sending input."""
    candidate = record["candidate"]
    receipt = load(child(job/"receipts",candidate+".json"))
    need(receipt["candidate"]==candidate and receipt["target"]==str(target)
         and receipt["files"]==tree(target), "different installed candidate")
    need(record["status"] in ("clear","failed","incomplete") and record["finding"].strip()
         and record["actions"].strip(), "describe observed actions and result")
    files = {str(Path(p).resolve()):sha(p) for p in record.get("evidence",[])}
    path = job/"observations"/(candidate+".json")
    history = load(path) if path.exists() else []
    history.append(dict(record,evidence=files))
    save(path,history)
    return record["status"]


def deploy(job, root, name, candidate, restore=False):
    target = safe_target(root, name)
    need(job.resolve() not in target.parents and target not in job.resolve().parents
         and target != job.resolve(), "overlapping job and destination")
    key = digest(str(target).casefold())
    record = job/"backups"/key/candidate
    with lock(ROOT/"locks"/key):
        current = tree(target) if target.exists() else None
        if restore:
            meta = load(record/"record.json")
            need(current==meta["installed"],"target changed since install")
            backup = record/"original" if meta["original"] is not None else None
            swap(backup,target,current,meta["original"])
        else:
            verified = child(job/"verified",candidate)
            receipt = load(job/"receipts"/(candidate+".json"))
            src = load(job/"candidate.json")
            need(src["id"]==candidate==receipt["candidate"] and tree(src["mod"])==receipt["files"],
                 "candidate superseded or edited")
            observations = job/"observations"/(candidate+".json")
            if observations.exists():
                need(load(observations)[-1]["status"]!="failed","in-game failure")
            need(receipt["allowed"] and receipt["files"]==tree(verified),"invalid release")
            need(receipt["target"]==str(target) and current==receipt["before"],"unplanned destination or modified baseline")
            if current == receipt["files"]:
                return
            if not record.exists():
                record.mkdir(parents=True)
                if current is not None:
                    shutil.copytree(target,record/"original")
                    need(tree(record/"original")==current,"backup changed")
                save(record/"record.json",dict(original=current,installed=receipt["files"]))
            meta = load(record/"record.json")
            need(meta["original"]==current and meta["installed"]==receipt["files"],"backup mismatch")
            swap(verified,target,current,receipt["files"])
