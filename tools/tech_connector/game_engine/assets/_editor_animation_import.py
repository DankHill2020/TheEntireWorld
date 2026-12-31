"""Resolve animation targets, inspect imported clips and retarget incompatible assets."""

from __future__ import annotations

from copy import deepcopy
import logging
from typing import Any, Mapping

from .asset_batch_readback import Review, _conversion_inputs, _key, publish


def resolve_animation_target(editor, target_hint):
    supported = {"tc.skeletal_mesh", "tc.skeleton", "tc.animation_controller"}
    records = [record for record in editor.database.list_assets() if record.asset_type in supported]
    hint = str(target_hint or "").strip().casefold()
    if hint:
        matched = [record for record in records if hint in record.asset_id.casefold()
                   or hint in record.source_path.stem.casefold()
                   or hint in str(record.source_path).casefold()]
        if len(matched) != 1:
            raise ValueError(f"Animation target '{target_hint}' resolved {len(matched)} assets; provide a unique hint.")
        seed = matched[0]
    elif len(records) == 1:
        seed = records[0]
    else:
        raise ValueError(f"Animation target requires a unique hint; found {len(records)} candidate assets.")
    try:
        seed_values = editor.properties(seed.asset_id)
    except Exception:
        seed_values = {}
    skeleton_id = seed.asset_id if seed.asset_type == "tc.skeleton" else str(
        seed_values.get("skeleton_id") or seed_values.get("skeleton_asset_id") or ""
    )
    def owned(record: Any) -> bool:
        try:
            values = editor.properties(record.asset_id)
        except Exception:
            return False
        return str(values.get("skeleton_id") or values.get("skeleton_asset_id") or "") == skeleton_id
    mesh = seed if seed.asset_type == "tc.skeletal_mesh" else next(
        (record for record in records if record.asset_type == "tc.skeletal_mesh" and owned(record)), None,
    )
    controller = seed if seed.asset_type == "tc.animation_controller" else next(
        (record for record in records if record.asset_type == "tc.animation_controller" and owned(record)), None,
    )
    return {
        "schema": "tech_connector.animation_target.v1", "resolved": True,
        "seed_asset_id": seed.asset_id, "skeletal_mesh_id": mesh.asset_id if mesh else "",
        "skeleton_id": skeleton_id, "animation_controller_id": controller.asset_id if controller else "",
    }


def inspect_imported_animation_pipeline(
    editor, imported_asset_ids, *, target_skeleton_id, target_skeletal_mesh_id,
):
    if target_skeleton_id:
        target = editor.database.asset(str(target_skeleton_id))
        if target is None or target.asset_type != "tc.skeleton":
            raise ValueError(f"Target Skeleton is unavailable: {target_skeleton_id}")
    if target_skeletal_mesh_id and editor.database.asset(str(target_skeletal_mesh_id)) is None:
        raise ValueError(f"Target Skeletal Mesh is unavailable: {target_skeletal_mesh_id}")
    animation_types = {
        "tc.animation_clip", "tc.animation_take", "tc.animation_montage",
        "tc.additive_animation", "tc.animation_layer_stack", "tc.camera_animation",
    }
    assets = []
    missing = []
    for asset_id in dict.fromkeys(str(value) for value in imported_asset_ids if str(value)):
        record = editor.database.asset(asset_id)
        if record is None:
            missing.append(asset_id)
            continue
        if record.asset_type not in animation_types:
            continue
        values = editor.properties(asset_id)
        skeleton_id = str(values.get("skeleton_id") or values.get("skeleton_asset_id") or "")
        duration = float(values.get("duration_seconds") or values.get("duration") or 0.0)
        sample_rate = float(values.get("sample_rate") or values.get("frame_rate") or 0.0)
        compatible = not target_skeleton_id or skeleton_id == str(target_skeleton_id)
        assets.append({
            "asset_id": asset_id, "asset_type": record.asset_type,
            "source_path": str(record.source_path), "skeleton_id": skeleton_id,
            "duration_seconds": duration, "sample_rate": sample_rate,
            "frame_count": max(0, int(round(duration * sample_rate))),
            "root_motion": deepcopy(dict(values.get("root_motion") or {})),
            "compatible": compatible,
            "compatibility_reason": "matching_skeleton" if compatible else "skeleton_mismatch",
        })
    return {
        "schema": "tech_connector.animation_pipeline_compatibility.v1",
        "imported_asset_ids": [str(value) for value in imported_asset_ids],
        "animation_asset_ids": [row["asset_id"] for row in assets],
        "target_skeleton_id": str(target_skeleton_id),
        "target_skeletal_mesh_id": str(target_skeletal_mesh_id),
        "assets": assets, "missing_asset_ids": missing,
        "compatible_count": sum(row["compatible"] for row in assets),
        "retarget_required_count": sum(not row["compatible"] for row in assets),
        "read_only": True,
    }


class _RetargetBatch(Review):
    """Reserve and publish complete clip documents in one registry transaction."""

    def __init__(self, service, inputs):
        self._initialize(
            service.project_root, "retarget_imported_animations_if_needed", {},
            publication=None, database=service.database.database_path,
        )
        self.inputs = _conversion_inputs(self.root, self.database, inputs)
        self.operations = service.operations

    def check_inputs(self):
        if self.inputs != _conversion_inputs(self.root, self.database, self.inputs):
            raise ValueError("An animation input changed before retargeting finished.")

    def stage_clip(self, folder, source, values):
        from .animation_asset_service import ANIMATION_CLIP_SCHEMA, _asset_references, validate_animation_clip
        from .asset_operations_service import _safe_asset_name

        errors = [issue.message for issue in validate_animation_clip(values) if issue.severity == "error"]
        if errors:
            raise ValueError("Retargeted clip is invalid: " + "; ".join(errors))
        name = _safe_asset_name(source.source_path.name.split(".")[0] + "_Retargeted")
        kind = "tc.animation_clip"
        descriptor = self.operations.registry.require(kind)
        if not descriptor.creatable:
            raise ValueError(f"{descriptor.display_name} assets must be imported.")
        extension = descriptor.extensions[0] if descriptor.extensions else ".tcasset"
        path = self.operations._project_destination(folder, name + extension)
        if path in self.documents:
            raise ValueError(f"Multiple clips would create the same retargeted asset: {path.name}")
        edges = sorted(
            (key, role) for key, role in _asset_references(kind, values)
            if self.operations.database.asset(key) is not None
        )
        document = {"schema": ANIMATION_CLIP_SCHEMA, "type_id": kind, "name": name, "properties": values}
        self.documents[path] = (document, {}, edges)
        return _key(self.publication, path)

    def recover(self):
        """Reclaim only this interrupted reservation. Never delete registered or changed clips."""
        from .asset_batch_recovery import _restore_unregistered

        with self.operations.database.recovery_batch() as batch:
            intent = dict(batch.pending_asset_sets()).get(self.publication)
            if intent is not None:
                if not batch.finish_asset_set(self.publication, intent):
                    raise RuntimeError("The clip reservation changed during recovery.")
                _restore_unregistered(self.root, batch, self.publication, intent)
                return "restored"
            if batch.publication_revision(self.publication):
                return "committed"
            return "no_reservation"

    def save(self):
        from tech_connector.services.state_inspection import _file_identity
        from ..integration.native_editor_undo_service import NativeEditorUndoJournal

        database = self.operations.database
        # Native dispatch already records its own checkpoint and registrations.
        journal = NativeEditorUndoJournal(self.root, database)
        tracked = getattr(database._capture, "assets", None) is not None
        token = "" if tracked else journal.begin("native." + self.method, {})
        try:
            with self.guard():
                records = publish(database, self.documents)
            if token:
                states = {item.asset_id: journal.expected_state(item.asset_id) for item in records.values()}
                self.confirm()
                journal.commit(token, created=states.keys(), expected_states=states)
                # Retain identities rather than all animation curves on the undo stack.
                files = self.published

                def undo():
                    if any(_file_identity(path) != revision for path, revision in files.items()):
                        raise ValueError("A retargeted clip or sidecar was replaced. Inspect it before undoing.")
                    return journal.undo(token)

                self.operations._remember_undo("Retarget animation clips", undo)
        except BaseException as exc:
            details = {
                "publication": self.publication,
                "asset_ids": [_key(self.publication, path) for path in self.documents],
                "paths": [str(path) for path in self.documents],
                "undo_token": token,
            }
            try:
                details["status"] = self.recover()
                if token and details["status"] != "committed":
                    journal.discard(token)
                    details["undo_token"] = ""
            except Exception as cleanup_error:
                details["status"] = "inspection_required"
                details["error"] = f"{type(cleanup_error).__name__}: {cleanup_error}"
            exc.retarget_recovery = details
            if details["status"] in {"inspection_required", "committed"}:
                message = (
                    f"Inspect retargeting publication {self.publication} before retrying. "
                    + details.get("error", "The clips were already committed.")
                )
                if hasattr(exc, "add_note"):
                    exc.add_note(message)
                logging.getLogger(__name__).error(message)
            raise


def retarget_imported_animations_if_needed(
    editor, compatibility_report, *, target_skeleton_id, output_folder, retargeter_asset_id,
):
    report = dict(compatibility_report or {})
    target_id = str(target_skeleton_id or report.get("target_skeleton_id") or "")
    target = editor.database.asset(target_id) if target_id else None
    if target is None or target.asset_type != "tc.skeleton":
        raise ValueError("A valid target Skeleton is required to retarget imported animation.")
    if retargeter_asset_id:
        retargeter = editor.database.asset(str(retargeter_asset_id))
        if retargeter is None or retargeter.asset_type not in {"tc.ik_retargeter", "tc.retarget_profile"}:
            raise ValueError(f"Retargeter is unavailable or incompatible: {retargeter_asset_id}")
    rows = [dict(row) for row in report.get("assets") or () if isinstance(row, Mapping)]
    inputs = {target_id, *(str(row.get("asset_id") or "") for row in rows)}
    if retargeter_asset_id:
        inputs.add(str(retargeter_asset_id))
    batch = _RetargetBatch(editor.animation, inputs)
    created: list[str] = []
    preserved: list[str] = []
    results = []
    for row in rows:
        source_id = str(row.get("asset_id") or "")
        source = editor.database.asset(source_id)
        if source is None or source.asset_type != "tc.animation_clip":
            raise ValueError(f"Retargeting currently requires a native Animation Clip: {source_id}")
        values = editor.animation.properties(source_id)
        if str(values.get("skeleton_id") or values.get("skeleton_asset_id") or "") == target_id:
            preserved.append(source_id)
            results.append({"source_asset_id": source_id, "asset_id": source_id, "action": "preserved"})
            continue
        values["skeleton_id"] = target_id
        values["source"] = {
            **dict(values.get("source") or {}), "retargeted_from_asset_id": source_id,
            "retargeter_asset_id": str(retargeter_asset_id),
        }
        values["retargeting"] = {
            **dict(values.get("retargeting") or {}), "target_skeleton_id": target_id,
            "retargeter_asset_id": str(retargeter_asset_id), "status": "retargeted",
        }
        clip_id = batch.stage_clip(output_folder, source, values)
        created.append(clip_id)
        results.append({"source_asset_id": source_id, "asset_id": clip_id, "action": "retargeted"})
    if created:
        batch.save()
    else:
        batch.check_inputs()
    return {
        "schema": "tech_connector.animation_pipeline_retarget.v1",
        "asset_id": created[0] if created else (preserved[0] if preserved else ""),
        "animation_asset_ids": [row["asset_id"] for row in results],
        "created_asset_ids": created, "preserved_asset_ids": preserved,
        "target_skeleton_id": target_id, "results": results,
    }


def report_animation_pipeline_assets(
    editor, imported_asset_ids, animation_asset_ids, *, target_skeleton_id,
    target_animation_controller_id,
):
    all_ids = list(dict.fromkeys(
        [str(value) for value in imported_asset_ids] + [str(value) for value in animation_asset_ids]
    ))
    rows = []
    for asset_id in all_ids:
        record = editor.database.asset(asset_id)
        values = editor.properties(asset_id) if record is not None else {}
        rows.append({
            "asset_id": asset_id, "exists": record is not None,
            "asset_type": record.asset_type if record else "",
            "source_path": str(record.source_path) if record else "",
            "saved": bool(record and record.source_path.is_file()),
            "revision": record.revision if record else 0,
            "skeleton_id": str(values.get("skeleton_id") or values.get("skeleton_asset_id") or ""),
        })
    controller = editor.database.asset(str(target_animation_controller_id)) if target_animation_controller_id else None
    controller_values = editor.properties(controller.asset_id) if controller is not None else {}
    return {
        "schema": "tech_connector.animation_pipeline_report.v1",
        "target_skeleton_id": str(target_skeleton_id),
        "target_animation_controller_id": str(target_animation_controller_id),
        "controller_exists": controller is not None,
        "controller_skeleton_id": str(controller_values.get("skeleton_id") or ""),
        "assets": rows, "asset_count": len(rows),
        "missing_asset_ids": [row["asset_id"] for row in rows if not row["exists"]],
        "saved_count": sum(row["saved"] for row in rows), "read_only": True,
    }
