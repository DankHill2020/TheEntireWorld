"""Create a complete validation level without publishing an empty or partially populated scene."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from io import BytesIO
import json
import os
from pathlib import Path
from uuid import UUID, uuid5
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile, ZipInfo

from tech_connector.services.state_inspection import _file_identity, _project_target
from ..authoring.level_actor_authoring_service import (
    LEVEL_ACTOR_EDIT_SCHEMA, LevelActorAuthoringService, reserve_actor_ids,
)
from ..scene.federated_scene_service import FederatedSceneDocument, load_federated_scene
from .asset_batch_readback import Review, _bytes, _hash, _publication_keys, active_review, publish
from .asset_operations_service import _safe_asset_name
from .asset_type_registry import builtin_asset_type_registry
from .level_readback import _new_actor


METHOD = "create_validation_world"
_LEVEL = "tc.level"
_ACTOR_FIELDS = {"actor_type", "type", "name", "location", "rotation", "scale", "select_created"}
_MAX_MANIFEST = 32 * 1024 * 1024


def _rows(value, label):
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"Expected a list of {label}.")
    return value


def _actor(row):
    if not isinstance(row, Mapping) or set(row) - _ACTOR_FIELDS:
        raise ValueError("A validation actor must use supported built-in placement fields.")
    kinds = set()
    for field in ("actor_type", "type"):
        if field in row:
            if not isinstance(row[field], str) or not row[field].strip():
                raise ValueError("Specify a non-empty built-in actor type.")
            kinds.add(row[field].strip().casefold().replace(" ", "_"))
    if len(kinds) > 1:
        raise ValueError("The actor type aliases disagree.")
    if not isinstance(row.get("name", ""), str) or type(row.get("select_created", False)) is not bool:
        raise ValueError("An actor needs a string name and a boolean selection flag.")
    values = {key: row[key] for key in ("name", "location", "rotation", "scale") if key in row}
    return dict(values, actor_type=next(iter(kinds), "empty"), select_created=row.get("select_created", False))


def _check_instruction_fields(value):
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("Instruction fields must have string names.")
            _check_instruction_fields(item)
    elif isinstance(value, (tuple, list)):
        for item in value:
            _check_instruction_fields(item)


def _request(root, params):
    if set(params) - {"name", "folder", "spawn_actors", "test_steps"}:
        raise ValueError("Unsupported validation world arguments.")
    name = params.get("name", "Disposable_TestMap")
    folder = params.get("folder", "Assets/Developers/AI_Validation")
    if not isinstance(name, str) or not isinstance(folder, (str, Path)) or not str(folder).strip():
        raise ValueError("A validation world requires a name and project content folder.")
    name = _safe_asset_name(name)
    suffix = builtin_asset_type_registry().require(_LEVEL).extensions[0]
    path = _project_target(root, str(root / folder / (name + suffix)))
    reserved = os.path.isreserved(path) if hasattr(os.path, "isreserved") else path.is_reserved()
    if reserved or any(path.is_relative_to(root / private) for private in (".git", ".tech_connector")):
        raise ValueError("Choose a project content path for the validation level.")
    actors = [_actor(row) for row in _rows(params.get("spawn_actors", ()), "actor specifications")]
    instructions = []
    for step in _rows(params.get("test_steps", ()), "test instructions"):
        if isinstance(step, str):
            instructions.append({"instruction": step})
        elif isinstance(step, Mapping):
            instructions.append(deepcopy(dict(step)))
        else:
            raise ValueError("A test instruction must be text or an object.")
    try:
        _bytes(instructions)
    except (ValueError, TypeError) as exc:
        raise ValueError("Validation instructions must be finite JSON data.") from exc
    _check_instruction_fields(instructions)
    return name, path, actors, instructions


def _scene(marker, name, world):
    # Match an ordinary empty level when the request does not include actors.
    return FederatedSceneDocument(name=name, scene_id=str(uuid5(UUID(marker), "scene")),
                                  metadata={"runtime_world": world} if world["entities"] else {})


def _archive(scene):
    # ZIP's default wall-clock timestamp would make the same approved scene
    # compare differently after a restart. There are no external blobs here.
    manifest = json.dumps(scene.to_dict(), indent=2, sort_keys=True, allow_nan=False).encode("utf-8")
    if len(manifest) > _MAX_MANIFEST:
        raise ValueError("The validation world exceeds the scene reader's manifest limit.")
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        info = ZipInfo("manifest.json", (1980, 1, 1, 0, 0, 0))
        info.create_system = 3
        archive.writestr(info, manifest, compress_type=ZIP_DEFLATED, compresslevel=3)
    return buffer.getvalue()


def _check_archive(data, expected):
    """Inspect the proposal before publishing it, even if the serializer has lost data."""
    from tech_connector.services.state_inspection import _unique_fields

    try:
        with ZipFile(BytesIO(data)) as archive:
            if archive.namelist() != ["manifest.json"] or archive.getinfo("manifest.json").file_size > _MAX_MANIFEST:
                raise ValueError("Expected exactly one bounded level manifest.")
            manifest = json.loads(archive.read("manifest.json"), object_pairs_hook=_unique_fields)
    except BadZipFile as exc:
        raise ValueError("The proposed validation level is not a readable scene.") from exc
    if _bytes(manifest) != _bytes(expected):
        raise ValueError("The proposed scene differs from the validation world request.")


def _receipt(key, path, actors, results, steps):
    return {"schema": "tech_connector.validation_world.v1", "status": "created",
            "level_asset_id": key, "path": str(path), "actors": actors,
            "creation_results": results, "test_steps": steps}


class WorldReview(Review):
    """Derive the requested built-in actors independently of the authoring service."""

    def __init__(self, root, method, params, publication=None, database=None):
        if method != METHOD:
            raise ValueError("Unknown validation world operation.")
        self._initialize(root, method, params, publication, database)
        name, self.path, specs, steps = _request(self.root, self.params)
        key = _publication_keys(self.publication, [self.path])[self.path]
        self.identities = []
        world = {"entities": []}
        results = []

        def allocate(kind):
            identity = uuid5(UUID(self.publication), f"{kind}/{len(self.identities)}")
            self.identities.append(f"{kind}-{identity.hex}")
            return self.identities[-1]

        for spec in specs:
            # Single-actor reviews require a vacant explicit name. The world
            # API also supports repeated names and numbers those in input order.
            if spec.get("name"):
                used = {row["name"] for row in world["entities"]}
                base, number = spec["name"], 2
                while spec["name"] in used:
                    spec["name"] = f"{base}_{number}"
                    number += 1
            _new_actor(world, spec, allocate)
            actor = world["entities"][-1]
            results.append({"schema": LEVEL_ACTOR_EDIT_SCHEMA, "operation": "create_actor",
                            "level_asset_id": key, "actor_ids": (actor["entity_id"],), "changed_count": 1,
                            "actor": actor, "placement_snap": 0.0, "selected": spec["select_created"]})
        # The reader constructs the expected empty scene independently of the
        # draft writer. Only the requested runtime actors may populate metadata.
        scene = FederatedSceneDocument(name=name, scene_id=str(uuid5(UUID(self.publication), "scene")))
        if world["entities"]:
            scene.metadata["runtime_world"] = world
        self.manifest = deepcopy(scene.to_dict())
        data = _archive(scene)
        _check_archive(data, self.manifest)
        self.documents[self.path] = {"type_id": _LEVEL, "source_bytes": data}, {}, []
        self.conversion = _receipt(key, self.path, world["entities"], results, steps)
        self._approved = _hash(_bytes([self.expected(), self.conversion]))

    def vacant(self):
        # Bind instructions to the approval without storing them as level data
        # or treating the world creation receipt as evidence of a test run.
        return {**super().vacant(), "instruction_digest": _hash(_bytes(self.conversion["test_steps"]))}

    def read(self):
        observed = super().read()
        if observed["outputs"][str(self.path)] is not None:
            digest = _hash(self.documents[self.path][0]["source_bytes"])
            scene, blobs = load_federated_scene(self.path, expected_sha256=digest)
            if (blobs or _bytes(scene.to_dict()) != _bytes(self.manifest)
                    or list(_file_identity(self.path) or ()) != observed["file_revisions"][str(self.path)]):
                raise ValueError("The saved level does not match the requested validation world.")
        return observed


class _WorldDraft(LevelActorAuthoringService):
    """Apply ordinary built-in placement mutations to the unpublished world."""

    def __init__(self, api, key):
        super().__init__(api.project_root, api.database)
        self.key = key
        self.world = {"entities": []}

    def _edit(self, level_asset_id, actor_ids, operation, mutation, *, skip_locked=False):
        if level_asset_id != self.key or operation != "create_actor" or actor_ids or skip_locked:
            raise ValueError("A world draft only supports actor placement.")
        mutation(self.world, [])
        return {"schema": LEVEL_ACTOR_EDIT_SCHEMA, "operation": operation, "level_asset_id": self.key}

    def actors(self, level_asset_id):
        if level_asset_id != self.key:
            raise ValueError("Wrong validation world.")
        return tuple(self.world["entities"])


def create_world(api, name, folder, spawn_actors, test_steps):
    params = {"name": name, "folder": folder, "spawn_actors": spawn_actors, "test_steps": test_steps}
    review = active_review(METHOD, api.project_root)
    if review is None:
        review = WorldReview(api.project_root, METHOD, params, database=api.database.database_path)
    name, path, specs, steps = _request(api.project_root, params)
    key = _publication_keys(review.publication, [path])[path]
    draft = _WorldDraft(api, key)
    with reserve_actor_ids(key, review.publication, review.identities):
        created = [draft.create_actor(key, **spec) for spec in specs]
    result = _receipt(key, path, deepcopy(list(draft.actors(key))), created, steps)
    if not review.matches_result(result):
        raise ValueError("The authored actors or instructions differ from the approved world.")
    data = _archive(_scene(review.publication, name, draft.world))
    _check_archive(data, review.manifest)
    with review.guard():
        publish(api.database, {path: ({"type_id": _LEVEL, "source_bytes": data}, {}, [])})

    def undo():
        review.confirm()
        return api.assets.delete_asset(key, _record_undo=False)

    # Keep the direct editor's single undo entry, with the same ownership
    # comparison as publication before moving any level or sidecar to trash.
    with api.assets.undo_group("Create Validation World"):
        api.assets._remember_undo("Create " + name, undo)
    return result
