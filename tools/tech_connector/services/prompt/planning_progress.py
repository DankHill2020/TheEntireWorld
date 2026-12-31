"""Request-scoped public milestones. No token streams or model-written narratives."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import re
import time

_current = ContextVar("tc_plan_progress", default=None)


@contextmanager
def planning_updates(emit):
    state = {"emit": emit, "started": time.monotonic(), "last": None}
    token = _current.set(state)
    try:
        yield
    finally:
        _current.reset(token)


def report_planning(method):
    """Let headless callers subscribe without resetting nested plan phases."""
    @wraps(method)
    def wrapped(*args, **kwargs):
        callback = kwargs.get("progress_callback")
        if callback is None:
            return method(*args, **kwargs)
        if not callable(callback):
            raise TypeError("progress_callback must be callable")
        with planning_updates(lambda stage, msg: callback({"stage": stage, "message": msg})):
            return method(*args, **kwargs)
    return wrapped


def milestone(message):
    """Only pass controller-authored text and checked counts or registry labels."""
    state = _current.get()
    if state is None or state["last"] == message:
        return
    state["last"] = message
    seconds = int(time.monotonic() - state["started"])
    elapsed = f" · {seconds}s" if seconds >= 5 else ""
    try:
        state["emit"]("planning", f"Plan · {message}{elapsed}")
    except Exception:
        # A disconnected progress listener cannot invalidate a plan.
        pass


def checking(proposal):
    if _current.get() is None:
        return
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    labels = []
    calls = proposal.get("function_calls") if isinstance(proposal, dict) else None
    if not isinstance(calls, (tuple, list)):
        calls = []
    for call in calls[:16]:
        args = call.get("arguments") if isinstance(call, dict) else None
        if not isinstance(args, dict):
            continue
        host, operation = args.get("host"), args.get("operation")
        if not all(isinstance(s, str) and re.fullmatch(r"[\w.]{1,96}", s) for s in (host, operation)):
            continue
        try:
            descriptor = registered_dcc_operation(host, operation)
        except Exception:
            continue
        if descriptor is None:
            continue
        label = getattr(descriptor, "label", "") or operation.rsplit(".", 1)[-1].replace("_", " ")
        if label not in labels and re.fullmatch(r"[\w .()/-]{1,60}", label):
            labels.append(label)
        if len(labels) == 3:
            break
    if labels:
        suffix = f" and {len(calls)-len(labels)} more" if len(calls) > len(labels) else ""
        milestone("Checking proposed actions · " + ", ".join(labels) + suffix)
    elif calls:
        milestone(f"Checking {len(calls)} proposed actions against the request")
    else:
        milestone("Checking whether the proposed steps cover the requirements")


def repairing(review, attempt, strategy):
    outstanding = len(review.get("missing") or []) + len(review.get("distorted") or [])
    detail = {"fill_gaps":"Filling gaps in the proposed steps",
              "isolate_requirement":"Rechecking unresolved requirements separately",
              "rebuild_dependencies":"Rebuilding the order of dependent steps"}.get(
                  strategy, "Looking for another supported approach")
    suffix = (" · 1 open finding" if outstanding == 1 else
              f" · {outstanding} open findings" if outstanding else "")
    milestone(f"Revision {attempt} · {detail}{suffix}")

