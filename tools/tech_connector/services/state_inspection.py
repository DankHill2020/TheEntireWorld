"""Independent, caller-owned state projections for writes without a built-in readback.

Reader implementations come from the embedding application, never from a model,
a graph, or the saved receipt. Keep the same version installed across restarts.
"""
from __future__ import annotations

import copy
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import stat
from typing import Callable

from .execution_journal import fingerprint
from .task_graph import binding_sites, same_value


@dataclass(frozen=True)
class StateReader:
    """A trusted host adapter. No action results or expected values reach read().

    target_for receives the writer's concrete input parameters. Return a stable
    object key or reject an ambiguous selection. read receives keyword arguments
    target, project_root, session, port. Return {target, revision, state}, where
    state contains only observed data and includes any protected properties.
    A version change requires a new review.
    """
    version: str
    target_for: Callable
    read: Callable


# Only file destinations. Do not infer an output from a source, directory,
# generated filename, script string, or a similarly named input field.
_OUTPUT_PATHS = {
    ("3dsmax", "io.export"): "filepath",
    ("blender", "io.export_fbx"): "filepath",
    ("blender", "blender.export_fbx"): "output_path",
    ("blender", "render.render_scene"): "output_path",
    ("gimp", "texture.pack_pbr"): "output_path",
    ("houdini", "geometry.export"): "filepath",
    ("houdini", "usd.export"): "filepath",
    ("maya", "animation.export"): "export_path",
    ("motionbuilder", "io.export_fbx"): "filepath",
}
_FILE_READER = "project.file.v1"
_GARDEN_READER = "garden.asset.v1"


def _project_target(root, target):
    if not root or not isinstance(target, str) or not target.strip():
        raise ValueError("A file observation requires a project and a fixed output path.")
    path = Path(target)
    base = Path(root).resolve(strict=True)
    if (not path.is_absolute() or ".." in path.parts or path == base or not path.is_relative_to(base)
            or path.resolve() != path or path.is_symlink() or not base.is_dir()
            or (os.name == "nt" and ":" in str(path)[len(path.anchor):])):
        raise ValueError("Only absolute, unredirected project outputs can be inspected.")
    return path


def inspect_project_output(project_root, target, *, capture=None):
    """Read an existing artifact or establish absence. Never follow redirected targets."""
    return _measure_file(project_root, target, capture)


def _measure_file(project_root, target, capture=None):
    path = _project_target(project_root, target)
    try:
        initial = path.lstat()
    except FileNotFoundError:
        if not path.parent.is_dir():
            raise ValueError("The reviewed destination directory is unavailable.")
        return {"target": target, "revision": "absent", "state": {"exists": False}}
    if not stat.S_ISREG(initial.st_mode):
        raise ValueError("Expected a regular project file.")

    def version(info):
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)

    digest = hashlib.sha256()
    with path.open("rb") as stream:
        # Windows directory entries and open handles can report different
        # change times after a replace. Compare each clock with its own source.
        opened = os.fstat(stream.fileno())
        if version(opened) != version(initial):
            raise ValueError("Output changed while opening the file.")
        for data in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(data)
            if capture is not None:
                capture.extend(data)
        finished = os.fstat(stream.fileno())
        if version(finished) != version(opened) or finished.st_ctime_ns != opened.st_ctime_ns:
            raise ValueError("Output changed during observation.")
    if version(_project_target(project_root, target).lstat()) != version(initial):
        raise ValueError("Output was replaced during observation.")
    state = {"size": initial.st_size, "sha256": digest.hexdigest()}
    return {"target": target, "revision": fingerprint([version(opened), opened.st_ctime_ns, state]), "state": state}


def _unique_fields(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Ambiguous fields in the stored asset.")
    return data


def _file_identity(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Expected a regular saved asset file.")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@contextmanager
def _asset_view(database, targets):
    """Ensure the registry, sources and sidecars belong to one observation.

    A SQLite read transaction protects the index, but another editor can
    replace a source or sidecar while we are reading a different file.
    """

    from tech_connector.game_engine.assets.asset_database_service import AssetDatabase

    def identities(db):
        rows = {}
        for key in targets:
            record = db.asset(key)
            if record is None or record.status != "ready":
                raise ValueError("The original Garden asset is no longer registered.")
            path = record.source_path
            rows[key] = (record, tuple(db.dependency_edges(key)),
                         _file_identity(path), _file_identity(Path(str(path) + ".tcmeta")))
        return rows

    with AssetDatabase.read_only_snapshot(database) as db:
        initial = identities(db)
        yield db, initial
    with AssetDatabase.read_only_snapshot(database) as latest:
        if initial != identities(latest):
            raise ValueError("An asset changed during inspection. Refresh the review.")


def inspect_garden_asset(project_root, target):
    """Observe an existing authored JSON asset directly, without starting an editor.

    The document, metadata, target path, sidecar and dependency edges are part
    of the reviewed comparison. The revision also detects identical rewrites.
    """

    if not project_root or not isinstance(target, str) or not target.strip():
        raise ValueError("A Garden observation requires a project and a stable asset ID.")
    root = Path(project_root).resolve(strict=True)
    database = _project_target(root, str(root / ".tech_connector" / "assets.sqlite3"))
    with _asset_view(database, [target]) as (db, initial):
        record = initial[target][0]
        if not record or record.asset_id != target or record.status != "ready":
            raise ValueError("The reviewed asset is missing or unavailable.")
        source = _project_target(root, str(record.source_path))
        sidecar = str(source) + ".tcmeta"
        # Capture both contents from files whose identities stay pinned for
        # this observation. Do not trust the cached database hash alone.
        payload, source_revision = _read_document(root, str(source))
        meta, meta_revision = _read_document(root, sidecar)
        if (record.content_hash != source_revision["state"]["sha256"]
                or payload.get("type_id") != record.asset_type
                or meta.get("asset_id") != target or meta.get("type_id") != record.asset_type
                or os.path.normcase(str(meta.get("source"))) != os.path.normcase(source.name)):
            raise ValueError("Garden source, sidecar and registry disagree.")
        state = {"path": source.relative_to(root).as_posix(), "document": payload,
                 "sidecar": meta, "metadata": record.metadata,
                 "dependencies": [list(edge) for edge in db.dependency_edges(target)]}
        revision = fingerprint([record.revision, source_revision, meta_revision, state])
        return {"target": target, "revision": revision, "state": _packet(state)}


def _read_document(root, target):
    data = bytearray()
    snapshot = _measure_file(root, target, data)
    if snapshot["revision"] == "absent":
        raise ValueError("An authored asset requires both source and sidecar.")
    document = json.loads(data, object_pairs_hook=_unique_fields)
    if not isinstance(document, dict):
        raise ValueError("Expected a named document.")
    return document, snapshot


def _read_garden(*, target, project_root, session, port):
    return inspect_garden_asset(project_root, target)


# Only writers known to update the supplied document can offer full-state
# comparison. An asset used as input (e.g. by a player) is not a write target.
_DOCUMENT_EDITORS = frozenset("editor." + name for name in (
    "apply_effect_preset", "apply_gameplay_graph_spec", "auto_map_ik_retargeter",
    "auto_setup_cloth", "auto_setup_ik_rig", "auto_setup_physics_asset",
    "author_behavior_task_graph", "author_behavior_wait_graph",
    "generate_character_lods", "generate_groom_lods",
    "integrate_stamina_character", "paint_foliage", "paint_terrain_layer",
    "project_groom_binding", "sculpt_terrain",
))


def _garden_target_field(descriptor):
    if "level_asset_id" in descriptor.required:
        # Federated levels are archives, not authored JSON documents.
        return None
    contract = descriptor.invocation_contract or {}
    if descriptor.key not in _DOCUMENT_EDITORS and not (
        descriptor.inspection or any(contract.get(name) for name in (
            "edit_inspection", "transform_inspection", "row_inspection"))
    ):
        return None
    # Never guess which of multiple asset arguments is being modified.
    keys = [k for k in descriptor.required if k in {
        "asset_id", "profile_asset_id", "level_asset_id", "inventory_asset_id"}]
    return keys[0] if len(keys) == 1 else None


def _native_targets(graph):
    """Pin explicit, existing asset identities. Never infer identity from a display name."""
    import re
    for row in graph["actions"]:
        args = row.get("args", {})
        if row.get("type") != "execute_dcc" or args.get("host") != "tech_connector":
            continue
        params = args.get("params", {})
        for name in ("asset_id", "profile_asset_id", "level_asset_id", "inventory_asset_id"):
            value = params.get(name)
            if isinstance(value, str) and re.fullmatch(r"tc\.asset\.[a-f0-9]{32}", value):
                yield row["id"], value
                break


def asset_versions(project_root, targets):
    """Hash existing assets and their sidecars in one read-only catalog snapshot."""
    from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal

    versions = {}
    if targets:
        database = _project_target(project_root, str(Path(project_root).resolve() / ".tech_connector" / "assets.sqlite3"))
        with _asset_view(database, set(targets)) as (db, initial):
            snapshot = NativeEditorUndoJournal(project_root, db)
            for target in initial:
                state = snapshot.expected_state(target)
                if not state:
                    raise ValueError("The original Garden asset is no longer registered.")
                versions[target] = fingerprint([state, initial[target][2:]])
    return versions


def pin_assets(graph, project_root):
    """Bind the review to the actual saved inputs. Do not refresh an old approval."""
    targets = dict(_native_targets(graph))
    prior = graph.get("reviewed_asset_versions")
    if not targets or not project_root:
        if prior is not None:
            raise ValueError("Cannot identify the original Garden targets.")
        return
    fresh = asset_versions(project_root, targets.values())
    if prior is not None and not same_value(prior, fresh):
        raise ValueError("Garden inputs changed since review. Prepare a new review.")
    graph["reviewed_asset_versions"] = fresh


def reviewed_assets(graph, *, project_root=None, recoverable=False, review=None):
    """Version guards restrict dispatch and can never substitute for an effect check."""
    versions = graph.get("reviewed_asset_versions")
    targets = dict(_native_targets(graph))
    if review is not None and not same_value(review, versions):
        raise ValueError("The plan no longer matches the approved Garden revisions.")
    if versions is None:
        # Direct submitters approve at execution time. Bind the original
        # revisions now without rewriting the caller's submission identity.
        if targets and recoverable:
            return targets, asset_versions(project_root, targets.values()) if project_root else {}
        return {}, {}
    if (not isinstance(versions, dict) or set(versions) != set(targets.values())
            or not all(isinstance(value, str) and len(value) == 64 for value in versions.values())):
        raise ValueError("The reviewed Garden targets no longer match the plan.")
    return targets, dict(versions)


def review_options(host, operation, descriptor):
    """Expose supported independent comparisons without claiming an observation."""
    if not descriptor.mutates_project or getattr(descriptor, "execution_mode", "") == "user_delegated":
        return []
    options = []
    if host == "tech_connector" and operation in _REIMPORTS:
        requires = "Existing source and paired asset, unchanged references and reviewed bytes."
        if operation in {"editor.generate_ai_effect_media", "editor.undo_ai_effect_media"}:
            requires = ("Reviewed media proposal or original wiring receipt, current saved graph and "
                        "independent source, document, registry and link comparisons.")
        elif operation in {"editor.apply_ai_effect", "editor.undo_ai_effect"}:
            requires = ("Current saved effect, registered resources and a matching validated preview "
                        "or the original undo receipt for that publication.")
        options.append({"reader": "garden.reimport.v1", "target_argument": "asset_id", "requires": requires})
    if host == "tech_connector" and operation in _ASSET_BATCHES:
        if operation == "editor.convert_engine_asset_batch":
            requires = ("A complete supported Unity or Unreal batch with unique destinations. Checks the "
                        "source and report archives, every native document and its registration and links.")
        elif operation == "editor.import_procedural_native_document":
            requires = ("Compatible native graph document with an output, resolved asset links and stable "
                        "input sockets. Verifies the saved graph only, without executing a host cook.")
        elif operation == "editor.ingest_dcc_rig":
            requires = ("A pinned rig source, resolved links and an unambiguous captured hierarchy. Verifies "
                        "the saved definition, modules and companions. Live rig evaluation is outside scope.")
        elif operation == "editor.create_ai_effect":
            requires = ("A vacant destination and a complete deterministic effect graph matching the reviewed "
                        "preset, platform and modifiers. Media creation and playback require separate evidence.")
        elif operation == "editor.build_figure":
            requires = "A vacant figure level, editable mesh companions and independently verified material bindings."
        elif operation == "editor.create_validation_world":
            requires = ("A vacant destination and a complete saved level with all requested actor transforms. "
                        "Test steps are returned as instructions. This does not run a gameplay test.")
        elif operation in _SEQUENCE_IMPORTS:
            requires = ("Unambiguous selected timelines, resolved asset and camera links, reserved destinations "
                        "and complete saved documents. Playback and rendering are outside this check.")
        elif operation in _SOURCE_IMPORTS:
            requires = ("Pinned source, vacant destination, checked payload, sidecar, links and registry. "
                        "Reused source files must keep the same identity. Does not verify native playback.")
        elif operation in _ANIMATION_IMPORTS:
            requires = ("Distinct exported animation assets, resolved project links, a complete archive and "
                        "stable source file when supplied. Verifies saved data only, without engine playback.")
        elif operation == "editor.ingest_simulation_products":
            requires = ("Distinct simulation products, stable registered sources and resolved project links. "
                        "Verifies saved assets and dependencies only, without simulating or cooking.")
        elif operation in _CONVERSIONS:
            requires = ("Exported data with distinct sources and at least one output. "
                        "Checks saved assets and dependencies only, without engine playback.")
        else:
            requires = ("Vacant destinations and full documents, identities and registrations. "
                        "Control Rig sources must be pinned. FACS and pose rigs must be self-contained.")
        options.append({"reader": "garden.creation.v1", "target_argument": "folder", "requires": requires})
    if host == "tech_connector" and operation in _EXPORTS:
        options.append({"reader": "garden.package.v1",
                        "target_argument": "destination" if operation == "editor.export_assets" else "options.destination",
                        "requires": "Export only. New destination, stable local sources and complete package inventory."})
        if operation == "editor.execute_bulk_asset_operation":
            options[-1]["when"] = {"operation": "export"}
    if host == "tech_connector" and operation in _NEW_RECORDS:
        options.append({"reader": "garden.document.v1", "target_argument": "reserved record",
                        "requires": "Vacant destination and complete empty session or campaign. No human ratings inferred."})
    if host == "tech_connector" and operation in _COLLECTIONS | _MANIFESTS:
        options.append({"reader":"garden.document.v1", "target_argument":"reviewed document",
                        "requires":"Reviewed source files and original destination, including absence."})
    if (host, operation) == ("godot", "scene.save"):
        options.append({"reader":_FILE_READER, "target_argument":"host_session_snapshot.scene",
                        "requires":"Pinned Godot scene, guarded save support and exact reviewed file contents."})
    if field := _OUTPUT_PATHS.get((host, operation)):
        options.append({"reader":_FILE_READER, "target_argument":field,
                        "requires":"Reviewed path, original revision and exact expected file contents."})
    if host == "tech_connector" and (field := _garden_target_field(descriptor)):
        options.append({"reader":_GARDEN_READER, "target_argument":field,
                        "requires":"An in-place edit to a saved JSON asset and a reviewed full document comparison."})
    return options


def controller_review(services):
    """Copy only trusted evidence inputs into prompt execution. Never inherit approval."""
    return {k:copy.deepcopy(services[k]) for k in (
        "readback_contracts", "state_contracts", "require_recoverable_writes", "mcp_config_path",
        "reviewed_document_versions", "reviewed_asset_versions") if k in services}


def _garden_reader(descriptor, spec):
    field = _garden_target_field(descriptor)
    original, intended = spec["before"], spec["after"]
    fields = {"path", "document", "sidecar", "metadata", "dependencies"}
    if not field or set(original) != fields or set(intended) != fields:
        raise ValueError("Garden verification requires one existing asset and complete reviewed states.")
    for row in (original, intended):
        if (not isinstance(row["document"], dict) or not isinstance(row["sidecar"], dict)
                or row["sidecar"].get("asset_id") != spec["target"]
                or row["sidecar"].get("type_id") != row["document"].get("type_id")):
            raise ValueError("Garden state refers to a different asset.")
    if (not same_value(original["path"], intended["path"])
            or not same_value(original["sidecar"], intended["sidecar"])
            or same_value(original["document"], intended["document"])):
        raise ValueError("Review an in-place document edit on the same Garden asset.")
    return StateReader(_GARDEN_READER, lambda values: values.get(field), _read_garden)


def _scene_path(project_root, session):
    scene = session.get("scene") or session.get("scene_path")
    root = Path(project_root).resolve(strict=True)
    if (not isinstance(scene, str) or not scene.startswith("res://") or not session.get("project_path")
            or Path(session["project_path"]).resolve(strict=True) != root
            or not (session.get("pid") or session.get("process_id"))
            or any(part in ("", ".", "..") for part in scene[6:].split("/")) or "\\" in scene[6:]):
        raise ValueError("The save needs a pinned scene and Godot project.")
    path = _project_target(root, str(root / scene[6:]))
    return str(path)


def _read_file(*, target, project_root, session, port):
    return inspect_project_output(project_root, target)


def _packet(value):
    """Use only finite, round-trippable JSON with unambiguous keys."""
    encoded = json.dumps(value, sort_keys=True, allow_nan=False)
    if not same_value(json.loads(encoded), value):
        raise ValueError("State must survive JSON serialization.")
    return json.loads(encoded)


def _meaningful(state):
    controls = {"exists", "status", "success", "ok", "verified", "message", "error",
                "revision", "target", "id", "session", "request_id"}
    if not isinstance(state, dict):
        raise ValueError("Expected named observed properties.")

    omitted = object()

    def properties(value):
        # A real empty collection is a value. A receipt wrapper emptied by
        # removing control fields provides no independent evidence.
        if isinstance(value, dict):
            fields = {}
            for key, item in value.items():
                if key.strip() and key.strip().casefold() not in controls:
                    clean = properties(item)
                    if clean is not omitted:
                        fields[key] = clean
            return omitted if value and not fields else fields
        if isinstance(value, list):
            rows = [row for row in map(properties, value) if row is not omitted]
            return omitted if value and not rows else rows
        return value

    result = properties(state)
    return {} if result is omitted else result


class _Comparison:
    reviewed = None

    def inspect(self):
        """An explicit review can strengthen a registered check, never replace it."""
        verdict, digest = self._inspect()
        if self.reviewed is None:
            return verdict, digest
        additional, revision = self.reviewed.inspect()
        return (verdict if verdict == additional else "conflict"), fingerprint([digest, revision])

    def require(self, expected, digest=None):
        result, observed = self.inspect()
        if result != expected or digest is not None and observed != digest:
            raise ValueError(f"State {result} or revision changed. Inspect the target before continuing.")
        return observed


@dataclass(frozen=True)
class StateCheck(_Comparison):
    reader: StateReader
    contract: dict
    project_root: str | None
    session: dict
    port: int | None

    def _inspect(self):
        """Return a classification and receipt digest, never a restorable write."""
        target = self.contract["target"]
        current = _packet(self.reader.read(target=target, project_root=self.project_root,
                                          session=copy.deepcopy(self.session), port=self.port))
        if (not isinstance(current, dict) or set(current) != {"target", "revision", "state"}
                or current["target"] != target or not isinstance(current["revision"], str)
                or not current["revision"].strip() or not isinstance(current["state"], dict)):
            raise ValueError("Missing or mismatched state identity, revision or properties.")
        original = self.contract["before_revision"]
        if current["revision"] == original and same_value(current["state"], self.contract["before"]):
            return "unchanged", fingerprint(current)
        if current["revision"] != original and same_value(current["state"], self.contract["after"]):
            return "observed", fingerprint(current)
        return "conflict", fingerprint(current)



@dataclass
class _SceneSaveCheck(_Comparison):
    """Bind both the reviewed bytes and the editor's live scene instance."""
    reader: StateReader
    contract: dict
    file: StateCheck
    baseline: dict | None = None
    original: dict | None = None

    def _current(self):
        from tech_connector.bridges.godot.godot_bridge import read_scene_save
        current = _packet(read_scene_save(self.file.project_root, self.file.session, self.file.port))
        if (not current.get("session_id") or not current.get("scene_root_id")
                or Path(current["absolute_path"]) != Path(self.contract["target"])
                or current["port"] != self.file.port):
            raise ValueError("Godot did not confirm the active scene.")
        return current

    @staticmethod
    def _identity(current):
        return fingerprint({k:v for k,v in current.items() if k != "sha256"})

    def capture(self):
        self.original = self._current()
        self.baseline = {"scene": self._identity(self.original)}
        return self.baseline

    def guard(self):
        from tech_connector.bridges.godot.godot_bridge import guard_scene_save
        return guard_scene_save(self.original)

    def _inspect(self):
        current = self._current()
        verdict, digest = self.file.inspect()
        if (not self.baseline or self.baseline["scene"] != self._identity(current)
                or verdict in {"observed", "unchanged"} and current["sha256"] !=
                self.contract["after" if verdict == "observed" else "before"].get("sha256", "")):
            return "conflict", digest
        return verdict, fingerprint([self.baseline, digest])


@dataclass
class _TranslationCheck(_Comparison):
    """Measure the position delta on the same objects, at the same frame.

    Save the computed destination and hashes of the original poses before
    dispatch. A lost reply must never cause an additive edit to run twice.
    """
    reader: StateReader
    contract: dict
    baseline: dict | None = None

    def _measurement(self):
        import math
        row = _packet(self.reader.read())
        if not isinstance(row, dict) or set(row) != {"positions", "identities", "basis", "scene", "time"}:
            raise ValueError("Expected a complete transform measurement.")
        ids = row["identities"]
        if (not isinstance(ids, list) or not ids or not all(isinstance(v, str) and v.strip() for v in ids)
                or len(set(ids)) != len(ids) or (self.contract["count"] is not None and len(ids) != self.contract["count"])
                or not isinstance(row["scene"], str) or not isinstance(row["time"], str) or not row["time"]):
            raise ValueError("Missing, repeated or ambiguous transform identities.")
        for field, width in (("positions", 3), ("basis", 9)):
            if not isinstance(row[field], list) or len(row[field]) != len(ids) or any(
                    not isinstance(vec, list) or len(vec) != width
                    or any(type(v) not in (int, float) or not math.isfinite(v) for v in vec)
                    for vec in row[field]):
                raise ValueError("Malformed transform observation.")
        positions = row.pop("positions")
        return positions, fingerprint(row)

    def capture(self):
        import math
        positions, protected = self._measurement()
        params = self.contract["write_args"]["params"]
        vector = params["translation"]
        expected = [[(v + d if params.get("relative", True) else d) for v, d in zip(pos, vector)]
                    for pos in positions]
        if not all(math.isfinite(n) for pos in expected for n in pos):
            raise ValueError("Non-finite destination.")
        self.baseline = {"original": fingerprint(positions), "protected": protected, "expected": expected}
        return self.baseline

    def _inspect(self):
        original = self.baseline
        if not original:
            raise ValueError("Original positions were not recorded.")
        positions, protected = self._measurement()
        digest = fingerprint([protected, positions])
        if original["protected"] != protected:
            return "conflict", digest
        if original["original"] == fingerprint(positions):
            return "unchanged", digest
        expected = original["expected"]
        if len(expected) == len(positions) and all(
                len(goal) == 3 and all(abs(a - b) <= 1e-5 for a, b in zip(pos, goal))
                for pos, goal in zip(positions, expected)):
            return "observed", digest
        return "conflict", digest


@dataclass
class _ActorInventoryCheck(_Comparison):
    reader: StateReader
    contract: dict
    baseline: dict | None = None
    reservation: tuple | None = None

    def capture(self):
        from tech_connector.game_engine.assets.level_readback import expected_actor_inventory
        original = _packet(self.reader.read())
        args = self.contract["write_args"]
        expected, ids = expected_actor_inventory(original, args["operation"], args["params"])
        self.reservation = (original["level_asset_id"], original["content_hash"], ids)
        self.baseline = {"original": fingerprint(original), "expected": fingerprint(_packet(expected))}
        return self.baseline

    def guard(self):
        from tech_connector.game_engine.authoring.level_actor_authoring_service import reserve_actor_ids
        if self.reservation is None:
            raise ValueError("Missing level reservation.")
        return reserve_actor_ids(*self.reservation)

    def _inspect(self):
        if not self.baseline:
            raise ValueError("Missing original level measurement.")
        current = _packet(self.reader.read())
        digest = fingerprint(current)
        if digest == self.baseline["original"]:
            return "unchanged", digest
        if not current.pop("content_hash", None):
            raise ValueError("Missing saved level revision.")
        return ("observed" if fingerprint(current) == self.baseline["expected"] else "conflict"), digest


@dataclass
class _SavedEditCheck(_Comparison):
    reader: StateReader
    contract: dict
    baseline: dict | None = None
    reservation: object | None = None
    project_root: str | None = None

    def guard(self):
        return self.reservation.guard() if self.reservation is not None else nullcontext()

    def capture(self):
        original = _packet(self.reader.read())
        params = self.contract["write_args"]["params"]
        if self.reader.version == "garden.transforms.v1":
            from tech_connector.game_engine.assets.level_readback import expected_transform_state
            expected = _packet(expected_transform_state(original, params))
        else:
            from tech_connector.game_engine.assets.saved_edit_readback import prepare_saved_edit
            target = self.contract["query"]["params"]
            if (not isinstance(original, dict)
                    or set(original) != {"asset_id", "operation", "state", "protected_hash"}
                    or original["asset_id"] != target["asset_id"] or original["operation"] != target["operation"]
                    or not isinstance(original["state"],dict) or not original["protected_hash"]):
                raise ValueError("Cannot establish the original identity and saved properties.")
            expected, self.reservation = prepare_saved_edit(
                copy.deepcopy(original), copy.deepcopy(params), project_root=self.project_root)
            expected = _packet(expected)
            if any(not same_value(expected[k], original[k]) for k in ("asset_id", "operation", "protected_hash")):
                raise ValueError("A saved edit may not redefine its target or protected properties.")
        self.baseline = {"original": fingerprint(original), "expected": fingerprint(expected)}
        return self.baseline

    def _inspect(self):
        if not self.baseline:
            raise ValueError("Missing original asset measurement.")
        digest = fingerprint(_packet(self.reader.read()))
        return ("unchanged" if digest == self.baseline["original"] else
                "observed" if digest == self.baseline["expected"] else "conflict"), digest


_REIMPORTS = frozenset({"editor.reimport_asset", "editor.configure_character_distance_lods",
                        "editor.generate_mesh_lod_geometry", "editor.apply_ai_effect", "editor.undo_ai_effect",
                         "editor.generate_ai_effect_media", "editor.undo_ai_effect_media"})
_ANIMATION_IMPORTS = frozenset({"editor.convert_unity_animation", "editor.convert_unreal_animation",
                                "editor.import_animation_interchange", "editor.convert_animation_export_file"})
_CONVERSIONS = frozenset({"editor.ingest_simulation_products", "editor.convert_unreal_audio", "editor.convert_unity_audio",
                          "editor.convert_unreal_effects", "editor.convert_unity_effects",
                          "editor.convert_unreal_data_assets", "editor.convert_unity_scriptable_objects"}) | _ANIMATION_IMPORTS
_SEQUENCE_IMPORTS = frozenset({"editor.import_level_sequence_interchange", "editor.retry_failed_level_sequence_interchange"})
_SOURCE_IMPORTS = frozenset({"editor.import_asset", "editor.ingest_source_asset"})
_ASSET_BATCHES = frozenset({"editor.build_figure", "editor.convert_engine_asset_batch", "editor.ingest_dcc_rig", "editor.create_validation_world", "editor.create_ai_effect",
                           "editor.import_procedural_native_document",
                           "editor.create_character_surface_materials", "editor.create_facs_facial_rig",
                           "editor.create_control_rig_from_asset", "editor.build_modular_fk_control_rig",
                           "editor.create_verified_ik_rig", "editor.create_ik_retargeter_from_template",
                           "editor.prototype_gameplay_from_template", "editor.create_starter_character",
                           "editor.create_pose_space_deformer"}) | _CONVERSIONS | _SOURCE_IMPORTS | _SEQUENCE_IMPORTS
_EXPORTS = frozenset({"editor.export_assets", "editor.execute_bulk_asset_operation"})
_COLLECTIONS = frozenset({"editor.save_content_browser_collection", "editor.delete_content_browser_collection"})
_NEW_RECORDS = frozenset({"editor.create_template_playtest_session", "editor.create_template_playtest_campaign",
                          "editor.create_combat_playtest_campaign", "editor.create_animation_fx_human_review"})
_MANIFESTS = frozenset({"editor.create_shipping_package_manifest", "editor.create_release_channel_manifest",
                        "editor.create_symbol_manifest"})


@dataclass
class _DocumentCheck(_Comparison):
    """Pin a reviewed input snapshot, then retain only comparison hashes on disk."""
    reader: StateReader
    contract: dict
    project_root: str
    baseline: dict | None = None
    original: dict | None = None

    @staticmethod
    def projection(data):
        return fingerprint({k:v for k,v in data.items() if k != "sha256"})

    def capture(self):
        current = _packet(self.reader.read())
        if self.baseline and self.baseline["original"] != fingerprint(current):
            raise ValueError("A document or its inputs changed since review.")
        args = self.contract["write_args"]
        expected = _packet(self._module().expected(copy.deepcopy(current), args["params"], args["operation"]))
        self.original = current
        self.baseline = {"original": fingerprint(current), "expected": self.projection(expected)}
        return self.baseline

    def _module(self):
        if self.contract["write_args"]["operation"] in _COLLECTIONS:
            from tech_connector.game_engine.assets import collection_state
            return collection_state
        from tech_connector.game_engine.integration import manifest_readback
        return manifest_readback

    def guard(self):
        args = self.contract["write_args"]
        if self.original is None:
            raise ValueError("Missing original document.")
        if args["operation"] in _COLLECTIONS:
            return self._module().guard(self.project_root, self.original["sha256"])
        return self._module().guard(self.project_root, args["params"], args["operation"], self.original)

    def _inspect(self):
        if not self.baseline or (self.contract["versions"] is not None
                                 and not same_value(self.baseline, self.contract["versions"])):
            raise ValueError("Missing or mismatched reviewed document baseline.")
        data = _packet(self.reader.read())
        digest = fingerprint(data)
        if digest == self.baseline["original"]:
            return "unchanged", digest
        return ("observed" if self.projection(data) == self.baseline["expected"] else "conflict"), digest


@dataclass
class _PackageCheck(_DocumentCheck):
    """Use a fresh publication identity even when another package has identical bytes."""

    def capture(self):
        from uuid import uuid4
        from tech_connector.game_engine.assets.package_readback import expected, require_vacant
        args = self.contract["write_args"]
        require_vacant(self.project_root, args["params"], args["operation"])
        current = _packet(self.reader.read())
        marker = self.baseline["publication_id"] if self.baseline else uuid4().hex
        reviewed = {"original": fingerprint(current), "publication_id": marker,
                    "expected": self.projection(expected(current, marker))}
        if self.baseline and not same_value(self.baseline, reviewed):
            raise ValueError("The export inputs changed since review.")
        self.original, self.baseline = current, reviewed
        return reviewed

    def guard(self):
        from tech_connector.game_engine.assets.package_readback import guard
        args = self.contract["write_args"]
        return guard(self.project_root, args["params"], args["operation"],
                     self.original, self.baseline["publication_id"])


@dataclass
class _CreationCheck(_DocumentCheck):
    review: object | None = None

    @staticmethod
    def projection(data):
        # Filesystem identities cannot be predicted before publication. Their
        # full digest is nevertheless journaled and required on subsequent reads.
        return _DocumentCheck.projection({k: v for k, v in data.items() if k != "file_revisions"})

    def capture(self):
        review = self.review
        review.require_vacant()
        measured = {"original": fingerprint(review.vacant()), "publication_id": review.publication,
                    "expected": fingerprint(review.expected())}
        if self.baseline and not same_value(self.baseline, measured):
            raise ValueError("The reserved outputs or their inputs changed since review.")
        self.baseline = measured
        return measured

    def guard(self):
        return self.review.guard()

    def _inspect(self):
        # Non-prepared calls restore their measured baseline from the journal
        # after constructing the reader. Inspect only those reserved identities.
        if self.baseline:
            self.review.publication = self.baseline["publication_id"]
        return super()._inspect()


def _document_check(action, project_root, versions, preparing):
    args = copy.deepcopy(action["args"])
    op = args["operation"]
    if not project_root or any(binding_sites(action)):
        raise ValueError("Document inspection requires a reviewed project and fixed arguments.")
    params = args["params"]

    def read():
        if op in _EXPORTS:
            from tech_connector.game_engine.assets.package_readback import read as read_package
            return read_package(project_root, params, op)
        if op in _COLLECTIONS:
            from tech_connector.game_engine.assets import collection_state
            return collection_state.read(project_root, params)
        from tech_connector.game_engine.integration import manifest_readback
        return manifest_readback.read(project_root, params, op)

    kind = _PackageCheck if op in _EXPORTS else _DocumentCheck
    version = "garden.package.v1" if op in _EXPORTS else "garden.document.v1"
    baseline = versions.get(action["id"])
    fields = {"original":64, "expected":64}
    if op in _EXPORTS | _ASSET_BATCHES | _REIMPORTS | _NEW_RECORDS:
        fields["publication_id"] = 32
    if baseline is not None and (
            not isinstance(baseline, dict) or set(baseline) != set(fields)
            or not all(isinstance(v, str) and len(v) == fields[k] and not set(v) - set("0123456789abcdef")
                       for k,v in baseline.items())):
        raise ValueError("Malformed reviewed document versions.")
    if op in _REIMPORTS:
        from tech_connector.game_engine.assets.asset_operations_service import ReimportPlan
        marker = (baseline or {}).get("publication_id")
        if op == "editor.reimport_asset":
            review = ReimportPlan(project_root, params, marker)
        elif op in {"editor.generate_ai_effect_media", "editor.undo_ai_effect_media"}:
            from tech_connector.game_engine.assets.effect_media_publication import MediaEdit
            review = MediaEdit(project_root, params, op.split(".", 1)[1], marker)
        elif op in {"editor.apply_ai_effect", "editor.undo_ai_effect"}:
            from tech_connector.game_engine.assets.effect_edit_service import EffectEdit
            review = EffectEdit(project_root, params, op.split(".", 1)[1], marker)
        else:
            from tech_connector.game_engine.assets.mesh_lod_publication import LodPlan
            review = LodPlan(project_root, params, op.split(".", 1)[1], marker)
        kind, version, read = _CreationCheck, "garden.reimport.v1", review.read
    elif op in _ASSET_BATCHES:
        from tech_connector.game_engine.assets.asset_batch_readback import review_publication

        review = review_publication(project_root, op.split(".", 1)[1], params, (baseline or {}).get("publication_id"))
        kind, version, read = _CreationCheck, "garden.creation.v1", review.read
    elif op in _NEW_RECORDS:
        from tech_connector.game_engine.integration.manifest_readback import CollectionPlan
        review = CollectionPlan(project_root, op.split(".", 1)[1], params, (baseline or {}).get("publication_id"))
        kind, read = _CreationCheck, review.read
    check = kind(StateReader(version, None, read), {"write_args":args}, project_root)
    if op in _ASSET_BATCHES | _REIMPORTS | _NEW_RECORDS:
        check.review = review
    check.baseline = baseline
    if preparing:
        reviewed = copy.deepcopy(check.baseline)
        check.capture()
        if reviewed is not None and not same_value(reviewed, check.baseline):
            raise ValueError("Document expectations changed. Prepare a new review.")
        versions[action["id"]] = check.baseline
    # Direct submissions have no earlier review. The dispatcher captures
    # these versions just before execution and persists them in the journal.
    check.contract["versions"] = copy.deepcopy(check.baseline)
    return check


def _registered_state_checks(graph, engine, context, project_root):
    """Discover opt-in measurement pairs from registered adapters, without calling them."""
    import math
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    from .request_postconditions import _read

    checks = {}
    versions = copy.deepcopy(graph.get("reviewed_document_versions", {}))
    if not isinstance(versions, dict):
        raise ValueError("Invalid document review.")
    documents = set()
    destinations = set()
    for action in graph["actions"]:
        if action.get("type") != "execute_dcc" or not action.get("requires_approval"):
            continue
        args = action["args"]
        host = args["host"]
        package = (args["operation"] in _EXPORTS and (args["operation"] == "editor.export_assets"
                   or args.get("params", {}).get("operation") == "export"))
        if host == "tech_connector" and (args["operation"] in _COLLECTIONS | _MANIFESTS | _ASSET_BATCHES | _REIMPORTS | _NEW_RECORDS or package):
            documents.add(action["id"])
            check = _document_check(action, project_root, versions, context is None)
            if isinstance(check, _CreationCheck):
                outputs = set(check.review.documents) | set(getattr(check.review, "sources", {}))
                if destinations.intersection(outputs):
                    raise ValueError("Multiple writes reserve the same output. Review distinct destinations.")
                destinations.update(outputs)
            checks[action["id"]] = check
            continue
        writer = registered_dcc_operation(host, args["operation"])
        declared = getattr(writer, "invocation_contract", None) or {}
        binding = declared.get("translation_inspection")
        registered = declared.get("edit_inspection")
        if registered and host == "tech_connector":
            from .execution_contracts import inspection_inputs
            op = registered["operation"]
            observer = registered_dcc_operation(host, op)
            params = inspection_inputs(registered, args.get("params") or {})
            if (not observer or observer.mutates_project is not False or observer.context_read_safe is not True
                    or any(binding_sites(action)) or not params or set(params) != {"asset_id","operation"}
                    or not isinstance(params["asset_id"],str) or not params["asset_id"].strip()
                    or args["operation"] != "editor." + params["operation"]):
                raise ValueError("The inspector must bind the exact saved edit and asset identity.")
            query = {"host":host, "operation":op, "params":params}
            reader = StateReader("garden.edit.v1", lambda p:p["asset_id"],
                                 lambda q=query: _read(engine, graph, context, q, True))
            checks[action["id"]] = _SavedEditCheck(reader, {
                "reader":reader.version, "query":query, "write_args":copy.deepcopy(args)}, project_root=project_root)
            continue
        inventory = declared.get("actor_inspection")
        if inventory and host == "tech_connector":
            op = inventory["operation"]
            observer = registered_dcc_operation(host, op)
            level_id = args.get("params", {}).get("level_asset_id")
            if (not observer or observer.mutates_project is not False or observer.context_read_safe is not True
                    or any(binding_sites(action)) or not isinstance(level_id, str) or not level_id.strip()):
                raise ValueError("Actor edits require a saved level and a trusted inventory reader.")
            query = {"host":host, "operation":op, "params":{"level_asset_id":level_id, "field":"actor_inventory"}}
            reader = StateReader("garden.actors.v1", lambda p:p["level_asset_id"],
                                 lambda q=query: _read(engine, graph, context, q, True))
            checks[action["id"]] = _ActorInventoryCheck(reader, {
                "reader":reader.version, "query":query, "write_args":copy.deepcopy(args)})
            continue
        level = declared.get("transform_inspection")
        if level and host == "tech_connector":
            op = level["operation"]
            observer = registered_dcc_operation(host, op)
            params = args.get("params") or {}
            actors = _packet(params.get("actor_ids"))
            if (not observer or observer.mutates_project is not False or observer.context_read_safe is not True
                    or any(binding_sites(action)) or not isinstance(actors, list) or not actors
                    or not all(isinstance(k,str) and k.strip() for k in actors)
                    or len(actors) != len(set(actors)) or not params.get("level_asset_id")):
                raise ValueError("Level edits require explicit actor IDs and an independent transform reader.")
            query = {"host":host, "operation":op, "params":{"level_asset_id":params["level_asset_id"],
                     "actor_ids":copy.deepcopy(actors), "field":"transforms"}}
            reader = StateReader("garden.transforms.v1", lambda p:p["actor_ids"],
                                 lambda q=query: _read(engine, graph, context, q, True))
            checks[action["id"]] = _SavedEditCheck(reader, {
                "reader":reader.version, "query":query, "write_args":copy.deepcopy(args)})
            continue
        if not binding:
            continue
        operation = binding["operation"]
        observer = registered_dcc_operation(host, operation)
        field = binding["target_parameter"]
        params = args.get("params") or {}
        targets, vector = _packet(params.get(field)), _packet(params.get("translation"))
        if (not observer or observer.mutates_project is not False or observer.context_read_safe is not True
                or any(binding_sites(action)) or not isinstance(targets, list) or not targets
                or any(not isinstance(v, str) or not v.strip() for v in targets)
                or len(set(targets)) != len(targets) or type(params.get("relative", True)) is not bool
                or params.get("select_after") or not isinstance(vector, list) or len(vector) != 3
                or any(type(v) not in (int, float) or not math.isfinite(v) for v in vector)):
            raise ValueError("Translation requires distinct, explicit targets and a read-only transform inspector.")
        query = {"host": host, "operation": operation, "params": {field: copy.deepcopy(targets)}}
        if "session_port" in args:
            query["session_port"] = args["session_port"]
        version = "transform.translation.v1"
        reader = StateReader(version, lambda p, k=field: p[k],
                             lambda q=query: _read(engine, graph, context, q, True))
        checks[action["id"]] = _TranslationCheck(reader, {
            "reader":version, "query":query, "write_args":copy.deepcopy(args), "count":None if binding.get("derived_targets") else len(targets)})
    if versions and documents != set(versions):
        raise ValueError("The reviewed documents no longer match the actions.")
    if documents and context and not same_value(context.policy.get("reviewed_document_versions") or {}, versions):
        raise ValueError("Document versions differ from the approved review.")
    if versions:
        graph["reviewed_document_versions"] = versions
    return checks


def check_mcp_config(snapshot, trusted_path):
    """Bind the explicitly reviewed server file. Never resolve ambient UI defaults."""
    if not trusted_path or str(trusted_path) != snapshot.get("config"):
        raise ValueError("The MCP server configuration must be selected by the caller.")
    path = Path(trusted_path)
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError("MCP recovery requires an explicit local configuration file.")
    current = _measure_file(path.parent, str(path))
    if current["state"]["sha256"] != snapshot.get("config_sha256"):
        raise ValueError("The MCP server configuration changed after review.")


def _mcp_state_reader(graph, key, pair, engine, context):
    """A restartable MCP write requires an exact target and session-bearing state read."""
    from .request_postconditions import _read_state
    from .submission_recovery import _target

    snapshot = graph.get("host_session_snapshot") or {}
    if (not isinstance(pair, dict) or snapshot.get("host") != "mcp"
            or not all(isinstance(snapshot.get(k), str) and snapshot[k].strip()
                       for k in ("server", "session_id", "config", "config_sha256"))
            or not isinstance(pair.get("target_fields"), dict) or len(pair["target_fields"]) != 1):
        raise ValueError(f"{key}: require one approved MCP reader and pinned server, session and configuration.")
    query = pair["read_args"]
    if (query.get("server") != snapshot["server"]
            or not isinstance(query.get("arguments"), dict)):
        raise ValueError("The MCP inspection does not match the reviewed connection.")
    field = next(iter(pair["target_fields"]))

    def read(*, target, project_root, session, port):
        check_mcp_config(snapshot, context.policy.get("mcp_config_path"))
        data = _packet(_read_state(engine, graph, context, query, True, "mcp_read_tool"))
        check_mcp_config(snapshot, context.policy.get("mcp_config_path"))
        if not isinstance(data, dict) or data.pop("session_id", None) != session["session_id"]:
            raise ValueError("The MCP observation came from a different session.")
        return data

    return StateReader("mcp.structured.v1", lambda values: _target(values, field), read)


def bind_state_checks(graph, contracts, project_root, readers=None, *, discover=False, engine=None, context=None,
                      readbacks=None):
    """Validate separate review material, without invoking live readers during planning."""
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation

    graph.pop("_state_checks", None)
    if contracts is None:
        contracts = {}
    if not isinstance(contracts, dict):
        raise ValueError("State contracts must be keyed by write ID.")
    checks = _registered_state_checks(graph, engine, context, project_root) if discover else {}
    actions = {item["id"]: item for item in graph["actions"]}
    for key, raw in contracts.items():
        action = actions.get(key, {})
        args = action.get("args") or {}
        host, operation = args.get("host"), args.get("operation")
        spec = _packet(raw)
        is_mcp = action.get("type") == "mcp_call_tool"
        if (action.get("type") not in {"execute_dcc", "mcp_call_tool"} or not action.get("requires_approval")
                or not isinstance(spec, dict) or any(binding_sites(action))
                or set(spec) != {"write_args", "target", "reader", "before", "before_revision", "after"}
                or not same_value(args, spec["write_args"])):
            raise ValueError(f"{key}: state review must bind the exact concrete writer.")
        if is_mcp:
            if spec["reader"] != "mcp.structured.v1":
                raise ValueError("MCP recovery requires a structured readback.")
            # These criteria are owned by the caller, never the proposed graph.
            from .submission_recovery import approved_readbacks
            if key not in approved_readbacks(graph, readbacks or {}):
                raise ValueError(f"{key}: missing independently reviewed MCP reader.")
        else:
            descriptor = registered_dcc_operation(host, operation)
            if not descriptor or not descriptor.mutates_project:
                raise ValueError(f"{key}: expected a registered writer.")
            from .dcc_argument_schema_service import executable_argument_contract
            _, wrapper = executable_argument_contract(host, descriptor)
            if wrapper.get("status") in {"manual_handoff", "mismatch", "unresolved"}:
                raise ValueError(f"{key}: a state reader cannot enable an unavailable implementation.")
        for field in ("target", "before_revision", "reader"):
            if not isinstance(spec[field], str) or not spec[field].strip():
                raise ValueError(f"{key}: missing reviewed {field}.")
        old, new = _meaningful(spec["before"]), _meaningful(spec["after"])
        if (not old and not same_value(spec["before"], {"exists": False})
                or not new and not same_value(spec["after"], {"exists": False})
                or same_value(old, new)):
            raise ValueError(f"{key}: require a substantive, independently specified state transition.")
        params = copy.deepcopy(args.get("params") or {})
        if is_mcp:
            reader = _mcp_state_reader(graph, key, readbacks[key], engine, context)
            params = copy.deepcopy(args.get("arguments") or {})
        elif spec["reader"] == _FILE_READER:
            field = _OUTPUT_PATHS.get((host, operation))
            scene = (host, operation) == ("godot", "scene.save")
            if not (field or scene):
                raise ValueError(f"{key}: no declared output file for this operation.")
            _project_target(project_root, spec["target"])
            for row in (spec["before"], spec["after"]):
                if row is spec["before"] and same_value(row, {"exists": False}):
                    if spec["before_revision"] != "absent":
                        raise ValueError("Missing file requires an absent revision.")
                    continue
                digest = row.get("sha256")
                if (set(row) != {"size", "sha256"} or type(row["size"]) is not int
                        or row["size"] < (1 if row is spec["after"] else 0)
                        or not isinstance(digest, str) or len(digest) != 64
                        or set(digest) - set("0123456789abcdef")):
                    raise ValueError("File evidence requires exact size and SHA-256.")
            if scene:
                path = _scene_path(project_root, graph.get("host_session_snapshot") or {})
                reader = StateReader(_FILE_READER, lambda values, path=path: path, _read_file)
            else:
                reader = StateReader(_FILE_READER, lambda values, name=field: values.get(name), _read_file)
        elif spec["reader"] == _GARDEN_READER:
            if host != "tech_connector":
                raise ValueError("Garden asset evidence is restricted to native operations.")
            reader = _garden_reader(descriptor, spec)
        else:
            reader = (readers or {}).get((host, operation))
        if (not isinstance(reader, StateReader) or reader.version != spec["reader"]
                or not callable(reader.read) or not callable(reader.target_for)):
            raise ValueError(f"{key}: the reviewed independent reader is unavailable.")
        try:
            target = reader.target_for(params)
        except Exception as exc:
            raise ValueError(f"{key}: could not bind the reviewed target.") from exc
        if not isinstance(target, str) or target != spec["target"]:
            raise ValueError(f"{key}: the observed target differs from the reviewed writer.")
        review = StateCheck(reader, spec, project_root, copy.deepcopy(graph.get("host_session_snapshot") or {}),
                            (graph.get("dcc_session_ports") or {}).get(host))
        if (host, operation) == ("godot", "scene.save") and spec["reader"] == _FILE_READER:
            review = _SceneSaveCheck(reader, spec, review)
        if key in checks:
            checks[key].reviewed = review
            checks[key].contract["additional_review"] = spec
        else:
            checks[key] = review
    if checks:
        graph["_state_checks"] = {key: fingerprint(row.contract) for key, row in checks.items()}
    return checks
