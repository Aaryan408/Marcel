"""Run any number of these: python -m app.worker"""
import signal
import threading
import time

from . import db, queue
from .pipeline import process

stop = threading.Event()


def main() -> None:
    for s in (signal.SIGINT, signal.SIGTERM):
        signal.signal(s, lambda *_: stop.set())  # finish the current unit, then exit
    db.init()
    print("worker ready", flush=True)
    last_reap = 0.0
    while not stop.is_set():
        try:
            if time.monotonic() - last_reap > 10:
                queue.reap()
                last_reap = time.monotonic()
            task = queue.claim()
            if not task:
                stop.wait(1)
                continue
            with queue.heartbeat(task):
                process(task)
        except Exception as e:  # e.g. the database restarted; the lease protects the unit
            print(f"worker error: {type(e).__name__}: {e}", flush=True)
            stop.wait(3)


if __name__ == "__main__":
    main()
