"""Scheduling for explicitly owned jobs in the existing single-worker queue."""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import threading
import time
from datetime import datetime


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS job_policy (
        job_id INTEGER PRIMARY KEY, owner TEXT NOT NULL, candidate TEXT NOT NULL,
        estimate INTEGER NOT NULL, timeout INTEGER NOT NULL, deadline REAL,
        inputs TEXT NOT NULL)""")


def options(parser):
    parser.add_argument("--job",type=Path,default=os.getenv("COSTUME_JOB"))
    parser.add_argument("--candidate",default=os.getenv("COSTUME_CANDIDATE"))
    parser.add_argument("--estimate",type=int,help="estimated seconds")
    parser.add_argument("--timeout",type=int,help="hard limit in seconds")
    parser.add_argument("--until",type=datetime.fromisoformat,default=os.getenv("COSTUME_UNTIL"))
    parser.add_argument("--input",action="append",default=[],help="additional input file")


def fingerprint(paths):
    result = {}
    for name in paths:
        path = Path(name).resolve(strict=True)
        with path.open('rb') as stream:
            result[str(path)] = hashlib.file_digest(stream, 'sha256').hexdigest()
    return result


def policy(args):
    if not args.job:
        if args.until or args.timeout is not None or args.estimate is not None or args.candidate or args.input:
            raise ValueError("managed queue options require --job and --candidate")
        return None
    owner = args.job.resolve()
    current = json.loads((owner/'candidate.json').read_text(encoding='utf8'))
    if not args.candidate or current['id'] != args.candidate:
        raise ValueError("candidate changed before enqueue")
    if (owner/'superseded.json').exists():
        raise ValueError("superseded job")
    paths = [args.script,*args.input]
    for arg in args.args:
        if len(arg)<260 and not arg.startswith('-') and Path(arg).is_file():
            paths.append(arg)
    estimate = args.estimate if args.estimate is not None else (600 if args.script.name=='audit.py' else 120)
    timeout = args.timeout if args.timeout is not None else max(1800,2*estimate)
    if estimate<=0 or timeout<=0:
        raise ValueError("positive estimate and timeout required")
    deadline = args.until.timestamp() if args.until else None
    if (owner/'schedule.json').exists():
        due=json.loads((owner/'schedule.json').read_text(encoding='utf8')).get("until")
        if due is not None:
            deadline=min(due,deadline) if deadline else due
    return (str(owner),args.candidate,estimate,timeout,deadline,json.dumps(fingerprint(paths),sort_keys=True))


def attach(db,key,added,managed):
    previous = db.execute("SELECT * FROM job_policy WHERE job_id=?", (key,)).fetchone()
    if previous:
        if not managed or tuple(previous)[1:3]!=managed[:2] or previous['inputs']!=managed[-1]:
            raise ValueError("different candidate or inputs: submit with a new key")
    elif managed:
        if not added:
            raise ValueError("unmanaged duplicate: verify original before adoption")
        db.execute("INSERT INTO job_policy VALUES(?,?,?,?,?,?,?)",(key,*managed))


def hold_reason(row,now,check_inputs=True):
    if row['deadline'] is not None and now+row['estimate']>=row['deadline']:
        return 'held_deadline'
    try:
        owner=Path(row['owner'])
        if (owner/'superseded.json').exists() or json.loads((owner/'candidate.json').read_text(encoding='utf8'))['id']!=row['candidate']:
            return 'held_stale'
        if check_inputs:
            expected=json.loads(row['inputs'])
            if fingerprint(expected)!=expected:
                return 'held_changed'
    except (OSError,ValueError,KeyError,TypeError):
        return 'held_changed'


def claim(db):
    # Reorder only the managed prefix. Never jump ahead of an unrelated FIFO job.
    while True:
        rows=db.execute("""SELECT j.id,p.*,strftime('%s',j.created_at) AS created FROM jobs j
            LEFT JOIN job_policy p ON j.id=p.job_id WHERE j.state='queued' ORDER BY j.id""").fetchall()
        if not rows:
            return None
        choices=[]
        now=time.time()
        for row in rows:
            if not row['owner']:
                if not choices:
                    choices.append((0,row['id'],row))
                break
            reason=hold_reason(row,now,False)
            if reason:
                db.execute("UPDATE jobs SET state=? WHERE id=? AND state='queued'",(reason,row['id']))
                continue
            score=row['estimate']-(now-float(row['created']))/2
            choices.append((score,row['id'],row))
        if not choices:
            continue
        _,key,row=min(choices)
        if row['owner']:
            reason=hold_reason(row,time.time())
            if reason:
                db.execute("UPDATE jobs SET state=? WHERE id=? AND state='queued'",(reason,key))
                continue
        job=db.execute("""UPDATE jobs SET state='running',started_at=CURRENT_TIMESTAMP,attempts=attempts+1
            WHERE id=? AND state='queued' RETURNING id,script,arguments,cwd""",(key,)).fetchone()
        if job:
            return dict(job,timeout=row['timeout'],deadline=row['deadline'])


def collect(process,timeout,limit):
    tail=bytearray()
    def read_output():
        for chunk in iter(lambda: process.stdout.read(8192),b""):
            tail.extend(chunk)
            if len(tail)>limit:
                del tail[:-limit]
    reader=threading.Thread(target=read_output,daemon=True)
    reader.start()
    try:
        code=process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()  # only the child spawned by this worker under its exclusive lock
        process.wait()
        code=None
    reader.join()
    output=tail.decode('utf-8',errors='replace')
    if code is None:
        output+='\nQueue time limit reached. Partial output is not a successful audit.'
    return code,output
