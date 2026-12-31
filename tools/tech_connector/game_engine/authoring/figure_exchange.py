"""Portable glTF 2.0 writer for Garden skeletons and rigid figures. Keep the editable source for round trips."""
from __future__ import annotations

import json
import struct

from . import tc_animation_take_service as takes
from .figure_asset_service import _garden, _geometry, _members
from .figure_rig import preview_figure_rig
from .procedural_geometry_advanced_service import _pack_face_uvs
from .rig_evaluation_service import _local_matrix, _quaternion_from_column_matrix
from ..assets.mesh_lod_readback import _inspect_glb
from ..scene.federated_scene_service import EditableRigGraph


def _clip(document, ids, axes, write):
    """Sample the native curves from rest to the approved pose and back."""
    graph = EditableRigGraph()
    take = takes.create_take(graph, "Pose", start_frame=0, end_frame=24, frame_rate=24)
    clip = dict(name="Pose", samplers=[], channels=[])
    times = None
    parents = {j["name"]: j["parent"] for j in document["joints"]}
    for control in document["controls"]:
        key = control["name"]
        angles = document["poses"][0]["controls"][key]["rotate"]
        if not any(angles):
            continue
        if max(map(abs, angles)) > 360:
            raise ValueError("Split rotations over one turn into additional keyframes.")
        graph.add_node(key, "transform", node_id=key)
        channels = ["rotate"+axis for axis in "XYZ"]
        for attr, angle in zip(channels, angles):
            for frame, value in ((0, 0), (12, angle), (24, 0)):
                takes.set_keyframe(graph, take, key, attr, frame, value, interpolation="linear")
        if times is None:
            times = write("SCALAR", [[f / 24] for f in range(25)], bounds=True)
        rotations = []
        joint = control["target"]
        parent_axes = axes[parents[joint]]
        for frame in range(25):
            euler = [takes.evaluate_curve(graph, take, key, attr, frame) for attr in channels]
            # Garden FK deltas are measured in bind-world axes. Convert to the
            # original parent frame, leaving the authored rest axes intact.
            delta = _local_matrix({"rotate": euler})[:3, :3]
            quat = _quaternion_from_column_matrix((axes[joint] @ delta @ parent_axes.T).T)
            if rotations and quat @ rotations[-1] < 0:
                quat = -quat
            rotations.append(quat)
        clip["channels"].append(dict(sampler=len(clip["samplers"]),
                                     target=dict(node=ids[control["target"]], path="rotation")))
        clip["samplers"].append(dict(input=times, output=write("VEC4", rotations), interpolation="LINEAR"))
    return clip


class _RigGlb:
    """Share bind frames, typed streams and independent readback across Garden rigs."""

    def __init__(self, doc, name):
        import numpy as np

        self.binary = bytearray()
        self.views, self.accessors = [], []
        self.name = name
        ids = self.ids = {j["name"]: i for i, j in enumerate(doc["joints"])}
        pivots = {j["name"]: np.array(j["position"]) for j in doc["joints"]}
        inverse = np.tile(np.eye(4), (len(ids), 1, 1))
        nodes = self.nodes = []
        axes = self.axes = {"": np.eye(3)}
        for j in doc["joints"]:
            key = j["name"]
            parent = j["parent"]
            if not key or key in axes or parent not in axes:
                raise ValueError("Order the unique joints from root to leaves before export.")
            local = np.asarray(j.get("local_bind_axes", axes[""]))
            if (local.shape != (3, 3) or not np.allclose(local @ local.T, np.eye(3), atol=1e-5)
                    or np.linalg.det(local) < 0):
                raise ValueError(f"Expected orthonormal bind axes for {key}.")
            axes[key] = local @ axes[parent]
            offset = (pivots[key] - pivots.get(parent, 0)) @ axes[parent].T
            nodes.append(dict(name=key, translation=offset.tolist(),
                              rotation=_quaternion_from_column_matrix(local.T).tolist()))
            inverse[ids[key], :3, :3] = axes[key].T
            inverse[ids[key], 3, :3] = -pivots[key] @ axes[key].T
            if parent:
                nodes[ids[parent]].setdefault("children", []).append(ids[key])
        roots = [ids[j["name"]] for j in doc["joints"] if not j["parent"]]
        if len(roots) > 1:
            # glTF requires a common ancestor, including any separate reverse-foot chains.
            nodes.append(dict(name=name + "_Skeleton", children=roots))
            roots = [len(nodes)-1]
        if not roots or len(ids) > 65536:
            raise ValueError("Expected one to 65,536 joints in the skin.")
        self.roots = roots
        self.skin = dict(joints=list(ids.values()), skeleton=roots[0],
                         inverseBindMatrices=self.write("MAT4", inverse.reshape(-1, 16)))

    def write(self, kind, values, *, bounds=False, joint=False, indices=False):
        import numpy as np

        dtype, component = ("<u2", 5123) if joint else ("<u4", 5125) if indices else ("<f4", 5126)
        array = np.asarray(values, dtype=dtype)
        if not np.isfinite(array).all():
            raise ValueError("Non-finite glTF channel in " + kind)
        entry = dict(bufferView=len(self.views), componentType=component, count=len(array), type=kind)
        if bounds:
            entry.update(min=array.min(axis=0).tolist(), max=array.max(axis=0).tolist())
        self.views.append(dict(buffer=0, byteOffset=len(self.binary), byteLength=array.nbytes))
        self.binary.extend(array.tobytes())
        self.accessors.append(entry)
        return len(self.accessors)-1

    def finish(self, meshes, clip, count, **options):
        binary = self.binary
        model = dict(asset=dict(version="2.0", generator="Tech Connector"), scene=0,
                     scenes=[dict(name=self.name, nodes=self.roots)], nodes=self.nodes,
                     meshes=meshes, skins=[self.skin], bufferViews=self.views,
                     accessors=self.accessors, buffers=[dict(byteLength=len(binary))], **options)
        if clip["channels"]:
            model["animations"] = [clip]
        header = json.dumps(model, separators=(",", ":"), allow_nan=False).encode()
        header += b" " * (-len(header) % 4)
        payload = (struct.pack("<4sIII4s", b"glTF", 2, 28+len(header)+len(binary), len(header), b"JSON")
                   + header + struct.pack("<I4s", len(binary), b"BIN\0") + binary)
        if _inspect_glb(payload, require_animation=bool(clip["channels"])) != (count, sorted(self.ids)):
            raise ValueError("The binary exchange file lost geometry or joints.")
        return payload


def figure_glb_bytes(api, asset_id):
    """Translate measured geometry and bindings. Do not embed paths or project context."""
    import numpy as np

    doc = api.export_rig_document(asset_id)
    capture = doc.get("capture_metadata", {})
    if not capture.get("native_figure"):
        raise ValueError("Choose a rigid figure created by the native Joint Placer.")
    name = capture["native_figure"]
    source = api.inspect_figure(name)
    draft = preview_figure_rig(name, capture["links"], capture["pose"],
                               template_id=capture.get("template_id", "parts"),
                               project_root=api.project_root, database=api.database)
    if (source["level_asset_id"] != draft["source_asset_id"]
            or doc["name"].casefold() != draft["document"]["name"].casefold()
            or any(doc.get(k) != v for k, v in draft["document"].items() if k != "name")):
        raise ValueError("The saved figure or rig changed. Refit and review before exporting.")
    rig = _RigGlb(doc, name)
    write = rig.write
    materials = []
    for mat in source["materials"]:
        pbr = dict(baseColorFactor=mat["color"]+[1.], roughnessFactor=mat["roughness"], metallicFactor=mat["metallic"])
        materials.append(dict(name=mat["name"], pbrMetallicRoughness=pbr))
    mat_ids = {mat["name"]: i for i, mat in enumerate(materials)}
    bindings = {row["mesh"]: row for row in doc["deformers"]}
    meshes, count = [], 0
    for part, repeat, label in _members(source["parts"]):
        mesh = _geometry(part)
        offset = _garden([v+repeat*s for v, s in zip(part["location"], part.get("step", [0]*3))])
        uv = np.array(_pack_face_uvs(mesh, .04))
        indices, corners, at = [], [], 0
        for face in mesh.faces:
            for j in range(1, len(face)-1):
                indices.extend((face[0], face[j], face[j+1]))
                corners.extend((at, at+j, at+j+1))
            at += len(face)
        xyz = np.asarray(mesh.vertices)[indices] + offset
        tris = xyz.reshape(-1, 3, 3)
        normals = np.cross(tris[:, 1]-tris[:, 0], tris[:, 2]-tris[:, 0])
        lengths = np.linalg.norm(normals, axis=1, keepdims=True)
        if np.any(lengths <= 0):
            raise ValueError("Degenerate triangle in " + label)
        joint, = bindings[label]["constant_weights"]
        attrs = dict(POSITION=write("VEC3", xyz, bounds=True),
                     NORMAL=write("VEC3", np.repeat(normals / lengths, 3, axis=0)),
                     TEXCOORD_0=write("VEC2", uv[corners]),
                     JOINTS_0=write("VEC4", np.tile([rig.ids[joint], 0, 0, 0], (len(xyz), 1)), joint=True),
                     WEIGHTS_0=write("VEC4", np.tile([1., 0, 0, 0], (len(xyz), 1))))
        rig.roots.append(len(rig.nodes))
        rig.nodes.append(dict(name=label+"_Mesh", mesh=len(meshes), skin=0,
                              extras={k: bindings[label][k] for k in ("collision", "detachable")}))
        meshes.append(dict(name=label, primitives=[dict(attributes=attrs, material=mat_ids[part["material"]])]))
        count += len(tris)
    clip = _clip(doc, rig.ids, rig.axes, write)
    extras = dict(omitted=["editable controls", "shader bump and emission", "gameplay"],
                  collisionSpace="bind world metres", normals="flat", uv="per-face islands")
    return rig.finish(meshes, clip, count, materials=materials, extras=extras)
