"""Warm-shutdown the local Celery worker without killing active tasks."""

import os
import signal
import time
from pathlib import Path


def process_identity(pid):
    """Return process state and start time, or None after it exits."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    fields = stat.rsplit(") ", 1)[1].split()
    return fields[0], fields[19]


def drain_worker(app, node, timeout=600):
    """Signal the worker master and wait, refusing to force termination."""
    replies = app.control.inspect(destination=[node], timeout=5).stats()
    worker = replies.get(node) if isinstance(replies, dict) else None
    pid = worker.get("pid") if isinstance(worker, dict) else None
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
        raise RuntimeError("Could not identify the local Celery worker PID")

    identity = process_identity(pid)
    if identity is None or identity[0] == "Z":
        raise RuntimeError("Local Celery worker exited before shutdown")
    command = Path(f"/proc/{pid}/cmdline").read_bytes()
    if b"celery" not in command or (
        b"worker" not in command and b":MainProcess" not in command
    ):
        raise RuntimeError("Reported PID does not identify a Celery worker")

    print("Waiting for the local Celery worker to finish active tasks.", flush=True)
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        print("Local Celery worker already exited.", flush=True)
        return
    deadline = time.monotonic() + timeout
    while True:
        current = process_identity(pid)
        if current is None or current[0] == "Z" or current[1] != identity[1]:
            print("Local Celery worker exited.", flush=True)
            return
        if time.monotonic() >= deadline:
            raise RuntimeError("Worker drain timed out; worker was not force-killed")
        time.sleep(1)


if __name__ == "__main__":
    from celery.utils.nodenames import default_nodename

    from app.celery import app as celery_app

    drain_worker(celery_app, default_nodename(None))
