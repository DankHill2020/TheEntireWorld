"""Inspect the current selection without changing it or relying on a previous reply."""


def inspect_selection(nodes: list, replace: bool = True) -> dict:
    if not isinstance(nodes, list) or not nodes or not all(isinstance(n, str) and n.strip() for n in nodes):
        raise ValueError("Expected a nonempty list of target names")
    import hou
    observed = {node.path() for node in hou.selectedNodes()}
    identities = []
    for name in nodes:
        node = hou.node(name)
        if node is None or not name.startswith("/"):
            raise ValueError("Expected a resolved absolute Houdini node path")
        identities.append(node.path())
    if len(set(identities)) != len(identities):
        raise ValueError("Duplicate selection identity")
    return {"matched": [name for name, identity in zip(nodes, identities) if identity in observed],
            "unexpected_count": len(observed.difference(identities)) if replace else 0}

