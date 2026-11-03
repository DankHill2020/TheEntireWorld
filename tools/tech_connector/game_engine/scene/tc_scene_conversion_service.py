"""Convert bridge scene packets into standalone Tech Connector scenes."""

from __future__ import annotations

import array
import copy
from dataclasses import dataclass
import json
from pathlib import Path
import time
import threading
import tempfile
from typing import Any

from tech_connector.game_engine.deformation.deformation_contract import normalize_deformation_binding
from tech_connector.game_engine.scene.federated_scene_service import (
    EditableRigGraph,
    FederatedSceneDocument,
    IDENTITY_MATRIX,
    save_federated_scene,
)
from tech_connector.game_engine.authoring.rig_topology_contract import normalize_rig_topology
from tech_connector.game_engine.scene.coordinate_space_service import (
    provider_axis_basis,
    provider_bbox_to_shared,
    provider_native_to_shared,
    unit_to_centimeters,
)
from tech_connector.game_engine.scene.source_conversion_adapter_service import conversion_readiness
from tech_connector.game_engine.scene.tc_native_scene_compiler_service import (
    compile_graph_to_tc_native,
    stable_tc_id,
)
from tech_connector.game_engine.runtime.tc_runtime_authoring_service import runtime_authoring_contract


EMBEDDED_SCENE_SNAPSHOT_BLOB = "conversion/tc_native_scene_snapshot.json"
CONVERSION_SCHEMA = "tech_connector.scene_conversion_report.v1"
_MAYA_TOPOLOGY_CACHE: dict[tuple[Any, ...], dict[str, Any]] = {}
_MAYA_TOPOLOGY_CACHE_LOCK = threading.Lock()
_MAYA_TOPOLOGY_CACHE_LIMIT = 4


@dataclass
class TCSceneConversionResult:
    """A standalone TC scene plus its binary sidecars and migration report."""

    document: FederatedSceneDocument
    blobs: dict[str, bytes]
    report: dict[str, Any]
    scene_snapshot: dict[str, Any]

    def save(self, path: str | Path) -> Path:
        return save_federated_scene(path, self.document, blobs=self.blobs)


def convert_to_tc(
    *,
    scene_snapshot: dict[str, Any] | None = None,
    rig_topology: dict[str, Any] | None = None,
    deformation_binding: dict[str, Any] | None = None,
    source_provider: str = "maya",
    source_native_id: str = "",
    scope: str = "scene",
    include_animation: bool = True,
    include_materials: bool = True,
    port: int | None = None,
    output_path: str | Path | None = None,
    progress_callback: Any = None,
    cancel_event: Any = None,
) -> TCSceneConversionResult:
    """Convert supplied packets, or capture a supported live DCC session."""
    total_started = time.perf_counter()
    provider = str(source_provider or "maya").strip().lower().split(":", 1)[0]
    capture_issues: list[dict[str, Any]] = []
    native_scene_asset: Any = None
    if scene_snapshot is None:
        if not port:
            raise ValueError("A scene snapshot or a live DCC command port is required.")
        if provider == "maya":
            scene_snapshot, rig_topology, deformation_binding, capture_issues = capture_maya_scene(
                int(port),
                source_native_id=source_native_id,
                scope=scope,
                include_animation=include_animation,
                progress_callback=progress_callback,
                cancel_event=cancel_event,
            )
        else:
            scene_snapshot, capture_issues = capture_live_scene(
                provider,
                int(port),
                source_native_id=source_native_id,
                scope=scope,
                include_materials=include_materials,
                progress_callback=progress_callback,
                cancel_event=cancel_event,
            )
            if (
                provider == "blender"
                and str(scope or "scene").lower() == "scene"
                and any(
                    str(item.get("type") or "").upper() == "ARMATURE"
                    for item in scene_snapshot.get("objects") or []
                    if isinstance(item, dict)
                )
            ):
                _emit_progress(progress_callback, 35, "Capturing Blender armatures, skin weights, constraints, and actions")
                native_scene_asset = capture_blender_native_scene_asset(
                    int(port), cancel_event=cancel_event
                )
                capture_issues = []
            elif (
                provider == "motionbuilder"
                and str(scope or "scene").lower() == "scene"
                and any(
                    any(token in str(item.get("type") or "").lower() for token in ("skeleton", "character"))
                    for item in scene_snapshot.get("objects") or []
                    if isinstance(item, dict)
                )
            ):
                _emit_progress(progress_callback, 35, "Baking MotionBuilder character data through native FBX")
                native_scene_asset = capture_motionbuilder_native_scene_asset(
                    int(port), cancel_event=cancel_event
                )
                capture_issues = []
            elif (
                provider == "3dsmax"
                and str(scope or "scene").lower() == "scene"
                and any(
                    any(token in str(item.get("type") or "").lower() for token in ("bone", "biped", "cat", "skeleton"))
                    for item in scene_snapshot.get("objects") or []
                    if isinstance(item, dict)
                )
            ):
                _emit_progress(progress_callback, 35, "Baking 3ds Max rig data through native FBX")
                native_scene_asset = capture_max_native_scene_asset(
                    int(port), cancel_event=cancel_event
                )
                capture_issues = []
            elif provider == "unity":
                unity_fbx_paths = list(dict.fromkeys(
                    str(item.get("source_asset_absolute_path") or "")
                    for item in scene_snapshot.get("objects") or []
                    if isinstance(item, dict)
                    and "skinnedmesh" in str(item.get("type") or "").lower()
                    and str(item.get("source_asset_absolute_path") or "").lower().endswith(".fbx")
                ))
                if len(unity_fbx_paths) == 1 and Path(unity_fbx_paths[0]).is_file():
                    _emit_progress(progress_callback, 35, "Importing Unity's authoritative character FBX into TC")
                    from tech_connector.game_engine.scene.native_fbx_service import import_native_fbx

                    native_scene_asset = import_native_fbx(unity_fbx_paths[0])
                    capture_issues = []
                elif len(unity_fbx_paths) > 1:
                    capture_issues.append(_issue(
                        "warning", "character_interchange", "",
                        "The Unity scene references multiple independent skinned FBX assets.",
                        "Convert each character selection separately so every skeleton keeps its own authoritative source.",
                    ))
            elif provider == "unreal":
                unreal_fbx_paths = list(dict.fromkeys(
                    str(item.get("source_asset_absolute_path") or "")
                    for item in scene_snapshot.get("objects") or []
                    if isinstance(item, dict)
                    and str(item.get("source_asset_absolute_path") or "").lower().endswith(".fbx")
                ))
                if len(unreal_fbx_paths) == 1 and Path(unreal_fbx_paths[0]).is_file():
                    _emit_progress(progress_callback, 35, "Importing Unreal's authoritative skeletal FBX into TC")
                    from tech_connector.game_engine.scene.native_fbx_service import import_native_fbx

                    native_scene_asset = import_native_fbx(unreal_fbx_paths[0])
                    capture_issues = []
                elif len(unreal_fbx_paths) > 1:
                    capture_issues.append(_issue(
                        "warning", "character_interchange", "",
                        "The Unreal level references multiple independent skeletal FBX sources.",
                        "Convert each skeletal actor selection separately to preserve its source skeleton and animation contract.",
                    ))
            elif (
                provider == "houdini"
                and str(scope or "scene").lower() == "scene"
                and any(
                    any(token in str(item.get("type") or "").lower() for token in ("bone", "agent", "character", "kinefx", "skeleton"))
                    for item in scene_snapshot.get("objects") or []
                    if isinstance(item, dict)
                )
            ):
                _emit_progress(progress_callback, 35, "Baking Houdini character data through a temporary FBX ROP")
                native_scene_asset = capture_houdini_native_scene_asset(
                    int(port), cancel_event=cancel_event
                )
                capture_issues = []
    _raise_if_cancelled(cancel_event)
    _emit_progress(progress_callback, 96, "Compiling validated TC scene chunks")
    compile_started = time.perf_counter()
    if native_scene_asset is not None:
        result = convert_native_scene_asset_to_tc(
            native_scene_asset,
            source_provider=provider,
            include_animation=include_animation,
            include_materials=include_materials,
        )
        scene_snapshot = result.scene_snapshot
    else:
        result = convert_scene_packets_to_tc(
            scene_snapshot,
            rig_topology=rig_topology,
            deformation_binding=deformation_binding,
            source_provider=provider,
            source_native_id=source_native_id,
            scope=scope,
            include_animation=include_animation,
            include_materials=include_materials,
            initial_issues=capture_issues,
        )
    compile_ms = (time.perf_counter() - compile_started) * 1000.0
    package_ms = 0.0
    if output_path:
        _raise_if_cancelled(cancel_event)
        _emit_progress(progress_callback, 98, "Writing compressed TC scene package")
        package_started = time.perf_counter()
        saved_path = result.save(output_path)
        package_ms = (time.perf_counter() - package_started) * 1000.0
        result.report["output_path"] = str(saved_path.resolve())
    capture_timings = dict((scene_snapshot.get("capture_chunks") or {}).get("timings_ms") or {})
    result.report["timings_ms"] = {
        "capture_total": round(float(capture_timings.get("total", 0.0) or 0.0), 3),
        "inventory": round(float(capture_timings.get("inventory", 0.0) or 0.0), 3),
        "rig_topology": round(float(capture_timings.get("rig_build", 0.0) or 0.0), 3),
        "geometry_chunks": list(capture_timings.get("geometry") or []),
        "skinning_chunks": list(capture_timings.get("skinning") or []),
        "tc_compile": round(compile_ms, 3),
        "package_write": round(package_ms, 3),
        "total": round((time.perf_counter() - total_started) * 1000.0, 3),
    }
    _emit_progress(progress_callback, 100, "TC scene conversion complete")
    return result


def _scene_snapshot_bridge(provider: str) -> Any:
    key = str(provider or "").strip().lower().split(":", 1)[0]
    if key == "maya":
        from tech_connector.bridges.maya.maya_bridge import MayaBridge
        return MayaBridge()
    if key == "blender":
        from tech_connector.bridges.blender.blender_bridge import BlenderBridge
        return BlenderBridge()
    if key == "houdini":
        from tech_connector.bridges.houdini.houdini_bridge import HoudiniBridge
        return HoudiniBridge()
    if key in {"3dsmax", "max"}:
        from tech_connector.bridges.max.max_bridge import MaxBridge
        return MaxBridge()
    if key == "motionbuilder":
        from tech_connector.bridges.motionbuilder.motionbuilder_bridge import MotionBuilderBridge
        return MotionBuilderBridge()
    if key == "unreal":
        from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge
        return UnrealBridge(forced_port=None)
    if key == "unity":
        from tech_connector.bridges.unity.unity_bridge import UnityBridge
        return UnityBridge()
    raise ValueError(f"No live TC scene conversion adapter is registered for {provider}.")


def capture_blender_native_scene_asset(port: int, *, cancel_event: Any = None) -> Any:
    """Capture a loaded Blender character into TC's packed native scene contract."""
    from tech_connector.bridges.blender.blender_bridge import BlenderBridge
    from tech_connector.game_engine.scene.native_fbx_service import NativeFbxAsset

    _raise_if_cancelled(cancel_event)
    with tempfile.TemporaryDirectory(prefix="tc_blender_character_") as directory:
        root = Path(directory)
        manifest_path = root / "scene.json"
        float_path = root / "scene.f32"
        uint_path = root / "scene.u32"
        code = "\n".join((
            "import json",
            "from tech_connector.game_engine.integration.blender_fbx_extract import extract",
            f"extract('__TECH_CONNECTOR_CURRENT_SCENE__', {str(manifest_path)!r}, {str(float_path)!r}, {str(uint_path)!r})",
            "print(json.dumps({'ok': True}))",
        ))
        ok, payload = BlenderBridge().execute_on_port(
            code,
            port=int(port),
            timeout=300.0,
            cancel_event=cancel_event,
        )
        if not ok:
            raise RuntimeError(f"Blender character capture failed: {payload}")
        if not manifest_path.is_file() or not float_path.is_file() or not uint_path.is_file():
            raise RuntimeError("Blender character capture did not produce its native scene buffers.")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        floats = array.array("f")
        integers = array.array("I")
        with float_path.open("rb") as stream:
            floats.fromfile(stream, float_path.stat().st_size // floats.itemsize)
        with uint_path.open("rb") as stream:
            integers.fromfile(stream, uint_path.stat().st_size // integers.itemsize)
        if not manifest.get("armatures"):
            raise RuntimeError("The loaded Blender scene did not contain an armature to convert.")
        return NativeFbxAsset(
            str(manifest.get("source_path") or "current_scene.blend"),
            manifest,
            floats,
            integers,
        )


def capture_motionbuilder_native_scene_asset(port: int, *, cancel_event: Any = None) -> Any:
    """Bake the loaded MotionBuilder character to FBX and ingest its complete native contract."""
    from tech_connector.bridges.motionbuilder.motionbuilder_bridge import MotionBuilderBridge
    from tech_connector.game_engine.scene.native_fbx_service import import_native_fbx

    _raise_if_cancelled(cancel_event)
    with tempfile.TemporaryDirectory(prefix="tc_motionbuilder_character_") as directory:
        fbx_path = Path(directory) / "motionbuilder_character.fbx"
        code = "\n".join((
            "import json",
            "from pyfbsdk import FBApplication, FBFbxOptions",
            "options = FBFbxOptions(False)",
            "setattr(options, 'SaveSelectedModelsOnly', False) if hasattr(options, 'SaveSelectedModelsOnly') else None",
            "application = FBApplication()",
            f"ok = bool(application.FileExport({str(fbx_path)!r}) if hasattr(application, 'FileExport') else application.FileSave({str(fbx_path)!r}, options))",
            "print(json.dumps({'ok': ok}))",
        ))
        ok, payload = MotionBuilderBridge().execute_on_port(
            code,
            port=int(port),
            timeout=300.0,
        )
        _raise_if_cancelled(cancel_event)
        if not ok or not fbx_path.is_file() or fbx_path.stat().st_size <= 0:
            raise RuntimeError(f"MotionBuilder character bake failed: {payload}")
        return import_native_fbx(fbx_path)


def capture_max_native_scene_asset(port: int, *, cancel_event: Any = None) -> Any:
    """Export the loaded 3ds Max rig without changing its scene, then ingest the FBX contract."""
    from tech_connector.bridges.max.max_bridge import MaxBridge
    from tech_connector.game_engine.scene.native_fbx_service import import_native_fbx

    _raise_if_cancelled(cancel_event)
    with tempfile.TemporaryDirectory(prefix="tc_3dsmax_character_") as directory:
        fbx_path = Path(directory) / "3dsmax_character.fbx"
        code = "\n".join((
            "import json",
            "import pymxs",
            "rt = pymxs.runtime",
            f"target = {str(fbx_path)!r}",
            "ok = bool(rt.exportFile(target, rt.name('noPrompt'), selectedOnly=False, using=rt.FBXEXP))",
            "print(json.dumps({'ok': ok, 'path': target}))",
        ))
        ok, payload = MaxBridge().execute_on_port(
            code,
            port=int(port),
            timeout=300.0,
        )
        _raise_if_cancelled(cancel_event)
        if not ok or not fbx_path.is_file() or fbx_path.stat().st_size <= 0:
            raise RuntimeError(f"3ds Max character bake failed: {payload}")
        return import_native_fbx(fbx_path)


def capture_houdini_native_scene_asset(port: int, *, cancel_event: Any = None) -> Any:
    """Export Houdini's character network through a disposable FBX ROP."""
    from tech_connector.bridges.houdini.houdini_bridge import HoudiniBridge
    from tech_connector.game_engine.scene.native_fbx_service import import_native_fbx

    _raise_if_cancelled(cancel_event)
    with tempfile.TemporaryDirectory(prefix="tc_houdini_character_") as directory:
        fbx_path = Path(directory) / "houdini_character.fbx"
        code = "\n".join((
            "import json",
            "import hou",
            "rop = None",
            "ok = False",
            "error = ''",
            "try:",
            "    out = hou.node('/out')",
            "    rop = out.createNode('filmboxfbx')",
            f"    rop.parm('sopoutput').set({str(fbx_path)!r})",
            "    rop.parm('startnode').set('/obj') if rop.parm('startnode') else None",
            "    rop.parm('trange').set(1) if rop.parm('trange') else None",
            "    rop.parmTuple('f').set((hou.playbar.frameRange()[0], hou.playbar.frameRange()[1], 1)) if rop.parmTuple('f') else None",
            "    rop.render()",
            "    ok = True",
            "except Exception as exc:",
            "    error = str(exc)",
            "finally:",
            "    rop.destroy() if rop is not None else None",
            "print(json.dumps({'ok': ok, 'error': error}))",
        ))
        ok, payload = HoudiniBridge().execute_on_port(
            code,
            port=int(port),
            timeout=300.0,
        )
        _raise_if_cancelled(cancel_event)
        if not ok or not fbx_path.is_file() or fbx_path.stat().st_size <= 0:
            raise RuntimeError(f"Houdini character bake failed: {payload}")
        return import_native_fbx(fbx_path)


def capture_live_scene(
    provider: str,
    port: int,
    *,
    source_native_id: str = "",
    scope: str = "scene",
    include_materials: bool = True,
    progress_callback: Any = None,
    cancel_event: Any = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Capture the authoritative static scene packet shared by non-Maya adapters."""
    _raise_if_cancelled(cancel_event)
    key = str(provider or "").strip().lower().split(":", 1)[0]
    bridge = _scene_snapshot_bridge(key)
    selected = str(scope or "scene").lower() == "selection"
    _emit_progress(progress_callback, 5, f"Capturing {key.title()} hierarchy, geometry, and materials")
    kwargs = {
        "port": int(port),
        "selected_only": selected and not bool(source_native_id),
        "include_geometry": True,
        "include_materials": bool(include_materials),
        "limit": 5000,
        "max_vertices_per_object": 2_000_000,
        "max_faces_per_object": 2_000_000,
        "timeout": 180.0,
        "cancel_event": cancel_event,
    }
    try:
        ok, payload = bridge.get_scene_snapshot(**kwargs)
    except TypeError:
        compatible = {
            name: value for name, value in kwargs.items()
            if name in {"port", "selected_only", "include_materials", "limit", "timeout"}
        }
        ok, payload = bridge.get_scene_snapshot(**compatible)
    if not ok or not isinstance(payload, dict):
        raise RuntimeError(f"{key.title()} scene capture failed: {payload}")
    snapshot = _scoped_scene_snapshot(
        payload,
        source_native_id=source_native_id,
        scope=scope,
    )
    issues: list[dict[str, Any]] = []
    incomplete = [
        str(item.get("native_id") or item.get("name") or "object")
        for item in snapshot.get("objects") or []
        if isinstance(item, dict)
        and str(item.get("type") or "").lower() not in {"camera", "light"}
        and str((item.get("geometry") or {}).get("representation") or "") != "mesh"
    ]
    if incomplete:
        issues.append(_issue(
            "warning",
            "geometry",
            incomplete[0] if len(incomplete) == 1 else "",
            f"{len(incomplete)} {key.title()} object(s) do not expose authoritative polygon geometry.",
            "Use the provider's FBX/USD interchange conversion for those objects before runtime packaging.",
        ))
    _emit_progress(progress_callback, 92, f"Captured {len(snapshot.get('objects') or [])} {key.title()} scene object(s)")
    return snapshot, issues


def capture_maya_scene(
    port: int,
    *,
    source_native_id: str = "",
    scope: str = "scene",
    include_animation: bool = True,
    progress_callback: Any = None,
    cancel_event: Any = None,
    bridge: Any = None,
) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None, list[dict[str, Any]]]:
    """Capture the three Maya packets needed for an offline conversion."""
    from tech_connector.bridges.maya.maya_bridge import MayaBridge

    bridge = bridge or MayaBridge()
    capture_started = time.perf_counter()
    _raise_if_cancelled(cancel_event)
    _emit_progress(progress_callback, 2, "Inventorying Maya render assets and references")
    selected = str(scope or "scene").lower() == "selection"
    targets = [str(source_native_id)] if source_native_id else []
    ok, payload = bridge.get_scene_snapshot(
        port=int(port),
        selected_only=selected and not targets,
        meshes_only=not bool(targets),
        target_native_ids=targets or None,
        include_geometry=False,
        include_cameras=True,
        include_faces=False,
        limit=5000,
        timeout=120.0,
        cancel_event=cancel_event,
    )
    if not ok or not isinstance(payload, dict):
        raise RuntimeError(f"Maya scene capture failed: {payload}")
    inventory = payload
    if not targets:
        targets = [
            str(item.get("native_id") or "")
            for item in inventory.get("objects") or []
            if isinstance(item, dict) and str(item.get("native_id") or "")
        ]
    mesh_targets = list(dict.fromkeys(targets))
    inventory_ms = (time.perf_counter() - capture_started) * 1000.0

    issues: list[dict[str, Any]] = []
    converted_objects: list[dict[str, Any]] = []
    geometry_timings: list[dict[str, Any]] = []
    for index, mesh_native_id in enumerate(mesh_targets):
        _raise_if_cancelled(cancel_event)
        phase_started = time.perf_counter()
        _emit_progress(
            progress_callback,
            5 + int(43 * index / max(1, len(mesh_targets))),
            f"Capturing geometry {index + 1}/{len(mesh_targets)}: {mesh_native_id.split('|')[-1]}",
        )
        ok, payload = bridge.get_scene_snapshot(
            port=int(port),
            target_native_ids=[mesh_native_id],
            include_geometry=True,
            include_cameras=False,
            include_faces=True,
            limit=8,
            max_vertices_per_object=2_000_000,
            max_faces_per_object=2_000_000,
            timeout=120.0,
            cancel_event=cancel_event,
        )
        if ok and isinstance(payload, dict) and payload.get("objects"):
            converted_objects.extend(
                dict(item) for item in payload.get("objects") or [] if isinstance(item, dict)
            )
        else:
            fallback = next(
                (
                    dict(item) for item in inventory.get("objects") or []
                    if isinstance(item, dict) and str(item.get("native_id") or "") == mesh_native_id
                ),
                None,
            )
            if fallback:
                converted_objects.append(fallback)
            issues.append(_issue(
                "warning", "geometry", mesh_native_id,
                f"Asset geometry capture failed: {payload}",
                "The asset keeps its inventory bounds and can be retried independently.",
            ))
        geometry_timings.append({
            "asset_id": mesh_native_id,
            "milliseconds": round((time.perf_counter() - phase_started) * 1000.0, 3),
            "ok": bool(ok),
        })
    snapshot = dict(inventory)
    snapshot["objects"] = converted_objects
    snapshot["capture_chunks"] = {
        "strategy": "one_render_asset_per_geometry_chunk",
        "geometry_chunks": len(mesh_targets),
        "rig_builder_seed_count": len(mesh_targets),
        "timings_ms": {"inventory": round(inventory_ms, 3), "geometry": geometry_timings},
    }

    topology: dict[str, Any] | None = None
    binding: dict[str, Any] | None = None
    if mesh_targets:
        _raise_if_cancelled(cancel_event)
        topology_cache_key = _maya_topology_cache_key(inventory, int(port), mesh_targets, include_animation)
        cached_topology = _cached_maya_topology(topology_cache_key)
        _emit_progress(
            progress_callback,
            52,
            "Reusing unchanged Maya rig topology" if cached_topology is not None else "Building the TC rig graph from semantic mesh roots",
        )
        phase_started = time.perf_counter()
        if cached_topology is not None:
            ok, payload = True, cached_topology
        else:
            ok, payload = bridge.get_rig_topology(
                port=int(port),
                target_native_ids=mesh_targets,
                include_attribute_values=bool(include_animation),
                timeout=180.0,
                cancel_event=cancel_event,
            )
            if ok and isinstance(payload, dict):
                _store_maya_topology(topology_cache_key, payload)
        snapshot["capture_chunks"]["timings_ms"]["rig_build"] = round(
            (time.perf_counter() - phase_started) * 1000.0, 3
        )
        snapshot["capture_chunks"]["rig_topology_cache_hit"] = cached_topology is not None
        if ok and isinstance(payload, dict):
            topology = payload
        else:
            issues.append(_issue("warning", "rig", "", f"Rig topology capture failed: {payload}", "Geometry remains convertible."))

        if topology:
            control_ids = [
                str(node.get("native_id") or "")
                for node in topology.get("nodes") or []
                if isinstance(node, dict)
                and str(node.get("node_type") or "") == "dag.control"
                and str(node.get("native_id") or "")
            ]
            phase_started = time.perf_counter()
            control_ok, control_payload = bridge.get_control_curve_geometry(
                port=int(port),
                control_native_ids=control_ids,
                timeout=120.0,
                cancel_event=cancel_event,
            )
            snapshot["capture_chunks"]["timings_ms"]["control_geometry"] = round(
                (time.perf_counter() - phase_started) * 1000.0, 3
            )
            if control_ok and isinstance(control_payload, dict):
                curve_nodes = {
                    str(node.get("native_id") or ""): node
                    for node in topology.get("nodes") or []
                    if isinstance(node, dict) and str(node.get("node_type") or "") == "control.curve"
                }
                for shape in control_payload.get("shapes") or []:
                    if not isinstance(shape, dict):
                        continue
                    node = curve_nodes.get(str(shape.get("native_id") or ""))
                    if node is None:
                        continue
                    node["curve_paths"] = list(shape.get("curve_paths") or [])
                    if shape.get("display_color") is not None:
                        node["display_color"] = list(shape["display_color"])
                snapshot["capture_chunks"]["control_shapes"] = len(control_payload.get("shapes") or [])
            else:
                issues.append(_issue(
                    "warning", "rig_controls", "", f"Control curve capture failed: {control_payload}",
                    "Control transforms remain editable and can be rehydrated independently.",
                ))

        binding_chunks: list[dict[str, Any]] = []
        skin_timings: list[dict[str, Any]] = []
        _raise_if_cancelled(cancel_event)
        phase_started = time.perf_counter()
        _emit_progress(progress_callback, 64, f"Capturing skinning for {len(mesh_targets)} render assets")
        ok, payload = bridge.get_deformation_binding(
            port=int(port),
            target_native_ids=mesh_targets,
            timeout=180.0,
            cancel_event=cancel_event,
        )
        batch_ms = (time.perf_counter() - phase_started) * 1000.0
        skin_timings.append({
            "asset_id": f"<batch:{len(mesh_targets)}>",
            "milliseconds": round(batch_ms, 3),
            "ok": bool(ok),
        })
        if ok and isinstance(payload, dict):
            binding_chunks.append(payload)
        else:
            # Keep the old per-asset path as a fault-isolating fallback. One
            # bad or plug-in-owned mesh must not prevent the rest of the rig
            # from becoming a valid TC asset.
            skin_timings[-1]["fallback"] = "per_asset"
            skin_timings[-1]["message"] = str(payload)[:240]
            for index, mesh_native_id in enumerate(mesh_targets):
                _raise_if_cancelled(cancel_event)
                phase_started = time.perf_counter()
                _emit_progress(
                    progress_callback,
                    65 + int(29 * index / max(1, len(mesh_targets))),
                    f"Retrying skinning {index + 1}/{len(mesh_targets)}: {mesh_native_id.split('|')[-1]}",
                )
                item_ok, item_payload = bridge.get_deformation_binding(
                    port=int(port),
                    target_native_ids=[mesh_native_id],
                    timeout=180.0,
                    cancel_event=cancel_event,
                )
                if item_ok and isinstance(item_payload, dict):
                    binding_chunks.append(item_payload)
                else:
                    issues.append(_issue(
                        "warning", "skinning", mesh_native_id,
                        f"Skin capture failed: {item_payload}",
                        "This asset remains static and its skin chunk can be retried independently.",
                    ))
                skin_timings.append({
                    "asset_id": mesh_native_id,
                    "milliseconds": round((time.perf_counter() - phase_started) * 1000.0, 3),
                    "ok": bool(item_ok),
                })
        binding = _merge_deformation_binding_chunks(binding_chunks, provider_id=f"maya:{int(port)}")
        snapshot["capture_chunks"]["skinning_chunks"] = len(binding_chunks)
        snapshot["capture_chunks"]["timings_ms"]["skinning"] = skin_timings
    snapshot["capture_chunks"]["timings_ms"]["total"] = round(
        (time.perf_counter() - capture_started) * 1000.0, 3
    )
    return snapshot, topology, binding, issues


def _emit_progress(callback: Any, percent: int, description: str) -> None:
    if callable(callback):
        callback(max(0, min(100, int(percent))), str(description))


def _maya_topology_cache_key(
    inventory: dict[str, Any],
    port: int,
    mesh_targets: list[str],
    include_animation: bool,
) -> tuple[Any, ...] | None:
    scene_path = Path(str(inventory.get("scene") or ""))
    scene_identity = str(scene_path.resolve()).lower() if scene_path.is_file() else "<untitled>"
    return (
        int(port),
        int(inventory.get("process_id", 0) or 0),
        scene_identity,
        int(inventory.get("structure_revision", 0) or 0),
        tuple(mesh_targets),
        bool(include_animation),
    )


def _cached_maya_topology(key: tuple[Any, ...] | None) -> dict[str, Any] | None:
    if key is None:
        return None
    with _MAYA_TOPOLOGY_CACHE_LOCK:
        cached = _MAYA_TOPOLOGY_CACHE.get(key)
    return copy.deepcopy(cached) if cached is not None else None


def _store_maya_topology(key: tuple[Any, ...] | None, topology: dict[str, Any]) -> None:
    if key is None:
        return
    with _MAYA_TOPOLOGY_CACHE_LOCK:
        _MAYA_TOPOLOGY_CACHE[key] = copy.deepcopy(topology)
        while len(_MAYA_TOPOLOGY_CACHE) > _MAYA_TOPOLOGY_CACHE_LIMIT:
            _MAYA_TOPOLOGY_CACHE.pop(next(iter(_MAYA_TOPOLOGY_CACHE)))


def _raise_if_cancelled(cancel_event: Any) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("TC scene conversion canceled.")


def _merge_deformation_binding_chunks(chunks: list[dict[str, Any]], *, provider_id: str) -> dict[str, Any] | None:
    if not chunks:
        return None
    skeletons: dict[str, dict[str, Any]] = {}
    meshes: dict[str, dict[str, Any]] = {}
    merged = {
        key: value for key, value in chunks[0].items()
        if key not in {"skeletons", "meshes", "contract_errors", "provider_id", "schema"}
    }
    for chunk in chunks:
        for skeleton in chunk.get("skeletons") or []:
            native_id = str(skeleton.get("native_id") or "")
            if native_id and native_id not in skeletons:
                skeletons[native_id] = skeleton
        for mesh in chunk.get("meshes") or []:
            native_id = str(mesh.get("native_id") or "")
            if native_id:
                meshes[native_id] = mesh
    merged.update({"skeletons": list(skeletons.values()), "meshes": list(meshes.values())})
    return normalize_deformation_binding(merged, provider_id=provider_id)


def convert_scene_packets_to_tc(
    scene_snapshot: dict[str, Any],
    *,
    rig_topology: dict[str, Any] | None = None,
    deformation_binding: dict[str, Any] | None = None,
    source_provider: str = "maya",
    source_native_id: str = "",
    scope: str = "scene",
    include_animation: bool = True,
    include_materials: bool = True,
    initial_issues: list[dict[str, Any]] | None = None,
    prebuilt_graph: EditableRigGraph | None = None,
    prebuilt_blobs: dict[str, bytes] | None = None,
) -> TCSceneConversionResult:
    """Create an editable, self-contained TC document from provider packets."""
    conversion_started = time.perf_counter()
    phase_timings: dict[str, float] = {}
    if not isinstance(scene_snapshot, dict):
        raise TypeError("scene_snapshot must be a dictionary.")
    provider = str(source_provider or scene_snapshot.get("provider_id") or "maya").strip().lower().split(":", 1)[0]
    normalized_topology: dict[str, Any] | None = None
    if rig_topology:
        phase_started = time.perf_counter()
        normalized_topology = normalize_rig_topology(rig_topology, provider_id=provider)
        phase_timings["normalize_topology"] = (time.perf_counter() - phase_started) * 1000.0
        contract_errors = list(normalized_topology.get("contract_errors") or [])
        if contract_errors:
            raise ValueError("Invalid source rig topology: " + "; ".join(contract_errors[:8]))
    phase_started = time.perf_counter()
    scoped_snapshot = _scoped_scene_snapshot(
        scene_snapshot,
        source_native_id=source_native_id,
        scope=scope,
    )
    snapshot_source = _snapshot_with_rig_controls(scoped_snapshot, normalized_topology)
    snapshot = _standalone_snapshot(snapshot_source, provider, include_materials=include_materials)
    phase_timings["snapshot"] = (time.perf_counter() - phase_started) * 1000.0
    objects = [item for item in snapshot.get("objects") or [] if isinstance(item, dict)]
    if not objects:
        raise ValueError("The source scene did not contain any convertible objects.")

    graph = copy.deepcopy(prebuilt_graph) if prebuilt_graph is not None else EditableRigGraph()
    blobs: dict[str, bytes] = dict(prebuilt_blobs or {})
    blobs.update({
        EMBEDDED_SCENE_SNAPSHOT_BLOB: json.dumps(snapshot, separators=(",", ":"), sort_keys=True).encode("utf-8")
    })
    issues = list(initial_issues or [])
    if normalized_topology:
        phase_started = time.perf_counter()
        graph.merge_rig_topology(normalized_topology, provider_id=provider, topology_is_normalized=True)
        marker = _extract_rig_mapping_identity(graph)
        if marker:
            graph.metadata["rig_mapping_identity"] = marker
        authored_controls = _authored_control_ids(graph)
        if authored_controls:
            detected = _detected_source_rig_contract(graph)
            graph.metadata["character_conversion_strategy"] = {
                "mode": (
                    "preserved_mapping_system_rig"
                    if marker else "preserved_source_rig"
                ),
                "reason": (
                    "portable_mapping_marker"
                    if marker else "authored_controls_available"
                ),
                "source_provider": provider,
                **detected,
            }
        else:
            detected = _detected_source_rig_contract(graph)
            if detected["has_reconstructable_graph"]:
                graph.metadata["character_conversion_strategy"] = {
                    "mode": "reconstructed_source_rig",
                    "reason": "dependency_graph_available",
                    "source_provider": provider,
                    **detected,
                }
        phase_timings["merge_topology"] = (time.perf_counter() - phase_started) * 1000.0

    normalized_binding: dict[str, Any] | None = None
    if deformation_binding:
        phase_started = time.perf_counter()
        normalized_binding = normalize_deformation_binding(deformation_binding, provider_id=provider)
        phase_timings["normalize_skinning"] = (time.perf_counter() - phase_started) * 1000.0
        contract_errors = list(normalized_binding.get("contract_errors") or [])
        if contract_errors:
            raise ValueError("Invalid source deformation binding: " + "; ".join(contract_errors[:8]))
        phase_started = time.perf_counter()
        blobs.update(graph.merge_deformation_binding(normalized_binding, provider_id=provider))
        phase_timings["merge_skinning"] = (time.perf_counter() - phase_started) * 1000.0

    phase_started = time.perf_counter()
    mapping_rebuilt, mapping_issues = _rebuild_recognized_mapping_rig(
        graph,
        source_provider=provider,
    )
    issues.extend(mapping_issues)
    if mapping_rebuilt:
        # Source control curves belong to the discarded DCC evaluation graph.
        # The authoritative controls are materialized from the rebuilt native
        # graph after stable TC identities have been assigned below.
        snapshot["objects"] = [
            item for item in snapshot.get("objects") or []
            if not (isinstance(item, dict) and bool(item.get("rig_control")))
        ]
    phase_timings["mapping_rig_rebuild"] = (time.perf_counter() - phase_started) * 1000.0

    phase_started = time.perf_counter()
    _promote_graph_to_native(graph, provider, issues)
    phase_timings["promote_graph"] = (time.perf_counter() - phase_started) * 1000.0
    if include_animation and normalized_topology:
        phase_started = time.perf_counter()
        _convert_animation_curves(graph, normalized_topology, provider, scene_snapshot)
        phase_timings["animation"] = (time.perf_counter() - phase_started) * 1000.0
    phase_started = time.perf_counter()
    conversion_receipt = compile_graph_to_tc_native(graph, provider)
    phase_timings["native_identity_compile"] = (time.perf_counter() - phase_started) * 1000.0
    if mapping_rebuilt:
        snapshot = _snapshot_with_native_rig_controls(snapshot, graph)
        blobs[EMBEDDED_SCENE_SNAPSHOT_BLOB] = json.dumps(
            snapshot, separators=(",", ":"), sort_keys=True
        ).encode("utf-8")

    scene_path = str(scene_snapshot.get("scene") or scene_snapshot.get("file") or "")
    scene_name = Path(scene_path).stem if scene_path else "Converted TC Scene"
    counts = _conversion_counts(snapshot, graph)
    guarantee = _runtime_conversion_guarantee(snapshot, graph, include_animation=include_animation)
    if not guarantee["standalone_runtime_ready"]:
        issues.append(_issue(
            "warning",
            "runtime_validation",
            str(source_native_id or ""),
            guarantee["summary"],
            guarantee["recommended_action"],
        ))
    report = {
        "schema": CONVERSION_SCHEMA,
        "source_provider": provider,
        "source_scene": scene_path,
        "source_native_id": str(source_native_id or ""),
        "scope": str(scope or "scene"),
        "status": "converted_with_warnings" if issues else "converted",
        "counts": counts,
        "issues": issues,
        "runtime_guarantee": guarantee,
        "adapter_readiness": conversion_readiness(provider),
        "native_conversion_receipt": conversion_receipt,
        "character_conversion_strategy": copy.deepcopy(
            graph.metadata.get("character_conversion_strategy") or {}
        ),
        "engine_transfer": {
            "geometry": "embedded_polygon_mesh",
            "rig": "tc_native_runtime_graph",
            "skinning": "sparse_csr_f32_u32" if graph.skins else "none",
            "animation": "tc_animation_take" if graph.animation else "none",
            "runtime_authoring": runtime_authoring_contract(),
        },
        "build_chunks": _conversion_build_chunks(snapshot, graph),
        "compiler_phases_ms": {
            key: round(value, 3) for key, value in phase_timings.items()
        },
    }
    graph.metadata.update({
        "conversion_schema": CONVERSION_SCHEMA,
        "source_provider": provider,
        "source_scene": scene_path,
        "converted_native": True,
    })
    document = FederatedSceneDocument(
        name=scene_name,
        sources=[{
            "provider": "tech_connector",
            "session_key": "tc_native_converted",
            "source_path": "",
            "reload_policy": "embedded",
            "snapshot_blob": EMBEDDED_SCENE_SNAPSHOT_BLOB,
            "origin": {"provider": provider, "source_path": scene_path, "native_id": str(source_native_id or "")},
        }],
        rig_graph=graph,
        timeline={
            "frame": int(float(scene_snapshot.get("current_time", 1) or 1)),
            "start": int(float(scene_snapshot.get("frame_start", 1) or 1)),
            "end": int(float(scene_snapshot.get("frame_end", 120) or 120)),
            "frame_rate": float(scene_snapshot.get("frame_rate", 24.0) or 24.0),
        },
        metadata={
            "tc_native_scene_snapshot_blob": EMBEDDED_SCENE_SNAPSHOT_BLOB,
            "conversion_report": report,
        },
    )
    report["compiler_phases_ms"]["total"] = round(
        (time.perf_counter() - conversion_started) * 1000.0, 3
    )
    return TCSceneConversionResult(document=document, blobs=blobs, report=report, scene_snapshot=snapshot)


def convert_native_scene_asset_to_tc(
    asset: Any,
    *,
    source_provider: str,
    include_animation: bool = True,
    include_materials: bool = True,
) -> TCSceneConversionResult:
    """Promote a Blender-normalized native scene asset into the same standalone TC contract."""
    graph, blobs = asset.to_editable_rig_graph()
    binding = copy.deepcopy(asset.build_deformation_binding(graph))
    prefix = "native_fbx::"
    for skeleton in binding.get("skeletons") or []:
        for joint in skeleton.get("joints") or []:
            for key in ("native_id", "parent_native_id"):
                value = str(joint.get(key) or "")
                if value.startswith(prefix):
                    joint[key] = value[len(prefix):]
    # The editable graph's compact skin placeholders reference the raw import
    # buffers. Replace them with the exact normalized sparse GPU bindings used
    # by saved TC scenes and the local runtime.
    graph.skins.clear()
    blobs.update(graph.merge_deformation_binding(binding, provider_id="native_fbx"))
    control_issues = _generate_native_character_controls(graph, source_provider=source_provider)
    snapshot = asset.to_scene_snapshot(source_provider=source_provider)
    return convert_scene_packets_to_tc(
        snapshot,
        source_provider=source_provider,
        include_animation=include_animation,
        include_materials=include_materials,
        initial_issues=control_issues,
        prebuilt_graph=graph,
        prebuilt_blobs=blobs,
    )


def _generate_native_character_controls(
    graph: EditableRigGraph,
    *,
    source_provider: str,
) -> list[dict[str, Any]]:
    """Choose the safest native control-rig conversion for an imported character.

    A valid semantic character mapping is the authority for using TC's full
    ``Create Rig From Mapping`` recipe.  Imported rigs that do not satisfy that
    contract must not be squeezed into a humanoid template: they receive a
    deterministic source-hierarchy FK rig instead.  If the source packet
    already supplied authored controls, those controls remain authoritative.
    """
    if not graph.joints or not graph.skins:
        return []
    authored_controls = _authored_control_ids(graph)
    if authored_controls:
        detected = _detected_source_rig_contract(graph)
        graph.metadata["character_conversion_strategy"] = {
            "mode": (
                "preserved_mapping_system_rig"
                if graph.metadata.get("rig_mapping_identity")
                else "reconstructed_source_rig"
            ),
            "reason": (
                "portable_mapping_marker"
                if graph.metadata.get("rig_mapping_identity")
                else "authored_controls_and_connections_available"
            ),
            "source_provider": str(source_provider or ""),
            **detected,
        }
        return []
    from tech_connector.game_engine.authoring.rigging_workspace_service import (
        CharacterDefinition,
        auto_map_character,
        validate_character_definition,
    )
    from tech_connector.game_engine.integration.tc_rigging_host_adapter import TCRiggingHostAdapter

    adapter = TCRiggingHostAdapter(graph)
    joints = adapter.scene_joints()
    marker = graph.metadata.get("rig_mapping_identity")
    definition = _definition_from_mapping_marker(marker, joints, CharacterDefinition)
    mapping_resolution = "portable_marker" if definition is not None else "auto_detect"
    if definition is None:
        definition = auto_map_character(
            joints,
            name="Converted Character",
            source_provider=source_provider,
        )
    validation = validate_character_definition(definition, joints)
    if not validation.ok and mapping_resolution == "portable_marker":
        definition = auto_map_character(
            joints,
            name="Converted Character",
            source_provider=source_provider,
        )
        validation = validate_character_definition(definition, joints)
        mapping_resolution = "auto_detect_after_stale_marker"
    if not validation.ok:
        detected = _detected_source_rig_contract(graph)
        graph.metadata["character_conversion_strategy"] = {
            "mode": (
                "reconstructed_source_rig"
                if detected["has_reconstructable_graph"]
                else "baked_skeleton_only"
            ),
            "reason": "character_mapping_incomplete",
            "source_provider": str(source_provider or ""),
            "mapping_resolution": mapping_resolution,
            "mapping_validation": validation.to_dict(),
            **detected,
        }
        if detected["has_reconstructable_graph"]:
            return []
        return [_issue(
            "warning", "control_rig", "",
            "The character skeleton and skin were preserved, but the interchange source exposed no control or dependency graph to reconstruct.",
            "Capture the live source scene with rig topology enabled, or export a format that retains controls, constraints, custom attributes, and driver connections.",
        )]
    result = adapter.execute("rig.build_full", {
        "definition": definition.to_dict(),
        "options": {"set_t_pose": False, "ground": False},
    })
    if not result.ok:
        detected = _detected_source_rig_contract(graph)
        graph.metadata["character_conversion_strategy"] = {
            "mode": (
                "reconstructed_source_rig"
                if detected["has_reconstructable_graph"]
                else "baked_skeleton_only"
            ),
            "reason": "mapped_rig_build_failed",
            "source_provider": str(source_provider or ""),
            "mapping_resolution": mapping_resolution,
            "mapping_validation": validation.to_dict(),
            "mapped_build_error": str(result.message or ""),
            **detected,
        }
        return [_issue(
            "warning", "control_rig", "", result.message,
            "The detected source rig graph was retained. Repair the mapped-rig build or recapture any source-only solver nodes before runtime packaging.",
        )]
    graph.metadata.setdefault("character_definition", definition.to_dict())
    graph.metadata["generated_control_rig"] = {
        "source": "automatic_character_mapping",
        "module_count": len(result.data.get("modules") or []),
        "created_count": len(result.created_ids),
    }
    graph.metadata["character_conversion_strategy"] = {
        "mode": "create_rig_from_mapping",
        "reason": {
            "portable_marker": "portable_mapping_marker",
            "auto_detect_after_stale_marker": "validated_auto_detect_after_stale_marker",
        }.get(mapping_resolution, "validated_character_mapping"),
        "control_count": len(_authored_control_ids(graph)),
        "source_provider": str(source_provider or ""),
        "mapping_resolution": mapping_resolution,
        "mapping_validation": validation.to_dict(),
    }
    return []


_TC_MAPPING_RIG_SIGNATURE = frozenset({
    "origin_ctrl", "pelvis_ctrl", "hipswing_ctrl",
    "spine1_ctrl", "spine3_ctrl", "spine5_ctrl",
    "l_hand_ik_ctrl", "r_hand_ik_ctrl",
    "l_ankle_ik_ctrl", "r_ankle_ik_ctrl",
})

_TC_MAPPING_SLOT_NAME_OVERRIDES = {
    "Reference": "reference",
    "Hips": "pelvis",
    "Spine": "spine1",
    "Spine1": "spine3",
    "Spine2": "spine5",
    "Spine3": "spine5_tip",
    "Neck": "neck1",
    "Neck1": "neck2",
    "Head": "head1",
    "LeftLeg": "l_knee",
    "RightLeg": "r_knee",
}


def _rebuild_recognized_mapping_rig(
    graph: EditableRigGraph,
    *,
    source_provider: str,
) -> tuple[bool, list[dict[str, Any]]]:
    """Replace a recognized TC-authored DCC graph with its native recipe.

    Early Maya rigs predate the portable mapping marker, but have a stable,
    unambiguous control signature.  Preserving their Maya dependency graph
    leaves follicles, DAG poses and skinCluster bookkeeping in the runtime.
    Re-running the same Create Rig From Mapping recipe produces the intended
    portable graph and keeps the captured skeleton and exact skin weights.
    """
    if not graph.joints or not graph.skins:
        return False, []
    marker = _extract_rig_mapping_identity(graph)
    control_names = {
        str(node.get("name") or "").strip().casefold()
        for node in graph.nodes.values()
        if str(node.get("contract_node_type") or node.get("node_type") or "") == "dag.control"
    }
    signature_match = _TC_MAPPING_RIG_SIGNATURE.issubset(control_names)
    if not marker and not signature_match:
        return False, []

    from tech_connector.game_engine.authoring.rigging_workspace_service import (
        CharacterDefinition,
        auto_map_character,
        validate_character_definition,
    )
    from tech_connector.game_engine.integration.tc_rigging_host_adapter import TCRiggingHostAdapter

    candidate = EditableRigGraph()
    candidate.metadata = copy.deepcopy(graph.metadata)
    candidate.joints = copy.deepcopy(graph.joints)
    candidate.skins = copy.deepcopy(graph.skins)
    candidate.animation = copy.deepcopy(graph.animation)

    # The skeleton and skin bindings are the source of truth.  Maya mesh DG,
    # bind-pose, groupParts and skinCluster nodes duplicate data already stored
    # in the TC scene and must not become runtime dependencies.
    retained_node_ids = set(candidate.joints)
    retained_node_ids.update(
        str(skin.get("mesh_id") or "") for skin in candidate.skins.values()
    )
    for node_id in sorted(retained_node_ids):
        if not node_id:
            continue
        source_node = copy.deepcopy(graph.nodes.get(node_id) or {})
        joint = candidate.joints.get(node_id)
        if joint is not None:
            source_attributes = dict(source_node.get("attributes") or {})
            exact_local_matrix = source_attributes.get("matrix") or joint.get("local_matrix") or IDENTITY_MATRIX
            source_node.update({
                "id": node_id,
                "native_id": node_id,
                "name": str(joint.get("name") or source_node.get("name") or node_id),
                "node_type": "dag.joint",
                "contract_node_type": "dag.joint",
                "source_type": "joint",
                "dag_parent_id": str(joint.get("parent_id") or ""),
                # Keep the exact authored local matrix.  Retaining Maya's TRS
                # channels here would make the generic evaluator rebuild the
                # matrix without jointOrient/rotateAxis and mirror limbs into
                # the wrong quadrants.
                "attributes": {
                    "matrix": list(exact_local_matrix),
                    "visibility": bool(source_attributes.get("visibility", True)),
                },
            })
        else:
            source_node.update({
                "id": node_id,
                "native_id": node_id,
                "name": str(source_node.get("name") or node_id),
                "node_type": "geometry.mesh",
                "contract_node_type": "geometry.mesh",
                "source_type": "mesh",
                "dag_parent_id": "",
                "attributes": {},
            })
        source_node.update({
            "portable": True,
            "evaluation_mode": "local",
            "ownership": "native",
            "edit_policy": "full",
        })
        candidate.nodes[node_id] = source_node
    for skin in candidate.skins.values():
        skin.update({"ownership": "native", "edit_policy": "full", "evaluation_mode": "gpu_local"})

    reference_id = "tc.mapping.reference"
    if reference_id in candidate.nodes or reference_id in candidate.joints:
        reference_id += ".root"
    candidate.add_joint("Reference", joint_id=reference_id, local_matrix=IDENTITY_MATRIX)

    adapter = TCRiggingHostAdapter(candidate)
    joints = adapter.scene_joints()
    definition = _definition_from_mapping_marker(marker, joints, CharacterDefinition) if marker else None
    mapping_resolution = "portable_marker" if definition is not None else "structural_signature"
    if definition is None:
        definition = auto_map_character(
            joints,
            name="Converted Character",
            source_provider=source_provider,
        )

    joint_id_by_name = {
        str(item.get("name") or "").strip().casefold():
            str(item.get("id") or item.get("native_id") or "")
        for item in joints
    }
    for slot, preferred_name in _TC_MAPPING_SLOT_NAME_OVERRIDES.items():
        joint_id = joint_id_by_name.get(preferred_name.casefold())
        if joint_id:
            definition.slots[slot] = joint_id

    hips_id = str(definition.slots.get("Hips") or "")
    if hips_id in candidate.joints:
        candidate.joints[hips_id]["parent_id"] = reference_id
        if hips_id in candidate.nodes:
            candidate.nodes[hips_id]["dag_parent_id"] = reference_id
        for item in joints:
            if str(item.get("id") or item.get("native_id") or "") == hips_id:
                item["parent_id"] = reference_id
                break

    validation = validate_character_definition(definition, joints)
    if not validation.ok:
        return False, [_issue(
            "warning", "control_rig", "",
            "A TC mapping-system signature was found, but its semantic mapping did not validate.",
            "Repair the character mapping before converting this rig to a standalone asset.",
        )]
    result = adapter.execute("rig.build_full", {
        "definition": definition.to_dict(),
        "options": {"set_t_pose": False, "ground": False},
    })
    if not result.ok:
        return False, [_issue(
            "warning", "control_rig", "", result.message,
            "Repair the native Create Rig From Mapping build before packaging this character.",
        )]

    candidate.metadata["character_definition"] = definition.to_dict()
    candidate.metadata["generated_control_rig"] = {
        "source": "recognized_mapping_system_rig",
        "module_count": len(result.data.get("modules") or []),
        "created_count": len(result.created_ids),
    }
    candidate.metadata["character_conversion_strategy"] = {
        "mode": "create_rig_from_mapping",
        "reason": "portable_mapping_marker" if marker else "validated_mapping_system_signature",
        "source_provider": str(source_provider or ""),
        "mapping_resolution": mapping_resolution,
        "mapping_validation": validation.to_dict(),
        "control_count": len(_authored_control_ids(candidate)),
        "source_control_count": len(control_names),
        "source_dependency_graph_replaced": True,
    }
    graph.nodes = candidate.nodes
    graph.connections = candidate.connections
    graph.joints = candidate.joints
    graph.skins = candidate.skins
    graph.constraints = candidate.constraints
    graph.deformers = candidate.deformers
    graph.animation = candidate.animation
    graph.metadata = candidate.metadata
    return True, []


def _definition_from_mapping_marker(
    marker: Any,
    joints: list[dict[str, Any]],
    definition_type: Any,
) -> Any:
    """Resolve a saved mapping definition after DCC namespaces/paths changed."""
    if not isinstance(marker, dict) or not isinstance(marker.get("definition"), dict):
        return None
    try:
        definition = definition_type.from_dict(dict(marker["definition"]))
    except (TypeError, ValueError, KeyError):
        return None
    by_id: dict[str, str] = {}
    by_leaf: dict[str, list[str]] = {}
    for joint in joints:
        joint_id = str(joint.get("id") or joint.get("native_id") or joint.get("name") or "")
        if not joint_id:
            continue
        by_id[joint_id] = joint_id
        for value in (joint_id, str(joint.get("name") or ""), str(joint.get("native_id") or "")):
            leaf = value.replace("\\", "|").rsplit("|", 1)[-1].rsplit(":", 1)[-1].casefold()
            if leaf:
                by_leaf.setdefault(leaf, []).append(joint_id)
    resolved: dict[str, str] = {}
    for slot, source_id in definition.slots.items():
        source_id = str(source_id or "")
        joint_id = by_id.get(source_id, "")
        if not joint_id:
            leaf = source_id.replace("\\", "|").rsplit("|", 1)[-1].rsplit(":", 1)[-1].casefold()
            matches = list(dict.fromkeys(by_leaf.get(leaf) or []))
            if len(matches) == 1:
                joint_id = matches[0]
        if joint_id:
            resolved[str(slot)] = joint_id
    definition.slots = resolved
    definition.source_provider = str(marker.get("builder_host") or definition.source_provider)
    definition.metadata.update({
        "mapping_method": "portable_rig_marker",
        "mapping_fingerprint": str(marker.get("mapping_fingerprint") or ""),
    })
    return definition


def _extract_rig_mapping_identity(graph: EditableRigGraph) -> dict[str, Any]:
    """Read the portable mapping marker captured from a source DCC node."""
    marker_names = {"tcRigMappingMarker", "tc_rig_mapping_marker"}
    for node in graph.nodes.values():
        candidates: list[Any] = []
        attributes = node.get("attributes") if isinstance(node.get("attributes"), dict) else {}
        specs = node.get("attribute_specs") if isinstance(node.get("attribute_specs"), dict) else {}
        for name in marker_names:
            if name in attributes:
                candidates.append(attributes[name])
            spec = specs.get(name)
            if isinstance(spec, dict) and "value" in spec:
                candidates.append(spec["value"])
        for candidate in candidates:
            if isinstance(candidate, dict):
                marker = dict(candidate)
            else:
                try:
                    marker = json.loads(str(candidate or ""))
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
            if (
                isinstance(marker, dict)
                and str(marker.get("schema") or "") == "tech_connector.rig_mapping_identity.v1"
                and str(marker.get("builder") or "") == "tech_connector.create_rig_from_mapping"
            ):
                return marker
    return {}


def _authored_control_ids(graph: EditableRigGraph) -> list[str]:
    """Return real rig controls without mistaking joints or shape nodes for them."""
    return sorted(
        node_id
        for node_id, node in graph.nodes.items()
        if str(node.get("node_type") or node.get("contract_node_type") or "") == "dag.control"
        or str(node.get("contract_node_type") or "") == "dag.control"
    )


def _detected_source_rig_contract(graph: EditableRigGraph) -> dict[str, Any]:
    """Inventory the actual custom rig graph without inventing replacement controls."""
    control_ids = _authored_control_ids(graph)
    custom_attribute_count = sum(
        len(node.get("attribute_specs") or {})
        for node in graph.nodes.values()
        if isinstance(node.get("attribute_specs"), dict)
    )
    driver_connections = [
        item for item in graph.connections.values()
        if str(item.get("connection_type") or "attribute") != "attribute"
    ]
    reconstructable_constraints = [
        item for item in graph.constraints.values()
        if str(item.get("ownership") or "native") != "baked"
        and bool(item.get("source_ids"))
        and bool(item.get("target_id"))
    ]
    has_graph = bool(
        control_ids
        or graph.connections
        or reconstructable_constraints
    )
    return {
        "has_reconstructable_graph": has_graph,
        "control_count": len(control_ids),
        "connection_count": len(graph.connections),
        "driver_connection_count": len(driver_connections),
        "constraint_count": len(graph.constraints),
        "reconstructable_constraint_count": len(reconstructable_constraints),
        "custom_attribute_count": custom_attribute_count,
        "generated_fallback_controls": False,
    }


def _runtime_conversion_guarantee(
    snapshot: dict[str, Any],
    graph: EditableRigGraph,
    *,
    include_animation: bool,
) -> dict[str, Any]:
    """Validate the produced asset, rather than trusting provider-level capability claims."""
    objects = [item for item in snapshot.get("objects") or [] if isinstance(item, dict)]
    renderables = [item for item in objects if _is_polygon_mesh_object(item)]
    incomplete_meshes: list[str] = []
    for item in renderables:
        geometry = item.get("geometry") if isinstance(item.get("geometry"), dict) else {}
        vertices = geometry.get("vertices") or geometry.get("vertices_f32") or []
        faces = geometry.get("faces") or geometry.get("indices") or geometry.get("triangles") or []
        if str(geometry.get("representation") or "").lower() != "mesh" or not vertices or not faces:
            incomplete_meshes.append(str((item.get("source_ref") or {}).get("native_id") or item.get("name") or item.get("id") or "mesh"))
    source_proxy_nodes = [
        str((node.get("source_ref") or {}).get("native_id") or node.get("name") or node_id)
        for node_id, node in graph.nodes.items()
        if str(node.get("evaluation_mode") or "") == "source_proxy"
    ]
    static_ready = bool(renderables) and not incomplete_meshes
    is_character = bool(graph.nodes or graph.joints or graph.skins or graph.constraints or graph.deformers)
    character_ready = bool(
        is_character
        and static_ready
        and graph.joints
        and graph.skins
        and not source_proxy_nodes
    )
    mode = "character" if is_character else "static_scene"
    standalone_ready = character_ready if is_character else static_ready and not source_proxy_nodes
    strategy = dict(graph.metadata.get("character_conversion_strategy") or {})
    rig_authoring_ready = bool(
        not is_character
        or strategy.get("mode") in {
            "create_rig_from_mapping",
            "preserved_mapping_system_rig",
            "preserved_source_rig",
            "reconstructed_source_rig",
        }
    )
    blockers: list[str] = []
    if not renderables:
        blockers.append("no polygon render meshes were produced")
    if incomplete_meshes:
        blockers.append(f"{len(incomplete_meshes)} mesh object(s) contain bounds or incomplete polygon data")
    if is_character and not graph.joints:
        blockers.append("no native skeleton was produced")
    if is_character and not graph.skins:
        blockers.append("no native skin binding was produced")
    if source_proxy_nodes:
        blockers.append(f"{len(source_proxy_nodes)} rig node(s) still require the source DCC")
    if standalone_ready:
        summary = "Standalone TC runtime validation passed."
        action = "The asset can be edited and played without its source DCC."
    else:
        summary = "Standalone TC runtime validation is incomplete: " + "; ".join(blockers or ["required runtime data is missing"]) + "."
        action = "Bake or export the missing data through FBX/USD, then reconvert and validate the asset."
    return {
        "mode": mode,
        "standalone_runtime_ready": standalone_ready,
        "static_scene_ready": static_ready,
        "character_ready": character_ready,
        "animation_ready": bool(graph.animation) if include_animation and is_character else True,
        "rig_authoring_ready": rig_authoring_ready,
        "rig_conversion_mode": str(strategy.get("mode") or ""),
        "source_dcc_required": bool(source_proxy_nodes),
        "incomplete_meshes": incomplete_meshes,
        "source_proxy_nodes": source_proxy_nodes,
        "blockers": blockers,
        "summary": summary,
        "recommended_action": action,
    }


def _scoped_scene_snapshot(
    snapshot: dict[str, Any],
    *,
    source_native_id: str,
    scope: str,
) -> dict[str, Any]:
    """Apply scene/selection conversion scope before IDs are promoted to TC IDs."""
    if str(scope or "scene").lower() != "selection" or not str(source_native_id or ""):
        return snapshot
    target = str(source_native_id)
    result = dict(snapshot)
    objects = [
        item for item in snapshot.get("objects") or []
        if isinstance(item, dict)
        and target in {
            str(item.get("native_id") or ""),
            str(item.get("id") or ""),
            str((item.get("source_ref") or {}).get("native_id") or ""),
        }
    ]
    if not objects:
        raise ValueError(f"The selected source object was not present in the captured scene: {target}")
    result["objects"] = objects
    result["isolation"] = {
        **dict(snapshot.get("isolation") or {}),
        "selected_only": True,
        "target_native_ids": [target],
    }
    return result


def _standalone_snapshot(snapshot: dict[str, Any], provider: str, *, include_materials: bool) -> dict[str, Any]:
    # _json_safe already constructs independent dictionaries/lists. A prior
    # deepcopy traversed every vertex, face and UV once before immediately
    # traversing all of it again here; on the demo rig that alone cost several
    # seconds and doubled peak conversion memory.
    result = _json_safe(snapshot)
    source_provider_id = str(snapshot.get("provider_id") or provider)
    unit_linear = str(snapshot.get("unit_linear") or "") or None
    up_axis = str(snapshot.get("up_axis") or "") or None
    axis_basis = provider_axis_basis(provider, up_axis)
    centimeters_per_unit = unit_to_centimeters(unit_linear, provider)
    result["provider_id"] = "tech_connector"
    result["source_provider"] = source_provider_id
    result["source_scene"] = str(snapshot.get("scene") or snapshot.get("file") or "")
    result["unit_linear"] = "cm"
    result["up_axis"] = "y"
    result["forward_axis"] = "z"
    result["conversion_state"] = "tc_native"
    object_id_map: dict[str, str] = {}
    for obj in result.get("objects") or []:
        if not isinstance(obj, dict):
            continue
        source_id = str(obj.get("native_id") or obj.get("id") or obj.get("name") or "object")
        tc_id = stable_tc_id("node", provider, source_id)
        object_id_map[source_id] = tc_id
        obj["source_ref"] = {
            **dict(obj.get("source_ref") or {}),
            "provider_id": source_provider_id,
            "native_id": source_id,
        }
        obj["native_id"] = tc_id
        obj["id"] = tc_id
        _canonicalize_point_field(obj, "translation", provider, unit_linear, up_axis)
        _canonicalize_point_field(obj, "position", provider, unit_linear, up_axis)
        if isinstance(obj.get("curve_paths"), list):
            obj["source_curve_paths"] = _json_safe(obj["curve_paths"])
            obj["curve_paths"] = [
                [
                    list(axis_basis.native_to_shared(point, centimeters_per_unit))
                    for point in path
                    if isinstance(point, (list, tuple)) and len(point) >= 3
                ]
                for path in obj["curve_paths"]
                if isinstance(path, list)
            ]
        if isinstance(obj.get("bbox"), (list, tuple)) and len(obj["bbox"]) == 6:
            obj["source_bbox"] = list(obj["bbox"])
            obj["bbox"] = list(provider_bbox_to_shared(provider, obj["bbox"], unit_linear, up_axis))
        geometry = obj.get("geometry") if isinstance(obj.get("geometry"), dict) else {}
        if not geometry.get("vertices") and geometry.get("vertices_f32"):
            flat = list(geometry.pop("vertices_f32"))
            geometry["vertices"] = [flat[index:index + 3] for index in range(0, len(flat) - 2, 3)]
        if not geometry.get("faces") and geometry.get("indices"):
            flat_indices = list(geometry.pop("indices"))
            geometry["faces"] = [
                flat_indices[index:index + 3]
                for index in range(0, len(flat_indices) - 2, 3)
            ]
        if not geometry.get("normals") and geometry.get("normals_f32"):
            flat_normals = list(geometry.pop("normals_f32"))
            geometry["normals"] = [
                flat_normals[index:index + 3]
                for index in range(0, len(flat_normals) - 2, 3)
            ]
        if not geometry.get("uvs") and geometry.get("uvs_f32"):
            flat_uvs = list(geometry.pop("uvs_f32"))
            geometry["uvs"] = [
                flat_uvs[index:index + 2]
                for index in range(0, len(flat_uvs) - 1, 2)
            ]
        if isinstance(geometry.get("vertices"), list):
            geometry["vertices"] = [
                list(axis_basis.native_to_shared(point, centimeters_per_unit))
                for point in geometry["vertices"] if isinstance(point, (list, tuple)) and len(point) >= 3
            ]
        if isinstance(geometry.get("normals"), list):
            geometry["normals"] = [
                list(axis_basis.native_to_shared(point, 1.0))
                for point in geometry["normals"] if isinstance(point, (list, tuple)) and len(point) >= 3
            ]
        geometry.pop("vertex_encoding", None)
        if not include_materials:
            obj.pop("material", None)
            obj.pop("materials", None)
    for obj in result.get("objects") or []:
        if not isinstance(obj, dict):
            continue
        for parent_key in ("parent_id", "parent_native_id"):
            parent_id = str(obj.get(parent_key) or "")
            if parent_id:
                obj[parent_key] = object_id_map.get(parent_id, stable_tc_id("node", provider, parent_id))
    for camera in result.get("cameras") or []:
        if not isinstance(camera, dict):
            continue
        source_id = str(camera.get("native_id") or camera.get("id") or camera.get("name") or "camera")
        camera["source_ref"] = {"provider_id": source_provider_id, "native_id": source_id}
        camera["native_id"] = stable_tc_id("camera", provider, source_id)
        camera["id"] = camera["native_id"]
        for key in ("translation", "position", "eye", "target", "up_target"):
            _canonicalize_point_field(camera, key, provider, unit_linear, up_axis)
    return result


def _snapshot_with_rig_controls(
    snapshot: dict[str, Any], normalized_topology: dict[str, Any] | None
) -> dict[str, Any]:
    """Materialize authored control curves as ordinary scene proxies.

    Mesh snapshots intentionally omit Maya curve shapes for speed. The rig packet
    already owns those shapes, so promote them here without asking Maya for a
    second scene traversal.
    """
    if not normalized_topology:
        return snapshot
    result = _json_safe(snapshot)
    objects = [item for item in result.get("objects") or [] if isinstance(item, dict)]
    result["objects"] = objects
    existing_ids = {
        str(item.get("native_id") or item.get("id") or "") for item in objects
    }
    nodes = {
        str(item.get("native_id") or ""): item
        for item in normalized_topology.get("nodes") or []
        if isinstance(item, dict) and str(item.get("native_id") or "")
    }
    shapes_by_parent: dict[str, list[dict[str, Any]]] = {}
    for node in nodes.values():
        if str(node.get("node_type") or "") != "control.curve":
            continue
        parent_id = str(node.get("dag_parent_native_id") or "")
        if parent_id:
            shapes_by_parent.setdefault(parent_id, []).append(node)
    control_nodes = {
        node_id: node for node_id, node in nodes.items()
        if str(node.get("node_type") or "") == "dag.control"
    }
    for parent_id, parent in control_nodes.items():
        if parent_id in existing_ids:
            continue
        shapes = shapes_by_parent.get(parent_id, [])
        curve_paths = [
            path
            for shape in shapes
            for path in (shape.get("curve_paths") or [])
            if isinstance(path, list) and path
        ]
        used_fallback = not curve_paths
        if not curve_paths:
            curve_paths = _fallback_control_paths(parent)
        points = [point for path in curve_paths for point in path if isinstance(point, (list, tuple)) and len(point) >= 3]
        bbox = []
        if points:
            bbox = [
                min(float(point[axis]) for point in points) for axis in range(3)
            ] + [
                max(float(point[axis]) for point in points) for axis in range(3)
            ]
        attributes = dict(parent.get("attributes") or {})
        color = next(
            (shape.get("display_color") for shape in shapes if shape.get("display_color") is not None),
            [0.25, 0.85, 1.0],
        )
        objects.append({
            "native_id": parent_id,
            "name": str(parent.get("name") or parent_id.split("|")[-1]),
            "type": "control",
            "shape_types": ["nurbsCurve"],
            "parent_native_id": str(parent.get("dag_parent_native_id") or ""),
            "translation": list(attributes.get("translate") or [0.0, 0.0, 0.0]),
            "rotation": list(attributes.get("rotate") or [0.0, 0.0, 0.0]),
            "scale": list(attributes.get("scale") or [1.0, 1.0, 1.0]),
            "visible": bool(attributes.get("visibility", True)),
            "curve_paths": curve_paths,
            "display_color": color,
            "bbox": bbox,
            "rig_control": True,
            "control_shape_fallback": used_fallback,
        })
        existing_ids.add(parent_id)
    return result


def _snapshot_with_native_rig_controls(
    snapshot: dict[str, Any], graph: EditableRigGraph
) -> dict[str, Any]:
    """Expose rebuilt TC controls to the viewport without source-DCC curves."""
    result = _json_safe(snapshot)
    objects = [item for item in result.get("objects") or [] if isinstance(item, dict)]
    result["objects"] = objects
    existing_ids = {
        str(item.get("native_id") or item.get("id") or "") for item in objects
    }
    try:
        world_matrices = dict(graph.evaluate_local().world_matrices)
    except Exception:
        world_matrices = {}
    for node_id, node in graph.nodes.items():
        if str(node.get("contract_node_type") or node.get("node_type") or "") != "dag.control":
            continue
        if node_id in existing_ids:
            continue
        attributes = dict(node.get("attributes") or {})
        world_matrix = list(
            world_matrices.get(node_id)
            or attributes.get("matrix")
            or IDENTITY_MATRIX
        )
        raw_curve_paths = attributes.get("control_cv_positions")
        if (
            isinstance(raw_curve_paths, list)
            and raw_curve_paths
            and isinstance(raw_curve_paths[0], (list, tuple))
            and raw_curve_paths[0]
            and isinstance(raw_curve_paths[0][0], (int, float))
        ):
            raw_curve_paths = [raw_curve_paths]
        curve_paths = None
        if isinstance(raw_curve_paths, list) and len(world_matrix) == 16:
            curve_paths = []
            for path in raw_curve_paths:
                converted = []
                for point in path if isinstance(path, (list, tuple)) else []:
                    if not isinstance(point, (list, tuple)) or len(point) < 3:
                        continue
                    x, y, z = (float(point[0]), float(point[1]), float(point[2]))
                    converted.append([
                        x * world_matrix[0] + y * world_matrix[4] + z * world_matrix[8] + world_matrix[12],
                        x * world_matrix[1] + y * world_matrix[5] + z * world_matrix[9] + world_matrix[13],
                        x * world_matrix[2] + y * world_matrix[6] + z * world_matrix[10] + world_matrix[14],
                    ])
                if converted:
                    curve_paths.append(converted)
        if not (
            isinstance(curve_paths, list)
            and curve_paths
            and isinstance(curve_paths[0], list)
        ):
            shape_node = copy.deepcopy(node)
            shape_node["attributes"] = {**attributes, "matrix": world_matrix}
            curve_paths = _fallback_control_paths(shape_node)
        points = [
            point for path in curve_paths for point in path
            if isinstance(point, (list, tuple)) and len(point) >= 3
        ]
        bbox = []
        if points:
            bbox = [
                min(float(point[axis]) for point in points) for axis in range(3)
            ] + [
                max(float(point[axis]) for point in points) for axis in range(3)
            ]
        translation = world_matrix[12:15] if len(world_matrix) == 16 else [0.0, 0.0, 0.0]
        objects.append({
            "native_id": node_id,
            "id": node_id,
            "name": str(node.get("name") or node_id),
            "type": "control",
            "shape_types": [str(attributes.get("control_shape") or "curve")],
            "parent_native_id": str(node.get("dag_parent_id") or ""),
            "translation": list(translation),
            "rotation": [0.0, 0.0, 0.0],
            "scale": [1.0, 1.0, 1.0],
            "visible": bool(attributes.get("visibility", True)),
            "curve_paths": curve_paths,
            "display_color": [0.25, 0.85, 1.0],
            "bbox": bbox,
            "rig_control": True,
            "control_shape_fallback": "control_cv_positions" not in attributes,
        })
        existing_ids.add(node_id)
    return result


def _fallback_control_paths(control: dict[str, Any]) -> list[list[list[float]]]:
    """Create a visible/selectable marker when a DCC curve cannot be sampled."""
    attributes = dict(control.get("attributes") or {})
    matrix = list(attributes.get("worldMatrix[0]") or attributes.get("matrix") or [])
    if len(matrix) == 16:
        center = [float(matrix[12]), float(matrix[13]), float(matrix[14])]
    else:
        center = [float(value) for value in list(attributes.get("translate") or [0.0, 0.0, 0.0])[:3]]
    while len(center) < 3:
        center.append(0.0)
    name = str(control.get("name") or "").lower()
    size = 0.75 if any(token in name for token in ("face", "lip", "eye", "brow", "nose", "cheek", "chin")) else 2.0
    if any(token in name for token in ("origin", "root")):
        size = 8.0
    elif any(token in name for token in ("pelvis", "spine", "ankle", "wrist", "hand", "foot")):
        size = 4.0
    x, y, z = center
    return [
        [[x - size, y, z], [x, y + size, z], [x + size, y, z], [x, y - size, z], [x - size, y, z]],
        [[x - size, y, z], [x, y, z + size], [x + size, y, z], [x, y, z - size], [x - size, y, z]],
    ]


def _canonicalize_point_field(
    payload: dict[str, Any], key: str, provider: str, unit_linear: str | None, up_axis: str | None
) -> None:
    value = payload.get(key)
    if not isinstance(value, (list, tuple)) or len(value) < 3:
        return
    payload[f"source_{key}"] = list(value)
    payload[key] = list(provider_native_to_shared(provider, value, unit_linear, up_axis))


def _promote_graph_to_native(graph: EditableRigGraph, provider: str, issues: list[dict[str, Any]]) -> None:
    promote_curve_parent_controls(graph)
    collections = (graph.nodes, graph.connections, graph.joints, graph.skins, graph.constraints, graph.deformers)
    for collection in collections:
        for item in collection.values():
            item["ownership"] = "native"
            item["edit_policy"] = "full"
    unsupported_by_type: dict[str, list[str]] = {}
    for node in graph.nodes.values():
        portable = bool(node.get("portable", False))
        node["evaluation_mode"] = "local" if portable else "source_proxy"
        source_ref = dict(node.get("source_ref") or {})
        source_ref["conversion_origin"] = provider
        node["source_ref"] = source_ref
        if not portable:
            source_type = str(node.get("source_type") or "Unknown")
            unsupported_by_type.setdefault(source_type, []).append(
                str(source_ref.get("native_id") or node.get("native_id") or node.get("id") or "")
            )
    for skin in graph.skins.values():
        skin["evaluation_mode"] = "gpu_local" if str(skin.get("deformation_mode")) == "linear_blend_skinning" else "local"
    for constraint in graph.constraints.values():
        constraint["evaluation_mode"] = "local" if str(constraint.get("type") or "") != "opaque" else "source_proxy"
    for source_type, source_ids in sorted(unsupported_by_type.items()):
        issue = _issue(
            "warning",
            "rig_node",
            source_ids[0] if len(source_ids) == 1 else "",
            f"{len(source_ids)} {source_type} node(s) have no native TC evaluator.",
            "They are retained as editable opaque source proxies and can be baked or replaced.",
        )
        issue["count"] = len(source_ids)
        issue["sample_source_ids"] = source_ids[:8]
        issues.append(issue)


def promote_curve_parent_controls(graph: EditableRigGraph) -> int:
    """Mark transform owners of DCC control curves as native rig controls.

    Older conversion packages captured the curve shape correctly but left its
    transform typed as a generic DAG node. That made a complete converted rig
    look control-less and prevented control-specific editor behavior.
    """
    promoted: set[str] = set()
    for node_id, node in graph.nodes.items():
        node_type = str(node.get("node_type") or "")
        source_type = str(node.get("source_type") or "")
        if source_type != "nurbsCurve" and node_type not in {"control.curve", "tc.rig.control_shape"}:
            continue
        parent_id = str(node.get("dag_parent_id") or "")
        parent = graph.nodes.get(parent_id)
        if parent is not None:
            parent["contract_node_type"] = "dag.control"
            promoted.add(parent_id)
    for node_id, node in graph.nodes.items():
        name = str(node.get("name") or "").casefold()
        if name.endswith(("_ctrl", "_ctl", "_control")) and str(node.get("source_type") or "") == "transform":
            node["contract_node_type"] = "dag.control"
            promoted.add(node_id)
    return len(promoted)


def _convert_animation_curves(
    graph: EditableRigGraph,
    topology: dict[str, Any],
    provider: str,
    snapshot: dict[str, Any],
) -> None:
    curves: dict[str, dict[str, Any]] = {}
    connections = list(topology.get("connections") or [])
    for node in topology.get("nodes") or []:
        if str(node.get("node_type") or "") != "animation.curve":
            continue
        source_id = str(node.get("native_id") or "")
        keys = list((node.get("attributes") or {}).get("keys") or [])
        if not keys or str((node.get("attributes") or {}).get("input_domain") or "time") != "time":
            continue
        for connection in connections:
            if str(connection.get("source_node") or "") != source_id:
                continue
            target_native_id = str(connection.get("target_node") or "")
            target_id = f"{provider}::{target_native_id}"
            if target_id not in graph.nodes:
                continue
            attribute = str(connection.get("target_attribute") or "")
            curve_id = f"{target_id}.{attribute}"
            curves[curve_id] = {
                "node_id": target_id,
                "attribute": attribute,
                "source_curve": source_id,
                "pre_infinity": (node.get("attributes") or {}).get("pre_infinity"),
                "post_infinity": (node.get("attributes") or {}).get("post_infinity"),
                "weighted_tangents": bool((node.get("attributes") or {}).get("weighted_tangents", False)),
                "keys": [dict(key) for key in keys if isinstance(key, dict)],
            }
    if not curves:
        return
    take_id = "take_maya_base"
    graph.animation[take_id] = {
        "id": take_id,
        "type": "animation_take",
        "name": "Maya Base Animation",
        "start_frame": int(float(snapshot.get("frame_start", 1) or 1)),
        "end_frame": int(float(snapshot.get("frame_end", 120) or 120)),
        "frame_rate": float(snapshot.get("frame_rate", 24.0) or 24.0),
        "timecode_start": str(snapshot.get("timecode_start") or "00:00:00:00"),
        "active_layer": "BaseAnimation",
        "layers": {
            "BaseAnimation": {
                "name": "BaseAnimation",
                "weight": 1.0,
                "muted": False,
                "solo": False,
                "additive": False,
                "curves": curves,
            }
        },
        "source_provider": provider,
    }


def _conversion_counts(snapshot: dict[str, Any], graph: EditableRigGraph) -> dict[str, int]:
    objects = [item for item in snapshot.get("objects") or [] if isinstance(item, dict)]
    return {
        "objects": len(objects),
        "meshes": sum(1 for item in objects if _is_polygon_mesh_object(item)),
        "materials": sum(1 for item in objects if item.get("material") or item.get("materials")),
        "cameras": len(snapshot.get("cameras") or []) + sum(1 for item in objects if str(item.get("type") or "").lower() == "camera"),
        "rig_nodes": len(graph.nodes),
        "connections": len(graph.connections),
        "joints": len(graph.joints),
        "skins": len(graph.skins),
        "constraints": len(graph.constraints),
        "animation_takes": len(graph.animation),
    }


def _is_polygon_mesh_object(item: dict[str, Any]) -> bool:
    geometry = item.get("geometry") if isinstance(item.get("geometry"), dict) else {}
    return (
        str(item.get("type") or "").lower() in {"mesh", "skeletal_mesh"}
        or str(geometry.get("representation") or "").lower() == "mesh"
    )


def _conversion_build_chunks(snapshot: dict[str, Any], graph: EditableRigGraph) -> dict[str, Any]:
    """Describe retryable asset chunks and the compact semantic rig-builder handoff."""
    objects = [item for item in snapshot.get("objects") or [] if isinstance(item, dict)]
    skins_by_mesh = {
        str((skin.get("source_ref") or {}).get("mesh_native_id") or ""): skin_id
        for skin_id, skin in graph.skins.items()
    }
    assets = []
    references: dict[str, dict[str, Any]] = {}
    for obj in objects:
        native_id = str(obj.get("native_id") or "")
        source_id = str((obj.get("source_ref") or {}).get("native_id") or native_id)
        reference = dict(obj.get("reference") or {}) if isinstance(obj.get("reference"), dict) else {}
        reference_path = str(reference.get("source_path") or "")
        assets.append({
            "asset_id": native_id,
            "source_id": source_id,
            "reference_source": reference_path,
            "chunks": {
                "geometry": {"source_id": source_id, "tc_id": native_id, "representation": str((obj.get("geometry") or {}).get("representation") or "bounds")},
                "material": {"source_id": str((obj.get("material") or {}).get("source_material_id") or "")},
                "skinning": {"skin_id": skins_by_mesh.get(source_id, ""), "required": source_id in skins_by_mesh},
            },
        })
        if reference_path:
            entry = references.setdefault(reference_path, {
                "source_path": reference_path,
                "reference_node": str(reference.get("reference_node") or ""),
                "namespace": str(reference.get("namespace") or ""),
                "asset_ids": [],
                "conversion_order": "child_tcscene_before_parent_reference_replacement",
                "target": "separate_tcscene",
            })
            entry["asset_ids"].append(native_id)
    return {
        "policy": "one asset per independently retryable chunk set",
        "assets": assets,
        "skeleton_chunks": [
            {"skeleton_id": str((joint.get("source_ref") or {}).get("native_id") or joint_id), "joint_id": joint_id}
            for joint_id, joint in graph.joints.items()
            if not str(joint.get("parent_id") or "")
        ],
        "rig_build": {
            "builder": "tc_native_rig_create",
            "inputs": {
                "node_ids": list(graph.nodes),
                "connection_ids": list(graph.connections),
                "constraint_ids": list(graph.constraints),
                "skeleton_root_ids": [joint_id for joint_id, joint in graph.joints.items() if not str(joint.get("parent_id") or "")],
                "skin_ids": list(graph.skins),
            },
            "parameter_policy": "resolve node parameters from chunk IDs; do not serialize every rig parameter into one command",
        },
        "references": list(references.values()),
        "parent_replacement_policy": (
            "convert each referenced source scene to a separate tcscene, load-validate it, then replace the parent reference with a tcscene reference"
        ),
        "reference_overrides": "store parent-local edits as a stable-ID override layer; never mutate or duplicate the child tcscene",
    }


def _issue(severity: str, category: str, source_id: str, message: str, fallback: str) -> dict[str, Any]:
    return {
        "severity": str(severity),
        "category": str(category),
        "source_id": str(source_id),
        "message": str(message),
        "fallback": str(fallback),
    }


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, array.array)):
        return [_json_safe(item) for item in value]
    if isinstance(value, memoryview):
        return [_json_safe(item) for item in value.tolist()]
    if isinstance(value, bytes):
        return list(value)
    return value


