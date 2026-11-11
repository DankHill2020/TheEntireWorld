"""Convert saved DCC scenes without requiring an interactive DCC session."""

from __future__ import annotations

import glob
import json
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time
from typing import Any

from tech_connector.game_engine.scene.native_fbx_service import (
    NATIVE_SCENE_EXTENSIONS,
    import_native_scene,
)
from tech_connector.game_engine.scene.source_embedding_service import DEFAULT_MAX_EMBEDDED_SOURCE_BYTES
from tech_connector.game_engine.scene.tc_scene_conversion_service import (
    convert_native_scene_asset_to_tc,
)


MAYA_SCENE_EXTENSIONS = frozenset({".ma", ".mb"})
UNREAL_SCENE_EXTENSIONS = frozenset({".uproject", ".umap"})
OFFLINE_SCENE_EXTENSIONS = frozenset(
    set(NATIVE_SCENE_EXTENSIONS) | set(MAYA_SCENE_EXTENSIONS) | set(UNREAL_SCENE_EXTENSIONS)
)
_PROGRESS_PREFIX = "TC_PROGRESS:"


def find_mayapy_executable() -> Path | None:
    configured = os.environ.get("TECH_CONNECTOR_MAYAPY") or os.environ.get("MAYAPY_EXECUTABLE")
    candidates = [configured]
    candidates.extend(sorted(glob.glob(r"C:\Program Files\Autodesk\Maya*\bin\mayapy.exe"), reverse=True))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate).resolve()
    return None


def find_unreal_command_executable() -> Path | None:
    configured = os.environ.get("TECH_CONNECTOR_UNREAL_CMD") or os.environ.get("UNREAL_EDITOR_CMD")
    candidates = [configured]
    candidates.extend(sorted(glob.glob(
        r"C:\Program Files\Epic Games\UE_*\Engine\Binaries\Win64\UnrealEditor-Cmd.exe"
    ), reverse=True))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate).resolve()
    return None


def offline_scene_conversion_capabilities() -> dict[str, Any]:
    from tech_connector.game_engine.scene.native_fbx_service import native_scene_import_capabilities

    native = native_scene_import_capabilities()
    formats = dict(native.get("formats") or {})
    mayapy = find_mayapy_executable()
    for extension in sorted(MAYA_SCENE_EXTENSIONS):
        formats[extension] = {
            "available": bool(mayapy),
            "backend": "maya_standalone",
            "implementation": "external_converter",
            "in_process": False,
            "requires": ["Autodesk Maya mayapy"],
            "geometry": True,
            "uvs": True,
            "materials": True,
            "hierarchy": True,
            "skinning": True,
            "animation": True,
        }
    unreal_cmd = find_unreal_command_executable()
    for extension in sorted(UNREAL_SCENE_EXTENSIONS):
        formats[extension] = {
            "available": bool(unreal_cmd),
            "backend": "unreal_commandlet",
            "implementation": "external_converter",
            "in_process": False,
            "requires": ["UnrealEditor-Cmd"],
            "geometry": True,
            "uvs": True,
            "materials": True,
            "hierarchy": True,
            "skinning": True,
            "animation": False,
        }
    return {
        "formats": formats,
        "mayapy_executable": str(mayapy or ""),
        "unreal_command_executable": str(unreal_cmd or ""),
    }


def convert_scene_file_to_tc(
    source_path: str | os.PathLike[str],
    output_path: str | os.PathLike[str],
    *,
    progress_callback: Any = None,
    cancel_event: threading.Event | None = None,
    timeout: float = 900.0,
    embed_original_source: bool = False,
    max_embedded_source_bytes: int = DEFAULT_MAX_EMBEDDED_SOURCE_BYTES,
) -> Path:
    source = Path(source_path).expanduser().resolve()
    output = Path(output_path).expanduser().resolve()
    if not source.is_file() or source.suffix.lower() not in OFFLINE_SCENE_EXTENSIONS:
        supported = ", ".join(sorted(OFFLINE_SCENE_EXTENSIONS))
        raise ValueError(f"Select a readable supported scene file ({supported}): {source}")
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("Offline scene conversion canceled.")
    output.parent.mkdir(parents=True, exist_ok=True)
    if source.suffix.lower() in MAYA_SCENE_EXTENSIONS:
        return _convert_maya_scene(
            source,
            output,
            progress_callback=progress_callback,
            cancel_event=cancel_event,
            timeout=timeout,
            embed_original_source=embed_original_source,
            max_embedded_source_bytes=max_embedded_source_bytes,
        )
    if source.suffix.lower() in UNREAL_SCENE_EXTENSIONS:
        return _convert_unreal_scene(
            source,
            output,
            progress_callback=progress_callback,
            cancel_event=cancel_event,
            timeout=timeout,
            embed_original_source=embed_original_source,
            max_embedded_source_bytes=max_embedded_source_bytes,
        )

    _emit(progress_callback, 3, f"Opening {source.name} in an isolated Blender worker")
    asset = import_native_scene(source, timeout=timeout, cancel_event=cancel_event)
    _emit(progress_callback, 82, "Compiling editable TC hierarchy, rig, and materials")
    result = convert_native_scene_asset_to_tc(
        asset,
        source_provider="blender" if source.suffix.lower() == ".blend" else f"native_{source.suffix.lower().lstrip('.')}",
        include_animation=True,
        include_materials=True,
        embed_original_source=embed_original_source,
        max_embedded_source_bytes=max_embedded_source_bytes,
    )
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("Offline scene conversion canceled.")
    _emit(progress_callback, 96, "Writing standalone TC scene")
    result.save(output)
    _emit(progress_callback, 100, f"Saved {output.name}")
    return output


def _convert_unreal_scene(
    source: Path,
    output: Path,
    *,
    progress_callback: Any,
    cancel_event: threading.Event | None,
    timeout: float,
    embed_original_source: bool,
    max_embedded_source_bytes: int,
) -> Path:
    unreal_cmd = find_unreal_command_executable()
    if unreal_cmd is None:
        raise RuntimeError("Unreal scene conversion requires an installed UnrealEditor-Cmd executable.")
    if source.suffix.lower() == ".uproject":
        project = source
        map_reference = ""
    else:
        project = next((candidate for parent in source.parents for candidate in parent.glob("*.uproject")), None)
        if project is None:
            raise RuntimeError("A .umap must be inside an Unreal project containing a .uproject file.")
        content_root = project.parent / "Content"
        try:
            relative_map = source.relative_to(content_root).with_suffix("")
        except ValueError as exc:
            raise RuntimeError("The selected .umap is not inside the Unreal project's Content folder.") from exc
        map_reference = "/Game/" + relative_map.as_posix()
    _emit(progress_callback, 3, f"Opening {project.name} in an isolated Unreal commandlet")
    from tech_connector.game_engine.integration.scene_snapshot_provider import unreal_scene_snapshot_code

    with tempfile.TemporaryDirectory(prefix="tech_connector_unreal_scene_") as directory:
        temp_root = Path(directory)
        snapshot_path = temp_root / "snapshot.json"
        script_path = temp_root / "capture_unreal_scene.py"
        prefix = "import unreal\n"
        if map_reference:
            prefix += f"unreal.EditorLoadingAndSavingUtils.load_map({map_reference!r})\n"
        capture_code = unreal_scene_snapshot_code(
            selected_only=False, include_materials=True, limit=10000
        ).replace("\nprint(json.dumps(payload))\n", "\n")
        script_path.write_text(
            prefix
            + capture_code
            + f"\nwith open({str(snapshot_path)!r}, 'w', encoding='utf-8') as _tc_stream:\n"
              "    _tc_stream.write(json.dumps(payload, separators=(',', ':')))\n",
            encoding="utf-8",
        )
        process = subprocess.Popen(
            [
                str(unreal_cmd), str(project), "-unattended", "-nosplash", "-nullrhi",
                f"-ExecutePythonScript={script_path}",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        deadline = time.monotonic() + max(1.0, float(timeout))
        output_text = ""
        while True:
            if cancel_event is not None and cancel_event.is_set():
                _stop_process(process)
                raise RuntimeError("Offline scene conversion canceled.")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _stop_process(process)
                raise TimeoutError(f"Unreal scene conversion exceeded {float(timeout):g} seconds.")
            try:
                output_text, _unused = process.communicate(timeout=min(0.25, remaining))
                break
            except subprocess.TimeoutExpired:
                continue
        if process.returncode != 0 or not snapshot_path.is_file():
            raise RuntimeError(
                f"Unreal could not capture {source.name}:\n"
                + (output_text[-5000:] or "Unreal returned no diagnostic output.")
            )
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    _emit(progress_callback, 82, "Compiling Unreal actors and materials into TC")
    from tech_connector.game_engine.scene.tc_scene_conversion_service import convert_scene_packets_to_tc

    result = convert_scene_packets_to_tc(
        snapshot,
        source_provider="unreal",
        include_animation=False,
        include_materials=True,
        embed_original_source=embed_original_source,
        max_embedded_source_bytes=max_embedded_source_bytes,
    )
    _emit(progress_callback, 96, "Writing standalone TC scene")
    result.save(output)
    _emit(progress_callback, 100, f"Saved {output.name}")
    return output


def _convert_maya_scene(
    source: Path,
    output: Path,
    *,
    progress_callback: Any,
    cancel_event: threading.Event | None,
    timeout: float,
    embed_original_source: bool,
    max_embedded_source_bytes: int,
) -> Path:
    mayapy = find_mayapy_executable()
    if mayapy is None:
        raise RuntimeError("Maya scene conversion requires an installed Autodesk Maya mayapy executable.")
    worker = Path(__file__).resolve().parents[1] / "integration" / "maya_offline_scene_extract.py"
    if not worker.is_file():
        raise RuntimeError("The packaged Maya offline conversion worker is missing.")
    environment = dict(os.environ)
    tools_root = str(Path(__file__).resolve().parents[3])
    environment["PYTHONPATH"] = tools_root + os.pathsep + environment.get("PYTHONPATH", "")
    startup_info = subprocess.STARTUPINFO() if hasattr(subprocess, "STARTUPINFO") else None
    if startup_info is not None:
        startup_info.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 0)
    process = subprocess.Popen(
        [
            str(mayapy), str(worker), "--input", str(source), "--output", str(output),
            "--max-embedded-source-bytes", str(max(0, int(max_embedded_source_bytes))),
            *(["--embed-original-source"] if embed_original_source else []),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=environment,
        startupinfo=startup_info,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    lines: queue.Queue[str | None] = queue.Queue()

    def read_output() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=read_output, daemon=True).start()
    deadline = time.monotonic() + max(1.0, float(timeout))
    diagnostics: list[str] = []
    reader_finished = False
    while process.poll() is None or not reader_finished:
        if cancel_event is not None and cancel_event.is_set():
            _stop_process(process)
            raise RuntimeError("Offline scene conversion canceled.")
        if time.monotonic() >= deadline:
            _stop_process(process)
            raise TimeoutError(f"Maya scene conversion exceeded {float(timeout):g} seconds.")
        try:
            line = lines.get(timeout=0.1)
        except queue.Empty:
            continue
        if line is None:
            reader_finished = True
            continue
        text = line.rstrip()
        if text.startswith(_PROGRESS_PREFIX):
            try:
                payload = json.loads(text[len(_PROGRESS_PREFIX):])
                _emit(progress_callback, int(payload.get("percent", 0)), str(payload.get("description") or "Converting Maya scene"))
            except (TypeError, ValueError, json.JSONDecodeError):
                diagnostics.append(text)
        elif text:
            diagnostics.append(text)
            diagnostics[:] = diagnostics[-100:]
    if process.returncode != 0 or not output.is_file():
        detail = "\n".join(diagnostics[-40:]) or "Maya batch returned no diagnostic output."
        raise RuntimeError(f"Maya could not convert {source.name}:\n{detail}")
    return output


def _stop_process(process: subprocess.Popen[Any]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        process.kill()


def _emit(callback: Any, percent: int, description: str) -> None:
    if callable(callback):
        callback(max(0, min(100, int(percent))), str(description))
