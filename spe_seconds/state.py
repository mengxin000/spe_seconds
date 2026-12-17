from contextlib import contextmanager
from pathlib import Path
import os,json,tempfile,time

def read_json(path,default=None):
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError):
        return default


@contextmanager
def atomic_path(path):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix="."+path.name+"-",dir=path.parent)
    os.close(fd)
    tmp=Path(name)
    try:
        yield tmp
        for attempt in range(3):
            try:
                os.replace(tmp,path)
                break
            except PermissionError:
                if attempt==2:
                    raise
                time.sleep(.04)
    finally:
        tmp.unlink(missing_ok=True)


def write_json(path,value):
    with atomic_path(path) as tmp:
        tmp.write_text(json.dumps(value,ensure_ascii=False,allow_nan=False,indent=2),encoding="utf8")


@contextmanager
def worker_lock(root):
    root.mkdir(parents=True,exist_ok=True)
    with (root/"worker.lock").open("a+b") as f:
        platform=os.name
        if platform=="nt":
            import msvcrt
            if f.seek(0,2)==0:
                f.write(b"0")
                f.flush()
            f.seek(0)
            try:
                msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:
                yield False
                return
        else:
            import fcntl
            try:
                fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
        try:
            yield True
        finally:
            if platform=="nt":
                f.seek(0)
                msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
            else:
                fcntl.flock(f,fcntl.LOCK_UN)
