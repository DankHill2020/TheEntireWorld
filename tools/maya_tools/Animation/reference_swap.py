"""Read a loaded reference's shot-side inputs before a rig/LOD swap."""
from __future__ import annotations


def _loaded_reference(cmds, name):
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Supply the exact Maya reference node name, not a path or namespace")
    matches = cmds.ls(name, type="reference") or []
    if len(matches) != 1 or name != matches[0] or name == "sharedReferenceNode":
        raise ValueError(f"Expected one exact Maya reference node named {name!r}")
    if not cmds.referenceQuery(name, isLoaded=True):
        raise ValueError(f"Reference {name!r} is not loaded")
    if cmds.referenceQuery(name, child=True, referenceNode=True):
        raise ValueError(f"Reference {name!r} has nested references. Inspect each exact child contract separately.")
    namespace = cmds.referenceQuery(name, namespace=True).lstrip(":")
    if not namespace:
        raise ValueError("References without a namespace cannot be compared by exact member identity")
    nodes = cmds.referenceQuery(name, nodes=True, dagPath=True) or []
    if not nodes or len(nodes) > 4096:
        raise ValueError("Reference inspection requires between 1 and 4096 native member nodes")
    prefix = namespace + ":"
    by_member = {}
    for node in nodes:
        leaf = node.rsplit("|", 1)[-1].lstrip(":")
        if not leaf.startswith(prefix) or ":" in leaf[len(prefix):]:
            raise ValueError("Reference members must belong directly to the loaded reference namespace")
        member = leaf[len(prefix):]
        if member in by_member and by_member[member] != node:
            raise ValueError(f"Multiple native nodes share reference member {member!r}; do not guess a replacement")
        by_member[member] = node
    if not by_member:
        raise ValueError("The reference has no resolvable members")
    uid = cmds.ls(name, uuid=True) or []
    if len(uid) != 1:
        raise ValueError("Cannot establish the reference node's native identity")
    return {"node":name, "namespace":namespace, "uuid":uid[0],
            "resolved_file":cmds.referenceQuery(name, filename=True, withoutCopyNumber=True)}, by_member


def _owns_plug(cmds, reference, plug):
    node = plug.partition(".")[0]
    if not cmds.referenceQuery(node, isNodeReferenced=True):
        return False
    return cmds.referenceQuery(node, referenceNode=True) == reference


def inspect_swap_inputs(reference_node: str, candidate_reference_node: str = "") -> dict:
    """Compare exact shot-side input plugs without replacing or loading files.

    The optional candidate is a second, already-loaded reference, preferably in
    an isolated rehearsal scene. This is a wiring preflight, not deformation,
    hierarchy, reference edit replay or runtime-equivalence qualification.
    """
    from maya import cmds

    active, source_members = _loaded_reference(cmds, reference_node)
    candidate, candidate_members = (None, {})
    if candidate_reference_node:
        if candidate_reference_node == reference_node:
            raise ValueError("The candidate must be a different loaded reference")
        candidate, candidate_members = _loaded_reference(cmds, candidate_reference_node)
    if candidate and candidate["resolved_file"] == active["resolved_file"]:
        raise ValueError("Both reference nodes resolve to the same asset file, not a replacement")

    slots, problems = [], []
    # Maya returns pairs with the queried destination first, then its source.
    # Do not skip unit conversion: it may carry a real shot-side connection.
    for name, node in sorted(source_members.items()):
        incoming = cmds.listConnections(node, source=True, destination=False,
                                        plugs=True, connections=True) or []
        if len(incoming) % 2:
            raise RuntimeError("Incomplete Maya connection pairs")
        for dest, driver in zip(incoming[::2], incoming[1::2]):
            _, separator, attr = dest.partition(".")
            if not separator or _owns_plug(cmds, reference_node, driver):
                continue
            if len(slots) >= 256:
                raise ValueError("External connection inspection exceeded 256 slots; narrow the reference")
            declared = cmds.getAttr(dest, type=True)
            row = {"member":name, "attribute":attr, "attribute_type":declared,
                   "driver":driver, "driver_type":cmds.nodeType(driver.partition(".")[0])}
            if candidate:
                replacement = candidate_members.get(name, "")
                plug = replacement + "." + attr if replacement else ""
                reason = None
                if not plug or not cmds.objExists(plug):
                    reason = "missing_input"
                elif cmds.getAttr(plug, type=True) != declared:
                    reason = "input_type_changed"
                elif cmds.getAttr(plug, lock=True):
                    reason = "candidate_input_locked"
                elif cmds.connectionInfo(plug, isDestination=True):
                    reason = "candidate_input_already_driven"
                row["candidate_input"] = plug or None
                row["status"] = reason or "available"
                if reason:
                    problems.append({"member":name,"attribute":attr,"reason":reason})
            slots.append(row)
    failed_existing = cmds.referenceQuery(reference_node, editStrings=True,
                                          successfulEdits=False, failedEdits=True) or []
    if failed_existing:
        problems.append({"reason":"preexisting_failed_reference_edits","count":len(failed_existing)})
    return {"ok":True, "read_only":True, "reference":active, "candidate":candidate,
            "external_inputs":slots, "blocking_findings":problems,
            "status":"incompatible_inputs" if problems else "inputs_available" if candidate else "candidate_not_inspected",
            "replacement_authorized":False, "motion_verified":False,
            "limitations":["Loaded reference input wiring only. Check compatible rig behavior, other reference edits and evaluated deformation on an isolated replacement before a live edit."]}



def _digest(value):
    import hashlib
    import json

    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _file_revision(value):
    import hashlib
    from pathlib import Path

    path = Path(value)
    if not path.is_absolute() or path.suffix.lower() not in {".ma", ".mb"} or not path.is_file():
        raise ValueError("An on-disk Maya reference file is required")
    before = path.stat()
    if not 0 < before.st_size <= 128 * 1024 * 1024:
        raise ValueError("Reference file must be between 1 byte and 128 MiB for a bounded preview")
    h = hashlib.sha256()
    count = 0
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            count += len(block)
            if count > before.st_size:
                raise RuntimeError("Reference changed while its revision was being read")
            h.update(block)
    after = path.stat()
    if count != before.st_size or (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
        raise RuntimeError("Reference changed while its revision was being read")
    return {"path":str(path.resolve()),"sha256":h.hexdigest()}


def _options(motion_members, frames):
    import math
    if (not isinstance(motion_members, list) or not 1 <= len(motion_members) <= 8
            or any(not isinstance(x, str) or not x for x in motion_members)
            or len(set(motion_members)) != len(motion_members)):
        raise ValueError("Choose 1–8 distinct joint or transform members to compare")
    if (not isinstance(frames, list) or not 3 <= len(frames) <= 24
            or any(type(x) not in (int, float) or not math.isfinite(x) for x in frames)
            or len(set(frames)) != len(frames)):
        raise ValueError("Choose 3–24 distinct finite sample frames, including intermediate poses")
    return sorted(frames)


def _reference_inventory(cmds, target):
    result = {}
    nodes = cmds.ls(type="reference") or []
    if len(nodes) > 256:
        raise ValueError("Reference inventory exceeds the bounded 256-node check")
    for node in nodes:
        if node not in {"sharedReferenceNode", target}:
            result[node] = {"file":cmds.referenceQuery(node, filename=True),
                            "loaded":bool(cmds.referenceQuery(node,isLoaded=True)),
                            "uuid":(cmds.ls(node,uuid=True) or [None])[0]}
    return result


def _motion_state(cmds, members, motion_members, frames):
    result = {}
    for name in motion_members:
        node = members.get(name)
        if not node or not cmds.objectType(node, isAType="transform"):
            raise ValueError(f"Reference motion member {name!r} must identify one transform or joint")
        result[name] = [list(cmds.getAttr(node + ".worldMatrix[0]", time=frame)) for frame in frames]
    return result


def _wiring_state(cmds, members, inputs, frames):
    result = {}
    for row in inputs:
        member, attribute, driver = row["member"], row["attribute"], row["driver"]
        plug = members.get(member, "") + "." + attribute
        if not cmds.objExists(plug) or not cmds.isConnected(driver, plug):
            raise RuntimeError(f"Shot input {member}.{attribute} lost the original connection")
        uid = cmds.ls(driver.partition(".")[0], uuid=True) or []
        if len(uid) != 1:
            raise RuntimeError("A shot driver's native identity is ambiguous")
        result[member + "." + attribute] = {
            "driver_uuid":uid[0], "driver":driver, "values":[cmds.getAttr(plug,time=frame) for frame in frames]}
    return result


def preview_swap(reference_node, candidate_reference_node, motion_members, frames):
    """Prepare a read-only transaction bound to the files, actual reference and sampled states."""
    from maya import cmds

    frames = _options(motion_members, frames)
    report = inspect_swap_inputs(reference_node, candidate_reference_node)
    if report["status"] != "inputs_available" or not report["external_inputs"]:
        return {**report, "ready":False, "context_fingerprint":None}
    source, source_members = _loaded_reference(cmds, reference_node)
    candidate, candidate_members = _loaded_reference(cmds, candidate_reference_node)
    # Available rig member types must be proven before replacement. Comparing
    # the candidate in its current shot pose to the active rig is not meaningful.
    _motion_state(cmds, candidate_members, motion_members, frames[:1])
    state = {
        "reference":source, "candidate":candidate, "reference_inventory":_reference_inventory(cmds, reference_node),
        "source_revision":_file_revision(source["resolved_file"]),
        "candidate_revision":_file_revision(candidate["resolved_file"]),
        "motion_members":motion_members, "frames":frames, "inputs":report["external_inputs"],
        "motion":_motion_state(cmds, source_members, motion_members, frames),
        "wiring":_wiring_state(cmds, source_members, report["external_inputs"], frames),
    }
    return {"ok":True, "ready":True, "context_fingerprint":_digest(state), "state":state,
            "scope":"Compare the exact shot wiring and sampled motion matrices. Not a whole-mesh or unsampled-frame comparison."}


def _same_motion(before, after):
    import math

    return before.keys() == after.keys() and all(
        len(before[key]) == len(after[key]) and all(
            len(a) == len(b) and all(math.isclose(x, y, rel_tol=1e-8, abs_tol=1e-6) for x, y in zip(a, b))
            for a, b in zip(before[key], after[key])
        ) for key in before
    )


def _observe_swap(cmds, state, expected_path):
    from pathlib import Path

    reference, members = _loaded_reference(cmds, state["reference"]["node"])
    if (reference["uuid"] != state["reference"]["uuid"] or reference["namespace"] != state["reference"]["namespace"]
            or Path(reference["resolved_file"]).resolve() != Path(expected_path).resolve()):
        raise RuntimeError("Reference path, namespace or identity did not match the approved transaction")
    if _reference_inventory(cmds, reference["node"]) != state["reference_inventory"]:
        raise RuntimeError("An unrelated reference changed")
    if cmds.referenceQuery(reference["node"], editStrings=True, successfulEdits=False, failedEdits=True):
        raise RuntimeError("Maya reported failed reference edits")
    wiring = _wiring_state(cmds, members, state["inputs"], state["frames"])
    if _digest(wiring) != _digest(state["wiring"]):
        raise RuntimeError("The sampled values or identities of existing shot inputs changed")
    motion = _motion_state(cmds, members, state["motion_members"], state["frames"])
    if not _same_motion(state["motion"], motion):
        raise RuntimeError("A sampled rig transform no longer matches the original performance")
    return {"reference":reference, "matched_input_count":len(wiring), "sampled_frames":state["frames"],
            "sampled_members":state["motion_members"]}


def apply_swap(reference_node, candidate_reference_node, motion_members, frames, expected_context_fingerprint):
    """Reload only the verified reference, restoring its original version on a failed check."""
    from maya import cmds

    preview = preview_swap(reference_node, candidate_reference_node, motion_members, frames)
    if not preview.get("ready") or not expected_context_fingerprint or preview["context_fingerprint"] != expected_context_fingerprint:
        raise ValueError("Reference or input state changed, or the candidate has blockers. Run the preview again.")
    state = preview["state"]
    time = cmds.currentTime(query=True)
    selection = cmds.ls(selection=True, long=True) or []
    if any("." in obj for obj in selection):
        raise ValueError("Select objects rather than topology components before replacing a reference")

    def restore_ui():
        if cmds.currentTime(query=True) != time:
            cmds.currentTime(time, edit=True)
        if (cmds.ls(selection=True,long=True) or []) != selection:
            cmds.select(selection, replace=True, noExpand=True) if selection else cmds.select(clear=True)
        if (cmds.ls(selection=True,long=True) or []) != selection or cmds.currentTime(query=True) != time:
            raise RuntimeError("Maya could not restore the original selection and time")

    original, replacement = (state[key]["path"] for key in ("source_revision", "candidate_revision"))
    try:
        cmds.file(replacement, loadReference=reference_node, executeScriptNodes=False)
        restore_ui()
        observations = _observe_swap(cmds, state, replacement)
    except Exception as error:
        try:
            if _file_revision(original) != state["source_revision"]:
                raise RuntimeError("The original source file changed and cannot be safely restored")
            cmds.file(original, loadReference=reference_node, executeScriptNodes=False)
            restore_ui()
            _observe_swap(cmds, state, original)
        except Exception as recovery:
            raise RuntimeError(f"Reference replacement failed and rollback could not be verified. Inspect the shot before continuing. Cause: {error}; recovery: {recovery}") from recovery
        raise RuntimeError(f"Reference replacement failed. Original reference and scoped observations were restored. {error}") from error
    return {"ok":True, "observation":observations, "saved":False, "native_undo_guaranteed":False,
            "audit":{"state":state, "time":time, "selection":selection}}


def inspect_swap_result(audit):
    """Read live state against the reviewed baseline, not against a success flag."""
    from maya import cmds

    state = audit["state"]
    result = _observe_swap(cmds, state, state["candidate_revision"]["path"])
    if ((cmds.ls(selection=True, long=True) or []) != audit["selection"]
            or cmds.currentTime(query=True) != audit["time"]):
        raise RuntimeError("Selection or current time no longer matches the reference swap")
    return {"ok":True, **result, "scope":"Exact shot inputs and sampled transforms, not full-surface deformation."}
