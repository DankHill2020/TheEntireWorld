from __future__ import annotations

"""Safe retention for generated qualification run directories."""

from pathlib import Path
import shutil
from typing import Iterable


DEFAULT_MINIMUM_FREE_BYTES = 20 * 1024 * 1024 * 1024


class QualificationStorageBudgetError(RuntimeError):
    """Raised before a qualification run can exhaust its destination drive."""


def qualification_storage_health(
    path: str | Path,
    *,
    minimum_free_bytes: int = DEFAULT_MINIMUM_FREE_BYTES,
) -> dict[str, int | bool | str]:
    """Return the free-space gate for the volume containing ``path``."""

    candidate = Path(path).expanduser().resolve()
    probe = candidate
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    usage = shutil.disk_usage(probe)
    minimum = max(0, int(minimum_free_bytes))
    return {
        "path": str(candidate),
        "volume_probe": str(probe),
        "free_bytes": int(usage.free),
        "minimum_free_bytes": minimum,
        "within_budget": int(usage.free) >= minimum,
    }


def ensure_qualification_storage_budget(
    path: str | Path,
    *,
    minimum_free_bytes: int = DEFAULT_MINIMUM_FREE_BYTES,
) -> dict[str, int | bool | str]:
    """Fail before artifact-heavy work when the destination volume is unsafe."""

    health = qualification_storage_health(
        path, minimum_free_bytes=minimum_free_bytes,
    )
    if health["within_budget"] is not True:
        raise QualificationStorageBudgetError(
            "Qualification storage budget is below the safety floor: "
            f"{int(health['free_bytes'])} bytes free, "
            f"{int(health['minimum_free_bytes'])} required on "
            f"{health['volume_probe']}. Clear generated artifacts before retrying."
        )
    return health


def prune_stale_qualification_runs(
    runs_root: str | Path,
    *,
    keep_run_names: Iterable[str] = (),
    retain_latest_stale: int = 1,
    minimum_free_bytes: int = DEFAULT_MINIMUM_FREE_BYTES,
) -> tuple[str, ...]:
    """Remove stale direct-child run directories beneath one exact runs root.

    Only immediate, non-symlink directories are eligible. Callers pass active
    or resumable run names explicitly; the newest prior run is retained by
    default so a failed replacement cannot destroy the last reproducible
    artifact set. Reports and receipts live above this root and are never
    touched.
    """

    root = Path(runs_root).expanduser().resolve()
    if not root.is_dir():
        ensure_qualification_storage_budget(
            root, minimum_free_bytes=minimum_free_bytes,
        )
        return ()
    keep = {str(value) for value in keep_run_names if str(value).strip()}
    stale_budget = max(0, int(retain_latest_stale))
    eligible: list[Path] = []
    for candidate in root.iterdir():
        if not candidate.is_dir() or candidate.name in keep:
            continue
        if candidate.is_symlink():
            raise RuntimeError(f"Refusing to prune symlinked qualification run: {candidate}")
        resolved = candidate.resolve()
        if resolved.parent != root:
            raise RuntimeError(
                f"Refusing to prune qualification data outside {root}: {resolved}"
            )
        eligible.append(resolved)
    eligible.sort(key=lambda path: (path.stat().st_mtime_ns, path.name.casefold()), reverse=True)
    removed: list[str] = []
    for candidate in eligible[stale_budget:]:
        shutil.rmtree(candidate)
        removed.append(str(candidate))
    ensure_qualification_storage_budget(
        root, minimum_free_bytes=minimum_free_bytes,
    )
    return tuple(sorted(removed, key=str.casefold))


__all__ = [
    "DEFAULT_MINIMUM_FREE_BYTES",
    "QualificationStorageBudgetError",
    "ensure_qualification_storage_budget",
    "prune_stale_qualification_runs",
    "qualification_storage_health",
]
