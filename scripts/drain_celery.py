"""Reversibly pause a local worker and wait for outstanding work to finish."""

import json
import os
import time
from pathlib import Path

STATE_PATH = Path("/vol/.surf-worker-consumers.json")


def inspect_worker(app, node, method):
    """Require the selected worker to reply to an inspection."""
    replies = getattr(app.control.inspect(destination=[node], timeout=5), method)()
    value = replies.get(node) if isinstance(replies, dict) else None
    if not isinstance(value, list):
        raise RuntimeError(f"Missing or invalid {method} reply from the local worker")
    return value


def change_consumer(app, node, method, queue):
    """Require acknowledgement of a targeted consumer change."""
    replies = getattr(app.control, method)(
        queue, destination=[node], reply=True, timeout=5
    )
    if not isinstance(replies, list):
        raise RuntimeError(f"Missing {method} acknowledgement")
    for reply in replies:
        result = reply.get(node) if isinstance(reply, dict) else None
        if isinstance(result, dict) and "ok" in result and "error" not in result:
            return
    raise RuntimeError(f"Missing or failed {method} acknowledgement")


def saved_queues(node, state_path):
    """Load the original consumers, including after an interrupted attempt."""
    state = json.loads(state_path.read_text(encoding="utf-8"))
    queues = state.get("queues")
    if (
        state.get("node") != node
        or not isinstance(queues, list)
        or any(not isinstance(queue, str) or not queue for queue in queues)
    ):
        raise RuntimeError("Invalid local worker consumption state")
    return queues


def pause_worker(app, node, state_path=STATE_PATH):
    """Persist recovery state before stopping delivery of new tasks."""
    if state_path.exists():
        queues = saved_queues(node, state_path)
    else:
        consumers = inspect_worker(app, node, "active_queues")
        queues = [
            queue.get("name") if isinstance(queue, dict) else None
            for queue in consumers
        ]
        if any(not isinstance(queue, str) or not queue for queue in queues):
            raise RuntimeError("Invalid local worker queue list")
        descriptor = os.open(state_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as destination:
            json.dump({"node": node, "queues": queues}, destination)
    for queue in queues:
        change_consumer(app, node, "cancel_consumer", queue)
    if inspect_worker(app, node, "active_queues"):
        raise RuntimeError("Local worker still has active consumers")
    print("Local worker consumption paused.", flush=True)


def drain_worker(app, node, timeout=600, state_path=STATE_PATH):
    """Wait for active, reserved and scheduled tasks without stopping the worker."""
    saved_queues(node, state_path)
    deadline = time.monotonic() + timeout
    while True:
        if inspect_worker(app, node, "active_queues"):
            raise RuntimeError("Local worker consumption is not paused")
        # Inspect in task-transition order so work moving into the pool is counted.
        work = [
            inspect_worker(app, node, method)
            for method in ("scheduled", "reserved", "active")
        ]
        if not any(work):
            print("Local worker has no outstanding tasks.", flush=True)
            return
        if time.monotonic() >= deadline:
            raise RuntimeError("Worker drain timed out; worker remains running")
        time.sleep(1)


def resume_worker(app, node, state_path=STATE_PATH):
    """Restore consumers after an aborted deployment without restarting processes."""
    if not state_path.exists():
        print("No saved worker consumers to restore.", flush=True)
        return
    queues = saved_queues(node, state_path)
    for queue in queues:
        change_consumer(app, node, "add_consumer", queue)
    consumers = inspect_worker(app, node, "active_queues")
    active = {queue.get("name") for queue in consumers if isinstance(queue, dict)}
    if not set(queues).issubset(active):
        raise RuntimeError("Local worker consumers were not restored")
    state_path.unlink()
    print("Local worker consumption restored.", flush=True)


if __name__ == "__main__":
    import sys

    from celery.utils.nodenames import default_nodename

    from app.celery import app as celery_app

    actions = {"pause": pause_worker, "wait": drain_worker, "resume": resume_worker}
    if len(sys.argv) != 2 or sys.argv[1] not in actions:
        raise SystemExit("Expected pause, wait or resume")
    actions[sys.argv[1]](celery_app, default_nodename(None))
