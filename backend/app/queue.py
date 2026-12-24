"""Postgres task queue. A task row is the checkpoint for one stage of one unit."""
import os
import threading
import time
import uuid

from . import db
from .config import settings


class RetryLater(Exception):
    """Rate limited or out of quota: wait, but do not count it as a failed attempt."""

    def __init__(self, seconds: float, reason: str):
        super().__init__(reason)
        self.seconds, self.reason = seconds, reason


class Permanent(Exception):
    """Retrying cannot help."""


class LeaseLost(Exception):
    """Another worker owns this task now, so our result must be thrown away."""


def reap() -> None:
    """Give back tasks whose worker died. After 3 crashes the unit is failed so it cannot block the queue."""
    with db.tx() as c:
        dead = c.execute("""
            UPDATE tasks SET crashes = crashes + 1, lease_token = NULL, lease_until = NULL,
              status = CASE WHEN crashes + 1 >= 3 THEN 'failed' ELSE 'pending' END,
              error = 'worker stopped while processing this unit'  -- keeps its place in the queue
            WHERE id IN (SELECT id FROM tasks WHERE status = 'running' AND lease_until < now() FOR UPDATE SKIP LOCKED)
            RETURNING id, document_id, stage, unit, status""").fetchall()
        for t in dead:
            c.execute("INSERT INTO task_attempts (task_id, document_id, stage, unit, outcome, error) VALUES (%s,%s,%s,%s,'crash','lease expired')",
                      (t["id"], t["document_id"], t["stage"], t["unit"]))
    from .pipeline import advance, on_failed
    for t in dead:
        if t["status"] == "failed":
            on_failed(t, "worker crashed three times on this unit")
    # A worker can also stop after it saved the last unit and before it started the next stage.
    for d in db.rows("""SELECT id FROM documents d WHERE status = 'processing' AND NOT EXISTS (SELECT 1 FROM tasks WHERE document_id = d.id
                        AND stage IN ('extract','structure','embed') AND status IN ('pending','running'))"""):
        advance(d["id"])


def claim() -> dict | None:
    return db.row("""
        UPDATE tasks SET status = 'running', lease_token = %s, lease_until = now() + make_interval(secs => %s),
          started_at = now(), waiting_for = NULL
        WHERE id = (SELECT id FROM tasks WHERE status = 'pending' AND next_run_at <= now()
                    ORDER BY CASE stage WHEN 'extract' THEN 2 WHEN 'vision' THEN 1 ELSE 0 END, next_run_at, id FOR UPDATE SKIP LOCKED LIMIT 1)
        RETURNING *""", (uuid.uuid4(), settings.lease_seconds))


class heartbeat:
    """Renews the lease while slow work runs."""

    def __init__(self, task: dict):
        self.task, self.stop = task, threading.Event()

    def _beat(self) -> None:
        end = time.monotonic() + settings.unit_seconds
        while not self.stop.wait(settings.lease_seconds / 4):
            if time.monotonic() > end:  # reading hangs and cannot be stopped from here; after three such crashes the page is reported as failed
                print(f"{self.task['stage']}[{self.task['unit']}] took longer than {settings.unit_seconds} s, stopping this worker", flush=True)
                os._exit(1)
            try:
                db.run("UPDATE tasks SET lease_until = now() + make_interval(secs => %s) WHERE id = %s AND lease_token = %s",
                       (settings.lease_seconds, self.task["id"], self.task["lease_token"]))
            except Exception as e:  # the next beat tries again; if they all fail the lease expires, which is safe
                print("heartbeat failed:", e, flush=True)

    def __enter__(self):
        threading.Thread(target=self._beat, daemon=True).start()

    def __exit__(self, *_):
        self.stop.set()


def finish(c, task: dict, ms: int) -> None:
    """Call inside the transaction that saves the unit's output, so both commit or neither does."""
    done = c.execute("""UPDATE tasks SET status = 'done', finished_at = now(), ms = %s, error = NULL, lease_token = NULL, lease_until = NULL
                        WHERE id = %s AND lease_token = %s AND status = 'running' RETURNING id""", (ms, task["id"], task["lease_token"])).fetchone()
    if not done:
        raise LeaseLost()
    c.execute("INSERT INTO task_attempts (task_id, document_id, stage, unit, outcome, ms) VALUES (%s,%s,%s,%s,'ok',%s)",
              (task["id"], task["document_id"], task["stage"], task["unit"], ms))


def release(task: dict, error: Exception, ms: int) -> bool:
    """Record a failure. Returns True when the unit has failed for good."""
    msg = f"{type(error).__name__}: {error}"[:500]
    with db.tx() as c:
        if isinstance(error, RetryLater):
            sql, args = "status = 'pending', waiting_for = %s, next_run_at = now() + make_interval(secs => %s)", (error.reason, error.seconds)
            outcome, failed = "unavailable" if "unavailable" in error.reason else "rate_limited", False
        elif isinstance(error, Permanent) or task["attempts"] + 1 >= settings.max_attempts:
            sql, args = "status = 'failed', attempts = attempts + 1, error = %s", (msg,)
            outcome, failed = "failed", True
        else:
            sql = "status = 'pending', attempts = attempts + 1, error = %s, next_run_at = now() + make_interval(secs => %s * (0.5 + random()))"
            args, outcome, failed = (msg, 2 ** (task["attempts"] + 1)), "retry", False
        ok = c.execute(f"UPDATE tasks SET {sql}, lease_token = NULL, lease_until = NULL WHERE id = %s AND lease_token = %s RETURNING id",
                       (*args, task["id"], task["lease_token"])).fetchone()
        if not ok:
            return False
        c.execute("INSERT INTO task_attempts (task_id, document_id, stage, unit, outcome, error, ms) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                  (task["id"], task["document_id"], task["stage"], task["unit"], outcome, msg, ms))
    return failed
