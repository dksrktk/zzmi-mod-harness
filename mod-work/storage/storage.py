"""Managed snapshots and bounded regenerable data. Never adopt a source as a blob."""
import argparse
from contextlib import contextmanager
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import uuid

WORK = Path(__file__).resolve().parents[1]
HOME = WORK / ".managed-storage"
MIB = 1024**2
GIB = 1024**3
ASSETS = {".dds",".buf",".ib",".vb",".bin",".npy",".npz",".png",".jpg",".blend"}
DEFAULTS = dict(floor=12*GIB, job=12*GIB, total=64*GIB, cache=12*GIB, hours=48)
ROLES = ("work","latest","best","approved","recovery","version","trial","cache")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def plain(path):
    path = Path(os.path.abspath(path))
    if path.resolve()!=path or any(p.is_symlink() or getattr(p,"is_junction",lambda:False)()
                                   for p in (path,*path.parents)):
        raise ValueError(f"redirected path: {path}")
    return path


def inventory(root):
    """Reject links and junctions instead of copying through them."""
    def visit(path):
        for p in path.iterdir():
            if p.is_symlink() or getattr(p,"is_junction",lambda:False)():
                raise ValueError(f"redirected entry: {p}")
            if p.is_dir():
                yield from visit(p)
            elif p.is_file():
                yield p
            else:
                raise ValueError(f"not a regular file: {p}")
    yield from visit(plain(root))


def allocated(path):
    if os.name!="nt":
        return path.stat().st_blocks*512
    import msvcrt
    # FILE_STANDARD_INFO starts with AllocationSize. GetCompressedFileSizeW
    # returns logical EOF for ordinary uncompressed files on this volume.
    info=(ctypes.c_int64*3)()
    with path.open("rb") as f:
        handle=ctypes.c_void_p(msvcrt.get_osfhandle(f.fileno()))
        if not ctypes.windll.kernel32.GetFileInformationByHandleEx(handle,1,ctypes.byref(info),ctypes.sizeof(info)):
            raise ctypes.WinError()
    return info[0]


def footprint(root):
    ids=set()
    logical=used=files=0
    for p in inventory(root):
        s=p.stat()
        logical+=s.st_size
        files+=1
        key=(s.st_dev,s.st_ino)
        if key not in ids:
            used+=allocated(p)
            ids.add(key)
    return dict(files=files,unique=len(ids),bytes=logical,allocated=used)


def unlink(path):
    """Remove only this directory entry. Never relax a shared inode's read-only bit."""
    try:
        path.unlink()
    except PermissionError:
        if os.name!="nt":
            raise
        if path.stat().st_nlink==1:
            path.chmod(stat.S_IREAD|stat.S_IWRITE)
            path.unlink()
            return
        from ctypes import wintypes as w
        api=ctypes.WinDLL("kernel32",use_last_error=True)
        create=api.CreateFileW
        create.argtypes=[w.LPCWSTR,w.DWORD,w.DWORD,w.LPVOID,w.DWORD,w.DWORD,w.HANDLE]
        create.restype=w.HANDLE
        handle=create(str(path),0x10000,7,None,3,0x00200000,None)
        if handle==w.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            flags=w.DWORD(1|2|16) # FileDispositionInfoEx, POSIX, ignore readonly
            if not api.SetFileInformationByHandle(w.HANDLE(handle),21,ctypes.byref(flags),4):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            api.CloseHandle(w.HANDLE(handle))


def discard(folder):
    """Only used on private staging trees or registered scratch under this store."""
    for p in list(inventory(folder)):
        unlink(p)
    for d in sorted(folder.rglob("*"),key=lambda p:len(p.parts),reverse=True):
        d.rmdir()
    folder.rmdir()


def private_copy(source,target):
    source,target=Path(source),Path(target)
    shutil.copyfile(source,target)
    target.chmod(stat.S_IREAD|stat.S_IWRITE)
    if digest(target)!=digest(source):
        raise OSError("copy mismatch")


def alive(pid):
    if pid==os.getpid():
        return True
    if os.name=="nt":
        from ctypes import wintypes as w
        api=ctypes.WinDLL("kernel32",use_last_error=True)
        api.OpenProcess.restype=w.HANDLE
        handle=api.OpenProcess(0x100000,False,pid)
        if not handle:
            return ctypes.get_last_error()!=87
        try:
            return api.WaitForSingleObject(w.HANDLE(handle),0)!=0
        finally:
            api.CloseHandle(w.HANDLE(handle))
    try:
        os.kill(pid,0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class Store:
    def __init__(self,owner=None,home=HOME,**limits):
        self.home=plain(home)
        self.home.mkdir(parents=True,exist_ok=True)
        self.owner=owner or os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SESSION_ID")
        if not self.owner:
            raise ValueError("supply --owner for a standalone job")
        self.pool=plain(self.home/"blobs")
        self.pool.mkdir(exist_ok=True)
        self.scratch=plain(self.home/"data")
        self.scratch.mkdir(exist_ok=True)
        self.history=plain(self.home/"history")
        self.history.mkdir(exist_ok=True)
        conf=self.home/"limits.json"
        self.policy=DEFAULTS | (json.loads(conf.read_text("utf-8-sig")) if conf.exists() else {}) | limits
        if self.policy.keys()!=DEFAULTS.keys() or not all(type(v)==int and v>=0 for v in self.policy.values()):
            raise ValueError("invalid storage limits")
        self.db=plain(self.home/"ledger.sqlite")
        self.linked=None
        with self.lock() as c:
            c.execute("CREATE TABLE IF NOT EXISTS items(path TEXT PRIMARY KEY, owner TEXT, role TEXT, bytes INTEGER, touched REAL, manifest TEXT)")
            c.execute("CREATE TABLE IF NOT EXISTS reservations(id TEXT PRIMARY KEY, owner TEXT, pid INTEGER, bytes INTEGER, path TEXT)")
            c.execute("""CREATE TABLE IF NOT EXISTS rotation(
                path TEXT PRIMARY KEY, owner TEXT, series TEXT, slot TEXT, identity TEXT)""")
            c.execute("""CREATE TRIGGER IF NOT EXISTS forget_rotation AFTER DELETE ON items
                         BEGIN DELETE FROM rotation WHERE path=OLD.path; END""")

    @contextmanager
    def lock(self):
        con=sqlite3.connect(self.db,timeout=120)
        try:
            with con:
                con.execute("BEGIN IMMEDIATE")
                yield con
        finally:
            con.close()

    def stats(self,c):
        for (pid,) in c.execute("SELECT DISTINCT pid FROM reservations").fetchall():
            if not alive(pid):
                c.execute("DELETE FROM reservations WHERE pid=?",(pid,))
        rows=c.execute("SELECT owner,role,SUM(bytes) FROM items GROUP BY owner,role").fetchall()
        pending=c.execute("SELECT owner,SUM(bytes) FROM reservations GROUP BY owner").fetchall()
        return dict(owner=self.owner,free=shutil.disk_usage(self.home).free,limits=self.policy,
                    allocated=sum(b for _,_,b in rows),reserved=sum(b for _,b in pending),
                    session=sum(b for o,_,b in rows if o==self.owner)+sum(b for o,b in pending if o==self.owner),
                    cache=sum(b for _,r,b in rows if r=="cache"),items=rows,pending=pending)

    def status(self):
        with self.lock() as c:
            return self.stats(c)

    def check(self,c,size):
        s=self.stats(c)
        if size<0:
            raise ValueError("negative estimate")
        if (s["free"]-s["reserved"]-size<self.policy["floor"] or
            s["session"]+size>self.policy["job"] or
            s["allocated"]+s["reserved"]+size>self.policy["total"]):
            raise OSError(f"storage budget exceeded, requested {size} bytes, see storage.py status")

    @contextmanager
    def reserve(self,size,path=None):
        token=uuid.uuid4().hex
        with self.lock() as c:
            if path and c.execute("SELECT 1 FROM items WHERE role='cache' AND path=?",(str(path),)).fetchone():
                self._room(c,size,size,False)
            self.check(c,size)
            c.execute("INSERT INTO reservations VALUES(?,?,?,?,?)",
                      (token,self.owner,os.getpid(),size,str(path or "")))
        try:
            yield token
        finally:
            with self.lock() as c:
                c.execute("DELETE FROM reservations WHERE id=?",(token,))

    @contextmanager
    def experiment(self,size,parent=None,prefix="trial-"):
        """For synchronous tools. Never give the caller an existing working tree to remove."""
        parent=plain(parent or self.scratch)
        if parent.stat().st_dev!=self.home.stat().st_dev:
            raise ValueError("trial must use the managed volume")
        if Path(prefix).name!=prefix or not prefix or prefix in (".",".."):
            raise ValueError("invalid trial name")
        with self.reserve(size,parent):
            root=Path(tempfile.mkdtemp(dir=parent,prefix=prefix))
            ident=root.stat().st_ino
            try:
                yield root
            finally:
                if root.parent!=parent or plain(root).stat().st_ino!=ident:
                    raise ValueError("trial replaced, refusing cleanup")
                discard(root)

    def _blob(self,source,key):
        path=self.pool/key
        if path.exists():
            if path.is_symlink() or path.stat().st_mode & stat.S_IWUSR or digest(path)!=key:
                raise ValueError("corrupt or writable blob")
        else:
            temp=self.pool/(uuid.uuid4().hex+".tmp")
            try:
                shutil.copyfile(source,temp)
                if digest(temp)!=key:
                    raise ValueError("source changed")
                temp.chmod(stat.S_IREAD)
                os.replace(temp,path)
            finally:
                if temp.exists():
                    unlink(temp)
        return path

    def supports_links(self):
        if self.linked is None:
            with tempfile.TemporaryDirectory(dir=self.home) as d:
                origin=Path(d)/"probe"
                origin.touch()
                try:
                    os.link(origin,Path(d)/"link")
                    self.linked=True
                except OSError:
                    self.linked=False
                    print("NTFS links unavailable. Budgeting full private copies.",file=sys.stderr)
        return self.linked

    def _plan(self,source,private,include):
        rows={}
        new=set()
        estimate=0
        for p in inventory(source):
            if include and not include(p):
                continue
            name=p.relative_to(source).as_posix()
            size=p.stat().st_size
            key=digest(p)
            share=(size>=65536 and p.suffix.lower() in ASSETS and p.suffix.lower() not in private
                   and name not in private and self.supports_links())
            rows[name]=[key,share]
            if not share or (key not in new and not (self.pool/key).exists()):
                estimate+=((size+4095)//4096)*4096
            if share:
                new.add(key)
        return rows,estimate

    def checkpoint(self,source,series,role="latest"):
        """Path-independent archive, including on a host that forbids hardlinks."""
        source=plain(source)
        if not series.strip() or role not in ("latest","best","approved","recovery","version"):
            raise ValueError("invalid checkpoint")
        if self.home.is_relative_to(source):
            raise ValueError("source contains storage")
        with self.lock() as c:
            files={p.relative_to(source).as_posix():digest(p) for p in inventory(source)}
            unique={key:source/name for name,key in files.items()}
            record=json.dumps(dict(series=series,files=files),sort_keys=True)
            existing=c.execute("SELECT path FROM items WHERE owner=? AND role=? AND manifest=?",
                               (self.owner,role,record)).fetchone()
            if existing:
                return Path(existing[0])
            self.check(c,sum((p.stat().st_size+4095)//4096*4096 for key,p in unique.items()
                             if not (self.pool/key).exists())+len(record)+4096)
            used=0
            for key,p in unique.items():
                new=not (self.pool/key).exists()
                blob=self._blob(p,key)
                if new:
                    used+=allocated(blob)
            if files!={p.relative_to(source).as_posix():digest(p) for p in inventory(source)}:
                raise ValueError("changed checkpoint source")
            path=self.history/(uuid.uuid4().hex+".json")
            path.write_text(record,encoding="utf-8")
            c.execute("INSERT INTO items VALUES(?,?,?,?,?,?)",
                      (str(path),self.owner,role,used+allocated(path),time.time(),record))
            if role in ("latest","best"):
                self._track(c,path)
                self._rotate(c,path,"archive/"+series,role)
        self.sweep("archive/"+series)
        return path

    def restore(self,checkpoint,dest):
        path,dest=plain(checkpoint),plain(dest)
        if path.parent!=self.history or dest.exists() or dest.is_relative_to(self.home):
            raise ValueError("use a managed checkpoint and a new independent destination")
        dest.parent.mkdir(parents=True,exist_ok=True)
        if dest.parent.stat().st_dev!=self.home.stat().st_dev:
            raise ValueError("restore on managed volume")
        with self.lock() as c:
            row=c.execute("SELECT manifest FROM items WHERE path=?",(str(path),)).fetchone()
            if not row or path.read_text("utf-8")!=row[0]:
                raise ValueError("altered checkpoint")
            files=json.loads(row[0])["files"]
            self.check(c,sum((self.pool/key).stat().st_size+4095 for key in files.values()))
            tmp=Path(tempfile.mkdtemp(dir=dest.parent,prefix=".restore-"))
            try:
                for name,key in files.items():
                    target=plain(tmp/name)
                    if not target.is_relative_to(tmp) or digest(self.pool/key)!=key:
                        raise ValueError("corrupt checkpoint")
                    target.parent.mkdir(exist_ok=True,parents=True)
                    private_copy(self.pool/key,target)
                used=footprint(tmp)["allocated"]
                tmp.rename(dest)
                rows={name:[key,False] for name,key in files.items()}
                c.execute("INSERT INTO items VALUES(?,?,?,?,?,?)",
                          (str(dest),self.owner,"work",used,time.time(),json.dumps(rows)))
            finally:
                if tmp.exists():
                    discard(tmp)
        return dest

    def clone(self,source,dest=None,role="work",private=(),include=None,*,managed=False):
        source=plain(source)
        if role not in ROLES or role=="cache":
            raise ValueError("invalid role")
        if dest is None:
            dest=self.scratch/uuid.uuid4().hex
        dest=plain(dest)
        if (dest.is_relative_to(source) or source.is_relative_to(dest) or dest.is_relative_to(self.pool)
            or source.is_relative_to(self.pool) or self.home.is_relative_to(source)):
            raise ValueError("overlapping source/destination")
        if dest.is_relative_to(self.home) and dest.parent!=self.scratch:
            raise ValueError("reserved location")
        if role in ("version","trial") and dest.parent!=self.scratch:
            raise ValueError("expiring copies must use internal scratch")
        if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
            raise FileExistsError(dest)
        dest.parent.mkdir(exist_ok=True,parents=True)
        if dest.parent.stat().st_dev!=self.home.stat().st_dev:
            raise ValueError("destination and storage must share a volume")
        with self.lock() as c:
            if c.execute("SELECT 1 FROM items WHERE path=?",(str(dest),)).fetchone():
                raise ValueError("registered destination")
            rows,amount=self._plan(source,set(private),include)
            self.check(c,amount)
            tmp=Path(tempfile.mkdtemp(dir=dest.parent,prefix=".staging-"))
            used=0
            try:
                for p in source.rglob("*"):
                    if p.is_dir() and not include:
                        plain(p)
                        (tmp/p.relative_to(source)).mkdir(parents=True,exist_ok=True)
                for name,(key,share) in rows.items():
                    src=source/name
                    target=tmp/name
                    target.parent.mkdir(parents=True,exist_ok=True)
                    if share:
                        new=not (self.pool/key).exists()
                        blob=self._blob(src,key)
                        if new:
                            used+=allocated(blob)
                        os.link(blob,target)
                    else:
                        private_copy(src,target)
                        used+=allocated(target)
                    if digest(target)!=key or digest(src)!=key:
                        raise ValueError("unstable source or target")
                if {p.relative_to(source).as_posix() for p in inventory(source) if not include or include(p)}!=rows.keys():
                    raise ValueError("source inventory changed")
                if dest.exists():
                    dest.rmdir()
                tmp.rename(dest)
                c.execute("INSERT INTO items VALUES(?,?,?,?,?,?)",
                          (str(dest),self.owner,role,used,time.time(),json.dumps(rows)))
                if managed or (role=="trial" and dest.parent==self.scratch and dest.name.startswith("revision-")):
                    self._track(c,dest)
            finally:
                if tmp.exists():
                    discard(tmp)
        return dest

    def edit(self,path):
        path=plain(path)
        with self.lock() as c:
            matches=[r for r in c.execute("SELECT path,role,manifest FROM items WHERE owner=?",(self.owner,))
                     if path.is_relative_to(Path(r[0]))]
            if len(matches)!=1 or matches[0][1] not in ("work","latest","trial","version"):
                raise ValueError("select an owned editable copy")
            root,role,manifest=matches[0]
            rows=json.loads(manifest)
            name=path.relative_to(root).as_posix()
            key,share=rows[name]
            if not share:
                if path.stat().st_nlink!=1:
                    raise ValueError("unexpected shared private file")
                return
            blob=self.pool/key
            if not path.samefile(blob) or digest(path)!=key:
                raise ValueError("shared asset changed")
            self.check(c,path.stat().st_size)
            temp=path.with_name(".private-"+uuid.uuid4().hex)
            try:
                private_copy(path,temp)
                if digest(temp)!=key:
                    raise ValueError("changed during detach")
                # Windows cannot overwrite a read-only target with os.replace.
                # Rename the link out of the way, restore on failed publication.
                hold=path.with_name(".link-"+uuid.uuid4().hex)
                path.rename(hold)
                try:
                    temp.rename(path)
                except BaseException:
                    hold.rename(path)
                    raise
                try:
                    unlink(hold)
                except OSError:
                    path.rename(temp)
                    hold.rename(path)
                    raise
            finally:
                if temp.exists():
                    temp.unlink()
            rows[name][1]=False
            c.execute("UPDATE items SET bytes=bytes+?,manifest=?,touched=? WHERE path=?",
                      (allocated(path),json.dumps(rows),time.time(),root))

    def mark(self,path,role):
        path=plain(path)
        if role not in ROLES or role=="cache" or role in ("version","trial") and path.parent not in (self.scratch,self.history):
            raise ValueError("invalid retention")
        if path.parent==self.history and role not in ("version","latest","approved","best","recovery"):
            raise ValueError("invalid archive role")
        with self.lock() as c:
            if not c.execute("UPDATE items SET role=?,touched=? WHERE path=? AND owner=? AND role!='cache'",
                             (role,time.time(),str(path),self.owner)).rowcount:
                raise ValueError("unknown or foreign version")
            c.execute("DELETE FROM rotation WHERE path=?",(str(path),))

    @staticmethod
    def _identity(path):
        s=path.stat()
        return f"{s.st_dev}/{s.st_ino}/{s.st_birthtime_ns if hasattr(s,'st_birthtime_ns') else 0}"

    def _track(self,c,path):
        c.execute("INSERT INTO rotation VALUES(?,?,?,?,?)",
                  (str(path),self.owner,"","draft",self._identity(path)))

    def moved_draft(self,old,new):
        """Follow the shoe solver's atomic staging rename, or forget a failed temporary build."""
        with self.lock() as c:
            row=c.execute("SELECT identity FROM rotation WHERE path=? AND owner=? AND slot='draft'",
                          (str(old),self.owner)).fetchone()
            if not row or old.exists():
                return
            if new and self._identity(plain(new))==row[0]:
                for table in ("items","rotation"):
                    c.execute(f"UPDATE {table} SET path=? WHERE path=?",(str(new),str(old)))
            else:
                c.execute("DELETE FROM items WHERE path=?",(str(old),))

    def _rotate(self,c,path,series,slot):
        # Only change the retention ledger here. Delete after publication commits.
        moves=[("previous","expired"),("latest","previous")] if slot=="latest" else [(slot,"expired")]
        for old,new in moves:
            c.execute("UPDATE rotation SET slot=? WHERE owner=? AND series=? AND slot=? AND path!=?",
                      (new,self.owner,series,old,str(path)))
        c.execute("UPDATE rotation SET series=?,slot=? WHERE path=?",(series,slot,str(path)))
        c.execute("""UPDATE items SET role=(SELECT slot FROM rotation WHERE rotation.path=items.path)
                     WHERE path IN (SELECT path FROM rotation WHERE owner=? AND series=?)""",
                  (self.owner,series))

    def _seal(self,c,path,files):
        row=c.execute("""SELECT manifest,identity FROM items JOIN rotation USING(path,owner)
                         WHERE path=? AND owner=? AND slot='draft'""",(str(path),self.owner)).fetchone()
        if not row or self._identity(path)!=row[1]:
            return False
        if files is not None:
            prior=json.loads(row[0])
            rows={name:[key,prior.get(name,[None,False])[1]] for name,key in files.items()}
            if {p.relative_to(path).as_posix():digest(p) for p in inventory(path)}!=files:
                return False
            used=sum(allocated(path/name) for name,(_,shared) in rows.items() if not shared)
            c.execute("UPDATE items SET manifest=?,bytes=? WHERE path=?",(json.dumps(rows),used,str(path)))
            if any(shared for _,shared in prior.values()):
                self._recount(c)
        return True

    def advance(self,current,*,series="default",files=None,slot="latest",keep=()):
        current=plain(current)
        if slot not in ("latest","best","recovery") or not series.strip():
            raise ValueError("invalid retention series")
        with self.lock() as c:
            rollback=slot=="latest" and c.execute("""SELECT 1 FROM rotation WHERE path=? AND owner=?
                AND series=? AND slot='previous' AND identity=?""",
                (str(current),self.owner,"copies/"+series,self._identity(current))).fetchone()
            if not rollback and not self._seal(c,current,files):
                return
            self._rotate(c,current,"copies/"+series,slot)
        self.sweep("copies/"+series,keep)

    def reject(self,path,files=None,*,series="default"):
        path=plain(path)
        with self.lock() as c:
            if not self._seal(c,path,files):
                return
            c.execute("UPDATE rotation SET slot='expired',series=? WHERE path=?",("rejected/"+series,str(path)))
            c.execute("UPDATE items SET role='expired' WHERE path=?",(str(path),))
        self.sweep("rejected/"+series)

    def sweep(self,series,keep=()):
        # Explicitly registered outputs only. A live reader, replacement or edit wins.
        with self.lock() as c:
            self.stats(c)
            protected=[Path(p) for p in keep if p]
            leases=[(Path(p),pid) for p,pid in c.execute("SELECT path,pid FROM reservations WHERE path!=''")]
            rows=c.execute("""SELECT path,identity,manifest FROM rotation JOIN items USING(path,owner)
                WHERE owner=? AND series=? AND slot='expired' AND role='expired'""",
                (self.owner,series)).fetchall()
            recount=False
            for name,identity,manifest in rows:
                try:
                    path=plain(name)
                    if any(p.is_relative_to(path) for p in protected):
                        continue
                    if any(p.is_relative_to(path) or (pid!=os.getpid() and path.is_relative_to(p))
                           for p,pid in leases):
                        continue
                    if self._identity(path)!=identity:
                        continue
                    if path.parent==self.history:
                        if path.read_text("utf-8")!=manifest:
                            continue
                        path.unlink()
                        recount=True
                    else:
                        saved=json.loads(manifest)
                        files=list(inventory(path))
                        if {p.relative_to(path).as_posix():digest(p) for p in files}!={k:v[0] for k,v in saved.items()}:
                            c.execute("UPDATE items SET role='work' WHERE path=?",(name,))
                            c.execute("DELETE FROM rotation WHERE path=?",(name,))
                            continue
                        # Never recurse into unrecorded files added after verification.
                        for p in files:
                            unlink(p)
                        for d in sorted(path.rglob("*"),key=lambda p:len(p.parts),reverse=True):
                            d.rmdir()
                        path.rmdir()
                        recount |= any(shared for _,shared in saved.values())
                    c.execute("DELETE FROM items WHERE path=?",(name,))
                except (OSError,ValueError) as exc:
                    print(f"storage cleanup deferred: {exc}",file=sys.stderr)
            if recount:
                self._recount(c)

    def revision(self,source,series):
        if not series.strip():
            raise ValueError("missing series")
        dest=self.clone(source,self.scratch/("revision-"+uuid.uuid4().hex),"trial")
        self.advance(dest,series="manual/"+series)
        return dest

    def cache_dir(self,token):
        """Hold an OS-process lease until close. Cache keys include the format version."""
        path=self.scratch/hashlib.sha256(token.encode()).hexdigest()
        plain(path)
        with self.lock() as c:
            now=time.time()
            item=c.execute("SELECT role FROM items WHERE path=?",(str(path),)).fetchone()
            if item is None:
                path.mkdir()
                c.execute("INSERT INTO items VALUES(?,?,?,?,?,?)",
                          (str(path),self.owner,"cache",0,now,"{}"))
            elif item[0]!="cache" or not path.is_dir():
                raise ValueError("invalid managed cache")
            c.execute("UPDATE items SET touched=? WHERE path=?",(now,str(path)))
            c.execute("INSERT OR IGNORE INTO reservations VALUES(?,?,?,?,?)",
                      (f"lease-{os.getpid()}-{path.name}",self.owner,os.getpid(),0,str(path)))
        return path

    def close_cache(self,path,*,evict=False):
        with self.lock() as c:
            c.execute("DELETE FROM reservations WHERE id=?",(f"lease-{os.getpid()}-{path.name}",))
            if evict and path.parent==self.scratch and c.execute("""SELECT 1 FROM items
                WHERE path=? AND role='cache' AND owner=? AND path NOT IN (SELECT path FROM reservations)""",
                (str(path),self.owner)).fetchone():
                discard(plain(path))
                c.execute("DELETE FROM items WHERE path=?",(str(path),))

    def _room(self,c,amount,physical,final):
        state=self.stats(c)
        own=state["session"]+amount-self.policy["job"]
        excess=max(state["allocated"]+state["reserved"]+amount-self.policy["total"],
                   self.policy["floor"]+state["reserved"]+physical-state["free"],
                   state["cache"]+amount-self.policy["cache"] if final else 0)
        if max(own,excess)<=0:
            return
        rows=c.execute("""SELECT path,bytes,owner FROM items WHERE role='cache'
            AND path NOT IN (SELECT path FROM reservations)
            ORDER BY CASE WHEN ? > 0 AND owner=? THEN 0 ELSE 1 END,touched""",
            (own,self.owner)).fetchall()
        if (sum(n for _,n,_ in rows)<excess or
                sum(n for _,n,o in rows if o==self.owner)<own):
            raise OSError("cache budget in use, close inactive previews")
        for name,n,o in rows:
            folder=plain(name)
            if folder.parent!=self.scratch:
                raise ValueError("invalid cache record")
            discard(folder)
            c.execute("DELETE FROM items WHERE path=?",(name,))
            excess-=n
            if o==self.owner:
                own-=n
            if max(own,excess)<=0:
                break

    def publish(self,temp,dest):
        """Commit exactly one cache file, evicting only unused, unpinned cache groups."""
        temp,dest=plain(temp),plain(dest)
        root=dest.parent
        if root.parent!=self.scratch or not temp.is_relative_to(root):
            raise ValueError("cache staging outside lease")
        with self.lock() as c:
            if not c.execute("SELECT 1 FROM reservations WHERE pid=? AND path=?",
                             (os.getpid(),str(root))).fetchone():
                raise ValueError("missing cache lease")
            delta=allocated(temp)-(allocated(dest) if dest.exists() else 0)
            self._room(c,delta,0,True)
            os.replace(temp,dest)
            c.execute("UPDATE items SET bytes=bytes+?,touched=? WHERE path=?",
                      (delta,time.time(),str(root)))

    def collect(self,apply=False):
        with self.lock() as c:
            self.stats(c)
            active={r[0] for r in c.execute("SELECT owner FROM reservations")}
            leases={r[0] for r in c.execute("SELECT path FROM reservations")}
            cutoff=time.time()-self.policy["hours"]*3600
            remove=[]
            for name,owner,role,manifest in c.execute(
                    "SELECT path,owner,role,manifest FROM items WHERE role IN ('trial','version','cache') AND touched<?",(cutoff,)):
                path=Path(name)
                if owner!=self.owner and role!="cache":
                    continue
                if role=="version" and path.parent==self.history and owner not in active:
                    if path.is_file() and plain(path).read_text("utf-8")==manifest:
                        remove.append(name)
                        if apply:
                            path.unlink()
                            c.execute("DELETE FROM items WHERE path=?",(name,))
                    continue
                if owner in active or name in leases or path.parent!=self.scratch or not path.is_dir():
                    continue
                if role!="cache":
                    rows=json.loads(manifest)
                    current={p.relative_to(path).as_posix():digest(p) for p in inventory(path)}
                    if current!={k:v[0] for k,v in rows.items()}:
                        continue
                remove.append(name)
                if apply:
                    discard(path)
                    c.execute("DELETE FROM items WHERE path=?",(name,))
            if apply and (remove or not active):
                self._recount(c)
            return remove

    def _recount(self,c):
        # Shared bytes remain charged exactly once when the first owner disappears.
        seen=set()
        kept=set()
        for name,role,manifest in c.execute("SELECT path,role,manifest FROM items ORDER BY rowid").fetchall():
            p=Path(name)
            if role=="cache":
                continue
            if p.parent==self.history:
                keys=set(json.loads(manifest)["files"].values())
                kept.update(keys)
                paths=[self.pool/k for k in keys]+[p]
            else:
                paths=[p/rel for rel in json.loads(manifest)]
            if not p.exists() and p.parent!=self.history:
                c.execute("DELETE FROM items WHERE path=?",(name,))
                continue
            used=0
            for path in paths:
                if not path.is_file() or path.is_symlink():
                    continue
                s=path.stat()
                key=(s.st_dev,s.st_ino)
                if key not in seen:
                    used+=allocated(path)
                    seen.add(key)
            c.execute("UPDATE items SET bytes=? WHERE path=?",(used,name))
        for blob in self.pool.iterdir():
            if len(blob.name)==64 and blob.name not in kept and not blob.is_symlink() and blob.stat().st_nlink==1:
                unlink(blob)


def cli():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--owner")
    commands=p.add_subparsers(dest="action",required=True)
    commands.add_parser("status")
    rev=commands.add_parser("revision")
    rev.add_argument("source",type=Path)
    rev.add_argument("series")
    trial=commands.add_parser("trial")
    trial.add_argument("mib",type=int)
    trial.add_argument("command",nargs=argparse.REMAINDER)
    snap=commands.add_parser("checkpoint")
    snap.add_argument("source",type=Path)
    snap.add_argument("series")
    snap.add_argument("--role",default="latest")
    restore=commands.add_parser("restore")
    restore.add_argument("checkpoint",type=Path)
    restore.add_argument("destination",type=Path)
    commands.add_parser("gc").add_argument("--apply",action="store_true")
    copy=commands.add_parser("copy")
    copy.add_argument("source",type=Path)
    copy.add_argument("destination",type=Path,nargs="?")
    copy.add_argument("--role",choices=ROLES[:-1],default="work")
    copy.add_argument("--private",action="append",default=[])
    commands.add_parser("edit").add_argument("file",type=Path)
    mark=commands.add_parser("mark")
    mark.add_argument("path",type=Path)
    mark.add_argument("role",choices=ROLES[:-1])
    commands.add_parser("size").add_argument("path",type=Path)
    args=p.parse_args()
    if args.action=="size":
        print(json.dumps(footprint(args.path)))
        return
    store=Store(args.owner)
    if args.action=="trial":
        if not args.command or args.mib<=0:
            p.error("trial requires MiB and a synchronous command")
        with store.experiment(args.mib*MIB) as work:
            sys.exit(subprocess.call(args.command,cwd=work,env=dict(os.environ,NAHIDA_TRIAL=str(work))))
    elif args.action=="gc":
        result=store.collect(args.apply)
    elif args.action=="revision":
        result=str(store.revision(args.source,args.series))
    elif args.action=="checkpoint":
        store.collect(True)
        result=str(store.checkpoint(args.source,args.series,args.role))
    elif args.action=="restore":
        result=str(store.restore(args.checkpoint,args.destination))
    elif args.action=="copy":
        store.collect(True)
        result=str(store.clone(args.source,args.destination,args.role,args.private))
    elif args.action=="mark":
        result=store.mark(args.path,args.role)
    elif args.action=="edit":
        result=store.edit(args.file)
    else:
        result=store.status()
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    cli()
