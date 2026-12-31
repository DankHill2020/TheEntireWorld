"""Publish a character mesh profile and a new generation of derived files together."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
from uuid import uuid4

from tech_connector.services.execution_journal import fingerprint
from tech_connector.services.state_inspection import _project_target

from .asset_database_service import AssetDatabase
from .asset_metadata_service import asset_metadata_path
from .asset_operations_service import (
    _ImportState, _directory_id, _import_file, _import_pair, _reimport_revision,
    _read_asset_document, _revision_with_outputs,
)
from .character_asset_service import recommended_mesh_lods, validate_character_lods
from .mesh_lod_generation_service import CharacterMeshLodLevel, CharacterMeshLodRequest
from .mesh_lod_readback import measure, source_versions

METHODS = {"configure_character_distance_lods", "generate_mesh_lod_geometry"}
_REVIEW = ContextVar("reviewed_lod_generation", default=None)


def _profile(params, properties, method):
    if method == "generate_mesh_lod_geometry":
        return properties.get("lods") or recommended_mesh_lods()
    count = params.get("lod_count", 4)
    if type(count) is not int or not 1 <= count <= 8:
        raise ValueError("lod_count must be between 1 and 8")

    def thresholds(name):
        raw = params.get(name)
        values = list(raw) if raw is not None else [0.5 ** i for i in range(count)]
        if (len(values) != count or any(type(v) not in (int, float) or not 0 < v <= 1 for v in values)
                or values[0] != 1 or any(b >= a for a, b in zip(values, values[1:]))):
            raise ValueError(name + " must start at 1 and decrease strictly to a positive value.")
        return values

    screens, ratios = thresholds("screen_sizes"), thresholds("triangle_ratios")
    base = recommended_mesh_lods(5)
    return [{**deepcopy(base[min(i, 4)]), "level": i, "screen_size": float(screens[i]),
             "triangle_percent": float(ratios[i]) * 100, "bone_lod": 0} for i in range(count)]


def _document(db, root, key, kind):
    return _read_asset_document(db, root, key, kind)


def _source(value):
    return Path(value).expanduser().absolute()


def _validate_status(row):
    if (not isinstance(row, dict) or row.get("succeeded", True) is not True
            or row.get("skinning_preserved", True) is not True
            or any(str(issue.get("severity")).lower() in {"error", "fatal"} for issue in row.get("diagnostics", []))):
        raise ValueError("Mesh generation returned an unsuccessful result.")


def _observe(directory, receipt, levels, bones, strict, animate=False):
    _validate_status(receipt)
    rows = receipt.get("levels")
    if not isinstance(rows, list) or len(rows) != len(levels):
        raise ValueError("Mesh generation did not return exactly the requested levels.")
    versions, artifacts = {}, []
    previous = None
    full_count = None
    for level, row in zip(levels, rows):
        _validate_status(row)
        path = Path(row.get("output_path") or "")
        kind = "custom" if level.source_path else "generated"
        if (path.parent != directory or path.name in versions or row.get("name") != level.name
                or row.get("skinning_preserved") is not True or row.get("source_kind", kind) != kind
                or row.get("triangle_ratio", level.triangle_ratio) != level.triangle_ratio):
            raise ValueError("An exported mesh is outside its generation or describes a different level.")
        count = row.get("output_triangles")
        version, joints = measure(path, count, require_glb=strict, require_animation=animate)
        size = version[0][2]
        declared = row.get("output_bytes", size)
        if (type(declared) is not int or declared != size or (joints is not None and joints != bones)
                or any(old[0][:2] == version[0][:2] for old in versions.values())):
            raise ValueError("The LOD file size, identity or saved skeleton differs from the requested mesh.")
        if strict and not level.source_path:
            if level.triangle_ratio == 1:
                full_count = count
            elif full_count is None or abs(count - full_count * level.triangle_ratio) >= 1:
                raise ValueError("The measured LOD triangle budget differs from the reviewed full-resolution mesh.")
            if previous and level.triangle_ratio < previous[0] and previous[1] > 1 and count >= previous[1]:
                raise ValueError("A lower-detail generated level did not reduce the measured triangle count.")
            previous = level.triangle_ratio, count
        versions[path.name] = version
        artifacts.append({"level": level.name, "source_kind": kind, "triangles": count,
                          "content_sha256": version[1], "output_bytes": size, "skinning_preserved": True,
                          "file_id": list(version[0][:2])})
    if set(versions) != {p.name for p in directory.iterdir()}:
        raise ValueError("Unexpected files were found in a mesh generation.")
    return versions, artifacts


class LodPlan:
    """Bind the operation to the mesh, rig, source bytes, settings and a vacant output generation."""

    def __init__(self, root, params, method, publication=None):
        self.root = Path(root).resolve(strict=True)
        self.database = _project_target(self.root, str(self.root / ".tech_connector" / "assets.sqlite3"))
        self.params = deepcopy(params)
        self.method = method
        self.key = params["asset_id"]
        self.publication = publication or uuid4().hex
        self.documents = {("reimport", self.key)}
        folder = Path(params.get("output_folder", "Derived/CharacterLODs"))
        if method == "configure_character_distance_lods":
            folder /= hashlib.sha256(self.key.encode()).hexdigest()[:16]
        self.output = _project_target(self.root, str(self.root / folder / ("import-" + self.publication)))
        if self.output.relative_to(self.root).parts[0].casefold() in {".tech_connector", ".git"}:
            raise ValueError("Invalid mesh output directory.")
        self.stage = _project_target(self.root, str(self.root / ".tech_connector" / "trash" / self.output.name))
        self.animate = params.get("include_animation", False)
        if type(self.animate) is not bool:
            raise ValueError("include_animation must be a Boolean.")

    def _capture(self, db):
        self.before, self.payload = _document(db, self.root, self.key, "tc.skeletal_mesh")
        props = self.payload["properties"]
        self.lods = _profile(self.params, props, self.method)
        errors = [issue.message for issue in validate_character_lods({**props, "lods": self.lods})
                  if issue.severity == "error"]
        if errors:
            raise ValueError("; ".join(errors))
        self.rig_key = props["skeleton_id"]
        self.rig, definition = _document(db, self.root, self.rig_key, "tc.skeleton")
        self.binding_key = props.get("skin_binding_id")
        self.binding = None
        if self.binding_key:
            self.binding, binding = _document(db, self.root, self.binding_key, "tc.skin_binding")
            owner = binding["properties"].get("mesh_id")
            if owner and owner != self.key and db.asset(owner) is not None:
                raise ValueError("Skin binding belongs to another registered mesh.")
            if binding["properties"].get("skeleton_id") != self.rig_key:
                raise ValueError("Skin binding uses a different skeleton.")
        self.bones = sorted(bone["name"] for bone in definition["properties"]["bones"])
        if not self.bones or len(set(self.bones)) != len(self.bones):
            raise ValueError("The character skeleton has no unambiguous joint palette.")
        self.source = _source(self.params["source_path"])
        custom = {}
        for index, value in (self.params.get("custom_lod_sources") or {}).items():
            if str(index) not in {str(i) for i in range(len(self.lods))} or int(index) in custom:
                raise ValueError("Invalid or duplicate custom mesh level.")
            custom[int(index)] = str(_source(value))
        self.levels = tuple(CharacterMeshLodLevel(
            f"LOD{i}", float(item.get("triangle_percent", 100)) / 100,
            max(0.0, float(item.get("max_deviation", 0))), custom.get(i, ""),
        ) for i, item in enumerate(self.lods))
        self.inputs = source_versions((self.source, *map(Path, custom.values())))

    def require_vacant(self, *, strict=True):
        with AssetDatabase.read_only_snapshot(self.database) as db:
            self._capture(db)
            if db.publication_revision(self.publication) is not None or self.output.exists() or self.stage.exists():
                raise ValueError("This generation was already attempted. Inspect the files and prepare a fresh review.")
            if strict:
                errors = CharacterMeshLodRequest(str(self.source), str(self.output), levels=self.levels).validate()
                if errors:
                    raise ValueError("; ".join(errors))


    def _state(self, published, *, predict=False):
        document = deepcopy(self.payload)
        props = document["properties"]
        if predict:
            props["lods"] = self.lods
        for field in ("lod_artifacts", "lod_generation_receipt"):
            props.pop(field, None)
        record = self.before.record
        return {"published": published, "state": fingerprint((
            document, record.asset_id, str(record.source_path), record.metadata, record.revision + int(predict),
            self.before.registry, self.before.dependencies, self.before.files[1][1],
            _reimport_revision(self.rig), _reimport_revision(self.binding) if self.binding else None,
            [(str(k), v) for k, v in self.inputs.items()],
            [asdict(level) for level in self.levels], self.animate, str(self.output),
        ))}

    def vacant(self):
        return {**self._state(False), "file_revisions": _reimport_revision(self.before)}

    def expected(self):
        return self._state(True, predict=True)

    @contextmanager
    def guard(self):
        token = _REVIEW.set(self)
        try:
            yield
        finally:
            _REVIEW.reset(token)

    def read(self):
        current = LodPlan(self.root, self.params, self.method, self.publication)
        with AssetDatabase.read_only_snapshot(self.database) as db:
            current._capture(db)
            seal = db.publication_revision(self.publication)
            if seal is None:
                if current.output.exists() or current.stage.exists():
                    raise OSError("An interrupted mesh generation needs inspection before a new submission.")
                return current.vacant()
            props = current.payload["properties"]
            receipt = props["lod_generation_receipt"]
            _, artifacts = _observe(current.output, receipt, current.levels, current.bones, True, current.animate)
            paths = current._paths(receipt, artifacts)
            if (props["lod_artifacts"] != artifacts or seal != _revision_with_outputs(current.before, paths)
                    or any(db.asset_for_path(path) for path in paths)):
                raise OSError("The published mesh generation changed after registration.")
        # Parsing all the skin streams can be slow. Check the inputs and
        # registry again outside the original SQLite snapshot.
        fresh = LodPlan(self.root, self.params, self.method, self.publication)
        with AssetDatabase.read_only_snapshot(self.database) as check:
            fresh._capture(check)
            if (check.publication_revision(self.publication) != seal or fresh.vacant() != current.vacant()
                    or any(check.asset_for_path(path) for path in paths)
                    or {p.name for p in fresh.output.iterdir()} != {p.name for p in paths}
                    or _revision_with_outputs(fresh.before, paths) != seal):
                raise OSError("Mesh inputs or published artifacts changed during verification.")
        return {**fresh._state(True), "file_revisions": seal}

    def confirm(self, db, key):
        state = self.read()
        state.pop("file_revisions")
        if key != self.key or self.database != db.database_path or state != self.expected():
            raise ValueError("The saved character LODs differ from the reviewed change.")

    def _paths(self, receipt, artifacts):
        paths = []
        for row, artifact in zip(receipt["levels"], artifacts):
            path = self.output / Path(row["output_path"]).name
            row["output_path"] = str(path)
            artifact["path"] = path.relative_to(self.root).as_posix()
            paths.append(path)
        return paths

    def _check_inputs(self, db):
        if (not all(self.inputs.values()) or any(_import_file(path) != version for path, version in self.inputs.items())
                or _document(db, self.root, self.rig_key, "tc.skeleton")[0] != self.rig
                or (self.binding and _document(db, self.root, self.binding_key, "tc.skin_binding")[0] != self.binding)):
            raise ValueError("The mesh source or rig changed while generating LODs.")

    def publish(self, api, worker, timeout, strict):
        record = self.before.record
        stage = _project_target(self.root, str(self.stage))
        stage.mkdir(parents=True, exist_ok=False)
        directory = stage / "derived"
        directory.mkdir()
        identity = _directory_id(stage), _directory_id(directory)
        request = CharacterMeshLodRequest(str(self.source), str(directory), levels=self.levels,
                                         include_animation=self.animate, preserve_skinning=True)
        if strict:
            self._check_inputs(api.database)
        receipt = deepcopy(worker(request, timeout=timeout))
        if identity != (_directory_id(stage), _directory_id(directory)):
            raise ValueError("The private generation folder changed.")
        if not isinstance(receipt, dict) or receipt.get("source_path", str(self.source)) != str(self.source):
            raise ValueError("The exported mesh references a different source.")
        self._check_inputs(api.database)
        versions, artifacts = _observe(directory, receipt, self.levels, self.bones,
                                       strict or "schema" in receipt or "backend" in receipt, self.animate)
        self._paths(receipt, artifacts)
        updated = deepcopy(self.payload)
        updated["properties"].update(lods=self.lods, lod_artifacts=artifacts, lod_generation_receipt=receipt)
        staged = stage / record.source_path.name
        data = json.dumps(updated, indent=2, allow_nan=False).encode("utf-8")
        with staged.open("xb") as stream:
            stream.write(data)
        with asset_metadata_path(staged).open("xb") as stream:
            stream.write(asset_metadata_path(record.source_path).read_bytes())
        pair = _import_pair(staged)
        if pair[0][1] != hashlib.sha256(data).hexdigest() or pair[1][1] != self.before.files[1][1]:
            raise ValueError("The staged mesh profile or identity changed.")
        self.output.mkdir(parents=True, exist_ok=False)
        try:
            api.assets._exchange_import(
                record.source_path, self.key, self.before, staged, pair, record.asset_type, record.metadata,
                companions=(self.output, versions), check_inputs=self._check_inputs,
                publication=self.publication if strict else None,
            )
        except OSError as exc:
            raise RuntimeError("The saved mesh or its outputs changed during publication.") from exc
        return receipt


def review(root, params, method):
    plan = LodPlan(root, params, method)
    active = _REVIEW.get()
    if active is not None:
        if (plan.root, method, plan.key) != (active.root, active.method, active.key):
            raise ValueError("Unexpected mesh authoring request during review.")
        plan = LodPlan(root, params, method, active.publication)
    plan.require_vacant()
    if active is not None and (plan.vacant() != active.vacant() or plan.expected() != active.expected()):
        raise ValueError("The reviewed mesh, generation settings or source changed.")
    return plan


def save(api, method, params, worker):
    strict = _REVIEW.get() is not None
    if strict:
        plan = review(api.project_root, params, method)
    else:
        plan = LodPlan(api.project_root, params, method)
        plan.require_vacant(strict=False)
    return plan.publish(api, worker, params["timeout"], strict)
