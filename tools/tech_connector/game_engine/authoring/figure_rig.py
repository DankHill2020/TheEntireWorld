"""Create a reversible, articulated draft from verified, independently editable parts."""
from __future__ import annotations

from copy import deepcopy
import math

from .figure_asset_service import _garden, _geometry, _members, inspect_figure
from .tc_mesh_modeling_service import MeshTopology, inspect_mesh_topology
from ..assets.rig_asset_service import ordered_rig_bones
from ..deformation.skinning_tool_service import auto_skin_cluster, inspect_skin_poses


def _by_part(rows, known, *, pose=False):
    allowed = {"part", "rotate"} if pose else {"part", "parent", "pivot", "detachable", "joint"}
    result = {}
    if rows is None:
        return result
    if not isinstance(rows, list):
        raise ValueError("Use a list of part settings.")
    for row in rows:
        if not isinstance(row, dict) or set(row) - allowed or not isinstance(row.get("part"), str):
            raise ValueError("Use a named part with only " + ", ".join(sorted(allowed)))
        key = row["part"]
        if key not in known or key in result:
            raise ValueError("Unknown or repeated figure part: " + key)
        if "joint" in row and (not isinstance(row["joint"], str) or not row["joint"].strip()):
            raise ValueError("Select a joint from the fitted skeleton.")
        if "parent" in row and not isinstance(row["parent"], str):
            raise ValueError("Parent must be another part name or the empty string for the root.")
        if type(row.get("detachable", False)) is not bool:
            raise ValueError("Choose true or false for detachable.")
        vector = "rotate" if pose else "pivot"
        if pose or vector in row:
            v = row.get(vector)
            if (not isinstance(v, list) or len(v) != 3 or
                    any(type(x) not in (float, int) or not math.isfinite(x) for x in v)):
                raise ValueError("Use three finite numbers for " + vector)
        result[key] = deepcopy(row)
    return result


def _choose_parents(bounds, links):
    """Connect adjacent pieces outward from the largest part. Explicit edits take priority."""
    root = next((k for k, v in links.items() if v.get("parent") == ""), None)
    eligible = [k for k in bounds if not links.get(k, {}).get("parent")]
    if not eligible:
        raise ValueError("Choose one root and remove cycles.")
    root = root or max(eligible, key=lambda k: math.prod(bounds[k]["half_extents"]))
    parents = {root: ""}
    remaining = dict.fromkeys(k for k in bounds if k != root)
    closest = {}
    last = root
    while remaining:
        a = bounds[last]
        for k in remaining:
            b = bounds[k]
            delta = [abs(x-y) for x, y in zip(a["center"], b["center"])]
            gap = sum(max(0, d-u-v)**2 for d, u, v in zip(delta, a["half_extents"], b["half_extents"]))
            pair = (gap, sum(d*d for d in delta), last)
            if k not in closest or pair < closest[k]:
                closest[k] = pair
        candidates = [k for k in remaining if links.get(k, {}).get("parent", closest[k][2]) in parents]
        if not candidates:
            raise ValueError("Choose one root. Check part names and remove hierarchy cycles.")
        last = min(candidates, key=closest.get)
        parents[last] = links.get(last, {}).get("parent", closest[last][2])
        del remaining[last]
    return parents


def preview_figure_rig(name, links=None, pose=None, *, project_root, database=None, progress=None,
                       template_id=None):
    """Fit a saved character or rigid assembly in Garden world metres and measure its pose."""
    import numpy as np
    from .joint_placement import fit_joint_positions
    from .rig_evaluation_service import _local_matrix
    from ..assets.asset_batch_readback import _bytes, _hash

    source = inspect_figure(name, project_root=project_root, database=database)
    members = list(_members(source["parts"]))
    names = {label for _, _, label in members}
    if len(names) != len(members):
        raise ValueError("Each expanded part needs a distinct name.")
    from blender_tools.figure_profiles import figure_parents

    parents = figure_parents([label for _, _, label in members])
    use_template = bool(parents) and template_id != "parts"
    edits = _by_part(links, names)
    meshes, bounds, details, pivots = {}, {}, {}, {}
    for i, (part, repeat, label) in enumerate(members):
        if progress:
            progress(i, 2*len(members), label)
        offset = _garden([v + repeat*s for v, s in zip(part["location"], part.get("step", [0]*3))])
        local = _geometry(part)
        mesh = MeshTopology.from_data((np.add(point, offset) for point in local.vertices), local.faces)
        info = inspect_mesh_topology(mesh)
        defects = [k for k, v in info.items() if k != "components" and v]
        if len(info["components"]) != 1 or defects:
            raise ValueError(f"{label} needs a single closed surface. Check " + ", ".join(defects or ["islands"]))
        box = info["components"][0]["collision"]
        overrides = edits.get(label, {})
        # A shared skeleton pivot may lie outside individual attached meshes.
        # Only an assembly's own geometry constrains its local joint to the interior.
        landmarks = {label: overrides["pivot"]} if not use_template and "pivot" in overrides else None
        fit = fit_joint_positions({label: box["center"]}, mesh.vertices, mesh.faces, landmark_points=landmarks)
        pivots[label] = fit["positions"][label]
        bounds[label] = box
        meshes[label] = mesh
        details[label] = dict(name=label, pivot=pivots[label], center=box["center"], collision=box,
                              material=part["material"], detachable=overrides.get("detachable", False),
                              section=fit["sections"][label], vertices=len(mesh.vertices))
    if use_template:
        from .figure_template import fit_figure_template

        hierarchy = ordered_rig_bones([dict(name=k, parent=v) for k, v in parents.items()])
        joints, assigned, template_id = fit_figure_template(members, bounds, hierarchy, edits, template_id)
        bones = ordered_rig_bones(joints)
    else:
        if template_id not in (None, "parts") or any("joint" in row for row in edits.values()):
            raise ValueError("This assembly has no matching character template.")
        if parents:
            parents.update({k: row["parent"] for k, row in edits.items() if "parent" in row})
            if list(parents.values()).count("") != 1:
                raise ValueError("Choose exactly one root after editing the figure hierarchy.")
        else:
            parents = _choose_parents(bounds, edits)
        bones = hierarchy = ordered_rig_bones([dict(name=k, parent=v, position=pivots[k]) for k, v in parents.items()])
        assigned = {k: k for k in names}

    joint_data = {k: b for k, _, b in bones}
    rotations = {}
    for key, row in _by_part(pose, names | joint_data.keys(), pose=True).items():
        joint = assigned.get(key, key)
        if rotations.setdefault(joint, row["rotate"]) != row["rotate"]:
            raise ValueError("Conflicting rotations for shared joint " + joint)
    controls, skins, transforms, angles = [], [], {}, {}
    error = 0.
    for label, parent, bone in bones:
        ctrl = "FK_" + label
        if ctrl in names:
            raise ValueError("A part conflicts with control " + ctrl)
        controls.append(dict(name=ctrl, target=label, parent="FK_" + parent if parent else "", type="fk"))
        angles[ctrl] = dict(rotate=rotations.get(label, [0., 0., 0.]))
        # Final bind-to-pose matrices, using Garden's row-vector convention.
        delta = _local_matrix(angles[ctrl])
        pivot = np.asarray(bone["position"])
        delta[3, :3] = pivot - pivot @ delta[:3, :3]
        if parent:
            delta = delta @ transforms[parent]
        transforms[label] = delta
    for i, (label, parent, _) in enumerate(hierarchy):
        if progress:
            progress(i+len(members), 2*len(members), label)
        joint = assigned[label]
        bone = joint_data[joint]
        delta = transforms[joint]
        pivot = np.asarray(bone["position"])
        if use_template:
            details[label].update(joint=joint, pivot=bone["position"])
        mesh = meshes[label]
        cluster = auto_skin_cluster(mesh_id=label, vertices=mesh.vertices, faces=mesh.faces,
                                    influences=[bone], rigid=True, max_influences=1).cluster
        if (cluster.vertex_count != len(mesh.vertices) or any(row.vertex_index != idx or row.weights != {joint: 1.}
                for idx, row in enumerate(cluster.vertex_weights))):
            raise ValueError("Rigid skin assignment failed for " + label)
        # The motion diagnostic deliberately rejects tests where nothing moved.
        # Exercise a stationary piece separately and preserve the actual requested pose.
        stationary = np.allclose(delta, np.eye(4), rtol=0, atol=1e-12)
        probe = delta
        if stationary:
            probe = _local_matrix({"rotate": [0, 0, 30]})
            probe[3, :3] = pivot - pivot @ probe[:3, :3]
        report = inspect_skin_poses(cluster, vertices=mesh.vertices, faces=mesh.faces,
                                    poses={"preview": {joint: probe.flatten().tolist()}})
        if not report["ok"]:
            raise ValueError(f"Deformation failed for {label}: {report['issues']}")
        metrics = report["poses"]["preview"]
        error = max(error, abs(metrics["max_stretch"] - 1), abs(metrics["min_edge_ratio"] - 1))
        detail = details[label]
        detail.update(parent=parent, posed_center=(np.asarray(detail["center"]) @ delta[:3, :3] + delta[3,:3]).tolist(),
                      posed_pivot=(pivot @ delta[:3, :3] + delta[3,:3]).tolist(), matrix=delta.flatten().tolist(),
                      moved_vertices=0 if stationary else metrics["moved_vertices"],
                      tested_with_probe=bool(stationary))
        # A constant weight applies to every vertex in the referenced piece.
        skins.append(dict(name="Skin_" + label, type="skin", mesh=label, vertex_count=cluster.vertex_count,
                          constant_weights={joint: 1.0}, material=detail["material"],
                          collision=detail["collision"], detachable=detail["detachable"]))
    if not math.isfinite(error) or error > 1e-6:
        raise ValueError("A rigid pose changed the lengths of mesh edges.")
    metadata = dict(native_figure=name, source_asset_id=source["level_asset_id"], links=deepcopy(links or []),
                    pose=deepcopy(pose or []), source_hash=_hash(_bytes([source["parts"], source["materials"]])))
    if use_template:
        metadata["template_id"] = template_id
    document = dict(schema="tech_connector.rig_interchange.v1", name=name + "_Rig", root_node=bones[0][0],
                    joints=[b for _, _, b in bones], controls=controls, deformers=skins,
                    evaluation_order=[c["name"] for c in controls], capture_metadata=metadata,
                    axis_conventions=dict(up="Y", forward="+Z" if use_template else "-Z", handedness="right", units="m"),
                    poses=[dict(name="Preview", controls=angles)])
    return dict(ok=True, source_asset_id=source["level_asset_id"], document=document,
                parts=[details[k] for k, _, _ in hierarchy], vertices=source["vertices"], max_edge_error=error,
                limitations=["Each piece follows one joint. Template helpers have no drivers." if use_template
                             else "Review inferred parents and pivots. Each part is rigid.",
                             "Collision boxes and detachment are metadata. No runtime behavior is installed."])
