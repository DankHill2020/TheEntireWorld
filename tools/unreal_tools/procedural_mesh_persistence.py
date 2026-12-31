"""Persist native, already-generated ProceduralMeshComponent geometry in one Unreal level."""

import hashlib
import json
from pathlib import Path
import re


_MAP_PATH = re.compile(r"/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+")
_MAX_MAP_BYTES = 32 * 1024 * 1024
_MAX_GEOMETRY_ITEMS = 150_000


def _sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _disk_state(unreal, path, *, verify_bytes=False):
    root = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_content_dir())).resolve()
    file = (root / (path.removeprefix("/Game/") + ".umap")).resolve()
    if not file.is_relative_to(root) or not file.is_file():
        raise ValueError("Use an already saved map file under the current project's Content folder.")
    info = file.stat()
    if not 0 < info.st_size <= _MAX_MAP_BYTES:
        raise ValueError("Use a nonempty map of at most 32 MiB for this bounded persistence check.")
    state = {"size": info.st_size, "mtime_ns": info.st_mtime_ns}
    if verify_bytes:
        with file.open("rb") as stream:
            state["sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
    return state


def _section_signature(unreal, component):
    sections = []
    budget = 0
    count = component.get_num_sections()
    if not 1 <= count <= 64:
        raise ValueError("The component needs 1 to 64 authored sections.")
    for index in range(count):
        vertices, triangles, normals, uvs, tangents = unreal.ProceduralMeshLibrary.get_section_from_procedural_mesh(component, index)
        budget += len(vertices) + len(triangles)
        if budget > _MAX_GEOMETRY_ITEMS:
            raise ValueError("The procedural mesh exceeds the bounded geometry check.")
        if len(triangles) % 3 or any(not 0 <= i < len(vertices) for i in triangles):
            raise ValueError("A procedural section has invalid triangle indices.")
        material = component.get_material(index)
        sections.append({
            "index": index, "vertices": len(vertices), "triangles": len(triangles) // 3,
            "visible": bool(component.is_mesh_section_visible(index)),
            "material": material.get_path_name() if material else None,
            "geometry_hash": _sha({
                "positions": [[v.x, v.y, v.z] for v in vertices], "indices": list(triangles),
                "normals": [[v.x, v.y, v.z] for v in normals], "uv0": [[v.x, v.y] for v in uvs],
                "tangents": [t.export_text() for t in tangents],
            }),
        })
    if not any(row["triangles"] for row in sections):
        raise ValueError("The selected component has no generated triangles to save.")
    return sections


def _capture(level_path, actor_name, component_name):
    import unreal

    if not isinstance(level_path, str) or not _MAP_PATH.fullmatch(level_path):
        raise ValueError("Name the exact /Game level package without an object or filesystem suffix.")
    if not all(isinstance(v, str) and v and len(v) <= 128 for v in (actor_name, component_name)):
        raise ValueError("Give the exact actor label and native component name.")
    from unreal_tools.runtime import _level_editor

    level = _level_editor(unreal)
    editor = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    world = editor.get_editor_world()
    persistent = level.get_current_level()
    if (not world or not persistent or level.is_in_play_in_editor()
            or world.get_path_name().partition(".")[0] != level_path
            or persistent.get_path_name() != world.get_path_name() + ":PersistentLevel"):
        raise ValueError("Open the exact persistent level in the editor and stop Play before saving.")
    matching = [a for a in actors.get_all_level_actors() if a.get_actor_label() == actor_name]
    if len(matching) != 1:
        raise ValueError("The open level must have exactly one actor with that label.")
    actor = matching[0]
    # Blueprint construction-script components may be recreated when the map
    # loads. An instance component owned by a native base Actor has no such
    # script; never claim a Blueprint component will persist just from Save.
    if (actor.get_class().get_path_name() != "/Script/Engine.Actor" or actor.is_package_external()
            or actor.get_editor_property("is_editor_only_actor")
            or not actor.get_path_name().startswith(persistent.get_path_name() + ".")):
        raise ValueError("Use a native level Actor with an internal, persistent, runtime-visible instance component; Blueprint and external actors are not supported here.")
    component_type = getattr(unreal, "ProceduralMeshComponent", None)
    if component_type is None:
        raise ValueError("Enable Unreal's Procedural Mesh Component plugin to inspect the generated geometry.")
    candidates = [c for c in actor.get_components_by_class(component_type)
                  if c.get_name() == component_name and c.get_outer() == actor]
    if len(candidates) != 1:
        raise ValueError("The actor does not own a unique procedural component with that exact name.")
    component = candidates[0]
    package = world.get_outer()
    if package.get_path_name() != level_path:
        raise ValueError("The resolved package does not match the requested level.")
    mesh = {
        "level_path": level_path, "actor_name": actor_name, "component_name": component_name,
        "actor_guid": actor.get_editor_property("actor_guid").export_text(),
        "actor_path": actor.get_path_name(), "component_path": component.get_path_name(),
        "transform": actor.get_actor_transform().export_text(),
        "sections": _section_signature(unreal, component),
    }
    disk = _disk_state(unreal, level_path, verify_bytes=True)
    return unreal, package, mesh, disk


def preview_procedural_mesh_save(level_path, actor_name, component_name):
    """Read and bind the exact currently open level and generated section buffers without saving."""
    _, _, mesh, disk = _capture(level_path, actor_name, component_name)
    return {"ok": True, "read_only": True, "context_fingerprint": _sha([mesh, disk]),
            "mesh": mesh, "scope": "Saving writes all pending changes in this exact level package, not just this component."}


def save_procedural_mesh_level(level_path, actor_name, component_name, expected_context_fingerprint):
    """Save just the explicitly reviewed level package; never regenerate any geometry."""
    unreal, package, mesh, disk = _capture(level_path, actor_name, component_name)
    if expected_context_fingerprint != _sha([mesh, disk]):
        raise ValueError("The level file or procedural geometry changed after review. Replan before saving.")
    # An explicit whole-package save, not Save All, auto source regeneration,
    # or a level switch. The caller reviewed this specific on-disk change.
    if not unreal.EditorLoadingAndSavingUtils.save_packages([package], False):
        raise RuntimeError("Unreal could not save the reviewed level package.")
    saved = _disk_state(unreal, level_path, verify_bytes=True)
    return {"ok": True, "level_path": level_path, "audit": {"level_path": level_path, "actor_name": actor_name,
            "component_name": component_name, "geometry_hash": _sha(mesh), "saved_file": saved}}


def inspect_procedural_mesh_save(audit):
    """Read back the map file and current native section buffers separately; does not reopen the level or enter Play."""
    if not isinstance(audit, dict):
        raise ValueError("Use the exact output of the level save.")
    unreal, _, mesh, disk = _capture(audit.get("level_path"), audit.get("actor_name"), audit.get("component_name"))
    still_dirty = any(p.get_path_name() == mesh["level_path"]
                      for p in unreal.EditorLoadingAndSavingUtils.get_dirty_map_packages())
    ok = bool(not still_dirty and _sha(mesh) == audit.get("geometry_hash") and disk == audit.get("saved_file"))
    return {"ok": ok, "geometry_unchanged": _sha(mesh) == audit.get("geometry_hash"),
            "saved_level_present": disk == audit.get("saved_file"), "level_still_dirty": still_dirty,
            "section_count": len(mesh["sections"]), "runtime_verified": False}
