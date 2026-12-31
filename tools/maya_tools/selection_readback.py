"""Inspect the current selection without changing it or relying on a previous reply."""


def inspect_selection(objects: list, replace: bool = True) -> dict:
    if not isinstance(objects, list) or not objects or not all(isinstance(n, str) and n.strip() for n in objects):
        raise ValueError("Expected a nonempty list of target names")
    import maya.cmds as cmds
    observed = set(cmds.ls(selection=True, long=True) or [])
    identities = []
    for name in objects:
        paths = cmds.ls(name, long=True) or []
        if len(paths) != 1 or any(c in name for c in "*?"):
            raise ValueError("Expected one unambiguous Maya object per target")
        identities.append(paths[0])
    if len(set(identities)) != len(identities):
        raise ValueError("Duplicate selection identity")
    return {"matched": [name for name, identity in zip(objects, identities) if identity in observed],
            "unexpected_count": len(observed.difference(identities)) if replace else 0}

