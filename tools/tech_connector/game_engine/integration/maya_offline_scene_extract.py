"""Maya-standalone entry point for converting a saved scene into a TC scene."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
from pathlib import Path
import traceback


def _progress(percent: int, description: str) -> None:
    print(
        "TC_PROGRESS:" + json.dumps({"percent": int(percent), "description": str(description)}),
        flush=True,
    )


def convert(
    source: str,
    output: str,
    *,
    embed_original_source: bool = False,
    max_embedded_source_bytes: int = 256 * 1024 * 1024,
) -> None:
    import maya.standalone

    maya.standalone.initialize(name="python")
    try:
        import maya.cmds as cmds

        source_path = Path(source).expanduser().resolve()
        output_path = Path(output).expanduser().resolve()
        _progress(1, f"Opening {source_path.name} in Maya batch")
        cmds.file(str(source_path), open=True, force=True, prompt=False)

        from tech_connector.bridges.maya.maya_bridge import MayaBridge
        from tech_connector.game_engine.scene.tc_scene_conversion_service import (
            capture_maya_scene,
            convert_scene_packets_to_tc,
        )

        class InProcessMayaBridge(MayaBridge):
            """Run existing authoritative bridge capture code in this Maya process."""

            def execute_on_port(self, code, port=0, timeout=5, cancel_event=None):
                if cancel_event is not None and cancel_event.is_set():
                    return False, "Maya batch conversion canceled."
                stream = io.StringIO()
                namespace = {"__name__": "__tech_connector_offline_capture__"}
                try:
                    with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
                        exec(compile(str(code), "<tech-connector-maya-capture>", "exec"), namespace, namespace)
                    return True, stream.getvalue()
                except Exception:
                    return False, stream.getvalue() + traceback.format_exc()

        snapshot, topology, binding, issues = capture_maya_scene(
            1,
            include_animation=True,
            progress_callback=_progress,
            bridge=InProcessMayaBridge(),
        )
        _progress(95, "Compiling standalone TC scene")
        result = convert_scene_packets_to_tc(
            snapshot,
            rig_topology=topology,
            deformation_binding=binding,
            source_provider="maya",
            include_animation=True,
            include_materials=True,
            embed_original_source=embed_original_source,
            max_embedded_source_bytes=max_embedded_source_bytes,
            initial_issues=issues,
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        result.save(output_path)
        _progress(100, f"Saved {output_path.name}")
    finally:
        maya.standalone.uninitialize()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--embed-original-source", action="store_true")
    parser.add_argument("--max-embedded-source-bytes", type=int, default=256 * 1024 * 1024)
    arguments = parser.parse_args()
    convert(
        arguments.input,
        arguments.output,
        embed_original_source=arguments.embed_original_source,
        max_embedded_source_bytes=arguments.max_embedded_source_bytes,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
