"""Merge verified John pose-cache libraries without losing source provenance."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import sys


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def merge(base_dir: Path, additional_dir: Path, *, prefix: str = "kaykit_") -> dict:
    base_dir = base_dir.expanduser().resolve()
    additional_dir = additional_dir.expanduser().resolve()
    base_path, additional_path = base_dir / "library.json", additional_dir / "library.json"
    base = json.loads(base_path.read_text(encoding="utf-8"))
    additional = json.loads(additional_path.read_text(encoding="utf-8"))
    if base.get("schema") != additional.get("schema"):
        raise ValueError("Motion library schemas do not match.")
    if base.get("joint_names") != additional.get("joint_names"):
        raise ValueError("Motion library joint topology does not match.")
    merged = dict(base)
    merged["clips"] = dict(base.get("clips") or {})
    added_roles = []
    for role, metadata in sorted(dict(additional.get("clips") or {}).items()):
        source = additional_dir / str(metadata["file"])
        if _sha256(source) != str(metadata.get("sha256") or ""):
            raise ValueError(f"Additional motion cache hash mismatch: {source}")
        merged_role = f"{prefix}{role}"
        if merged_role in merged["clips"]:
            raise ValueError(f"Motion role already exists: {merged_role}")
        destination = base_dir / f"{merged_role}.pose.f32"
        shutil.copy2(source, destination)
        copied = dict(metadata)
        copied["file"] = destination.name
        copied["sha256"] = _sha256(destination)
        copied["source_library"] = str(additional.get("source") or additional.get("credit") or "additional")
        merged["clips"][merged_role] = copied
        added_roles.append(merged_role)
    attributions = list(base.get("attributions") or [])
    for attribution in additional.get("attributions") or ():
        row = dict(attribution)
        row["roles"] = added_roles
        attributions.append(row)
    merged["attributions"] = attributions
    sources = list(base.get("sources") or [])
    for source in additional.get("sources") or ():
        if source not in sources:
            sources.append(source)
    if not additional.get("sources"):
        sources.append({
            "source_url": str(additional.get("source_url") or ""),
            "license": str(additional.get("license") or ""),
        })
    merged["sources"] = sources
    licenses = []
    for value in (base.get("license"), additional.get("license")):
        for item in str(value or "").split(","):
            item = item.strip()
            if item and item not in licenses:
                licenses.append(item)
    merged["license"] = ", ".join(licenses)
    merged["credit"] = "; ".join(value for value in (
        str(base.get("credit") or "").strip(), str(additional.get("credit") or "").strip(),
    ) if value)
    merged["changes"] = "; ".join(value for value in (
        str(base.get("changes") or "").strip(), str(additional.get("changes") or "").strip(),
    ) if value)
    fingerprints = sorted((str(base.get("source_sha256") or ""), str(additional.get("source_sha256") or "")))
    merged["source_sha256"] = hashlib.sha256("\n".join(fingerprints).encode("utf-8")).hexdigest()
    merged["corpus_summary"] = {
        "base_clip_count": len(base.get("clips") or {}),
        "added_clip_count": len(added_roles),
        "total_clip_count": len(merged["clips"]),
        "added_prefix": prefix,
    }
    temporary = base_path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
    temporary.replace(base_path)
    return merged


if __name__ == "__main__":
    if len(sys.argv) not in {3, 4}:
        raise SystemExit("Expected BASE_LIBRARY_DIR ADDITIONAL_LIBRARY_DIR [PREFIX]")
    result = merge(Path(sys.argv[1]), Path(sys.argv[2]), prefix=sys.argv[3] if len(sys.argv) == 4 else "kaykit_")
    print(json.dumps(result["corpus_summary"], indent=2))
