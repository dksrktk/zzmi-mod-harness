"""Process-owned lease; an old PID or a saved status cannot keep a job alive."""
from contextlib import contextmanager
import os


@contextmanager
def lease(job):
    with (job/"supervisor.lock").open("a+b") as f:
        try:
            if os.name=="nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except (PermissionError,BlockingIOError) as error:
            raise FileExistsError("supervisor already active") from error
        yield


def active(job):
    if not (job/"supervisor.lock").is_file():
        return False
    try:
        with lease(job):
            return False
    except FileExistsError:
        return True
