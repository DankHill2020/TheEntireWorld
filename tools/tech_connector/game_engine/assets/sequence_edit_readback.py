"""Reserve identities and compare sequence edits with a fresh, complete saved timeline."""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import uuid

_CURRENT = ContextVar("reviewed_sequence_edit", default=None)
_BINDING_FIELDS = {"object_id", "binding_type", "parent_binding_id", "component_path",
                   "bone_name", "socket_name", "skeleton_asset_id"}
_CAMERA_FIELDS = _BINDING_FIELDS | {"name", "camera_asset_id", "start_frame", "end_frame",
                                    "duration_frames", "transform_keys"}


def _references(state):
    refs = {item["skeleton_asset_id"] for item in state.get("bindings", []) if item.get("skeleton_asset_id")}
    for track in state["tracks"]:
        if track["type"] != "camera_cut":
            refs.update(section["asset_id"] for section in track.get("sections", []) if section.get("asset_id"))
    if state.get("render_preset"):
        refs.add(state["render_preset"])
    return [[key, "sequence_reference"] for key in sorted(refs)]


def _inputs(root, state):
    """Bind the exact referenced revisions, including inputs added by this edit."""
    from tech_connector.services.state_inspection import _asset_view, _read_document, fingerprint, inspect_project_output

    ids = [key for key, _ in state["dependencies"]]
    if not ids:
        return {}
    types = {item["skeleton_asset_id"]: {"tc.skeleton"} for item in state["bindings"] if item.get("skeleton_asset_id")}
    for track in state["tracks"]:
        if track["type"] == "camera":
            for part in track.get("sections", []):
                if part.get("asset_id"):
                    types[part["asset_id"]] = {"tc.cinematic_camera", "tc.camera_animation"}
    inputs = {}
    with _asset_view(Path(root) / ".tech_connector" / "assets.sqlite3", ids) as (_, rows):
        for key, (record, edges, _, _) in rows.items():
            source = inspect_project_output(root, str(record.source_path))
            meta, sidecar = _read_document(root, str(record.source_path) + ".tcmeta")
            if (record.content_hash != source["state"].get("sha256")
                    or meta.get("asset_id") != key or meta.get("type_id") != record.asset_type
                    or (key in types and record.asset_type not in types[key])):
                raise ValueError("A referenced timeline asset is missing, incompatible or stale.")
            inputs[key] = fingerprint([record.revision, source, sidecar, edges])
    return inputs


def inspect_sequence(root, database, record, operation):
    """Pin file, sidecar, protected properties, registration and actual dependency edges."""
    from tech_connector.services.state_inspection import inspect_garden_asset, fingerprint

    key = record.asset_id
    inventory = inspect_garden_asset(root, key)["state"]
    if database.asset(key) != record:
        raise ValueError("Sequence registration changed during inspection.")
    props = inventory["document"]["properties"]
    state = {name: props.pop(name) for name in ("tracks", "bindings", "playback_range") if name in props}
    state["render_preset"] = (props.get("render_settings") or {}).get("render_queue_preset_asset_id")
    state["dependencies"] = inventory.pop("dependencies")
    state["revision"] = record.revision
    if state["dependencies"] != _references(state):
        raise ValueError("Sequence dependency registration and saved references disagree.")
    state["inputs"] = _inputs(root, state)
    return {"asset_id": key, "operation": operation, "state": state, "protected_hash": fingerprint(inventory)}


def new_id(kind):
    edit = _CURRENT.get()
    if edit is None:
        return f"{kind}_{uuid.uuid4().hex[:12]}"
    if not edit.remaining or edit.remaining[0][0] != kind:
        raise ValueError("An unexpected timeline object was requested.")
    return edit.remaining.popleft()[1]


class SequenceEdit:
    """Reserve every new row before dispatch. Nested native execution consumes the same review."""

    def __init__(self, original, params):
        self.original = deepcopy(original)
        self.params = deepcopy(params)
        self.remaining = deque()
        self.published = False
        self.output = None
        self.identity = None

    def owns(self, registrations):
        """A file replaced between publication and registration must never be undone."""
        from tech_connector.services.state_inspection import _file_identity

        target = self.original["asset_id"]
        if not self.published or set(registrations) != {target}:
            return False
        recorded = registrations[target]
        path = Path(recorded["source_path"])
        return (not recorded["created"] and recorded["content_hash"] == self.output
                and recorded["revision"] == self.expected["state"]["revision"]
                and recorded["dependencies"] == self.expected["state"]["dependencies"]
                and self.identity == (_file_identity(path), _file_identity(Path(str(path) + ".tcmeta"))))

    def reserve(self, kind):
        key = f"{kind}_{uuid.uuid4().hex[:12]}"
        self.remaining.append((kind, key))
        return key

    @contextmanager
    def guard(self):
        if _CURRENT.get() is self:
            yield
            return
        if _CURRENT.get() is not None or self.published:
            raise ValueError("A timeline review cannot be replaced or reused.")
        token = _CURRENT.set(self)
        try:
            yield
            if self.remaining or not self.published:
                raise ValueError("The reviewed timeline was not published in full.")
        finally:
            _CURRENT.reset(token)


def prepare(original, params, project_root):
    from .saved_edit_readback import expected_edit_state
    from tech_connector.services.task_graph import same_value

    edit = _CURRENT.get()
    if edit is None:
        edit = SequenceEdit(original, params)
        edit.expected = expected_edit_state(original, params, reserve=edit.reserve)
        state = edit.expected["state"]
        state["inputs"] = _inputs(project_root, state)
        if any(state["inputs"].get(k) != value for k, value in original["state"]["inputs"].items()):
            raise ValueError("An existing timeline dependency changed during review.")
    elif not same_value(edit.original, original) or not same_value(edit.params, params):
        raise ValueError("Sequence state or arguments changed after review.")
    return edit


def publish(service, record, values):
    from tech_connector.services.state_inspection import _file_identity, _unique_fields
    from tech_connector.services.task_graph import same_value

    edit = _CURRENT.get()
    if edit is None:
        service.database.write_properties(record, values)
        return
    original = edit.original
    if edit.published or edit.remaining or original["asset_id"] != record.asset_id:
        raise ValueError("Missing sequence identities or unexpected publication target.")
    path = record.source_path
    sidecar = Path(str(path) + ".tcmeta")
    metadata_identity = _file_identity(sidecar)
    state = edit.expected["state"]
    if (not same_value(inspect_sequence(service.project_root, service.database, record, original["operation"]), original)
            or _inputs(service.project_root, state) != state["inputs"]):
        raise ValueError("The saved sequence or its inputs changed before publication.")
    intended = json.loads(path.read_bytes(), object_pairs_hook=_unique_fields)
    for name in ("tracks", "bindings", "playback_range"):
        if name in state:
            intended["properties"][name] = state[name]
    if not same_value(intended["properties"], values):
        raise ValueError("Proposed sequence changes disagree with the reviewed timeline.")
    content = json.dumps(intended, indent=2, sort_keys=True, allow_nan=False) + "\n"
    edit.output = hashlib.sha256(content.encode("utf-8")).hexdigest()
    service.database.write_properties(record, values)
    edit.identity = (_file_identity(path), metadata_identity)
    if hashlib.sha256(path.read_bytes()).hexdigest() != edit.output or _file_identity(sidecar) != metadata_identity:
        raise ValueError("Another writer changed the timeline before registration.")
    edit.published = True


def _binding(name, values, reserve):
    for key in _BINDING_FIELDS:
        if key in values and not isinstance(values[key], str):
            raise ValueError("Sequence binding fields must be strings.")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Review an explicit sequence binding name.")
    return {"id": reserve("binding"), "name": name, "tags": [],
            "type": values.get("binding_type") or "possessable",
            **{key: values.get(key, "") for key in _BINDING_FIELDS - {"binding_type"}}}


def _camera_cuts(state, cameras, reserve):
    from .saved_edit_readback import _insert_key

    def track(kind, name, binding="", channels=()):
        return {"id": reserve("track"), "name": name, "type": kind, "binding_id": binding,
                "target_path": "", "parent_id": "", "evaluation_priority": 0,
                "muted": False, "locked": False, "solo": False, "sections": [],
                "default_channels": [{"id": key, "name": key, "value_type": "float", "keys": []}
                                     for key in channels]}

    def section(name, start, end, reference=""):
        return {"id": reserve("section"), "name": name, "asset_id": reference,
                "start_frame": start, "end_frame": end, "row": 0, "source_offset": 0.0,
                "time_scale": 1.0, "blend_type": "absolute", "ease_in": 0, "ease_out": 0,
                "pre_roll": 0, "post_roll": 0, "completion_mode": "restore_state", "channels": []}

    if not cameras:
        raise ValueError("Review at least one camera.")
    cuts = track("camera_cut", "Camera Cuts")
    prior = None
    playback = state.setdefault("playback_range", {})
    for index, item in enumerate(cameras, 1):
        if set(item) - _CAMERA_FIELDS:
            raise ValueError("Unknown camera cut arguments.")
        start = item.get("start_frame", prior if prior is not None else 0)
        end = item.get("end_frame", start + item.get("duration_frames", 1))
        if (type(start) is not int or type(end) is not int or start >= end
                or (prior is not None and start < prior)):
            raise ValueError("Review ordered, non-overlapping camera cut ranges.")
        name = item.get("name") or f"Camera {index}"
        asset = item.get("camera_asset_id", "")
        binding = _binding(name, {"object_id": asset, **item}, reserve)
        state.setdefault("bindings", []).append(binding)
        cuts["sections"].append(section(name, start, end, binding["id"]))
        if asset:
            lens = track("camera", name + " Camera", binding["id"], ("focal_length", "aperture", "focus_distance"))
            lens["sections"].append(section(name, start, end, asset))
            state["tracks"].append(lens)
        if item.get("transform_keys"):
            channels = [prefix + "." + axis for prefix in ("translation", "rotation", "scale") for axis in "xyz"]
            part = track("transform", name + " Transform", binding["id"], channels)
            clip = section(part["name"], start, end)
            clip["channels"] = deepcopy(part["default_channels"])
            for key in item["transform_keys"]:
                if set(key) - {"channel_name", "channel", "frame", "value", "interpolation"} or "value" not in key:
                    raise ValueError("Invalid camera transform key.")
                _insert_key(clip["channels"], {"channel_name": key.get("channel_name") or key.get("channel") or "value",
                            "frame": key.get("frame", start), "value": key["value"],
                            "interpolation": key.get("interpolation") or "linear"})
            part["sections"].append(clip)
            state["tracks"].append(part)
        playback["end"] = max(playback.get("end") or 1, end)
        prior = end
    state["tracks"].append(cuts)


def project(state, params, operation, reserve):
    from .saved_edit_readback import _sequence, _unique
    from tech_connector.services.task_graph import same_value

    old = deepcopy(state)
    if operation == "add_sequence_binding":
        if set(params) - _BINDING_FIELDS - {"asset_id", "name"}:
            raise ValueError("Unexpected sequence binding option.")
        state.setdefault("bindings", []).append(_binding(params["name"], params, reserve))
    elif operation == "author_sequence_camera_cuts":
        _camera_cuts(state, params["cameras"], reserve)
    elif operation in ("duplicate_sequence_section", "split_sequence_section"):
        track = _unique(state["tracks"], params["track_id"])
        sections = track["sections"]
        source = _unique(sections, params["section_id"])
        new = deepcopy(source)
        new["id"] = reserve("section")
        name = source.get("name") or "Section"
        if operation == "duplicate_sequence_section":
            new["name"] = name + " Copy"
            for field in ("start_frame", "end_frame"):
                new[field] += params.get("frame_offset", 0)
            new["row"] = max(0, new.get("row", 0) + params.get("row_offset", 0))
            sections.append(new)
        else:
            cut = params["frame"]
            if not source["start_frame"] < cut < source["end_frame"]:
                raise ValueError("The split must be inside the reviewed section.")
            source["end_frame"] = new["start_frame"] = cut
            new["source_offset"] = float(source.get("source_offset") or 0) + (
                cut - source["start_frame"]) * float(source.get("time_scale") or 1)
            new["name"] = name + " B"
            sections.insert(sections.index(source) + 1, new)
    else:
        _sequence(state["tracks"], params, operation)
    state["dependencies"] = _references(state)
    if not same_value(old, state):
        state["revision"] += 1
