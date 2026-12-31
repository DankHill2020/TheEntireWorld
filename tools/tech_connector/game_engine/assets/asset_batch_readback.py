"""Verify a set of newly authored documents as one reviewed project change."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
from uuid import UUID, uuid4, uuid5

from tech_connector.services.state_inspection import _ANIMATION_IMPORTS, _ASSET_BATCHES, _CONVERSIONS, _SEQUENCE_IMPORTS

from .asset_database_service import AssetDatabase
from .asset_metadata_service import ASSET_METADATA_SCHEMA, _identity_fields, asset_metadata_path
from .asset_type_registry import builtin_asset_type_registry

_CURRENT = ContextVar("new_garden_documents", default=None)
SURFACES = "create_character_surface_materials"
CONTROL_RIG = "create_control_rig_from_asset"
FK_RIG = "build_modular_fk_control_rig"
IK_RIG = "create_verified_ik_rig"
RETARGET = "create_ik_retargeter_from_template"
PROTOTYPE = "prototype_gameplay_from_template"
SIMULATION = "ingest_simulation_products"
OPERATIONS = frozenset(key.removeprefix("editor.") for key in _ASSET_BATCHES)


def _bytes(value):
    return (json.dumps(value, allow_nan=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _hash(data):
    if not isinstance(data, (bytes, bytearray, memoryview)):
        from .asset_batch_recovery import StreamedFile
        if isinstance(data, StreamedFile):
            return data.sha256
    return hashlib.sha256(data).hexdigest()


def _key(publication, path):
    return "tc.asset." + uuid5(UUID(publication), path.name).hex


def _publication_keys(publication, paths):
    """Keep existing IDs for unique names. Disambiguate equal names by relative path."""
    from collections import Counter

    paths = tuple(paths)
    counts = Counter(path.name for path in paths)
    keys = {path: _key(publication, path) for path in paths}
    if len(counts) != len(paths):
        base = Path(os.path.commonpath([path.parent for path in paths]))
        for path in paths:
            if counts[path.name] > 1:
                relative = path.relative_to(base).as_posix()
                keys[path] = "tc.asset." + uuid5(UUID(publication), "relative.v2\0" + relative).hex
    if len(set(keys.values())) != len(paths):
        raise ValueError("Overlapping document identities in one publication.")
    return keys


def _index_fields(path, metadata):
    return {**metadata, "identity_schema": ASSET_METADATA_SCHEMA,
            "metadata_sidecar": path.name + ".tcmeta"}


def _rig_document(method, params):
    """Project a self-contained rig from the public authoring inputs before generation."""
    from .asset_schema_service import merge_asset_properties
    from .character_surface_material_service import default_character_surface_material_set

    if any(params.get(key) for key in ("rig_definition_asset_id", "blend_shape_deformer_id",
                                       "base_mesh_asset_id", "corrective_shape_set_asset_id")):
        raise ValueError("Linked rig creation requires a review of each referenced asset.")
    name = params["name"]
    if method == "create_facs_facial_rig":
        from ..authoring.facs_facial_rig_service import build_facs_facial_rig
        kind = "tc.facial_rig"
        values = build_facs_facial_rig(
            rig_id=name, controls=params.get("controls"), correctives=params.get("correctives", ()),
            oral_cavity_profile=params.get("oral_cavity_profile"))
        fields = {key: values[key] for key in ("controls", "solver", "correctives", "corrective_joint_rig",
                                               "oral_cavity_profile", "blend_shape_deformer_id", "fallback_policy")}
        fields.update(facs_schema=values["schema"], poses=[], rig_definition_asset_id="",
                      surface_material_profile=default_character_surface_material_set())
    elif method == "create_pose_space_deformer":
        from ..authoring.pose_space_deformer_service import build_pose_space_deformer
        kind = "tc.pose_space_deformer"
        deformer = build_pose_space_deformer(params["correctives"], deformer_id=name)
        fields = dict(rig_definition_asset_id="", base_mesh_asset_id="", corrective_shape_set_asset_id="",
                      deformers=[deformer])
    else:
        raise ValueError("Unknown reviewed authoring method.")
    return {"schema": "tech_connector.asset." + kind[3:] + ".v1", "type_id": kind,
            "name": name, "properties": merge_asset_properties(kind, fields)}


def _fk_controls(properties, params, bones):
    from .rig_asset_service import ordered_rig_bones

    include_root = params.get("include_root", True)
    if type(include_root) is not bool:
        raise ValueError("Choose whether to include root controls.")
    hierarchy = ordered_rig_bones(bones)
    labels = {name: "FK_" + name for name, parent, _ in hierarchy if parent or include_root}
    ids = {name: label.rstrip().replace(" ", "_") for name, label in labels.items()}
    if not labels or len(set(ids.values())) != len(labels):
        raise ValueError("Each requested bone must resolve to one distinct FK control.")
    controls = []
    for bone, parent, spec in hierarchy:
        if bone not in labels:
            continue
        pose = {}
        for attr, neutral in (("translation", [0.0] * 3), ("rotation", [0.0] * 3 + [1.0]), ("scale", [1.0] * 3)):
            pose[attr] = spec.get("reference_" + attr) or neutral
        controls.append({"id": ids[bone], "parent_id": ids.get(parent, ""), "name": labels[bone],
                         "shape": "circle", "type": "control", "color": [0.8, 0.3, 0.1], "default_value": pose})
        properties["graph"]["nodes"].append({
            "id": ids[bone], "title": labels[bone], "opcode": "control", "position": [0, 0],
            "inputs": [], "outputs": ["value:any"], "control_id": ids[bone]})
    properties.update(hierarchy=[], controls=controls)


def _gameplay_prototype(params, inputs, root):
    from tech_connector.services.state_inspection import inspect_garden_asset
    from .gameplay_class_service import _asset_references, gameplay_class_defaults, validate_gameplay_class

    template = params["template"].casefold().replace(" ", "_")
    options = params.get("parameters") or {}
    if template in {"stamina", "stamina_character", "sprint"}:
        if set(options) - {"sprint_action"}:
            raise ValueError("Unsupported stamina template parameters.")
        axis = options.get("sprint_action", "Sprint")
        if not isinstance(axis, str) or not axis.strip():
            raise ValueError("The sprint action must have a name.")
        props = gameplay_class_defaults(class_kind="character")
        props["components"].append({"id": "stamina", "type": "stamina", "name": "Stamina", "enabled": True,
                                    "parent_id": "root", "properties": {"archetype_asset_id": ""}})
        props["variables"] = [{"name": k, "default": 100.0, "type": "float", "replication": "replicated"}
                              for k in ("MaxStamina", "Stamina")]
        props["event_graph"].update(nodes=[
            {"id": "ReadSprint", "operation": "input.read_axis", "parameters": {"axis": axis}},
            {"id": "SpendStamina", "operation": "variable.add", "parameters": {"name": "Stamina", "amount": -1.0}},
        ], connections=[{"source": "ReadSprint", "source_pin": "value",
                         "target": "SpendStamina", "target_pin": "amount"}])
    elif template in {"actor", "character", "component", "pawn", "controller"}:
        if set(options) - {"components", "variables"}:
            raise ValueError("Unsupported Gameplay Class template parameters.")
        props = gameplay_class_defaults(class_kind=template)
        for key, items in options.items():
            if not isinstance(items, (list, tuple)) or not all(isinstance(item, dict) for item in items):
                raise ValueError("Gameplay components and variables must be lists of records.")
            if items:
                props[key] = list(items)
    else:
        raise ValueError("Unknown Gameplay Class template.")
    if any(issue.severity == "error" for issue in validate_gameplay_class(props)):
        raise ValueError("The proposed Gameplay Class does not validate.")
    edges = []
    for ref in sorted(_asset_references(props)):
        inputs[ref] = inspect_garden_asset(root, ref)
        edges.append((ref, "class_reference"))
    return {"name": params["name"], "type_id": "tc.gameplay_class", "properties": props,
            "schema": "tech_connector.asset.gameplay_class.v1"}, {}, edges


def _ik_document(method, params, inputs, root):
    from tech_connector.services.state_inspection import inspect_garden_asset
    from .asset_schema_service import merge_asset_properties
    from .rig_asset_service import (_chain_key, automatic_ik_chains, validate_ik_rig_properties,
                                    validate_ik_retargeter_properties)

    def properties(key, kind):
        if key not in inputs:
            inputs[key] = inspect_garden_asset(root, key)
        document = inputs[key]["state"]["document"]
        if document["type_id"] != kind:
            raise ValueError(f"Expected {kind} for {key}.")
        return document["properties"]

    def check_bones(skeleton, selected, chains, root_bone):
        from .rig_asset_service import ordered_rig_bones

        rows = ordered_rig_bones(properties(skeleton, "tc.skeleton").get("bones") or ())
        parents = {name: parent for name, parent, _ in rows}
        names = {row.get("name") or row.get("id") for row in selected}
        if (not names or not all(names) or len(names) != len(selected) or not names <= parents.keys()
                or root_bone and root_bone not in parents):
            raise ValueError("Resolve IK bones and root against the selected skeleton.")
        for chain in chains:
            start, end = chain.get("start_bone"), chain.get("end_bone")
            if start not in names or end not in names:
                raise ValueError("IK chain endpoints must belong to the selected skeleton.")
            if any(parents.values()):
                while end and end != start:
                    end = parents[end]
                if end != start:
                    raise ValueError("IK chain endpoints are on separate or reversed branches.")

    if method == IK_RIG:
        kind = "tc.ik_rig"
        skeleton = params["skeleton_id"]
        bones = properties(skeleton, "tc.skeleton").get("bones") or []
        selected = [item if isinstance(item, dict) else {"name": item} for item in params.get("bones", ())] or bones
        chains = list(params.get("chains") or automatic_ik_chains(selected))
        if not all(isinstance(row, dict) for row in chains):
            raise ValueError("Expected explicit chain records.")
        check_bones(skeleton, selected, chains, params.get("retarget_root"))
        props = {"skeleton_id": skeleton, "skeleton_bones": selected, "chains": chains,
                 "retarget_root": params.get("retarget_root", "")}
        edges = [(skeleton, "skeleton")]
        validator = validate_ik_rig_properties
    else:
        kind = "tc.ik_retargeter"
        template = properties(params["template_asset_id"], kind)
        source, target = params["source_ik_rig_id"], params["target_ik_rig_id"]
        mode = params.get("mapping_mode", "exact").casefold()
        if source == target or mode not in {"exact", "fuzzy"}:
            raise ValueError("The retargeter needs distinct rigs and a verifiable mapping mode.")
        chains = []
        for ref in (source, target):
            rig = properties(ref, "tc.ik_rig")
            check_bones(rig["skeleton_id"], rig.get("skeleton_bones") or [], rig["chains"], rig.get("retarget_root"))
            if any(issue.severity == "error" for issue in validate_ik_rig_properties(rig)):
                raise ValueError("Review invalid source or target rig chains.")
            names = {_chain_key(c["name"]): c["name"] for c in rig["chains"]}
            if not all(names) or len(names) != len(rig["chains"]):
                raise ValueError("Ambiguous chain names. Review the mapping before publishing.")
            chains.append(names)
        mappings = []
        for key, name in chains[0].items():
            if key in chains[1]:
                mappings.append({"source": name, "target": chains[1][key], "translation_mode": "scaled",
                                 "rotation_mode": "interpolated", "weight": 1.0})
        props = {k: template[k] for k in ("source_retarget_pose", "target_retarget_pose",
                                         "root_settings", "profiles") if k in template}
        props.update(source_ik_rig_id=source, target_ik_rig_id=target, chain_mapping=mappings)
        edges = sorted([(source, "source_ik_rig"), (target, "target_ik_rig")])
        validator = validate_ik_retargeter_properties
    props = merge_asset_properties(kind, props)
    if any(issue.severity == "error" for issue in validator(props)):
        raise ValueError("Review the proposed IK chains and mappings before publishing.")
    return {"type_id": kind, "name": params["name"], "schema": "tech_connector.asset." + kind[3:] + ".v1",
            "properties": props}, {}, edges


def _control_rig(method, inputs, params):
    from .asset_schema_service import merge_asset_properties

    source = inputs[params["source_asset_id"]]["state"]
    skeleton = next(key for key, info in inputs.items() if info["state"]["document"]["type_id"] == "tc.skeleton")
    name = params.get("name") or Path(source["path"]).stem + "_ControlRig"
    graph = {"nodes": [{"id": "OutputPose", "title": "Output Pose", "opcode": "output_pose",
                        "position": [560, 160], "inputs": ["pose:pose"], "outputs": []}], "connections": []}
    props = merge_asset_properties("tc.control_rig", {"skeleton_id": skeleton, "graph": graph})
    if method == FK_RIG:
        _fk_controls(props, params, inputs[skeleton]["state"]["document"]["properties"].get("bones") or ())
    return {"type_id": "tc.control_rig", "name": name, "schema": "tech_connector.asset.control_rig.v1",
            "properties": props}, {}, [(skeleton, "skeleton")]


def _intent(method, params, inputs=None, root=None):
    """Derive the complete expected output from the request, without calling an editor writer."""
    from .asset_operations_service import _safe_asset_name
    from .character_surface_material_service import SURFACE_PRESETS, default_character_surface_material_set
    from .material_asset_service import MATERIAL_SCHEMA, material_preset

    if method in (CONTROL_RIG, FK_RIG):
        doc, metadata, edges = _control_rig(method, inputs, params)
        if _safe_asset_name(doc["name"]) != doc["name"]:
            raise ValueError("Choose a portable name for the new Control Rig.")
        yield doc, metadata, edges
        return
    name = params.get("name")
    if not isinstance(name, str) or _safe_asset_name(name) != name:
        raise ValueError("Use an explicit portable asset name for reviewed creation.")
    if method in (IK_RIG, RETARGET):
        yield _ik_document(method, params, inputs, root)
        return
    if method == PROTOTYPE:
        yield _gameplay_prototype(params, inputs, root)
        return
    if method != SURFACES:
        yield _rig_document(method, params), {}, []
        return
    profile = default_character_surface_material_set(quality=params.get("quality", "cinematic"))
    if set(profile) - {"schema", "quality", "runtime"} != set(SURFACE_PRESETS):
        raise ValueError("The material role list differs from the character profile.")
    for role, preset in SURFACE_PRESETS.items():
        yield {
            "name": name + "_" + role.title().replace("_", ""), "type_id": "tc.material",
            "schema": MATERIAL_SCHEMA, "properties": {**material_preset(preset), **profile[role]},
        }, {"character_surface": role, "quality": profile["quality"]}, []


def _db_identity(path):
    info = path.stat()
    return [info.st_dev, info.st_ino]


def _document_data(doc, metadata, path, key):
    kind = doc["type_id"]
    if "source_bytes" in doc:
        if kind == "tc.level":
            return doc["source_bytes"], _identity_fields(path, key, kind)
        return doc["source_bytes"], _identity_fields(
            path, key, kind, "builtin:" + kind, metadata["importer_settings"])
    return _bytes(doc), _identity_fields(path, key, kind)


def _read_import(root, database, path, kind, key, digest, settings):
    """Pin the source, importer, identity, edges and sidecar when a project reuses an input."""
    from tech_connector.services.state_inspection import _file_identity, inspect_project_output
    from tech_connector.services.execution_journal import fingerprint

    sidecar = asset_metadata_path(path)
    initial = _file_identity(path), _file_identity(sidecar)
    with AssetDatabase.read_only_snapshot(database) as db:
        row = db.asset_for_path(path)
        if (not row or row.asset_id != key or row.status != "ready" or db.asset(key) != row
                or row.asset_type != kind or row.content_hash != digest or not all(initial)
                or (row.size, row.modified_ns) != initial[0][2:4] or db.dependency_edges(key)
                or row.metadata.get("importer_settings") != settings):
            raise ValueError("The shared import is incomplete or has changed.")
    source = inspect_project_output(root, str(path))
    identity = inspect_project_output(root, str(sidecar))
    if (source["state"]["sha256"] != digest
            or identity["state"]["sha256"] != _hash(_bytes(_identity_fields(
                path, key, kind, "builtin:" + kind, settings)))
            or initial != (_file_identity(path), _file_identity(sidecar))):
        raise ValueError("The shared import or its sidecar changed.")
    return fingerprint([key, row.revision, row.metadata, initial, source, identity])


def _check_character(review):
    """Check the actual data that will be committed, independently of receipt generation."""
    from math import isclose
    from .starter_character_service import _starter_request

    name, variant, _ = _starter_request(**review.params)
    docs = {doc["type_id"]: (path, doc.get("properties"), edges)
            for path, (doc, _, edges) in review.documents.items()}
    ids = {role: _key(review.publication, info[0]) for role, info in docs.items()}
    for path, (kind, key, *_) in review.reused.items():
        ids[kind] = key
    skeleton = ids["tc.skeleton"]
    texture = ids["tc.texture"]
    mesh = docs["tc.skeletal_mesh"][1]
    skin = docs["tc.skin_binding"][1]
    material = docs["tc.material"][1]
    geometry, = review.sources
    source = review.sources[geometry]
    vertices = source.count(b"\nv ")
    faces = source.count(b"\nf ")
    bones = docs["tc.skeleton"][1]["bones"]
    influences = {bone["id"] for bone in bones}
    if (len(ids) != 8 or not vertices or not faces or len(influences) != len(bones)
            or geometry.name != f"{name}_{variant}.obj"
            or source.count(b"\nvt ") != vertices or source.count(b"\nvn ") != vertices
            or len(skin["vertex_weights"]) != vertices or skin["topology"]["vertex_count"] != vertices
            or {item["id"] for item in skin["influences"]} != influences
            or skin["topology"]["triangle_count"] != faces or skin["topology"]["source"] != str(geometry)
            or mesh["source_geometry"] != str(geometry) or mesh["active_presentation_variant"] != variant
            or mesh["skin_binding_id"] != ids["tc.skin_binding"] or skin["mesh_id"] != ids["tc.skeletal_mesh"]
            or mesh["sections"][0]["material_id"] != ids["tc.material"]
            or material["base_color_texture"] != texture or material["pixel_snap"] != (variant == "pixel_8bit")
            or docs["tc.physics_asset"][1]["skeletal_mesh_id"] != ids["tc.skeletal_mesh"]
            or any(docs[k][1]["skeleton_id"] != skeleton for k in (
                "tc.skeletal_mesh", "tc.skin_binding", "tc.ik_rig", "tc.control_rig", "tc.physics_asset"))):
        raise ValueError("Starter geometry, joint mapping or asset references are inconsistent.")
    for index, vertex in enumerate(skin["vertex_weights"]):
        weights = vertex["weights"]
        if (index != vertex["vertex_index"] or not 1 <= len(weights) <= 4
                or not weights.keys() <= influences or any(not 0 <= weight <= 1 for weight in weights.values())
                or not isclose(sum(weights.values()), 1, abs_tol=1e-6)):
            raise ValueError("Invalid skin influences for the reviewed character.")


def _simulation_source(root, record, content, *, simulation=True):
    """Authored scenes can stand alone. Ingested scenes also pin the managed copy."""
    from tech_connector.services.state_inspection import _file_identity, _read_document, inspect_project_output
    from .source_asset_service import INGESTIBLE_SOURCE_TYPES

    if record.asset_type not in INGESTIBLE_SOURCE_TYPES:
        return None
    wrapper, observed = _read_document(root, str(record.source_path))
    if observed != content or wrapper.get("type_id") != record.asset_type:
        raise ValueError("A source wrapper changed during inspection.")
    values = wrapper["properties"]
    managed = values.get("managed_source_path")
    if not managed and not any(values.get(k) for k in ("source_hash", "source_size", "source_modified_ns")):
        return None
    if not isinstance(managed, str) or not managed or Path(managed).anchor:
        raise ValueError("A managed input requires a project-relative path.")
    target = root / managed
    observed = inspect_project_output(root, str(target))
    identity = _file_identity(target)
    if (not identity or identity[3] != values.get("source_modified_ns")
            or observed["state"] != {"sha256": values.get("source_hash"), "size": values.get("source_size")}):
        source = "simulation source" if simulation else "rig source"
        raise ValueError(f"A managed {source} disagrees with its wrapper.")
    return observed


def _conversion_inputs(root, database, references, expected_types=None, *, simulation=False, managed=False):
    """Pin linked assets (including binary clips) and the absence of external engine IDs."""
    from tech_connector.services.execution_journal import fingerprint
    from tech_connector.services.state_inspection import _asset_view, _read_document, inspect_project_output

    if not references:
        return {}
    result = dict.fromkeys(references)
    with AssetDatabase.read_only_snapshot(database) as db:
        present = [key for key in result if db.asset(key) is not None]
    if (simulation or managed) and len(present) != len(result):
        raise ValueError("A managed dependency could not be resolved.")
    if expected_types and set(expected_types).intersection(result) - set(present):
        raise ValueError("An animation dependency could not be resolved.")
    if present:
        with _asset_view(database, present) as (_, rows):
            for key, (record, edges, source, sidecar) in rows.items():
                if expected_types and record.asset_type not in expected_types[key]:
                    raise ValueError(f"Animation link resolves to the wrong asset type: {key}")
                path = record.source_path
                content = inspect_project_output(root, str(path))
                meta, identity = _read_document(root, str(asset_metadata_path(path)))
                if (not source or not sidecar or (record.size, record.modified_ns) != source[2:4]
                        or record.content_hash != content["state"]["sha256"]
                        or meta.get("schema") != ASSET_METADATA_SCHEMA or meta.get("asset_id") != key
                        or meta.get("type_id") != record.asset_type
                        or os.path.normcase(str(meta.get("source"))) != os.path.normcase(path.name)):
                    raise ValueError("Conversion dependency and registered revision disagree.")
                evidence = [record.revision, record.metadata, content, identity, edges]
                if simulation or managed:
                    if managed and record.status != "ready":
                        raise ValueError("The managed input is not ready.")
                    evidence.append(_simulation_source(root, record, content, simulation=simulation))
                result[key] = fingerprint(evidence)
    return result


def _animation_roles(provider, payload):
    """Inventory every requested role, including generated Unity blend trees, before translating."""
    from .animation_asset_service import ANIMATION_INTERCHANGE_SCHEMA, _safe_name

    def group(*choices):
        selected = [rows for rows in choices if rows]
        if len(selected) > 1:
            raise ValueError("Multiple animation export aliases would omit rows.")
        return selected[0] if selected else []

    roles = {kind: [] for kind in ("tc.animation_clip", "tc.blend_space", "tc.animation_mask",
                                   "tc.animation_controller")}
    if payload.get("schema") == ANIMATION_INTERCHANGE_SCHEMA:
        if any(payload.get(k) for k in ("clips", "animation_sequences", "animation_clips", "controllers",
                                        "animation_blueprints", "animator_controllers", "blend_spaces",
                                        "animation_masks", "avatar_masks", "state_machines", "layers")):
            raise ValueError("Separate interchange assets and engine export rows.")
        for row in payload.get("assets") or []:
            kind = row.get("type_id")
            if kind not in roles:
                raise ValueError("Review only supported animation assets.")
            name = _safe_name(str(row.get("name") or kind.removeprefix("tc.")))
            roles[kind].append(str(row.get("source_id") or name))
    else:
        unity = provider == "unity"
        key = "guid" if unity else "object_path"
        clips = group(payload.get("animation_clips" if unity else "animation_sequences"), payload.get("clips"))
        for row in clips:
            source = row.get(key) or row.get("id") or (unity and row.get("asset_path")) or row.get("name")
            roles["tc.animation_clip"].append(str(source))
        if unity:
            for row in group(payload.get("animation_masks"), payload.get("avatar_masks")):
                roles["tc.animation_mask"].append(str(row.get(key) or row.get("id") or row.get("name")))
        else:
            for row in payload.get("blend_spaces") or []:
                roles["tc.blend_space"].append(str(row.get(key) or row.get("id") or row.get("name")))
        single = payload.get("layers" if unity else "state_machines")
        controllers = group(payload.get("animator_controllers" if unity else "animation_blueprints"),
                            payload.get("controllers"), [payload] if single else [])
        for row in controllers:
            roles["tc.animation_controller"].append(str(row.get(key) or row.get("id") or row.get("name")))
            if unity:
                for i, layer in enumerate(row.get("layers") or []):
                    machines = group(layer.get("state_machine"), layer.get("stateMachine"))
                    for j, state in enumerate((machines or layer).get("states") or []):
                        motion = state.get("motion")
                        if isinstance(motion, dict) and str(motion.get("type")).casefold() in {"blendtree", "blend_tree"}:
                            ref = motion.get("id") or f"{row.get('name', 'Controller')}:{i}:{j}:blend_tree"
                            roles["tc.blend_space"].append(str(ref))
    for kind, sources in roles.items():
        for source in sources:
            yield kind, source


def _conversion_roles(domain, provider, payload):
    """Derive the required source roles from the export, independently of the translator."""
    unity = provider == "unity"
    key = "guid" if unity else "object_path"

    def one_group(*groups):
        populated = [group for group in groups if group]
        if len(populated) > 1:
            raise ValueError("Separate alternative export formats before reviewing the conversion.")
        return populated[0] if populated else []

    if domain == "Data":
        for row in payload.get("scriptable_objects" if unity else "data_assets") or []:
            yield "tc.data_schema", None
            yield "tc.data", str(row.get(key) or row.get("name") or ("ScriptableObject" if unity else "UnrealDataAsset"))
    elif domain == "Effects":
        if unity:
            single = payload.get("systems") or payload.get("contexts")
            rows = one_group(payload.get("visual_effect_graphs"), payload.get("graphs"), [payload] if single else [])
        else:
            rows = one_group(payload.get("niagara_systems"), payload.get("systems"),
                             [payload] if payload.get("emitters") else [])
        for row in rows:
            yield "tc.effect_system", str(row.get(key) or row.get("id") or row.get("name"))
    else:
        for row in payload.get("audio_mixers" if unity else "submixes") or []:
            yield "tc.audio_mixer", str(row.get(key) or row.get("name"))
        if unity:
            rows = one_group(payload.get("audio_sources"), payload.get("random_containers"))
            for row in rows:
                if row.get("spatial_blend", row.get("spatialBlend")):
                    yield "tc.audio_attenuation", str(row.get(key) or row.get("id") or row.get("name")) + ":attenuation"
        else:
            rows = one_group(payload.get("sound_cues"), payload.get("metasounds"))
            for row in payload.get("attenuation_settings") or []:
                yield "tc.audio_attenuation", str(row.get(key) or row.get("name"))
        for row in rows:
            yield "tc.sound_cue", str(row.get(key) or (unity and row.get("id")) or row.get("name"))


def _simulation_edges(properties):
    """Inventory project links from the request without using the writer's dependency filter."""
    priority = ("modules", "renderers", "pieces", "agents", "inputs", "outputs")
    standard = ("asset_id", "material_asset_id", "mesh_asset_id", "module_asset_id")
    roles = {}

    def link(value, kind, plural=False):
        if not value:
            return
        if plural and not isinstance(value, (list, tuple)):
            raise ValueError("Expected a list of simulation asset IDs.")
        for key in value if plural else [value]:
            if not isinstance(key, str) or not key.strip():
                raise ValueError("Expected an explicit simulation asset ID.")
            roles.setdefault(key, kind)

    for name, value in properties.items():
        if name.endswith(("_asset_id", "_asset_ids")):
            link(value, name.rsplit("_asset_id", 1)[0], name.endswith("s"))
    for name in priority:
        for row in properties.get(name) or ():
            if isinstance(row, dict):
                for field in standard:
                    link(row.get(field), name.rstrip("s"))

    # A project reference in a nested graph must survive even when the
    # provider also embeds unrelated external IDs in its source extensions.
    pending = [(name.removesuffix("s"), value) for name, value in reversed(properties.items())
               if name != "source_extensions" and not name.endswith(("_asset_id", "_asset_ids"))]
    while pending:
        role, value = pending.pop()
        if isinstance(value, (list, tuple)):
            pending.extend((role, item) for item in value if isinstance(item, (dict, list, tuple)))
        elif isinstance(value, dict):
            for field, item in value.items():
                if field in ("asset_id", "asset_ids") or field.endswith(("_asset_id", "_asset_ids")):
                    link(item, role, field.endswith("s"))
                elif field != "source_extensions" and isinstance(item, (dict, list, tuple)):
                    pending.append((role, item))
    return sorted(roles.items())


def _simulation_intent(params):
    """Recover the requested document roles and fallback policy independently of the writer."""
    from .asset_family_types import SIMULATION_ASSET_TYPES
    from .asset_operations_service import _safe_asset_name
    from .asset_schema_service import merge_asset_properties
    from .simulation_asset_service import CACHE_TYPES

    source = str(params["source_asset_id"])
    if not source.strip():
        raise ValueError("A simulation product needs its registered source.")
    documents, warnings = [], []
    for index, row in enumerate(params["products"]):
        kind = str(row.get("type_id") or "").casefold()
        if kind not in SIMULATION_ASSET_TYPES:
            fallback = row.get("fallback_type_id")
            target = fallback if fallback in CACHE_TYPES else "tc.simulation_cache"
            warnings.append(f"{row.get('name') or index}: unsupported {kind or 'construct'} preserved as {target}.")
            kind = target
        key = str(row.get("source_id") or row.get("name") or index)
        name = _safe_asset_name(str(row.get("name") or f"Simulation_{index + 1}"))
        properties = merge_asset_properties(kind, row.get("properties"))
        if properties.get("source_asset_id") and properties["source_asset_id"] != source:
            raise ValueError("Conflicting source for a simulation product.")
        properties.update(source_asset_id=source, source_provider=str(params["provider"]), source_id=key,
                          source_extensions=list(row.get("source_extensions") or ()),
                          fallback_policy=str(row.get("fallback_policy") or properties.get("fallback_policy") or "bake"))
        document = {"type_id": kind, "name": name, "schema": f"tech_connector.asset.{kind[3:]}.v1",
                    "properties": properties}
        documents.append((document, {}, _simulation_edges(properties)))
    return documents, warnings


class _Conversion:
    """Translate an exported payload in memory before a writer can claim any paths."""

    def __init__(self, root, database, marker, method, params, *, reviewed):
        from graphlib import TopologicalSorter

        if "editor." + method not in _CONVERSIONS:
            raise ValueError("Unknown exported asset conversion.")
        animation = "editor." + method in _ANIMATION_IMPORTS
        simulation = method == SIMULATION
        self.archive = {}
        self.archive_metadata = {}
        self.origin = None
        self.expected_types = {}
        if animation:
            from .animation_asset_service import _animation_request, _plan_conversion
            self.provider, payload, default_folder, self.origin = _animation_request(method, params)
        elif simulation:
            from .simulation_asset_service import _plan_conversion
            self.provider, payload = str(params["provider"]), deepcopy(params)
            default_folder = "Assets/Simulation/Converted"
        elif method.endswith("_audio"):
            from .audio_asset_service import _plan_conversion
            domain = "Audio"
        elif method.endswith("_effects"):
            from .effect_asset_service import _plan_conversion
            domain = "Effects"
        else:
            from .gameplay_foundation_service import _plan_conversion
            domain = "Data"
        self.root, self.database, self.marker = root, database, marker
        if not animation and not simulation:
            self.provider = method.split("_")[1]
            payload = deepcopy(params["exported_data"])
            default_folder = f"Assets/{domain}/Converted/{self.provider.title()}"
        folder = params.get("folder", default_folder)
        if not isinstance(folder, (str, Path)) or not str(folder).strip():
            raise ValueError("Specify a project folder for the converted assets.")
        self.folder = root / folder
        self.types = builtin_asset_type_registry()
        self.destinations = {}
        self.sources = {}
        self.documents = {}
        if animation:
            from tech_connector.services.state_inspection import _project_target
            archive = _project_target(root, str(self.folder / "Source" / (marker + ".json")))
            self.archive[archive] = _bytes(payload)
            self.archive_metadata = {"animation_source_archive": str(archive),
                                     "animation_source_sha256": _hash(self.archive[archive])}
        if simulation:
            expected, warnings = _simulation_intent(params)
            roles = [(doc["type_id"], doc["properties"]["source_id"]) for doc, _, _ in expected]
        elif reviewed:
            roles = list(_animation_roles(self.provider, payload) if animation
                         else _conversion_roles(domain, self.provider, payload))
        self.receipt = _plan_conversion(self, payload)
        self.result = self.receipt if isinstance(self.receipt, dict) else self.receipt.to_dict()
        if simulation:
            # Preserve the direct API's tuple fields while comparing the public JSON receipt.
            self.result = json.loads(_bytes(self.result))
            requested = [self.folder / (doc["name"] + self.types.require(doc["type_id"]).extensions[0])
                         for doc, _, _ in expected]
            if (list(self.documents) != requested or self.result.get("source_asset_id") != str(params["source_asset_id"])
                    or self.result.get("warnings") != warnings
                    or _bytes(list(self.documents.values())) != _bytes(expected)):
                raise ValueError("Simulation products differ from the requested sources, properties or links.")
        if reviewed:
            sources = {path: key for key, path in self.sources.items()}
            actual = [(doc["type_id"], sources.get(path)) for path, (doc, _, _) in self.documents.items()]
            if not roles or actual != roles or self.result.get("succeeded") is False:
                raise ValueError("A reviewed conversion needs a complete, non-empty asset set.")
        if (self.documents.keys() != self.ids.keys() or self.result.get("asset_ids") != list(self.ids.values())
                or self.result.get("source_to_asset") != {k: self.ids[p] for k, p in self.sources.items()}
                or animation and self.result.get("source_archive") != str(archive)
                or self.result.get("provider") != self.provider):
            raise ValueError("The conversion receipt does not identify every reserved output.")

        # Preserve receipt order while registering dependencies before their consumers.
        paths = {key: path for path, key in self.ids.items()}
        references = {ref for _, _, edges in self.documents.values() for ref, _ in edges}
        external = references - paths.keys()
        if animation:
            if references != self.expected_types.keys():
                raise ValueError("The animation links disagree with the dependency inventory.")
            for key, path in paths.items():
                if key in self.expected_types and self.documents[path][0]["type_id"] not in self.expected_types[key]:
                    raise ValueError("Animation reference points to an incompatible converted asset.")
        if simulation and external != references:
            raise ValueError("Simulation asset IDs must refer to existing project assets.")
        if reviewed or animation or simulation or not external:
            self.inputs = _conversion_inputs(root, database, external, self.expected_types, simulation=simulation)
        else:
            with AssetDatabase.read_only_snapshot(database) as db:
                self.inputs = {key: db.asset(key) for key in external}
        graph = TopologicalSorter()
        for path, (doc, metadata, edges) in self.documents.items():
            _bytes(doc)
            graph.add(path, *(paths[key] for key, _ in edges if key in paths))
            saved = [edge for edge in edges if edge[0] in paths or self.inputs[edge[0]] is not None]
            self.documents[path] = (doc, metadata, saved)
        self.documents = {path: self.documents[path] for path in graph.static_order()}

    def reserve(self, kind, name, source=None, *, suffix=False, subfolder=""):
        from tech_connector.services.state_inspection import _project_target
        from .asset_operations_service import _safe_asset_name

        base = _safe_asset_name(name)
        extension = self.types.require(kind).extensions[0]
        number = 1
        while True:
            name = base if number == 1 else f"{base}_{number}"
            path = _project_target(self.root, str(self.folder / subfolder / (name + extension)))
            reserved = os.path.isreserved(path) if hasattr(os.path, "isreserved") else path.is_reserved()
            if reserved or path.parent == self.root:
                raise ValueError("Invalid converted asset destination.")
            if path not in self.destinations:
                if not suffix or not path.exists():
                    break
                # Reconciliation must find our own original outputs, even when a
                # previous run already occupied one or more unsuffixed names.
                with AssetDatabase.read_only_snapshot(self.database) as db:
                    owner = db.asset_for_path(path)
                if owner and owner.asset_id == _key(self.marker, path):
                    break
            if not suffix:
                raise ValueError("Conversion rows target the same asset.")
            number += 1
        if source is not None:
            if not source.strip() or source in self.sources:
                raise ValueError("Conversion requires distinct source identities.")
            self.sources[source] = path
        self.destinations[path] = kind, name
        return path

    def bind(self):
        self.ids = _publication_keys(self.marker, self.destinations)
        self.mapping = {source: self.ids[path] for source, path in self.sources.items()}

    def document(self, path, schema, properties, references):
        kind, name = self.destinations[path]
        edges = sorted(set(references))
        if len(dict(edges)) != len(edges):
            raise ValueError("Conflicting dependency roles in a converted asset.")
        doc = {"name": name, "type_id": kind, "schema": schema, "properties": properties}
        self.documents[path] = doc, dict(self.archive_metadata), edges


def publish_animation(service, method, params):
    """Publish the animation graph and its original export in the same reviewed batch."""
    return _publish_conversion_graph(service, method, params)


def publish_simulation(service, params):
    return _publish_conversion_graph(service, SIMULATION, params)


def _publish_conversion_graph(service, method, params):
    review = active_review(method, service.project_root)
    marker = review.publication if review else uuid4().hex
    plan = _Conversion(service.project_root, service.database.database_path, marker, method, params,
                       reviewed=review is not None or method == SIMULATION)
    if review is None:
        review = _EditorConversionReview(plan, method, params)
    if (plan.origin != review.origin or plan.archive != review.sources or plan.inputs != review.inputs
            or not review.matches_result(plan.result)):
        raise ValueError("Conversion source, links or output identities changed after review.")
    with review.guard():
        records = publish(service.database, plan.documents)
        tracked = getattr(service.database._capture, "assets", None)
        if tracked is not None:
            tracked.created_sources.update(review.created_sources())
    for path, record in records.items():
        kind, name = plan.destinations[path]
        service.operations._creation_receipt(plan.types.require(kind), record, path, name)
    return plan.receipt


def publish_conversion(service, method, payload, folder):
    """Build the proposed documents from the actual call, separately from the earlier review."""
    review = active_review(method, service.project_root)
    marker = review.publication if review else uuid4().hex
    plan = _Conversion(service.project_root, service.database.database_path, marker, method,
                       {"exported_data": payload, "folder": folder}, reviewed=review is not None)
    if review and (plan.inputs != review.inputs or not review.matches_result(plan.result)):
        raise ValueError("Conversion inputs or output identities changed after review.")
    if plan.documents:
        records = (publish(service.database, plan.documents) if review
                   else _publish(service.database, plan.documents, marker))
        for path, record in records.items():
            kind, name = plan.destinations[path]
            service.operations._creation_receipt(plan.types.require(kind), record, path, name)
    return plan.receipt


class Review:
    """Bind publication IDs to destinations before any writer or receipt exists."""

    def _initialize(self, root, method, params, publication, database=None):
        from tech_connector.services.state_inspection import _project_target

        self.root = Path(root).resolve(strict=True)
        self.method = method
        self.params = deepcopy(params)
        self._publication = publication or uuid4().hex
        self.sources = {}
        self.reused = {}
        self.inputs = {}
        self.character = None
        self.registry_root = self.root if database is None else database.parent
        self.database = _project_target(self.registry_root, str(database or self.root / ".tech_connector" / "assets.sqlite3"))
        self.registry = _db_identity(self.database)
        self.documents = {}
        self.published = None
        self.conversion = None
        self.origin = None

    def _bind_conversion(self, plan):
        self.documents, self.inputs, self.conversion = plan.documents, plan.inputs, plan.result
        self.sources = plan.archive
        self.origin = plan.origin
        self._approved = _hash(_bytes([self.expected(), self.conversion]))

    def __init__(self, root, method, params, publication=None, *, database=None):
        from tech_connector.services.state_inspection import _project_target

        self._initialize(root, method, params, publication, database)
        if "editor." + method in _CONVERSIONS:
            plan = _Conversion(self.root, self.database, self.publication, method, self.params, reviewed=True)
            self._bind_conversion(plan)
            return
        if method == "import_procedural_native_document":
            from ..integration.procedural_native_serializer_service import deserialize_native_procedural_graph
            from .asset_operations_service import _safe_asset_name
            from .procedural_graph_asset_service import _import_properties

            graph = deserialize_native_procedural_graph(self.params["document"])
            graph.name = str(self.params.get("name", "ImportedProceduralGraph") or graph.name)
            values, edges = _import_properties(graph.name, graph)
            self.inputs = _conversion_inputs(self.root, self.database, (key for key, _ in edges))
            if any(v is None for v in self.inputs.values()):
                raise ValueError("Unresolved procedural graph dependency.")
            kind = "tc.procedural_graph"
            name = _safe_asset_name(graph.name)
            extension = builtin_asset_type_registry().require(kind).extensions[0]
            target = self.root / self.params.get("folder", "Assets/Procedural") / (name + extension)
            path = _project_target(self.root, str(target))
            document = {"schema": "tech_connector.asset.procedural_graph.v1", "type_id": kind,
                        "name": name, "properties": values}
            self.documents[path] = document, {}, edges
            return
        if method == "create_starter_character":
            from .starter_character_service import _plan_starter

            self.character = _plan_starter(self, self.params)
            _check_character(self)
            self._approved = _hash(_bytes(self.expected()))
            return
        folders = {SURFACES: "Assets/Characters/Materials", RETARGET: "Assets/Animation/Retargeting",
                   PROTOTYPE: "Assets/Gameplay/Classes"}
        default_folder = ("Assets/Animation/Rigs" if method in (CONTROL_RIG, FK_RIG, IK_RIG)
                          else folders.get(method, "Assets/Characters/Rigging"))
        folder = params.get("folder", default_folder)
        if not isinstance(folder, (str, Path)) or not str(folder).strip():
            raise ValueError("Specify a project folder for the new assets.")
        inputs = {}
        if method in (CONTROL_RIG, FK_RIG):
            from tech_connector.services.state_inspection import inspect_garden_asset

            source = params["source_asset_id"]
            inputs[source] = inspect_garden_asset(self.root, source)
            doc = inputs[source]["state"]["document"]
            if doc["type_id"] == "tc.skeletal_mesh":
                skeleton = doc["properties"].get("skeleton_id")
                inputs[skeleton] = inspect_garden_asset(self.root, skeleton)
                doc = inputs[skeleton]["state"]["document"]
            if doc["type_id"] != "tc.skeleton":
                raise ValueError("A Control Rig requires an independently resolved Skeleton.")
        types = builtin_asset_type_registry()
        for payload, metadata, edges in _intent(method, params, inputs, self.root):
            ext = types.require(payload["type_id"]).extensions[0]
            target = self.root / folder / (payload["name"] + ext)
            path = _project_target(self.root, str(target))
            reserved = os.path.isreserved(path) if hasattr(os.path, "isreserved") else path.is_reserved()
            if path in self.documents or reserved or path.parent == self.root:
                raise ValueError("Review distinct named assets inside a project folder.")
            self.documents[path] = (payload, metadata, edges)

        self.inputs = {key: info["revision"] for key, info in inputs.items()}

    @property
    def publication(self):
        return self._publication

    @publication.setter
    def publication(self, marker):
        if marker != self._publication:
            # A direct call can rehydrate its original reservation from the
            # journal after a reader has already been assembled.
            self.__init__(self.root, self.method, self.params, marker)

    def reserve_import(self, path, kind, data, metadata):
        with AssetDatabase.read_only_snapshot(self.database) as db:
            existing = db.asset_for_path(path)
        key = _key(self.publication, path)
        if existing is None or existing.asset_id == key:
            self.documents[path] = ({"type_id": kind, "source_bytes": data}, metadata, [])
            return key
        values = kind, existing.asset_id, _hash(data), metadata["importer_settings"]
        self.reused[path] = values
        self.inputs[str(path)] = _read_import(self.root, self.database, path, *values)
        return existing.asset_id

    def created_sources(self):
        if self.published is None:
            return {}
        return {str(path): {"sha256": _hash(data), "identity": list(self.published[path])}
                for path, data in self.sources.items()}

    def check_inputs(self):
        from tech_connector.services.state_inspection import inspect_garden_asset
        if self.origin is not None:
            from tech_connector.services.state_inspection import inspect_project_output
            path = Path(self.origin["target"])
            observed = inspect_project_output(path.parent, str(path))
            if observed != self.origin:
                raise ValueError("The input animation export changed after review.")
        if self.conversion is not None or self.method == "import_procedural_native_document":
            if self.inputs != _conversion_inputs(self.root, self.database, self.inputs,
                                                 simulation=self.method == SIMULATION,
                                                 managed=self.method == "ingest_dcc_rig"):
                raise ValueError("The conversion dependencies changed after review.")
            return
        for key, revision in self.inputs.items():
            if Path(key) in self.reused:
                observed = _read_import(self.root, self.database, Path(key), *self.reused[Path(key)])
            else:
                observed = inspect_garden_asset(self.root, key)["revision"]
            if observed != revision:
                raise ValueError("The input asset changed after review.")

    def vacant(self):
        result = {"database": self.registry, "inputs": self.inputs,
                  "outputs": {str(p): None for p in (*self.documents, *self.sources)}}
        if self.origin is not None:
            result["export"] = self.origin
        return result

    def expected(self):
        result = self.vacant()
        keys = _publication_keys(self.publication, self.documents)
        for path, (document, metadata, edges) in self.documents.items():
            key = keys[path]
            kind = document["type_id"]
            content, meta = _document_data(document, metadata, path, key)
            result["outputs"][str(path)] = [key, kind, 1, _hash(content),
                                           _hash(_bytes(meta)), _index_fields(path, metadata), [list(e) for e in edges]]
        for path, data in self.sources.items():
            result["outputs"][str(path)] = _hash(data)
        return result

    def read(self):
        """Read files independently, comparing every registry row and file identity twice."""
        from tech_connector.services.state_inspection import _file_identity, _project_target, inspect_project_output

        keys = _publication_keys(self.publication, self.documents)

        def inventory():
            self.check_inputs()
            if _db_identity(_project_target(self.registry_root, str(self.database))) != self.registry:
                raise ValueError("Garden registry was replaced.")
            values = {}
            with AssetDatabase.read_only_snapshot(self.database) as db:
                for path in self.documents:
                    sidecar = asset_metadata_path(path)
                    for target in (path, sidecar):
                        _project_target(self.root, str(target))
                    record = db.asset_for_path(path)
                    key = keys[path]
                    if db.asset(key) != record:
                        raise ValueError("A publication identity has moved or been replaced.")
                    values[path] = (record, db.dependency_edges(key), _file_identity(path), _file_identity(sidecar))
                for path in self.sources:
                    sidecar = asset_metadata_path(path)
                    for target in (path, sidecar):
                        _project_target(self.root, str(target))
                    if db.asset_for_path(path) or _file_identity(sidecar):
                        raise ValueError("A source file gained a separate owner.")
                    values[path] = _file_identity(path)
                sealed = db.publication_revision(self.publication)
            return values, sealed

        first, sealed = inventory()
        result = self.vacant()
        revisions = {}
        for path, item in first.items():
            if path in self.sources:
                if item is not None:
                    revisions[str(path)] = list(item)
                    result["outputs"][str(path)] = inspect_project_output(self.root, str(path))["state"]["sha256"]
                continue
            record, dependencies, source, sidecar = item
            if record is None and source is None and sidecar is None:
                continue
            if not record or record.status != "ready" or not source or not sidecar:
                raise ValueError("Incomplete asset publication. Inspect before continuing.")
            revisions[str(path)] = list(source)
            revisions[str(asset_metadata_path(path))] = list(sidecar)
            content = inspect_project_output(self.root, str(path))["state"]["sha256"]
            if record.content_hash != content or (record.size, record.modified_ns) != source[2:4]:
                raise ValueError("Saved document no longer matches the registered revision.")
            result["outputs"][str(path)] = [
                record.asset_id, record.asset_type, record.revision, content,
                inspect_project_output(self.root, str(asset_metadata_path(path)))["state"]["sha256"], record.metadata,
                [list(edge) for edge in dependencies]]
        if (first, sealed) != inventory():
            raise ValueError("A document changed during inspection.")
        # The outer dispatch journal may have missed the reply entirely.
        # A byte-identical replacement still cannot inherit this publication.
        if sealed != (_hash(_bytes(revisions)) if revisions else None):
            raise ValueError("Published file identities no longer match the committed batch.")
        if revisions:
            result["file_revisions"] = revisions
        return result

    def require_vacant(self):
        if self.read() != self.vacant():
            raise FileExistsError("A reviewed asset destination is already occupied.")

    def confirm(self):
        observed = self.read()
        identities = observed.pop("file_revisions", {})
        if self.published is None or identities != {str(p): list(v) for p, v in self.published.items()}:
            raise ValueError("A published document or sidecar was replaced.")
        if observed != self.expected():
            raise ValueError("Saved documents differ from the complete reviewed asset set.")

    @contextmanager
    def guard(self):
        if _CURRENT.get() is self:
            yield
            return
        if _CURRENT.get() is not None or self.published is not None:
            raise ValueError("A reviewed asset batch cannot be reused or nested.")
        self.require_vacant()
        token = _CURRENT.set(self)
        try:
            yield
            if self.published is None:
                raise ValueError("No reviewed documents were created.")
            self.confirm()
        finally:
            _CURRENT.reset(token)

    def matches_result(self, result):
        """Only expose downstream IDs that correspond to the inspected role or document."""
        if not isinstance(result, dict):
            return False
        if self.conversion is not None:
            return self._approved == _hash(_bytes([self.expected(), result]))
        if self.character:
            expected = json.loads(_bytes(self.character.to_dict()))
            return all(result.get(key) == value for key, value in expected.items())
        ids = _publication_keys(self.publication, self.documents)
        if self.method == "import_procedural_native_document":
            path, = ids
            return (result.get("asset_id") == ids[path] and result.get("type_id") == "tc.procedural_graph"
                    and result.get("destination_path") == str(path) and result.get("operation") == "create")
        if self.method == SURFACES:
            return result.get("materials") == {
                meta["character_surface"]: ids[path] for path, (_, meta, _) in self.documents.items()
            }
        if result.get("asset_id") != next(iter(ids.values())):
            return False
        props = next(iter(self.documents.values()))[0]["properties"]
        if self.method == FK_RIG:
            return (result.get("verified") is True and result.get("controls") == props["controls"]
                    and result.get("control_count") == len(props["controls"])
                    and result.get("source_asset_id") == next(iter(self.inputs))
                    and result.get("skeleton_asset_id") == props["skeleton_id"])
        if self.method == IK_RIG:
            return (result.get("valid") is True and result.get("chains") == props["chains"]
                    and result.get("skeleton_asset_id") == props["skeleton_id"]
                    and result.get("retarget_root") == props["retarget_root"])
        if self.method == RETARGET:
            return (result.get("valid") is True and result.get("chain_mappings") == props["chain_mapping"]
                    and all(result.get(k) == props.get(k, {}) for k in ("source_ik_rig_id", "target_ik_rig_id",
                            "profiles", "root_settings", "source_retarget_pose", "target_retarget_pose")))
        return True

    def owns(self, registrations):
        from tech_connector.services.state_inspection import _file_identity

        return (self.published is not None
                and set(registrations) == set(_publication_keys(self.publication, self.documents).values())
                and all(row["created"] for row in registrations.values())
                and all(_file_identity(path) == identity for path, identity in self.published.items()))


class _EditorConversionReview(Review):
    """Direct service callers may supply a custom registry and retain unsupported export rows."""

    def __init__(self, plan, method, params):
        self._initialize(plan.root, method, params, plan.marker, plan.database)
        self._bind_conversion(plan)


def active_review(method, root):
    review = _CURRENT.get()
    if review is not None:
        if method != review.method or Path(root).resolve() != review.root:
            raise ValueError("Wrong editor or operation for the reviewed asset set.")
        return review
    return None


def review_publication(root, method, params, publication=None):
    """Resolve the same reader for approval, direct execution and recovery."""
    if method == "convert_engine_asset_batch":
        from .engine_batch_publication import review_publication as reader
    elif method == "ingest_dcc_rig":
        from .rig_import_service import RigImportReview as reader
    elif method == "create_ai_effect":
        from .effect_creation_service import EffectCreationReview as reader
    elif method == "build_figure":
        from ..authoring.figure_asset_service import FigureReview as reader
    elif method == "create_validation_world":
        from .validation_world_service import WorldReview as reader
    elif "editor." + method in _SEQUENCE_IMPORTS:
        from .sequence_import_service import SequenceImportReview as reader
    elif method in {"import_asset", "ingest_source_asset"}:
        from .import_readback import ImportReview as reader
    else:
        reader = Review
    return reader(root, method, params, publication)


def current_review(method, root, params=None, database=None):
    active = active_review(method, root)
    if active:
        return active
    if (params is None or database is not None
            and database.database_path != Path(root).resolve() / ".tech_connector" / "assets.sqlite3"):
        return None
    if method in {"ingest_dcc_rig", "create_validation_world", "create_ai_effect", "convert_engine_asset_batch"}:
        return review_publication(root, method, params)
    # Direct editor calls may author linked rigs outside this comparison.
    # Only attach a confirmation when the complete request is representable.
    from .asset_operations_service import _safe_asset_name
    if (params.get("name") and _safe_asset_name(params["name"]) != params["name"]
            or any(params.get(k) for k in ("rig_definition_asset_id", "blend_shape_deformer_id",
                                            "base_mesh_asset_id", "corrective_shape_set_asset_id"))):
        return None
    if "editor." + method in _SEQUENCE_IMPORTS:
        from .sequence_import_service import RETRY, failed_ids
        if method == RETRY and not failed_ids(params["previous_result"]):
            return None
    return review_publication(root, method, params)


def publish(database, documents):
    """Reserve every path under one registry transaction and only create vacant files.

    The registry reserves the batch before publication. A writable reopen can
    reclaim interrupted files once the entire set is accounted for.
    """
    return _publish(database, documents, None)


def _publication_data(documents, keys, sources):
    outputs = [*documents, *sources]
    targets = {name for path in outputs for name in (path, asset_metadata_path(path))}
    if (len(targets) != 2 * len(outputs) or any(
            not path.is_absolute() or ".." in path.parts or path.resolve() != path
            or any(parent in targets for parent in path.parents) for path in targets)):
        raise ValueError("Overlapping or redirected document, source or sidecar paths.")
    contents = dict(sources)
    identities = {}
    for path, (doc, metadata, _) in documents.items():
        contents[path], identities[path] = _document_data(doc, metadata, path, keys[path])
        contents[asset_metadata_path(path)] = _bytes(identities[path])
    return contents, identities


def _publish(database, documents, publication, *, source_files=None, shared_inputs=()):
    from tech_connector.services.project_edit.publication import write_reviewed_file
    from tech_connector.services.state_inspection import _file_identity

    review = _CURRENT.get()
    from .asset_batch_recovery import StreamedFile, reserve_outputs

    marker = review.publication if review else publication or uuid4().hex
    sources = review.sources if review else {}
    if source_files is not None:
        if review and source_files != review.sources:
            raise ValueError("The proposed loose files differ from the reviewed sources.")
        sources = source_files

    def matches(path, doc, metadata, edges):
        expected = review.documents[path]
        if isinstance(doc.get("source_bytes"), (bytes, StreamedFile)):
            return doc == expected[0] and _bytes([metadata, edges]) == _bytes(expected[1:])
        return _bytes(expected) == _bytes([doc, metadata, edges])

    if review:
        if review.published is not None or review.database != database.database_path:
            raise ValueError("The reviewed database or publication has changed.")
        review.require_vacant()
        if review.conversion is not None and not review.matches_result(review.conversion):
            raise ValueError("The reserved conversion changed after review.")
        if review.character:
            if documents is not review.documents or _hash(_bytes(review.expected())) != review._approved:
                raise ValueError("The reserved character changed after review.")
        elif (set(review.documents) != set(documents) or any(
                not matches(p, doc, meta, edges)
                for p, (doc, meta, edges) in documents.items())):
            raise ValueError("The proposed documents differ from the reviewed asset set.")
    keys = _publication_keys(marker, documents)
    contents, identities = _publication_data(documents, keys, sources)
    files = {}
    records = {}

    def create(output, data):
        if isinstance(data, StreamedFile):
            data.publish(output)
        else:
            write_reviewed_file(output, None, data)
        files[output] = _file_identity(output)
        if not isinstance(data, StreamedFile) and output.read_bytes() != data:
            raise ValueError("A concurrent edit replaced a new document.")

    def check_import_inputs():
        if review:
            # Reviewed submissions already compare against the complete preflight.
            review.check_inputs()
            return
        # Direct API importers must also pin the original and any pre-existing
        # managed copy until the transaction has registered the final wrapper.
        from .asset_operations_service import _import_file
        for entry in (*contents.values(), *shared_inputs):
            if isinstance(entry, StreamedFile) and _import_file(entry.path) != (entry.identity, entry.sha256):
                raise OSError(f"An import input changed during publication: {entry.path}")

    with reserve_outputs(database, marker, keys, contents) as batch:
        if review:
            if _db_identity(database.database_path) != review.registry:
                raise ValueError("The reviewed registry is no longer active.")
        check_import_inputs()
        for path in documents:
            if (batch.asset(keys[path]) or batch.asset_for_path(path)
                    or _file_identity(path) or _file_identity(asset_metadata_path(path))):
                raise FileExistsError(path)
        for path, data in sources.items():
            if batch.asset_for_path(path) or _file_identity(asset_metadata_path(path)):
                raise FileExistsError(path)
            create(path, data)
        for path, (doc, metadata, edges) in documents.items():
            key = keys[path]
            kind = doc["type_id"]
            content, identity = contents[path], identities[path]
            # Claim the source name first. A competing source must never
            # acquire a sidecar bearing one of our reserved identities.
            create(path, content)
            create(asset_metadata_path(path), contents[asset_metadata_path(path)])
            record = batch._record_asset(path, kind, identity, True, key, metadata, edges)
            if record.revision != 1 or record.content_hash != _hash(content):
                raise ValueError("The new registration differs from its proposed document.")
            records[path] = record
        check_import_inputs()
        if review:
            batch.record_publication(marker, _hash(_bytes({str(p): value for p, value in files.items()})))
            record_origin = getattr(review, "record_edit_origin", None)
            if record_origin:
                record_origin(batch)
        if any(_file_identity(asset_metadata_path(p)) for p in sources):
            raise ValueError("A source acquired a sidecar during creation.")
        if any(_file_identity(p) != before for p, before in files.items()):
            raise ValueError("A document changed before the publication was complete.")
    if review:
        review.published = files
    return records
