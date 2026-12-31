"""Fit existing skeletons to Garden figure landmarks without changing the source hierarchy."""
from __future__ import annotations

from .figure_asset_service import _garden, _oriented
from .tc_rig_template_service import (
    DEFAULT_TC_BIPED_TEMPLATE, _joint_matrix, character_template_joints, default_character_template,
)


def _landmarks(parts, bounds, quadruped):
    """Recover segment ends in metres, excluding the overlap of adjacent pieces."""
    import numpy as np
    from blender_tools.biped_form import limb_overlap

    def center(name):
        return np.asarray(bounds[name]["center"])

    def extent(name):
        return np.asarray(bounds[name]["half_extents"])

    def ends(name):
        part = parts[name]
        length = part["size"][2]
        overlap = 0 if quadruped else limb_overlap(name)
        if length <= overlap:
            raise ValueError(f"Cannot locate joints in {name}. Check the segment length.")
        half = .5 * (1 - overlap / length)
        return [center(name) + _garden(v) for v in _oriented(part, [(0, 0, half), (0, 0, -half)])]

    head = center("Head") - extent("Head") * [0, .52, .22]
    points, binding, feet = {}, {}, {}
    if quadruped:
        points.update(origin=np.zeros(3), head=head)
        binding.update(Body="root", Head="head", Bib="spine_03", Tail="tail_01", LowerBeak="jaw")
        for side in ("L", "R"):
            for part, limb, proximal in (("Fore", "front", "shoulder"), ("Hind", "hind", "hip")):
                leg, paw = (p + "_" + part + "_" + side for p in ("Leg", "Paw"))
                start, end = ends(leg)
                key = side + "_" + limb + "_"
                points[key + proximal], points[key + "paw"] = start, end
                binding[leg], binding[paw] = key + proximal, key + "paw"
                feet[limb + "_" + side] = (key + "paw", paw)
            for feature in ("Ear", "Eye"):
                name = feature + "_" + side
                if name in parts:
                    binding[name] = side + "_" + feature.lower()
                    points[binding[name]] = center(name) - extent(name) * [0, .65 if feature == "Ear" else 0, 0]
        rump = (points["L_hind_hip"] + points["R_hind_hip"]) / 2
        chest = (points["L_front_shoulder"] + points["R_front_shoulder"]) / 2
        points.update(root=rump, spine_03=chest)
        if "Tail" in parts:
            start, end = ends("Tail")
            if np.linalg.norm(start-rump) > np.linalg.norm(end-rump):
                start, end = end, start
            points.update(tail_01=start, tail_tip_02=end)
    else:
        points.update(Reference=np.zeros(3), Head=head)
        binding.update(Body="Hips", Head="Head", Breastplate="Spine2", Scarf="Neck", Collar="Neck")
        for side, prefix in (("L", "Left"), ("R", "Right")):
            suffix = "_" + side
            hip, ankle = ends("Leg" + suffix)
            shoulder, elbow = ends("Sleeve" + suffix)
            forearm, wrist = ends("Cuff" + suffix)
            for slot, point in (("UpLeg", hip), ("Foot", ankle), ("Arm", shoulder),
                                ("ForeArm", (forearm + elbow)/2), ("Hand", wrist), ("Eye", center("Eye"+suffix))):
                points[prefix + slot] = point
            for part, slot in (("Leg", "UpLeg"), ("Boot", "Foot"), ("BootTop", "Leg"),
                               ("Sleeve", "Arm"), ("Cuff", "ForeArm"), ("Hand", "Hand"),
                               ("Pauldron", "Arm"), ("Eye", "Eye"), ("Thumb", "HandThumb1")):
                binding[part + suffix] = prefix + slot
            feet[side.lower()] = (prefix + "Foot", "Boot" + suffix)
        points["Hips"] = (points["LeftUpLeg"] + points["RightUpLeg"])/2
        chest = (points["LeftArm"] + points["RightArm"])/2
        points["Spine2"] = chest
        for prefix in ("Left", "Right"):
            points[prefix+"Shoulder"] = chest + (points[prefix+"Arm"] - chest)*.3
    return points, binding, feet


def _fit_chains(parents, reference, anchors, scale):
    """Transfer the template's bend between measured endpoints, preserving short side branches."""
    import numpy as np

    fitted = dict(anchors)
    for end in anchors:
        start = parents[end]
        chain = []
        while start and start not in fitted:
            chain.append(start)
            start = parents[start]
        if not start or not chain:
            continue
        axis = reference[end] - reference[start]
        squared = axis @ axis
        for i, key in enumerate(chain):
            offset = reference[key] - reference[start]
            t = float(np.clip(offset @ axis / squared, 0., 1.)) if squared > 1e-12 else 1-(i+1)/(len(chain)+1)
            fitted[key] = fitted[start] + t*(fitted[end]-fitted[start]) + scale*(offset-t*axis)
    for key, parent in parents.items():
        if key not in fitted:
            fitted[key] = fitted.get(parent, 0) + scale*(reference[key] - reference.get(parent, 0))
    return fitted


def fit_figure_template(members, bounds, hierarchy, edits, pinned_id=None):
    """Return the full skeleton, part bindings and template identity for a saved character."""
    import numpy as np

    parts = {label: part for part, _, label in members}
    quadruped = "Bib" in parts
    path = (DEFAULT_TC_BIPED_TEMPLATE if pinned_id == "tc_biped_v1" and not quadruped
            else default_character_template(quadruped))
    identity, rows = character_template_joints(path)
    if pinned_id is not None and identity != pinned_id:
        raise ValueError(f"Restore the original {pinned_id} template or review a new fit.")
    slots = {r[k]: r["id"] for r in rows for k in ("slot", "face_slot") if r.get(k)}
    names = {r["id"] for r in rows}
    points, binding, feet = _landmarks(parts, bounds, quadruped)
    missing = (points.keys() | {v for k, v in binding.items() if k in parts}) - slots.keys()
    if missing:
        raise ValueError("Incomplete character template. Missing slots " + ", ".join(sorted(missing)))
    anchors = {slots[key]: value for key, value in points.items()}
    by_id = {row["id"]: row for row in rows}
    parents = {key: row.get("parent", "") for key, row in by_id.items()}
    reference = {}
    for key, row in by_id.items():
        reference[key] = (np.asarray(row["world_position"]) if "world_position" in row
                          else reference.get(parents[key], 0) + np.asarray(row["t"]))
    head = slots["head" if quadruped else "Head"]
    if reference[head][1] <= 0 or anchors[head][1] <= 0:
        raise ValueError("Check the reference skeleton and the figure's standing height.")
    scale = anchors[head][1] / reference[head][1]
    # Fit reverse-foot banks to the measured ground and ankle height.
    for prefix, (slot, mesh) in feet.items():
        ankle = prefix + "_ankle_RFL"
        if ankle not in by_id:
            continue
        ref = reference[ankle]
        ground = bounds[mesh]["center"][1] - bounds[mesh]["half_extents"][1]
        for key, point in reference.items():
            if key.startswith(prefix + "_") and key.endswith("_RFL"):
                anchors[key] = points[slot] + (point - ref)*scale
                if ref[1] > 0:
                    anchors[key][1] = ground + (points[slot][1] - ground)*point[1]/ref[1]
    assignments, overrides = {}, {}
    for label, parent, _ in hierarchy:
        edit = edits.get(label, {})
        if "parent" in edit:
            raise ValueError("Assign a template joint instead of changing the character hierarchy.")
        target = edit.get("joint") or (slots[binding[label]] if label in binding else assignments[parent])
        if target not in names:
            raise ValueError("Unknown template joint: " + target)
        assignments[label] = target
        if "pivot" in edit and overrides.setdefault(target, edit["pivot"]) != edit["pivot"]:
            raise ValueError("Conflicting pivots for shared joint " + target)
    anchors.update({k: np.asarray(v) for k, v in overrides.items()})
    fitted = _fit_chains(parents, reference, anchors, scale)
    return fitted_template_joints(rows, fitted), assignments, identity


def fitted_template_joints(rows, fitted):
    """Keep the authored joint axes and metadata for both mesh and figure fits."""
    import numpy as np

    bones = []
    for row in rows:
        key = row["id"]
        axes = np.asarray(_joint_matrix(row)).reshape(4, 4)[:3, :3]
        bones.append(dict(name=key, parent=row.get("parent", ""), position=fitted[key].tolist(),
                          local_bind_axes=axes.tolist(),
                          **{k: row[k] for k in ("slot", "face_slot", "category", "preferred_angle") if k in row}))
    return bones
