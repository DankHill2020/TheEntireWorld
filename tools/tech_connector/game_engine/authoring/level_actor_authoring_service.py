"""Headless level-actor editing over the same runtime-world schema used by Garden."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import copy
from tempfile import TemporaryDirectory
import uuid
from pathlib import Path
from typing import Any, Callable, Iterable

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.scene.federated_scene_service import load_federated_scene, save_federated_scene


LEVEL_ACTOR_EDIT_SCHEMA = "tech_connector.level_actor_edit.v1"

LEVEL_ACTOR_TYPES = {
    "empty", "cube", "point_light", "directional_light", "camera", "player_start", "trigger",
}


_placement = ContextVar("garden_actor_placement", default=None)


@contextmanager
def reserve_actor_ids(level_asset_id, content_hash, ids):
    """Reserve unique IDs for one measured level edit. Never carry a reservation into another edit."""
    token = _placement.set((level_asset_id, content_hash, iter(ids)))
    try:
        yield
    finally:
        _placement.reset(token)


def _has_actor_review():
    return _placement.get() is not None


def _new_id(kind, *, default=None):
    placement = _placement.get()
    if placement is None:
        return default or f"{kind}-{uuid.uuid4().hex}"
    value = next(placement[2], "")
    if not value.startswith(kind + "-"):
        raise ValueError("The actor edit requested an unplanned identity.")
    return value


class LevelActorAuthoringService:
    """Apply deterministic, reference-safe actor edits to a saved Level asset."""

    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database

    def actors(self, level_asset_id: str) -> tuple[dict[str, Any], ...]:
        _record, _document, _blobs, world = self._load(level_asset_id)
        return tuple(copy.deepcopy(item) for item in world.get("entities") or () if isinstance(item, dict))

    def set_render_mesh(self, level_asset_id: str, actor_name: str, mesh_asset_id: str) -> dict[str, Any]:
        """Bind an imported OBJ mesh to one named actor in a saved Level."""
        mesh = self.database.asset(str(mesh_asset_id))
        if mesh is None or mesh.asset_type != "tc.static_mesh" or mesh.source_path.suffix.casefold() != ".obj":
            raise ValueError("Runtime render mesh must be an imported tc.static_mesh OBJ asset.")
        record, document, blobs, world = self._load(level_asset_id, editing=True)
        matches = [row for row in world.get("entities") or () if isinstance(row, dict) and str(row.get("name") or "") == str(actor_name)]
        if len(matches) != 1:
            raise ValueError(f"Expected exactly one level actor named '{actor_name}', found {len(matches)}.")
        actor = matches[0]
        if bool(actor.get("editor_locked", False)):
            raise ValueError(f"Level actor '{actor_name}' is locked.")
        actor.setdefault("render", {})["mesh"] = str(mesh.source_path)
        document.metadata["runtime_world"] = world
        self._save(record, document, blobs, mesh=mesh, mesh_slot=f"actor_mesh:{actor_name}")
        return {
            "schema": LEVEL_ACTOR_EDIT_SCHEMA, "operation": "set_render_mesh",
            "level_asset_id": record.asset_id, "actor_name": str(actor_name),
            "mesh_asset_id": mesh.asset_id, "mesh_source": str(mesh.source_path),
        }

    def transform(
        self, level_asset_id: str, actor_ids: Iterable[str], *,
        translation: Iterable[float] = (0.0, 0.0, 0.0),
        rotation: Iterable[float] = (0.0, 0.0, 0.0),
        scale_multiplier: Iterable[float] = (1.0, 1.0, 1.0),
        translation_snap: float = 0.0,
        rotation_snap: float = 0.0,
        scale_snap: float = 0.0,
        snap_mode: str = "increment",
    ) -> dict[str, Any]:
        move, rotate, scale = _vector(translation, 0.0), _vector(rotation, 0.0), _vector(scale_multiplier, 1.0)
        move_step = max(0.0, float(translation_snap))
        rotate_step = max(0.0, float(rotation_snap))
        scale_step = max(0.0, float(scale_snap))
        mode = str(snap_mode or "increment").strip().casefold()
        if mode not in {"increment", "grid"}:
            raise ValueError("snap_mode must be 'increment' or 'grid'.")
        if move_step and mode == "increment":
            move = [_snap(value, move_step) for value in move]
        def mutate(world: dict[str, Any], selected: list[dict[str, Any]]) -> None:
            for entity in selected:
                transform = entity.setdefault("transform", {})
                position = _vector(transform.get("position"), 0.0); angles = _vector(transform.get("rotation"), 0.0); size = _vector(transform.get("scale"), 1.0)
                transform["position"] = [position[i] + move[i] for i in range(3)]
                transform["rotation"] = [angles[i] + rotate[i] for i in range(3)]
                transform["scale"] = [size[i] * scale[i] for i in range(3)]
                if move_step and mode == "grid":
                    transform["position"] = [_snap(value, move_step) for value in transform["position"]]
                if rotate_step:
                    transform["rotation"] = [_snap(value, rotate_step) for value in transform["rotation"]]
                if scale_step:
                    transform["scale"] = [max(0.001, _snap(value, scale_step)) for value in transform["scale"]]
        result = self._edit(level_asset_id, actor_ids, "transform", mutate, skip_locked=True)
        result["snapping"] = {
            "translation": move_step, "rotation": rotate_step, "scale": scale_step,
            "mode": mode,
        }
        return result

    def create_actor(
        self, level_asset_id: str, actor_type: str = "empty", *, name: str = "",
        location: Iterable[float] = (0.0, 0.0, 0.0),
        rotation: Iterable[float] = (0.0, 0.0, 0.0),
        scale: Iterable[float] = (1.0, 1.0, 1.0),
        placement_snap: float = 0.0,
        select_created: bool = True,
    ) -> dict[str, Any]:
        """Place a built-in actor using the same schema and defaults as the viewport UI."""

        kind = str(actor_type or "empty").strip().casefold().replace(" ", "_")
        if kind not in LEVEL_ACTOR_TYPES:
            raise ValueError("Unsupported actor_type: " + kind)
        actor_id = _new_id("actor")
        component_id = _new_id("component")
        position = _vector(location, 0.0)
        step = max(0.0, float(placement_snap))
        if step:
            position = [_snap(value, step) for value in position]
        angles = _vector(rotation, 0.0)
        size = [max(0.001, value) for value in _vector(scale, 1.0)]
        labels = {
            "empty": "EmptyActor", "cube":"Cube", "point_light": "PointLight",
            "directional_light": "DirectionalLight", "camera": "CameraActor",
            "player_start": "PlayerStart", "trigger": "TriggerVolume",
        }

        def mutate(world: dict[str, Any], _rows: list[dict[str, Any]]) -> None:
            entities = world.setdefault("entities", [])
            existing = {str(row.get("name") or "") for row in entities if isinstance(row, dict)}
            base_name = str(name or labels[kind])
            unique_name = base_name
            suffix = 2
            while unique_name in existing:
                unique_name = f"{base_name}_{suffix}"
                suffix += 1
            actor: dict[str, Any] = {
                "entity_id": actor_id, "name": unique_name,
                "transform": {"position": position, "rotation": angles, "scale": size},
                "asset_instance": {"asset_id": "", "type_id": f"tc.{kind}", "source": f"builtin:{kind}"},
                "participation": {"editor": True, "play": True, "build": True, "reason": "engine_actor"},
                "components": [{"component_id": component_id, "type": "transform", "enabled": True}],
            }
            if kind=='cube':
                actor['render']={'mesh':'builtin:cube','base_color':[.5,.5,.5],'roughness':.65}
                actor['collider']={'shape':'box','half_extents':[.5,.5,.5],'layer':2}
                actor['components'].extend([
                    {'component_id':_new_id("component"),'type':'mesh_renderer','enabled':True},
                    {'component_id':_new_id("component"),'type':'collider','enabled':True}])
            elif kind in {"point_light", "directional_light"}:
                actor["light"] = {
                    "type": kind.removesuffix("_light"), "color": [1.0, 1.0, 1.0],
                    "intensity": 1000.0 if kind == "point_light" else 10.0, "cast_shadows": True,
                }
                actor["components"].append({"component_id": _new_id("component"), "type": "light", "enabled": True})
            elif kind == "camera":
                actor["camera"] = {"fov_degrees": 60.0, "near_clip": 10.0, "far_clip": 100000.0}
                actor["components"].append({"component_id": _new_id("component"), "type": "camera", "enabled": True})
            elif kind == "player_start":
                actor["spawn_point"] = {"player_index": 0, "enabled": True}
                actor["components"].append({"component_id": _new_id("component"), "type": "player_start", "enabled": True})
            elif kind == "trigger":
                actor["collision"] = {"shape": "box", "is_trigger": True, "size": [100.0, 100.0, 100.0]}
                actor["components"].append({"component_id": _new_id("component"), "type": "trigger", "enabled": True})
            entities.append(actor)
            if select_created:
                world["editor_selected_actor_ids"] = [actor_id]

        result = self._edit(level_asset_id, (), "create_actor", mutate)
        created = next(row for row in self.actors(level_asset_id) if str(row.get("entity_id") or "") == actor_id)
        result.update({
            "actor_ids": (actor_id,), "changed_count": 1, "actor": created,
            "placement_snap": step, "selected": bool(select_created),
        })
        return result

    def set_visibility(self, level_asset_id: str, actor_ids: Iterable[str], visible: bool) -> dict[str, Any]:
        return self._edit(level_asset_id, actor_ids, "visibility", lambda _world, rows: [row.__setitem__("visible", bool(visible)) for row in rows])

    def isolate(self, level_asset_id: str, actor_ids: Iterable[str]) -> dict[str, Any]:
        wanted = {str(value) for value in actor_ids}
        def mutate(world: dict[str, Any], _selected: list[dict[str, Any]]) -> None:
            world["editor_isolation_visibility"] = {str(row.get("entity_id") or ""): bool(row.get("visible", True)) for row in world.get("entities") or () if isinstance(row, dict)}
            for row in world.get("entities") or ():
                if isinstance(row, dict): row["visible"] = str(row.get("entity_id") or "") in wanted
        return self._edit(level_asset_id, wanted, "isolate", mutate)

    def show_all(self, level_asset_id: str) -> dict[str, Any]:
        def mutate(world: dict[str, Any], rows: list[dict[str, Any]]) -> None:
            for row in rows: row["visible"] = True
            world.pop("editor_isolation_visibility", None)
        return self._edit(level_asset_id, (str(row.get("entity_id") or "") for row in self.actors(level_asset_id)), "show_all", mutate)

    def set_locked(self, level_asset_id: str, actor_ids: Iterable[str], locked: bool) -> dict[str, Any]:
        return self._edit(level_asset_id, actor_ids, "lock", lambda _world, rows: [row.__setitem__("editor_locked", bool(locked)) for row in rows])

    def duplicate(self, level_asset_id: str, actor_ids: Iterable[str]) -> dict[str, Any]:
        """Duplicate unlocked actors while giving actors and components fresh identities."""

        created_ids: list[str] = []

        def mutate(world: dict[str, Any], rows: list[dict[str, Any]]) -> None:
            duplicates: list[dict[str, Any]] = []
            for row in rows:
                duplicate = copy.deepcopy(row)
                duplicate_id = _new_id("actor")
                duplicate["entity_id"] = duplicate_id
                duplicate["name"] = f"{str(row.get('name') or 'Actor')} Copy"
                duplicate["editor_locked"] = False
                for component in duplicate.get("components") or ():
                    if isinstance(component, dict):
                        component["component_id"] = _new_id("component")
                transform = duplicate.setdefault("transform", {})
                position = _vector(transform.get("position"), 0.0)
                transform["position"] = [position[0] + 0.5, position[1], position[2] + 0.5]
                duplicates.append(duplicate)
                created_ids.append(duplicate_id)
            world.setdefault("entities", []).extend(duplicates)

        receipt = self._edit(level_asset_id, actor_ids, "duplicate", mutate, skip_locked=True)
        receipt["source_actor_ids"] = receipt["actor_ids"]
        receipt["actor_ids"] = tuple(created_ids)
        receipt["changed_count"] = len(created_ids)
        return receipt

    def delete(self, level_asset_id: str, actor_ids: Iterable[str]) -> dict[str, Any]:
        """Delete unlocked actors and detach surviving children from deleted parents."""

        deleted_ids: list[str] = []

        def mutate(world: dict[str, Any], rows: list[dict[str, Any]]) -> None:
            deleted_ids.extend(str(row.get("entity_id") or "") for row in rows)
            deleted = set(deleted_ids)
            survivors = [
                row for row in world.get("entities") or ()
                if not isinstance(row, dict) or str(row.get("entity_id") or "") not in deleted
            ]
            for row in survivors:
                if isinstance(row, dict) and str(row.get("parent_entity_id") or "") in deleted:
                    row["parent_entity_id"] = ""
            world["entities"] = survivors
            if "editor_selected_actor_ids" in world:
                world["editor_selected_actor_ids"] = [
                    key for key in world["editor_selected_actor_ids"] if key not in deleted]
            for key in deleted:
                world.get("editor_isolation_visibility", {}).pop(key, None)

        receipt = self._edit(level_asset_id, actor_ids, "delete", mutate, skip_locked=True)
        receipt["actor_ids"] = tuple(deleted_ids)
        receipt["changed_count"] = len(deleted_ids)
        return receipt

    def move_to_folder(self, level_asset_id: str, actor_ids: Iterable[str], folder: str) -> dict[str, Any]:
        value = str(folder or "").replace("\\", "/").strip(" /")
        def mutate(world: dict[str, Any], rows: list[dict[str, Any]]) -> None:
            if value:
                folders = world.setdefault("editor_folders", [])
                if value not in folders: folders.append(value); folders.sort()
            for row in rows: row["editor_folder"] = value
        return self._edit(level_asset_id, actor_ids, "folder", mutate, skip_locked=True)

    def parent(self, level_asset_id: str, actor_ids: Iterable[str], parent_actor_id: str = "") -> dict[str, Any]:
        selected_ids = {str(value) for value in actor_ids}; parent_id = str(parent_actor_id or "")
        def mutate(world: dict[str, Any], rows: list[dict[str, Any]]) -> None:
            by_id = {str(row.get("entity_id") or ""): row for row in world.get("entities") or () if isinstance(row, dict)}
            if parent_id and parent_id not in by_id: raise KeyError(f"Unknown parent actor: {parent_id}")
            ancestor = parent_id
            while ancestor:
                if ancestor in selected_ids: raise ValueError("Parenting would create an actor hierarchy cycle.")
                ancestor = str(by_id.get(ancestor, {}).get("parent_entity_id") or "")
            for row in rows: row["parent_entity_id"] = parent_id
        return self._edit(level_asset_id, selected_ids, "parent", mutate, skip_locked=True)

    def reorder_component(self, level_asset_id: str, actor_id: str, component_id: str, new_index: int) -> dict[str, Any]:
        def mutate(_world: dict[str, Any], rows: list[dict[str, Any]]) -> None:
            if not rows: return
            components = list(rows[0].get("components") or ()); index = next((i for i, item in enumerate(components) if str(item.get("component_id") or "") == str(component_id)), -1)
            if index < 0: raise KeyError(f"Unknown component: {component_id}")
            if str(components[index].get("type") or "") == "transform": raise ValueError("The Transform component must remain first.")
            component = components.pop(index); components.insert(max(1, min(len(components), int(new_index))), component); rows[0]["components"] = components
        return self._edit(level_asset_id, (actor_id,), "reorder_component", mutate, skip_locked=True)

    def selected_actors(self, level_asset_id: str) -> tuple[dict[str, Any], ...]:
        """Read the persisted native editor actor selection for one level."""
        _record, _document, _blobs, world = self._load(level_asset_id)
        selected = {str(value) for value in world.get("editor_selected_actor_ids") or ()}
        return tuple(copy.deepcopy(row) for row in world.get("entities") or ()
                     if isinstance(row, dict) and str(row.get("entity_id") or "") in selected)

    def set_selected_actors(self, level_asset_id: str, actor_ids: Iterable[str]) -> dict[str, Any]:
        """Persist an exact actor selection after validating every target identity."""
        wanted = tuple(dict.fromkeys(str(value) for value in actor_ids if str(value)))
        def mutate(world: dict[str, Any], _rows: list[dict[str, Any]]) -> None:
            world["editor_selected_actor_ids"] = list(wanted)
        return self._edit(level_asset_id, wanted, "set_selection", mutate)

    def set_ground_response(
        self, level_asset_id: str, actor_ids: Iterable[str], response: dict[str, Any] | str,
    ) -> dict[str, Any]:
        from ..runtime.ground_response import assign_ground_response, ground_actors

        record, document, blobs, world = self._load(level_asset_id, editing=True)
        rows = ground_actors(world["entities"], actor_ids)
        assign_ground_response(rows, response)
        document.metadata["runtime_world"] = world
        self._save(record, document, blobs)
        return {
            "schema": LEVEL_ACTOR_EDIT_SCHEMA, "operation": "set_ground_response",
            "level_asset_id": record.asset_id, "changed_count": len(rows),
            "actor_ids": tuple(row.get("entity_id") or row["name"] for row in rows),
        }

    def set_collision_profile(
        self, level_asset_id: str, actor_ids: Iterable[str], profile_name: str, *, component_name: str = "",
    ) -> dict[str, Any]:
        """Assign a collision profile to matching actor components with readback."""
        changed_components: list[str] = []
        def mutate(_world: dict[str, Any], rows: list[dict[str, Any]]) -> None:
            for actor in rows:
                components = [row for row in actor.get("components") or () if isinstance(row, dict)]
                matches = [row for row in components if not component_name or str(row.get("name") or row.get("component_id") or "") == str(component_name)]
                if component_name and not matches:
                    raise KeyError(f"Actor '{actor.get('name')}' has no component '{component_name}'.")
                if not component_name:
                    matches = [row for row in matches if str(row.get("type") or "") != "transform"] or matches
                for component in matches:
                    component["collision_profile"] = str(profile_name)
                    changed_components.append(str(component.get("component_id") or component.get("name") or ""))
        result = self._edit(level_asset_id, actor_ids, "collision_profile", mutate, skip_locked=True)
        result.update({"profile_name": str(profile_name), "component_ids": tuple(changed_components)})
        return result

    def add_effect_actor(
        self, level_asset_id: str, effect_asset_id: str, *, location: Iterable[float] = (0.0, 0.0, 0.0),
        name: str = "Effect",
    ) -> dict[str, Any]:
        """Instantiate a native Effect System as a level actor."""
        effect = self.database.asset(str(effect_asset_id))
        if effect is None or effect.asset_type != "tc.effect_system":
            raise ValueError(f"Expected a native Effect System asset: {effect_asset_id}")
        actor_id = f"actor-{uuid.uuid4().hex}"
        component_id = f"component-{uuid.uuid4().hex}"
        position = _vector(location, 0.0)
        def mutate(world: dict[str, Any], _rows: list[dict[str, Any]]) -> None:
            world.setdefault("entities", []).append({
                "entity_id": actor_id, "name": str(name),
                "transform": {"position": position, "rotation": [0.0, 0.0, 0.0], "scale": [1.0, 1.0, 1.0]},
                "components": [
                    {"component_id": f"component-{uuid.uuid4().hex}", "name": "Transform", "type": "transform"},
                    {"component_id": component_id, "name": "Effect", "type": "effect", "effect_asset_id": effect.asset_id, "parameters": {}},
                ],
            })
        result = self._edit(level_asset_id, (), "add_effect_actor", mutate)
        result.update({"actor_ids": (actor_id,), "changed_count": 1, "effect_asset_id": effect.asset_id, "component_id": component_id})
        return result

    def attach_effect(
        self, level_asset_id: str, actor_ids: Iterable[str], effect_asset_id: str, *,
        component_name: str = "Effect", socket_name: str = "", parameters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Attach an editable Effect System component to existing level actors."""
        effect = self.database.asset(str(effect_asset_id))
        if effect is None or effect.asset_type != "tc.effect_system":
            raise ValueError(f"Expected a native Effect System asset: {effect_asset_id}")
        created: list[str] = []
        def mutate(_world: dict[str, Any], rows: list[dict[str, Any]]) -> None:
            if parameters and "formation" in parameters:
                from ..runtime.player_effect_records import formation_fields
                formation_fields(parameters, _world.get("entities", ()))
            for actor in rows:
                component_id = f"component-{uuid.uuid4().hex}"; created.append(component_id)
                actor.setdefault("components", []).append({
                    "component_id": component_id, "name": str(component_name), "type": "effect",
                    "effect_asset_id": effect.asset_id, "socket_name": str(socket_name),
                    "parameters": copy.deepcopy(dict(parameters or {})),
                })
        result = self._edit(level_asset_id, actor_ids, "attach_effect", mutate, skip_locked=True)
        result.update({"effect_asset_id": effect.asset_id, "component_ids": tuple(created)})
        return result

    def add_navigation_bounds(
        self, level_asset_id: str, *, location: Iterable[float] = (0.0, 0.0, 0.0),
        extent: Iterable[float] = (1000.0, 1000.0, 500.0), name: str = "Navigation Bounds",
    ) -> dict[str, Any]:
        """Place an editable native navigation-bounds volume in a saved Level."""
        actor_id = f"actor-{uuid.uuid4().hex}"; component_id = f"component-{uuid.uuid4().hex}"
        position = _vector(location, 0.0); size = _vector(extent, 1.0)
        if any(value <= 0.0 for value in size): raise ValueError("Navigation bounds extents must be positive.")
        def mutate(world: dict[str, Any], _rows: list[dict[str, Any]]) -> None:
            world.setdefault("entities", []).append({
                "entity_id": actor_id, "name": str(name),
                "transform": {"position": position, "rotation": [0.0, 0.0, 0.0], "scale": [1.0, 1.0, 1.0]},
                "components": [
                    {"component_id": f"component-{uuid.uuid4().hex}", "name": "Transform", "type": "transform"},
                    {"component_id": component_id, "name": "Navigation Bounds", "type": "navigation_bounds", "extent": size},
                ],
            })
            world.setdefault("navigation_bounds", []).append({"actor_id": actor_id, "location": position, "extent": size})
        result = self._edit(level_asset_id, (), "add_navigation_bounds", mutate)
        result.update({"actor_ids": (actor_id,), "component_id": component_id, "location": position, "extent": size, "changed_count": 1})
        return result

    def save_camera_bookmark(self, level_asset_id: str, slot: int, camera: dict[str, Any]) -> dict[str, Any]:
        index = max(1, min(9, int(slot)))
        required = {"eye", "target", "up"}
        if not required.issubset(camera): raise ValueError("Camera bookmark requires eye, target, and up vectors.")
        def mutate(world: dict[str, Any], _rows: list[dict[str, Any]]) -> None:
            world.setdefault("editor_camera_bookmarks", {})[str(index)] = copy.deepcopy(camera)
        return self._edit(level_asset_id, (), "camera_bookmark", mutate)

    def _edit(
        self, level_asset_id: str, actor_ids: Iterable[str], operation: str,
        mutation: Callable[[dict[str, Any], list[dict[str, Any]]], None], *, skip_locked: bool = False,
    ) -> dict[str, Any]:
        record, document, blobs, world = self._load(level_asset_id, editing=True)
        wanted = {str(value) for value in actor_ids if str(value)}
        selected = [row for row in world.get("entities") or () if isinstance(row, dict) and str(row.get("entity_id") or "") in wanted]
        missing = sorted(wanted - {str(row.get("entity_id") or "") for row in selected})
        if missing: raise KeyError("Unknown level actor IDs: " + ", ".join(missing))
        if skip_locked: selected = [row for row in selected if not bool(row.get("editor_locked", False))]
        mutation(world, selected)
        document.metadata["runtime_world"] = world
        self._save(record, document, blobs)
        return {"schema": LEVEL_ACTOR_EDIT_SCHEMA, "operation": operation, "level_asset_id": record.asset_id, "actor_ids": tuple(str(row.get("entity_id") or "") for row in selected), "changed_count": len(selected)}

    def _save(self, record, document, blobs, *, mesh=None, mesh_slot="", anchors=()):
        """Compress off-lock, then compare the file and catalog before replacing either."""
        from tech_connector.game_engine.assets.asset_metadata_service import read_asset_metadata
        from tech_connector.services.project_edit.publication import publish_reviewed_archive

        # The asset database has a single edge per level/resource pair. Per-actor
        # ownership stays in the scene, even when actors are duplicated or removed.
        surfaces = {
            source["asset_id"]
            for row in document.metadata["runtime_world"]["entities"]
            if isinstance(source := row.get("surface_source"), dict)
            and isinstance(source.get("asset_id"), str) and source["asset_id"]
        }
        path = record.source_path
        with TemporaryDirectory(dir=path.parent, prefix=".tc-level-") as folder:
            staged = save_federated_scene(Path(folder) / path.name, document, blobs=blobs)
            with self.database.recovery_batch() as batch:
                if batch.asset(record.asset_id) != record:
                    raise ValueError("The level registration changed during the edit.")
                sidecar = read_asset_metadata(path)
                if record.metadata.get("metadata_sidecar") and (
                    not sidecar or sidecar["asset_id"] != record.asset_id or sidecar["type_id"] != record.asset_type
                ):
                    raise ValueError("The level metadata changed during the edit.")
                edges = [(key, slot) for key, slot in batch.dependency_edges(record.asset_id)
                         if not slot.startswith("surface:")]
                if anchors:
                    from ..assets.asset_database_service import _file_hash
                    for item in anchors:
                        if batch.asset(item.asset_id) != item or _file_hash(item.source_path) != item.content_hash:
                            raise ValueError(f"{item.source_path.name} changed during the level edit.")
                if mesh is not None:
                    if batch.asset(mesh.asset_id) != mesh:
                        raise ValueError("The render mesh changed during the edit.")
                    edges = [edge for edge in edges if edge[1] != mesh_slot]
                    edges.append((mesh.asset_id, mesh_slot))
                linked = {asset for asset, _ in edges}
                edges.extend((key, "surface:material") for key in sorted(surfaces - linked))
                publish_reviewed_archive(path, staged, record.content_hash)
                batch.register_asset(path, record.asset_type, asset_id=record.asset_id,
                                     metadata=record.metadata, dependencies=edges)

    def _load(self, level_asset_id: str, *, editing: bool = False):
        record = self.database.asset(str(level_asset_id))
        if record is None or record.asset_type != "tc.level": raise KeyError(f"Expected tc.level asset: {level_asset_id}")
        placement = _placement.get()
        if editing and placement is not None and placement[:2] != (record.asset_id, record.content_hash):
            raise ValueError("The level changed after the actor edit was reviewed.")
        document, blobs = load_federated_scene(record.source_path, expected_sha256=record.content_hash if editing else None)
        world = dict(document.metadata.get("runtime_world") or {}); world.setdefault("entities", [])
        return record, document, blobs, world


def _vector(values: Iterable[float] | None, default: float) -> list[float]:
    result = [float(value) for value in (values or ())]
    result += [float(default)] * (3 - len(result))
    return result[:3]


def _snap(value: float, step: float) -> float:
    """Round predictably to an editor increment while avoiding binary float noise."""

    if step <= 0.0:
        return float(value)
    snapped = round(float(value) / float(step)) * float(step)
    return round(snapped, 10)


__all__ = ["LEVEL_ACTOR_EDIT_SCHEMA", "LEVEL_ACTOR_TYPES", "LevelActorAuthoringService"]
