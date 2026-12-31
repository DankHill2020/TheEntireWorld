"""Portable continuous skin with the fitted rest axes and a baked pose-test take."""
from __future__ import annotations

import numpy as np

from .character_limbs import POSE_TEST_FPS as _FPS, iter_pose_samples, solve_character_pose
from .figure_exchange import _RigGlb
from .rig_evaluation_service import _quaternion_from_column_matrix
from ..deformation.blend_shape import blend_shape_target_from_dict
from ..deformation.character_binding import _Surface, _pack
from ..deformation.character_correctives import corrective_weights



def _normals(points, triangles):
    first, second, third = triangles.T
    faces = np.cross(points[second] - points[first], points[third] - points[first])
    normals = np.zeros_like(points)
    for corner in triangles.T:
        np.add.at(normals, corner, faces)
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    if not lengths.all():
        raise ValueError("Check for folded or inconsistently wound faces in the character surface.")
    return normals / lengths


def _mesh(rig, name, skin, shapes, surface, uvs):
    points, triangles = surface.points, surface.triangles
    palette, weights = _pack(skin["weights"], rig.ids, len(points))
    normals = _normals(points, triangles)
    attributes = dict(POSITION=rig.write("VEC3", points, bounds=True),
                      NORMAL=rig.write("VEC3", normals),
                      JOINTS_0=rig.write("VEC4", palette, joint=True),
                      WEIGHTS_0=rig.write("VEC4", weights))
    if uvs is not None:
        if np.shape(uvs) != (len(points), 2):
            raise ValueError("Provide one UV pair per exported vertex.")
        attributes["TEXCOORD_0"] = rig.write("VEC2", uvs)
    primitive = dict(attributes=attributes, indices=rig.write("SCALAR", triangles.ravel(), indices=True))
    mesh = dict(name=name, primitives=[primitive])
    targets = {}
    for row in shapes:
        target = blend_shape_target_from_dict(row).validated(len(points))
        if (target.target_id in targets or len(target.frames) != 1 or target.frames[0].weight != 1
                or target.driver or target.animation_keys or target.weight):
            raise ValueError("Bake a single unit frame per unique corrective before exporting.")
        targets[target.target_id] = target
        delta = np.zeros_like(points)
        for index, offset in target.frames[0].deltas.items():
            delta[index] = offset
        if target.mask is not None:
            delta *= np.asarray(target.mask.values)[:, None]
        normal_delta = _normals(points + delta, triangles) - normals
        primitive.setdefault("targets", []).append(dict(
            POSITION=rig.write("VEC3", delta, bounds=True), NORMAL=rig.write("VEC3", normal_delta)))
    if targets:
        mesh.update(weights=[0.] * len(targets), extras=dict(targetNames=[t.name for t in targets.values()]))
    return mesh, targets


def _sample_correctives(fit, morphs, matrices, start):
    """Bake the same intermediate rotations inspected during deformation testing."""
    from itertools import chain

    for step, world in enumerate(chain(iter_pose_samples(fit, matrices), [matrices]), start=1):
        for drivers, targets, curve in morphs.values():
            values = corrective_weights(fit, world, drivers)
            if values.keys() - targets.keys():
                raise ValueError("A corrective driver references an absent shape.")
            sample = [min(t.maximum, max(t.minimum, values.get(name, 0.))) for name, t in targets.items()]
            curve[start + step] = curve[start + _FPS - step] = sample


def _clip(rig, document, fit, morphs):
    tests = document["test_poses"]
    if not tests:
        raise ValueError("Run the character pose tests before exporting the take.")
    clip = dict(name="Pose Tests", samplers=[], channels=[],
                extras=dict(fps=_FPS, poses=[dict(name=row["name"], frame=_FPS*i + (_FPS // 2))
                                             for i, row in enumerate(tests)]))
    samples = len(tests)*2 + 1
    times = rig.write("SCALAR", (np.arange(samples)*.5)[:, None], bounds=True)
    tracks = {}
    for i, row in enumerate(tests):
        solved = solve_character_pose(fit, row["pose"])
        deltas = {k: np.reshape(v, (4, 4))[:3, :3] for k, v in solved["matrices"].items()}
        deltas[""] = np.eye(3)
        for joint, parent in fit["parents"].items():
            node = rig.ids[joint]
            if not parent:
                position = solved["positions"][joint]
                bind = rig.nodes[node]["translation"]
                if position != bind:
                    tracks.setdefault((node, "translation"), [bind]*samples)[2*i+1] = position
            change = deltas[joint] @ deltas[parent].T
            if np.max(np.abs(change - np.eye(3))) < 1.e-10:
                continue
            # Re-express Garden's bind-world delta in the authored parent basis.
            local = rig.axes[joint] @ change @ rig.axes[parent].T
            q = _quaternion_from_column_matrix(local.T)
            bind = rig.nodes[node]["rotation"]
            tracks.setdefault((node, "rotation"), [bind]*samples)[2*i+1] = q if q @ bind >= 0 else -q
        if morphs:
            _sample_correctives(fit, morphs, solved["matrices"], i * _FPS)

    def channel(node, path, inputs, output):
        clip["channels"].append(dict(sampler=len(clip["samplers"]), target=dict(node=node, path=path)))
        clip["samplers"].append(dict(input=inputs, output=output, interpolation="LINEAR"))

    if not tracks:
        raise ValueError("The pose tests did not move the character skeleton.")
    for (node, path), values in tracks.items():
        channel(node, path, times, rig.write("VEC4" if path == "rotation" else "VEC3", values))
    if morphs:
        frames = rig.write("SCALAR", (np.arange(len(tests)*_FPS + 1)/_FPS)[:, None], bounds=True)
        for mesh_node, (_, _, curve) in morphs.items():
            channel(mesh_node, "weights", frames, rig.write("SCALAR", curve.ravel()))
    return clip


def character_glb_bytes(document, vertices, faces, *, uvs=None, layers=()) -> bytes:
    """Bake the body and ordered garment skins to one shared skeleton and pose take.

    Each layer supplies its own seam-expanded vertices, faces and optional UVs.
    Its weights, corrective shapes and drivers belong to the matching deformer.
    """
    from .imported_character import character_fit_from_document

    fit = character_fit_from_document(document)
    rig = _RigGlb(document, document["name"])
    geometry = (dict(vertices=vertices, faces=faces, uvs=uvs), *layers)
    if len(document["deformers"]) != len(geometry):
        raise ValueError("Supply one mesh per deformer, beginning with the character body.")
    meshes, morphs = [], {}
    triangles = 0
    for index, (skin, layer) in enumerate(zip(document["deformers"], geometry)):
        name = skin.get("name") if index else rig.name
        if not name or not isinstance(name, str):
            raise ValueError("Name each garment before exporting.")
        if layer.get("name", skin.get("name")) != skin.get("name"):
            raise ValueError("Export the garment meshes in the same order as their skin deformers.")
        surface = _Surface.from_mesh(layer["vertices"], layer["faces"])
        triangles += len(surface.triangles)
        source = skin if index else document
        shapes = source.get("blend_shapes", skin.get("blend_shapes", []))
        drivers = source.get("pose_space_deformers", skin.get("pose_space_deformers", []))
        mesh, targets = _mesh(rig, name, skin, shapes, surface, layer.get("uvs"))
        if {driver["target_id"] for driver in drivers} != targets.keys():
            raise ValueError(f"Each corrective on {name} must have a corresponding pose driver.")
        node = len(rig.nodes)
        rig.roots.append(node)
        rig.nodes.append(dict(name=name + "_Mesh", mesh=index, skin=0))
        meshes.append(mesh)
        if targets:
            curve = np.zeros((len(document["test_poses"])*_FPS + 1, len(targets)), dtype=np.float32)
            morphs[node] = drivers, targets, curve
    clip = _clip(rig, document, fit, morphs)
    return rig.finish(meshes, clip, triangles,
                      extras=dict(omitted=["editable controls", "live corrective drivers", "source materials"]))
