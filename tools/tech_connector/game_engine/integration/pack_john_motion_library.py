"""Convert baked John animation FBXs into runtime world-pose caches."""

from __future__ import annotations

from array import array
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tech_connector.game_engine.scene.native_fbx_service import import_native_fbx  # noqa: E402
from tech_connector.game_engine.assets.pose_cache_service import compress_pose_cache  # noqa: E402


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pack(source_dir: Path, output_dir: Path) -> dict:
    source_dir, output_dir = source_dir.resolve(), output_dir.resolve()
    john_report = source_dir / "john_motion_library.json"
    kaykit_report = source_dir / "motion_library_report.json"
    report_path = john_report if john_report.is_file() else kaykit_report
    report = json.loads(report_path.read_text(encoding="utf-8"))
    source_url = str(report.get("source_url") or "")
    source_sha256 = str(report.get("source_sha256") or "")
    if not source_sha256:
        source_hashes = sorted(str(row.get("sha256") or "") for row in (report.get("source_files") or {}).values())
        source_sha256 = hashlib.sha256("\n".join(source_hashes).encode("utf-8")).hexdigest()
    output_dir.mkdir(parents=True, exist_ok=True)
    attributions = list(report.get("attributions") or [])
    sources = list(report.get("sources") or [
        {"source_url": str(row.get("url") or ""), "license": str(row.get("license") or "")}
        for row in attributions
    ])
    library = {
        "schema": "tech_connector.john_pose_library.v1",
        "license": str(report.get("license") or "CC0-1.0"),
        "license_url": str(report.get("license_url") or ""),
        "credit": str(report.get("credit") or ""),
        "changes": str(report.get("changes") or ""),
        "attributions": attributions,
        "sources": sources,
        "source_url": source_url, "source_sha256": source_sha256, "clips": {},
        "source_release": str(report.get("source_release") or ""),
        "source_archive_sha256": str(report.get("source_archive_sha256") or ""),
    }
    expected_names: list[str] | None = None
    for role, metadata in report["clips"].items():
        native = import_native_fbx(metadata["path"], timeout=300)
        binding = native.build_deformation_binding()
        skeleton = binding["skeletons"][0]
        names = [str(row["name"]) for row in skeleton["joints"]]
        if expected_names is None:
            expected_names = names
        elif names != expected_names:
            raise ValueError(f"John skeleton topology changed in {role}")
        frame_start = int(native.manifest["frame_start"])
        frame_end = int(native.manifest["frame_end"])
        matrices = array("f")
        for frame in range(frame_start, frame_end + 1):
            pose = native.deformation_pose_at_frame(binding, frame)
            if pose["pose_source"] != "baked_exact":
                raise ValueError(f"No exact baked pose for {role} frame {frame}")
            values = np.frombuffer(pose["skeletons"][0]["joint_matrices_f32"], dtype=np.float32)
            matrices.frombytes(values.tobytes())
        raw_output = output_dir / f"{role}.pose.f32"
        raw_output.write_bytes(matrices.tobytes())
        output = output_dir / f"{role}.pose.tcpc"
        compression = compress_pose_cache(
            raw_output, output,
            frame_count=frame_end - frame_start + 1,
            joint_count=len(expected_names or ()),
        )
        raw_output.unlink()
        library["clips"][role] = {
            "file": output.name, "frames": frame_end - frame_start + 1,
            "fps": float(native.manifest["fps"]), "loop": bool(metadata["loop"]),
            "sha256": compression["compressed_sha256"],
            "uncompressed_sha256": compression["uncompressed_sha256"],
            "uncompressed_bytes": compression["uncompressed_bytes"],
            "compressed_bytes": compression["compressed_bytes"],
            "pose_cache_schema": compression["schema"],
            "codec": compression["codec"], "chunk_frames": compression["chunk_frames"],
            "runtime_file": f"{role}.pose.f32", "source_action": metadata["source_action"],
            "reference_speed": float(metadata.get("reference_speed", 0.0) or 0.0),
        }
        print(f"TC_JOHN_POSE_CACHE {role} {library['clips'][role]['frames']}", flush=True)
    library["joint_names"] = expected_names or []
    (output_dir / "library.json").write_text(json.dumps(library, indent=2), encoding="utf-8")
    return library


if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) != 2:
        raise SystemExit("Expected BAKED_FBX_DIR OUTPUT_DIR")
    result = pack(*(Path(value) for value in args))
    print(f"TC_JOHN_POSE_LIBRARY_OK {len(result['clips'])}", flush=True)
