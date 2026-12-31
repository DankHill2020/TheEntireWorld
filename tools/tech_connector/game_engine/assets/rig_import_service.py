"""Review and save a captured rig as one recoverable project change."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict
from graphlib import TopologicalSorter
from pathlib import Path
from typing import Mapping

from tech_connector.services.state_inspection import _project_target

from .asset_batch_readback import (
    Review, _bytes, _conversion_inputs, _hash, _key, active_review, publish,
)
from .asset_database_service import AssetDatabase
from .asset_operations_service import _safe_asset_name
from .asset_schema_service import default_asset_properties
from .asset_type_registry import builtin_asset_type_registry
from .rig_asset_service import (
    RIG_ASSET_SCHEMA, _describe_rig, _portable_rig, _rig_links, validate_rig_asset,
)

METHOD = "ingest_dcc_rig"
ROW_FIELDS = (
    "joints", "controls", "control_shapes", "constraints", "constraint_connections",
    "deformers", "deformer_connections", "corrective_shapes", "corrective_drivers",
    "poses", "test_poses", "modules", "custom_attributes", "unsupported_nodes",
    "blend_shapes", "pose_space_deformers", "muscles", "specialist_assets",
)
PACKETS = ("facial_rig", "body_rig", "retarget_profile")
CAPTURE_FIELDS = frozenset(ROW_FIELDS + PACKETS + (
    "schema", "name", "rig_mapping_identity", "mapping", "mapping_confidence",
    "root_node", "unmapped_nodes", "control_colors", "deformer_evaluation_order",
    "blend_shape_evaluation_order", "evaluation_order", "base_mesh_asset_id",
    "base_mesh_vertex_count", "vertex_count", "axis_conventions", "capture_metadata",
    "neutral_pose", "measurements",
))


def _check_capture(document, reviewed):
    if not isinstance(document, Mapping):
        raise ValueError("Supply a captured rig document.")
    if reviewed and set(document) - CAPTURE_FIELDS:
        raise ValueError("Unsupported rig fields: " + ", ".join(sorted(set(document) - CAPTURE_FIELDS)))
    for key in ROW_FIELDS:
        rows = document.get(key, ())
        if not isinstance(rows, (list, tuple)) or not all(isinstance(row, Mapping) for row in rows):
            raise ValueError(f"Each entry in {key} must be a complete rig record.")
    for specialist in document.get("specialist_assets", ()):
        if not isinstance(specialist.get("properties"), Mapping) or not specialist.get("type_id"):
            raise ValueError("Expected a specialist asset type and properties.")
    for key in PACKETS + ("capture_metadata", "mapping", "rig_mapping_identity"):
        if key in document and not isinstance(document[key], Mapping):
            raise ValueError(f"Invalid {key} document.")
    if document.get("capture_metadata", {}).get("truncated"):
        raise ValueError("Capture the complete rig before importing it.")

    owners = {}
    for key in ("joints", "controls"):
        for index, row in enumerate(document.get(key, ())):
            for field in ("name", "id", "native_id"):
                value = row.get(field)
                if value:
                    owners.setdefault(str(value), set()).add((key, index))

    def resolve(key):
        if not isinstance(key, str) or len(owners.get(key, ())) != 1:
            raise ValueError(f"Unresolved or ambiguous rig member: {key!r}")

    if document.get("root_node"):
        resolve(document["root_node"])
    for control in document.get("controls", ()):
        if control.get("target"):
            resolve(control["target"])
    if not reviewed:
        return
    if not owners:
        raise ValueError("A reviewed rig requires captured joints or controls.")
    for key in document.get("mapping", {}).values():
        resolve(key)
    for module in document.get("modules", ()):
        for key in module.get("nodes", ()):
            resolve(key)
    for key in document.get("neutral_pose", {}):
        resolve(key)
    for pose in document.get("poses", ()):
        for key in pose.get("controls", {}):
            resolve(key)


def _require_preserved(original, saved, location):
    """Check source data in the reverse projection, allowing authored defaults."""
    if isinstance(original, Mapping) and isinstance(saved, Mapping):
        for key, value in original.items():
            if key not in saved:
                raise ValueError(f"Lost rig field: {location}.{key}")
            _require_preserved(value, saved[key], f"{location}.{key}")
    elif isinstance(original, (tuple, list)) and isinstance(saved, (tuple, list)) and len(original) == len(saved):
        for i, (a, b) in enumerate(zip(original, saved)):
            _require_preserved(a, b, f"{location}[{i}]")
    elif _bytes(original) != _bytes(saved):
        raise ValueError(f"Rig capture did not round-trip: {location}")


def _check_projection(document, receipt, staged):
    """Compare the requested hierarchy and all companion data before reserving a path."""
    root = receipt.rig_definition_asset_id
    if not staged or tuple(staged) != receipt.asset_ids or staged[root]["type_id"] != "tc.rig_definition":
        raise ValueError("The rig inventory changed during conversion.")
    if staged[root]["name"] != _safe_asset_name(document.get("name") or "ConvertedRig"):
        raise ValueError("The rig name changed during conversion.")
    definition = staged[root]["properties"]
    if definition["source_asset_id"] != receipt.source_asset_id:
        raise ValueError("Rig provenance changed during conversion.")
    for key, payload in staged.items():
        if key != root and payload["properties"].get("rig_definition_asset_id") != root:
            raise ValueError("A companion asset belongs to a different rig.")
    projected = _portable_rig(root, staged[root]["name"],
                              lambda key: staged[key]["type_id"], lambda key: staged[key]["properties"])
    for field in CAPTURE_FIELDS.intersection(document):
        if field in {"schema", "name", "base_mesh_asset_id", "base_mesh_vertex_count",
                     "vertex_count", "blend_shape_evaluation_order"}:
            continue
        value = document[field]
        if field in {"test_poses", "capture_metadata"} and not value:
            continue  # Empty tests request a generated neutral pose and a control sweep.
        if field in PACKETS + ("blend_shapes", "muscles", "pose_space_deformers") and not value:
            continue
        if field == "mapping_confidence":
            value = float(value)
        if field in PACKETS or field in {"modules", "specialist_assets"}:
            # The back-link always names this import, even for an exported packet.
            value = deepcopy(value)
            for row in (value if isinstance(value, (tuple, list)) else [value]):
                fields = row["properties"] if field == "specialist_assets" else row
                if "rig_definition_asset_id" in fields:
                    fields["rig_definition_asset_id"] = root
                if field == "specialist_assets" and row.get("type_id") in {"tc.blend_shape_rig", "tc.pose_space_deformer"}:
                    fields["corrective_shape_set_asset_id"] = definition["corrective_shape_set_asset_id"]
        _require_preserved(value, projected.get(field), field)

    if not document.get("blend_shapes") and document.get("blend_shape_evaluation_order"):
        raise ValueError("Blend shape order requires captured blend shapes.")
    if document.get("blend_shapes"):
        counts = [document[k] for k in ("vertex_count", "base_mesh_vertex_count") if k in document]
        if any(isinstance(n, bool) or not isinstance(n, int) or n < 0 for n in counts) or len(set(counts)) > 1:
            raise ValueError("The rig has invalid or conflicting vertex counts.")
    for payload in staged.values():
        kind, values = payload["type_id"], payload["properties"]
        if kind in {"tc.corrective_shape_set", "tc.blend_shape_rig", "tc.pose_space_deformer", "tc.muscle_rig"}:
            if values.get("base_mesh_asset_id", "") != document.get("base_mesh_asset_id", ""):
                raise ValueError("The requested rig mesh was not preserved.")
        if kind == "tc.blend_shape_rig":
            if values.get("vertex_count") != int(document.get("vertex_count") or document.get("base_mesh_vertex_count") or 0):
                raise ValueError("The blend shape vertex count changed.")
            _require_preserved(document.get("blend_shape_evaluation_order", []), values["evaluation_order"], "blend shapes")


class RigImportReview(Review):
    """Reserve all identities before publication, including forward references."""

    def __init__(self, root, method, params, publication=None, database=None, *, reviewed=True):
        self._initialize(root, method, params, publication, database)
        if method != METHOD:
            raise ValueError("Unknown rig operation.")
        document = self.params["document"]
        _check_capture(document, reviewed)
        source_id = self.params["source_asset_id"]
        folder = self.root / Path(self.params.get("folder", "Assets/Rigging/Converted"))
        registry = builtin_asset_type_registry()
        staged, paths = {}, {}
        occupied = set()

        def stage(kind, name, *, properties):
            name = _safe_asset_name(name)
            suffix = registry.require(kind).extensions[0]
            path = _project_target(self.root, str(folder / (name + suffix)))
            key = _key(self.publication, path)
            if key in staged or str(path).casefold() in occupied:
                raise ValueError(f"Multiple rig records target {path.name}.")
            occupied.add(str(path).casefold())
            paths[key] = path
            schema = RIG_ASSET_SCHEMA if kind == "tc.rig_definition" else f"tech_connector.asset.{kind[3:]}.v1"
            staged[key] = {"type_id": kind, "schema": schema, "name": name, "properties": properties}
            return key

        self.receipt = _describe_rig(source_id, document, stage)
        if self.receipt.source_asset_id != source_id:
            raise ValueError("The selected rig source changed during conversion.")
        graph = TopologicalSorter()
        inputs = set()
        dependencies = {}
        for key, payload in staged.items():
            kind = payload["type_id"]
            values = default_asset_properties(kind)
            values.update(payload["properties"])
            payload["properties"] = values
            for issue in validate_rig_asset(kind, values):
                if issue.severity == "error":
                    raise ValueError("Invalid rig asset: " + issue.message)
            links = sorted(_rig_links(key, values))
            dependencies[key] = links
            graph.add(key, *(k for k, _ in links if k in staged))
            inputs.update(k for k, _ in links if k not in staged)
        if source_id not in inputs:
            raise ValueError("The rig needs a registered external source.")
        _check_projection(document, self.receipt, staged)
        self.inputs = _conversion_inputs(self.root, self.database, sorted(inputs), managed=True)
        with AssetDatabase.read_only_snapshot(self.database) as db:
            source = db.asset(source_id)
            if source is None:
                raise KeyError(f"Unknown source asset: {source_id}")
            metadata = document.get("capture_metadata", {})
            if "native_figure" in metadata:
                from ..authoring.figure_rig import preview_figure_rig

                if source.asset_type != "tc.level" or source_id != metadata.get("source_asset_id"):
                    raise ValueError("Select the saved figure level used for the preview.")
                expected = preview_figure_rig(metadata["native_figure"], metadata.get("links"), metadata.get("pose"),
                                              template_id=metadata.get("template_id", "parts"),
                                              project_root=self.root, database=db)
                if expected["source_asset_id"] != source_id or _bytes(expected["document"]) != _bytes(document):
                    raise ValueError("The figure or rig changed. Review the current pose again.")
                self.inputs.update(_conversion_inputs(self.root, self.database,
                                                      [key for key, _ in db.dependency_edges(source_id)], managed=True))
            elif "native_character" in metadata:
                from ..authoring.imported_character import verify_character_rig

                verify_character_rig(self.root, db, source_id, document)
            elif reviewed and source.asset_type not in {"tc.dcc_scene", "tc.usd_stage", "tc.usd_layer"}:
                raise ValueError("A reviewed import needs a captured scene or USD source.")
            expected_types = {
                "base_mesh": {"tc.skeletal_mesh", "tc.static_mesh", "tc.editable_mesh", "tc.mesh"},
                "skeleton": {"tc.skeleton"},
                "source_rig": {"tc.rig_definition"},
                "target_rig": {"tc.rig_definition"},
            }
            for links in dependencies.values():
                for key, role in links:
                    if role not in expected_types:
                        continue
                    if key in staged:
                        kind = staged[key]["type_id"]
                    else:
                        record = db.asset(key)
                        kind = record.asset_type if record else None
                    if kind not in expected_types[role]:
                        raise ValueError(f"Wrong rig input type for {role}: {kind}")
        self.documents = {paths[k]: (staged[k], {}, dependencies[k]) for k in graph.static_order()}
        self.conversion = asdict(self.receipt)
        self._approved = _hash(_bytes([self.expected(), self.conversion]))


def import_rig(service, source_id, document, folder):
    """Publish children and definition once, with registration in a single transaction."""
    review = active_review(METHOD, service.project_root)
    params = {"source_asset_id": source_id, "document": document, "folder": folder}
    batch = RigImportReview(service.project_root, METHOD, params, review.publication if review else None,
                            service.database.database_path, reviewed=review is not None)
    if review is None:
        _save_with_undo(service, batch)
    else:
        if review.inputs != batch.inputs or not review.matches_result(batch.conversion):
            raise ValueError("The rig source or approved inventory changed.")
        # Native dispatch already owns the checkpoint for this operation.
        with review.guard():
            publish(service.database, batch.documents)
    return batch.receipt


def _save_with_undo(service, batch):
    """Guard the entire set before removing any member during direct editor undo."""
    from ..integration.native_editor_undo_service import NativeEditorUndoJournal

    journal = NativeEditorUndoJournal(service.project_root, service.database)
    # Only new records belong to this checkpoint. The source and mesh are inputs.
    token = journal.begin("native." + METHOD, {})
    try:
        with batch.guard():
            records = publish(service.database, batch.documents)
    except BaseException:
        if batch.published is None:
            journal.discard(token)
        raise
    states = {item.asset_id: journal.expected_state(item.asset_id) for item in records.values()}
    batch.confirm()
    journal.commit(token, created=states.keys(), expected_states=states)

    def undo():
        batch.confirm()
        return journal.undo(token)

    service.operations._remember_undo("Import rig assets", undo)
