"""Read texture-border edge IDs with Maya OpenMaya, without selecting anything."""


def inspect_uv_border_edges(mesh_name, edge_ids=None, uv_set=""):
    """Separate geometric boundary edges from UV seams in a chosen UV set."""
    from maya import cmds
    from maya.api import OpenMaya as om

    if not mesh_name or any(ch in mesh_name for ch in "*?[]"):
        raise ValueError("Specify an exact mesh name")
    paths = cmds.ls(mesh_name, long=True) or []
    if len(paths) != 1:
        raise ValueError("Choose an unambiguous mesh")
    shape = paths[0]
    if cmds.nodeType(shape) == "transform":
        shapes = cmds.listRelatives(shape, shapes=True, noIntermediate=True, type="mesh", fullPath=True) or []
        if len(shapes) != 1:
            raise ValueError("Choose the exact mesh shape")
        shape = shapes[0]
    elif cmds.nodeType(shape) != "mesh":
        raise ValueError("This is not a mesh")
    selection = om.MSelectionList()
    selection.add(shape)
    path = selection.getDagPath(0)
    mesh = om.MFnMesh(path)
    name = uv_set or mesh.currentUVSetName()
    if name not in mesh.getUVSetNames():
        raise ValueError(f"UV set {name!r} does not exist on the mesh")
    if edge_ids is None:
        if mesh.numEdges > 8192:
            raise ValueError("Large meshes need an explicit batch of up to 8192 edge IDs")
        ids = range(mesh.numEdges)
    else:
        if (not isinstance(edge_ids, list) or len(edge_ids) > 8192
                or any(type(e) is not int or not 0 <= e < mesh.numEdges for e in edge_ids)):
            raise ValueError("Provide a list of up to 8192 valid edge IDs")
        ids = sorted(set(edge_ids))
    result = dict(open_edges=[], seam_edges=[], continuous_edges=[], missing_uv_edges=[], nonmanifold_edges=[])
    edge = om.MItMeshEdge(path)
    polygon = om.MItMeshPolygon(path)
    faces = {}
    for index in ids:
        edge.setIndex(index)
        connected = edge.getConnectedFaces()
        if len(connected) == 1:
            result["open_edges"].append(index)
            continue
        if len(connected) != 2:
            result["nonmanifold_edges"].append(index)
            continue
        v1, v2 = edge.vertexId(0), edge.vertexId(1)
        pairs = []
        for face in connected:
            if face not in faces:
                polygon.setIndex(face)
                # Match face-corner UV IDs against mesh vertex IDs so face
                # winding and coincident but disconnected UVs cannot fool us.
                if polygon.hasUVs(name):
                    faces[face] = {v: polygon.getUVIndex(i, name) for i, v in enumerate(polygon.getVertices())}
                else:
                    faces[face] = {}
            uv = faces[face]
            pairs.append((uv.get(v1, -1), uv.get(v2, -1)))
        if any(min(pair) < 0 for pair in pairs):
            result["missing_uv_edges"].append(index)
        elif pairs[0] != pairs[1]:
            result["seam_edges"].append(index)
        else:
            result["continuous_edges"].append(index)
    return dict(ok=True, mesh=shape, uv_set=name, edge_count=len(ids),
                border_edges=sorted(result["open_edges"] + result["seam_edges"]), **result)
