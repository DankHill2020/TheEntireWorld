"""Safe command and entry-point dispatch for workers in frozen desktop builds."""

from __future__ import annotations

import importlib
import sys
from collections.abc import Sequence


WORKER_MARKER = "--tech-connector-worker"
WORKER_SEPARATOR = "--"
ALLOWED_WORKER_MODULES = frozenset({
    "tech_connector.game_engine.rendering.material_mask_gpu",
    "tech_connector.knowledge.build_knowledge_index_v2",
})


def is_frozen_runtime() -> bool:
    """Return whether the current process is a packaged executable."""

    return bool(getattr(sys, "frozen", False))


def module_worker_command(
    module: str,
    arguments: Sequence[str] = (),
    *,
    executable: str | None = None,
    frozen: bool | None = None,
) -> list[str]:
    """Build a module-worker command without treating a frozen EXE as Python."""

    if module not in ALLOWED_WORKER_MODULES:
        raise ValueError(f"Unsupported packaged worker module: {module}")
    program = str(executable or sys.executable)
    packaged = is_frozen_runtime() if frozen is None else bool(frozen)
    tail = [str(value) for value in arguments]
    if packaged:
        return [program, WORKER_MARKER, module, WORKER_SEPARATOR, *tail]
    return [program, "-X", "faulthandler", "-u", "-m", module, *tail]


def parse_frozen_worker_request(
    argv: Sequence[str] | None = None,
    *,
    frozen: bool | None = None,
) -> tuple[str, list[str]] | None:
    """Parse an explicit packaged-worker request, rejecting arbitrary modules."""

    packaged = is_frozen_runtime() if frozen is None else bool(frozen)
    values = list(sys.argv[1:] if argv is None else argv)
    if not packaged or not values or values[0] != WORKER_MARKER:
        return None
    if len(values) < 2 or values[1] not in ALLOWED_WORKER_MODULES:
        raise ValueError("The packaged worker request is missing or unsupported.")
    module = values[1]
    tail = values[2:]
    if tail and tail[0] == WORKER_SEPARATOR:
        tail = tail[1:]
    return module, tail


def run_requested_frozen_worker(argv: Sequence[str] | None = None) -> int | None:
    """Run an allowlisted frozen worker and return its process exit code."""

    request = parse_frozen_worker_request(argv)
    if request is None:
        return None
    module_name, arguments = request
    module = importlib.import_module(module_name)
    main = getattr(module, "main", None)
    if not callable(main):
        raise RuntimeError(f"Packaged worker has no callable main(): {module_name}")
    result = main(arguments)
    return int(result or 0)
