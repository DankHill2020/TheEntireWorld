"""Inspect the current selection without changing it or relying on a previous reply."""


def inspect_selection(nodes: list, replace: bool = True) -> dict:
    if not isinstance(nodes, list) or not nodes or not all(isinstance(n, str) and n.strip() for n in nodes):
        raise ValueError("Expected a nonempty list of target names")
    from pymxs import runtime as rt
    observed = {node.handle for node in rt.selection}
    lookup = {}
    for obj in rt.objects:
        lookup.setdefault(str(obj.name), []).append(obj.handle)
    if any(len(lookup.get(name, ())) != 1 for name in nodes):
        raise ValueError("Expected one unambiguous 3ds Max node per target")
    identities = [lookup[name][0] for name in nodes]
    if len(set(identities)) != len(identities):
        raise ValueError("Duplicate selection identity")
    return {"matched": [name for name, identity in zip(nodes, identities) if identity in observed],
            "unexpected_count": len(observed.difference(identities)) if replace else 0}

