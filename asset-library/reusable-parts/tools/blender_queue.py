"""Queue Blender script invocations with one Windows worker per workspace."""

import argparse
from contextlib import closing, contextmanager
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import queue_policy


ROOT = Path(__file__).resolve().parents[3]
QUEUE_DIR = ROOT / "mod-work" / "blender-queue"
CYCLES_SETUP = Path(__file__).resolve().with_name("queue_cycles.py")
DEFAULT_BLENDER = (
    Path.home() / "Documents/ChatGPT/찢 최적화/.local/blender-4.5.0-windows-x64/blender.exe"
)
OUTPUT_LIMIT = 128 * 1024
MUTEX_NAME = r"Local\NahidaOriginalWornPreviews"
SUMMARY_COLUMNS = "id, job_key, state, script, created_at, started_at, finished_at, returncode, attempts"


def connect(folder):
    folder.mkdir(parents=True, exist_ok=True)
    database = sqlite3.connect(folder / "jobs.sqlite3", timeout=30, isolation_level=None)
    database.row_factory = sqlite3.Row
    database.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY,
            job_key TEXT NOT NULL UNIQUE,
            script TEXT NOT NULL,
            arguments TEXT NOT NULL,
            cwd TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'queued',
            attempts INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            started_at TEXT,
            finished_at TEXT,
            returncode INTEGER,
            output TEXT
        )
    """)
    queue_policy.schema(database)
    return database


def enqueue(database, script, arguments, key=None, retry=False, *, managed=None):
    script = str(script.resolve(strict=True))
    if not Path(script).is_file():
        raise ValueError(f"Script is not a file: {script}")
    cwd = str(Path.cwd())
    args_json = json.dumps(arguments, ensure_ascii=False)
    if key is None:
        identity = json.dumps([os.path.normcase(script), arguments, os.path.normcase(cwd)])
        key = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    elif not key.strip():
        raise ValueError("Job key must not be blank")
    database.execute("BEGIN IMMEDIATE")
    try:
        added = database.execute(
            """INSERT INTO jobs(job_key, script, arguments, cwd)
               VALUES (?, ?, ?, ?) ON CONFLICT(job_key) DO NOTHING""",
            (key, script, args_json, cwd),
        ).rowcount == 1
        job = database.execute("SELECT * FROM jobs WHERE job_key = ?", (key,)).fetchone()
        if (os.path.normcase(job["script"]), job["arguments"], os.path.normcase(job["cwd"])) != (
            os.path.normcase(script), args_json, os.path.normcase(cwd)
        ):
            raise ValueError(f"Job key belongs to another command: {key}")
        queue_policy.attach(database,job["id"],added,managed)
        retried = False
        if retry and job["state"] == "failed":
            database.execute(
                """UPDATE jobs SET state = 'queued', started_at = NULL, finished_at = NULL,
                   returncode = NULL, output = NULL WHERE id = ?""",
                (job["id"],),
            )
            retried = True
        database.commit()
    except BaseException:
        database.rollback()
        raise
    return {"id": job["id"], "key": key, "state": "queued" if retried else job["state"],
            "added": added, "retried": retried}


@contextmanager
def worker_lock():
    # The existing worn-preview runners use the presence of this mutex as a lock.
    # Keep a handle in the Blender child so a worker crash cannot release it early.
    system = ctypes.WinDLL("kernel32", use_last_error=True)
    create = system.CreateMutexW
    create.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    create.restype = wintypes.HANDLE
    close = system.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    handle = create(None, False, MUTEX_NAME)
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    try:
        if error == 183:
            raise RuntimeError("A Blender queue worker or worn preview is already running.")
        os.set_handle_inheritable(handle, True)
        # Local mutexes are session-scoped. Isolated desktop sessions share
        # the queue directory and must not invalidate another worker's job.
        open_file = system.CreateFileW
        open_file.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                              ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        open_file.restype = wintypes.HANDLE
        # GENERIC_WRITE, no sharing, OPEN_ALWAYS. The file stays in place.
        guard = open_file(str(QUEUE_DIR / "worker.lock"), 0x40000000, 0, None, 4, 0x80, None)
        if guard == ctypes.c_void_p(-1).value:
            error = ctypes.get_last_error()
            if error == 32:
                raise RuntimeError("A Blender queue worker is already running in another session.")
            raise ctypes.WinError(error)
        try:
            os.set_handle_inheritable(guard, True)
            yield [handle, guard]
        finally:
            close(guard)
    finally:
        close(handle)


def claim(database):
    return queue_policy.claim(database)


def invoke(blender, job, lock):
    command = [str(blender), "--background", "--disable-autoexec", "--python-exit-code", "1",
               "--python", str(CYCLES_SETUP), "--python", job["script"]]
    arguments = json.loads(job["arguments"])
    if arguments:
        command.extend(["--", *arguments])
    startup = subprocess.STARTUPINFO(lpAttributeList={"handle_list": lock})
    timeout = job.get('timeout') if isinstance(job,dict) else None
    if isinstance(job,dict) and job.get('deadline'):
        timeout = min(timeout,job['deadline']-time.time())
        if timeout <= 0:
            return None, 'Queue deadline reached before launch'
    try:
        with subprocess.Popen(
            command, cwd=job["cwd"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, startupinfo=startup, close_fds=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ) as blender_process:
            return queue_policy.collect(blender_process,timeout,OUTPUT_LIMIT)
    except OSError as error:
        return None, f"Blender could not be run: {error}"


def blender_running():
    class ProcessEntry(ctypes.Structure):
        _fields_ = [
            ("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
            ("default_heap", ctypes.c_size_t), ("module_id", wintypes.DWORD),
            ("thread_count", wintypes.DWORD), ("parent_id", wintypes.DWORD),
            ("priority", wintypes.LONG), ("flags", wintypes.DWORD), ("exe", wintypes.WCHAR * 260),
        ]

    system = ctypes.WinDLL("kernel32", use_last_error=True)
    snapshot = system.CreateToolhelp32Snapshot
    snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    snapshot.restype = wintypes.HANDLE
    first, next_process = system.Process32FirstW, system.Process32NextW
    for read_process in (first, next_process):
        read_process.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessEntry))
        read_process.restype = wintypes.BOOL
    close = system.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    handle = snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = ProcessEntry(size=ctypes.sizeof(ProcessEntry))
        present = first(handle, ctypes.byref(entry))
        while present:
            if entry.exe.casefold() == "blender.exe":
                return True
            present = next_process(handle, ctypes.byref(entry))
        error = ctypes.get_last_error()
        if error != 18:  # ERROR_NO_MORE_FILES
            raise ctypes.WinError(error)
        return False
    finally:
        close(handle)


def run(database, blender, watch, idle_seconds):
    blender = blender.resolve(strict=True)
    if not blender.is_file():
        raise ValueError(f"Blender is not a file: {blender}")
    with worker_lock() as handle:
        database.execute("""
            UPDATE jobs SET state = 'failed', finished_at = CURRENT_TIMESTAMP,
                            output = 'The previous worker ended before recording a result.'
            WHERE state = 'running'
        """)
        idle_deadline = time.monotonic() + idle_seconds
        while True:
            pending = database.execute("SELECT 1 FROM jobs WHERE state = 'queued' LIMIT 1").fetchone()
            if pending is None:
                remaining = idle_deadline - time.monotonic()
                if not watch or remaining <= 0:
                    return
                time.sleep(min(1, remaining))
                continue
            if blender_running():
                raise RuntimeError("Blender is running outside the queue. Jobs are still queued.")
            job = claim(database)
            if job is None:
                continue
            print(f"Job {job['id']} running", flush=True)
            returncode, output = invoke(blender, job, handle)
            state = "succeeded" if returncode == 0 else "failed"
            database.execute(
                """UPDATE jobs SET state = ?, finished_at = CURRENT_TIMESTAMP,
                                   returncode = ?, output = ? WHERE id = ?""",
                (state, returncode, output, job["id"]),
            )
            print(f"Job {job['id']} {state}", flush=True)
            idle_deadline = time.monotonic() + idle_seconds


def status(database, job_id):
    if job_id is None:
        rows = database.execute(f"SELECT {SUMMARY_COLUMNS} FROM jobs ORDER BY id").fetchall()
        return [dict(row) for row in rows]
    row = database.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown job: {job_id}")
    result = dict(row)
    result["arguments"] = json.loads(result["arguments"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    submit = commands.add_parser("enqueue")
    queue_policy.options(submit)
    submit.add_argument("--script", required=True, type=Path)
    submit.add_argument("--key", help="Stable identity for this job")
    submit.add_argument("--retry", action="store_true", help="Requeue a matching failed job")
    submit.add_argument("--args", nargs=argparse.REMAINDER, default=[],
                        help="Script arguments. Pass this option last.")
    worker = commands.add_parser("run")
    worker.add_argument("--blender", type=Path, default=DEFAULT_BLENDER)
    worker.add_argument("--watch", action="store_true", help="Wait for jobs after the queue drains")
    worker.add_argument("--idle-seconds", type=int, default=60, help="Stop after this much idle time")
    query = commands.add_parser("status")
    query.add_argument("job_id", type=int, nargs="?")
    args = parser.parse_args()
    if args.command == "run" and args.idle_seconds < 0:
        parser.error("--idle-seconds must be nonnegative")
    try:
        with closing(connect(QUEUE_DIR)) as database:
            if args.command == "run":
                run(database, args.blender, args.watch, args.idle_seconds)
                return 0
            result = (enqueue(database, args.script, args.args, args.key, args.retry, managed=queue_policy.policy(args))
                      if args.command == "enqueue" else status(database, args.job_id))
            print(json.dumps(result, ensure_ascii=False))
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
        print(error, file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
