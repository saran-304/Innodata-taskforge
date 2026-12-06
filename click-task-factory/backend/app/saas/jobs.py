"""Database-backed background jobs.

A job row is claimed atomically (``UPDATE … WHERE status='queued'``), so several
workers (threads in the API process, or ``python -m app.saas.cli worker``
processes) can share one queue without running a job twice.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
import traceback
import uuid
from collections.abc import Callable
from datetime import timedelta

from sqlalchemy import select, update

from app.saas.db import new_session
from app.saas.models import Job, utcnow

LOGGER = logging.getLogger("taskforge.jobs")
MAX_LOG_CHARS = 200_000
STALE_AFTER = timedelta(hours=int(os.environ.get("TASKFORGE_JOB_STALE_HOURS", "3")))

Handler = Callable[[Job, Callable[[str], None]], dict]


class JobCancelled(Exception):
    """Raised by a handler that noticed a cancellation request; the job ends as 'cancelled'."""
HANDLERS: dict[str, Handler] = {}


def handler(kind: str):
    def deco(fn: Handler) -> Handler:
        HANDLERS[kind] = fn
        return fn

    return deco


def enqueue(db, kind: str, params: dict, *, workspace_id: int | None, user_id: int | None, max_attempts: int = 1) -> Job:
    if kind not in HANDLERS:
        raise ValueError(f"unknown job kind {kind}")
    job = Job(
        id=uuid.uuid4().hex,
        kind=kind,
        params=params,
        workspace_id=workspace_id,
        user_id=user_id,
        max_attempts=max_attempts,
    )
    db.add(job)
    db.flush()
    return job


def _append_log(job_id: str, line: str) -> None:
    db = new_session()
    try:
        job = db.get(Job, job_id)
        if job is None:
            return
        stamp = utcnow().strftime("%H:%M:%S")
        text = (job.log + f"{stamp} {line}\n")[-MAX_LOG_CHARS:]
        job.log = text
        db.commit()
    finally:
        db.close()


def claim(worker_id: str, kinds: set[str] | None = None) -> Job | None:
    db = new_session()
    try:
        q = select(Job.id).where(Job.status == "queued").order_by(Job.created_at).limit(5)
        if kinds:
            q = q.where(Job.kind.in_(kinds))
        for job_id in db.scalars(q).all():
            res = db.execute(
                update(Job)
                .where(Job.id == job_id, Job.status == "queued")
                .values(status="running", locked_by=worker_id, started_at=utcnow(), attempts=Job.attempts + 1)
            )
            db.commit()
            if res.rowcount == 1:
                return db.get(Job, job_id)
        return None
    finally:
        db.close()


_job_scope = threading.local()


def on_job_end(closer: Callable[[], None]) -> bool:
    """Register ``closer`` to run when the job running on this thread ends (succeeded, failed or cancelled).

    Resources a handler opens for the duration of one job (a Gemini client, for example) are closed here,
    once, after the handler returns or raises. Returns False when no job is running on this thread, in which
    case nothing was registered and the caller remains responsible for closing."""
    closers = getattr(_job_scope, "closers", None)
    if closers is None:
        return False
    closers.append(closer)
    return True


def _close_job_resources(job: Job, closers: list[Callable[[], None]]) -> None:
    for closer in reversed(closers):
        try:
            closer()
        except Exception:  # a failed close is logged; it does not change the job's recorded outcome
            LOGGER.error("job %s (%s): closing a resource failed\n%s", job.id, job.kind, traceback.format_exc())


def run_one(job: Job) -> None:
    fn = HANDLERS.get(job.kind)

    def log(msg: str) -> None:
        _append_log(job.id, msg)

    status, result, error = "succeeded", {}, ""
    closers: list[Callable[[], None]] = []
    outer = getattr(_job_scope, "closers", None)
    _job_scope.closers = closers
    try:
        if fn is None:
            raise RuntimeError(f"no handler for job kind {job.kind}")
        result = fn(job, log) or {}
    except JobCancelled as exc:
        status, error = "cancelled", str(exc)[:1000] or "cancelled by user"
        log(f"cancelled: {error}")
    except Exception as exc:  # recorded on the job, never swallowed
        status, error = "failed", f"{type(exc).__name__}: {exc}"[:1000]
        LOGGER.error("job %s (%s) failed\n%s", job.id, job.kind, traceback.format_exc())
        log(f"error: {error}")
    finally:
        _job_scope.closers = outer
        _close_job_resources(job, closers)
    db = new_session()
    try:
        row = db.get(Job, job.id)
        if row is not None:
            if status == "failed" and row.attempts < row.max_attempts:
                row.status = "queued"  # controlled retry
                row.error = error
            else:
                row.status, row.result, row.error = status, result, error
                row.finished_at = utcnow()
            db.commit()
    finally:
        db.close()


def recover_stale() -> int:
    """Mark jobs left 'running' by a dead worker as interrupted (retryable)."""
    db = new_session()
    try:
        cutoff = utcnow() - STALE_AFTER
        rows = db.scalars(select(Job).where(Job.status == "running")).all()
        n = 0
        for job in rows:
            started = job.started_at
            if started is not None and started.tzinfo is None:
                from datetime import timezone

                started = started.replace(tzinfo=timezone.utc)
            if started is None or started < cutoff or job.locked_by.endswith(":inproc-dead"):
                job.status, job.error, job.finished_at = "interrupted", "worker stopped while the job was running", utcnow()
                n += 1
        db.commit()
        return n
    finally:
        db.close()


def interrupt_own(prefix: str) -> int:
    """At API start-up: jobs held by an earlier in-process worker of this host are dead."""
    db = new_session()
    try:
        rows = db.scalars(select(Job).where(Job.status == "running", Job.locked_by.like(f"{prefix}%"))).all()
        for job in rows:
            job.status, job.error, job.finished_at = "interrupted", "server restarted while the job was running", utcnow()
        db.commit()
        return len(rows)
    finally:
        db.close()


class Worker:
    def __init__(self, name: str = "worker", poll_s: float = 1.0, kinds: set[str] | None = None,
                 report_sandbox_s: float | None = None):
        self.id = f"{socket.gethostname()}:{name}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self.poll_s = poll_s
        self.kinds = kinds
        self.report_sandbox_s = report_sandbox_s  # standalone worker: publish its sandbox status this often
        self._reported = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def loop(self) -> None:
        while not self._stop.is_set():
            if self.report_sandbox_s and time.monotonic() - self._reported >= self.report_sandbox_s:
                self._reported = time.monotonic()
                try:
                    from app.saas import sandbox

                    sandbox.report_status(self.id)
                except Exception:  # never stop the worker over a status file
                    LOGGER.exception("sandbox status report failed")
            try:
                job = claim(self.id, self.kinds)
            except Exception:  # database briefly unavailable
                LOGGER.exception("claim failed")
                job = None
            if job is None:
                self._stop.wait(self.poll_s)
                continue
            run_one(job)

    def start(self) -> "Worker":
        self._thread = threading.Thread(target=self.loop, name=f"taskforge-{self.id}", daemon=True)
        self._thread.start()
        return self

    def stop(self, timeout: float = 5) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)


def drain(max_jobs: int = 50, timeout_s: float = 600) -> int:
    """Run queued jobs synchronously (tests and the CLI)."""
    done, deadline = 0, time.monotonic() + timeout_s
    wid = f"drain:{os.getpid()}"
    while done < max_jobs and time.monotonic() < deadline:
        job = claim(wid)
        if job is None:
            break
        run_one(job)
        done += 1
    return done


def cancel_queued(job_id: str) -> bool:
    """Cancel a job that no worker has claimed yet (atomic with claim())."""
    db = new_session()
    try:
        res = db.execute(update(Job).where(Job.id == job_id, Job.status == "queued")
                         .values(status="cancelled", error="cancelled by user", finished_at=utcnow()))
        db.commit()
        return res.rowcount == 1
    finally:
        db.close()
