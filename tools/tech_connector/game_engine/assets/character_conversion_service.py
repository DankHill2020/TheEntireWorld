"""Character conversion from explicitly normalized source-editor exports.

Foreign binary decoding and coordinate inference are deliberately excluded.
"""
from __future__ import annotations
from copy import deepcopy
import math
from pathlib import Path
from typing import Any, Mapping
from .asset_database_service import AssetDatabase
from .character_asset_service import validate_skeleton_properties, validate_skin_binding_properties

SCHEMA = "tech_connector.character_export.v1"


def _prepare(row: Mapping[str, Any]) -> dict[str, Any]:
    bones = deepcopy(list(row.get("bones") or []))
    names = [str(b.get("name") or "") for b in bones]
    for bone in bones:
        if "parent_index" in bone:
            index = bone["parent_index"]
            if not isinstance(index,int) or isinstance(index,bool) or index < -1 or index >= len(bones):
                raise ValueError("Invalid bone parent_index")
            parent = names[index] if index >= 0 else ""
            if "parent" in bone and bone["parent"] != parent:
                raise ValueError("Conflicting bone parent and parent_index")
            bone["parent"] = parent
        if not isinstance(bone.get("reference_pose"),dict):
            raise ValueError("Every bone requires an explicit local reference_pose")
    skeleton = {"bones":bones,"sockets":deepcopy(row.get("sockets") or []),
                "retarget_pose":deepcopy(row.get("retarget_pose") or {})}
    errors = [i.message for i in validate_skeleton_properties(skeleton) if i.severity=="error"]
    if errors:raise ValueError("; ".join(errors))
    vertices = deepcopy(row.get("vertices") or [])
    if not vertices or any(len(v)!=3 or not all(math.isfinite(float(n)) for n in v) for v in vertices):
        raise ValueError("Character requires finite 3D vertices")
    triangles = deepcopy(row.get("triangles") or [])
    if not triangles or any(len(t)!=3 or len(set(t))!=3 or any(not isinstance(i,int) or isinstance(i,bool) or i<0 or i>=len(vertices) for i in t) for t in triangles):
        raise ValueError("Character requires valid triangle vertex indices")
    weights = []
    for row_weights in row.get("vertex_weights") or []:
        named = {}
        for key, value in dict(row_weights.get("weights") or {}).items():
            if str(key) not in names:
                raise ValueError("Skin weights must use unambiguous bone names")
            weight = float(value)
            if not math.isfinite(weight) or weight < 0:
                raise ValueError("Skin weights must be finite and nonnegative")
            named[str(key)] = weight
        weights.append({"vertex_index":row_weights["vertex_index"],"weights":named})
    if any(not isinstance(r["vertex_index"],int) or isinstance(r["vertex_index"],bool) for r in weights):
        raise ValueError("Skin vertex indices must be integers")
    indices = [r["vertex_index"] for r in weights]
    if len(indices)!=len(set(indices)) or set(indices)!=set(range(len(vertices))):
        raise ValueError("Exactly one skin-weight row is required for every vertex")
    influences = [{"name":name} for name in names]
    inverse_binds = row.get("inverse_bind_matrices") or {}
    if set(inverse_binds)-set(names):raise ValueError("Inverse bind matrix references unknown bone")
    for influence in influences:
        if influence["name"] in inverse_binds:
            matrix=inverse_binds[influence["name"]]
            if len(matrix)!=16 or not all(math.isfinite(float(v)) for v in matrix):
                raise ValueError("Inverse bind matrix must contain 16 finite values")
            influence["inverse_bind_matrix"] = deepcopy(matrix)
    skin = {"mesh_id":"pending","skeleton_id":"pending","influences":influences,
            "vertex_weights":weights,"topology":{"vertex_count":len(vertices),"triangle_count":len(triangles)},
            "normalize":False,"max_influences":max(len(w["weights"]) for w in weights)}
    errors=[i.message for i in validate_skin_binding_properties(skin) if i.severity=="error"]
    if errors:raise ValueError("; ".join(errors))
    channels = {}
    for key,width in (("normals",3),("uv0",2)):
        channel = deepcopy(row.get(key) or [])
        if channel and (len(channel)!=len(vertices) or any(len(value)!=width or not all(math.isfinite(float(v)) for v in value) for value in channel)):
            raise ValueError(f"{key} must have one finite {width}D value per exported vertex")
        channels[key] = channel
    return {"skeleton":skeleton,"skin":skin,"vertices":vertices,"triangles":triangles,**channels}


class CharacterConversionService:
    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root=Path(project_root).resolve()
        self.database=database

    def convert_unreal(self, payload: Mapping[str, Any], *, folder: str | Path) -> dict[str, Any]:
        return self._convert(payload,folder,"unreal")

    def convert_unity(self, payload: Mapping[str, Any], *, folder: str | Path) -> dict[str, Any]:
        return self._convert(payload,folder,"unity")

    def _convert(self, payload: Mapping[str, Any], folder: str | Path, provider: str) -> dict[str, Any]:
        if payload.get("schema")!=SCHEMA or payload.get("coordinate_system")!="tc":
            raise ValueError("Export must declare character_export.v1 and coordinate_system='tc'; normalize axes, units and bind transforms in the source editor")
        rows=payload.get("characters") or []
        source_ids=[str(r.get("source_id") or "") for r in rows]
        if any(not s for s in source_ids) or len(source_ids)!=len(set(source_ids)):
            raise ValueError("Characters require unique source_id values")
        prepared=[_prepare(row) for row in rows]
        target=(self.project_root/folder).resolve()
        if not target.is_relative_to(self.project_root):raise ValueError("Character folder must stay inside project")
        from .editor_python_api import TCEditorAPI
        api=TCEditorAPI(self.project_root,database=self.database)
        created,mapping,diagnostics=[],{},[]
        for index,(row,data) in enumerate(zip(rows,prepared)):
            destination=target/str(index)
            name=str(row.get("name") or "Character")
            skeleton=api.create_skeleton(name+"_Skeleton",folder=destination,**data["skeleton"])
            mesh=api.create_skeletal_mesh_asset(name+"_Mesh",skeleton_id=skeleton.asset_id,bones=data["skeleton"]["bones"],lod_count=1,folder=destination)
            geometry=destination/"geometry.obj"
            lines=["# TC-normalized character geometry"]
            lines += ["v "+" ".join(str(float(v)) for v in point) for point in data["vertices"]]
            lines += ["vt "+" ".join(str(float(v)) for v in uv) for uv in data["uv0"]]
            lines += ["vn "+" ".join(str(float(v)) for v in normal) for normal in data["normals"]]
            def vertex_ref(i: int) -> str:
                value=str(i+1)
                return value+("/"+(value if data["uv0"] else "")+("/"+value if data["normals"] else "") if data["uv0"] or data["normals"] else "")
            lines += ["f "+" ".join(vertex_ref(i) for i in triangle) for triangle in data["triangles"]]
            geometry.write_text("\n".join(lines)+"\n",encoding="utf-8")
            api.set_properties(mesh.asset_id,{"source_geometry":str(geometry),"bounds":deepcopy(row.get("bounds") or {}),"source":{"provider":provider,"source_id":row["source_id"]}})
            skin=api.create_skin_binding(name+"_Skin",mesh_id=mesh.asset_id,skeleton_id=skeleton.asset_id,dcc_payload=data["skin"],folder=destination)
            api.assign_skin_binding(mesh.asset_id,skin.asset_id)
            created.extend([skeleton.asset_id,mesh.asset_id,skin.asset_id])
            mapping[row["source_id"]]=mesh.asset_id
            diagnostics.append({"severity":"warning","code":"character_render_validation_required","message":f"{name}: positions, triangles and skin weights converted. Optional per-vertex normals/UV0 retained when supplied. Materials, morphs, constraints and native rendering require separate adapters/validation."})
            if len(row.get("inverse_bind_matrices") or {})!=len(data["skeleton"]["bones"]):
                diagnostics.append({"severity":"warning","code":"incomplete_inverse_binds","message":f"{name}: not all inverse bind matrices were exported."})
        return {"asset_ids":created,"source_to_asset":mapping,"diagnostics":diagnostics}
