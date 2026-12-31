"""Blender undo expectations, held separately from the consumable undo/redo buffers.

Record the intended state before the undo starts. Only an independent live read
can satisfy it. Reopening a different Blender process cannot validate old undo
IDs and must request reconciliation rather than repeat an undo.
"""

from collections import OrderedDict


_EXPECTED = OrderedDict()


def remember_undo(kind, checkpoint_id, name, target):
    """Retain only identities, reference digests and bounded selection indices."""
    key = (kind, checkpoint_id)
    value = (name, target)
    if key in _EXPECTED and _EXPECTED[key] != value:
        raise ValueError("The undo target differs from its original reviewed state")
    _EXPECTED[key] = value
    while len(_EXPECTED) > 32:
        _EXPECTED.popitem(last=False)


def _expected(kind, checkpoint_id):
    try:
        return _EXPECTED[kind, checkpoint_id]
    except KeyError:
        raise ValueError("No retained pre-undo target in this Blender process") from None


def inspect_restored_shapes(checkpoint_id: str) -> dict:
    from blender_tools.Rigging.shape_key_repair import _state

    name, (indices, revision, protected) = _expected("shapes", checkpoint_id)
    state = _state(name, list(indices))
    return {"coordinates_restored": state["coordinate_revision"] == revision,
            "protected_unchanged": state["protected"] == protected}


def inspect_restored_bones(checkpoint_id: str) -> dict:
    from blender_tools.Rigging.bone_rename import _checkpoint_fingerprint, _meshes, _rig, _snapshot

    name, target = _expected("bones", checkpoint_id)
    rig = _rig(name)
    observed = _snapshot(rig, _meshes(rig))
    return {"rig_and_bindings_restored": _checkpoint_fingerprint(observed) == target}


def inspect_restored_keys(checkpoint_id: str) -> dict:
    from blender_tools.animation import _duplicate_keys_state, _key_hash

    name, (identities, digest) = _expected("keys", checkpoint_id)
    state = _duplicate_keys_state(name, None, None, require_selection=False)
    current = tuple(state["context"][field] for field in ("object_uid", "action_uid", "slot"))
    return {"same_action_slot": identities == current, "curves_restored": _key_hash(state["records"]) == digest}
