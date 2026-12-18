"""Read-only live arena snapshots for the Windows A/B viewer."""
from contextlib import contextmanager
import json
import mmap
import threading
import time

CAPACITY = 2 ** 21


def channel(root, index):
    return mmap.mmap(-1, CAPACITY, tagname=f"Local\\BrotatoAI-{root.name}-{index}")


def active(root):
    """Windows releases the coordinator's byte lock even on an abrupt exit."""
    import msvcrt
    with (root/"active.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return True
        msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        return False


def snapshot(view):
    job = view.job
    frame = dict(view.latest[1]) if view.latest else {}
    frame.pop("toggled", None)
    state = dict(latest=(time.monotonic(), frame), status=view.status,
                 score=view.score, motion=view.motion, episodes=view.episodes,
                 steps=view.steps, total=getattr(view, "total_steps", 0), offset=view.offset,
                 action=view.action, updates=getattr(job.get("policy"), "updates", 0),
                 job=dict(variant=job.get("variant"), run=job.get("run"), runs=job.get("runs"),
                          wave=job.get("wave"), needs=job.get("needs"), recent=job.get("recent", ()), shop=job.get("shop", ())[-1:]))
    return json.dumps(state, separators=(",", ":")).encode()


def read(stream):
    header = stream[:8]
    size = int.from_bytes(header[4:], "little")
    if not 0 < size <= CAPACITY - 8:
        return None
    body = stream[8:8+size]
    if stream[:8] != header:
        return None
    return json.loads(body)


@contextmanager
def publish(root, views):
    streams = [channel(root, view.job["index"]) for view in views]
    closed = threading.Event()

    def update():
        sequence = 0
        while not closed.wait(0.2):
            sequence += 1
            for view, stream in zip(views, streams):
                body = snapshot(view)
                if len(body) <= CAPACITY - 8:
                    stream[:8] = bytes(8)
                    stream[8:8+len(body)] = body
                    stream[:8] = sequence.to_bytes(4, "little") + len(body).to_bytes(4, "little")

    thread = threading.Thread(target=update, daemon=True)
    thread.start()
    try:
        yield
    finally:
        closed.set()
        thread.join()
        for stream in streams:
            stream.close()
