"""Author editable runtime sweeps using native Geometry Script Blueprint nodes.

No Python interpreter is used by the generated actor at runtime. Geometry
Script must be enabled in the target project and qualified for its build target.
"""
from __future__ import annotations

import json
import math
import re
import uuid

from unreal_tools import blueprint as bp

_OWNER_TAG = "TechConnector.SplineSweep.Owner"
_VERSION_TAG = "TechConnector.SplineSweep.Version"
_FUNCTIONS = {
    "component": "/Script/GeometryFramework.DynamicMeshActor:GetDynamicMeshComponent",
    "mesh": "/Script/GeometryFramework.BaseDynamicMeshComponent:GetDynamicMesh",
    "reset": "/Script/GeometryFramework.DynamicMesh:Reset",
    "sample": "/Script/GeometryScriptingCore.GeometryScriptLibrary_PolyPathFunctions:SampleSplineToTransforms",
    "sweep": "/Script/GeometryScriptingCore.GeometryScriptLibrary_MeshPrimitiveFunctions:AppendSweepPolygon",
}


def _points(values, dimensions, minimum, maximum, label):
    if not isinstance(values, (list, tuple)) or not minimum <= len(values) <= maximum:
        raise ValueError(f"{label} needs {minimum}–{maximum} points")
    result = []
    for row in values:
        if not isinstance(row, (list, tuple)) or len(row) != dimensions:
            raise ValueError(f"Each {label} point needs {dimensions} coordinates")
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or abs(v) > 1e6 for v in row):
            raise ValueError(f"{label} coordinates must be finite numbers within +/-1,000,000")
        point = tuple(float(v) for v in row)
        if result and math.dist(result[-1], point) < 1e-5:
            raise ValueError(f"{label} contains consecutive duplicate points")
        result.append(point)
    return result


def _profile(values):
    points = _points(values, 2, 3, 64, "profile_points")
    if math.dist(points[0], points[-1]) < 1e-5:
        raise ValueError("Profile is closed automatically; omit the repeated end point")
    if len(set(points)) != len(points):
        raise ValueError("Profile vertices must be unique")
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1]))
    if abs(area) < 1e-5:
        raise ValueError("Profile must enclose a non-zero area")
    # Reject touching/crossing non-adjacent edges before Unreal can create an asset.
    def cross(a, b, c):
        return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])
    def on(a, b, c):
        return abs(cross(a,b,c)) < 1e-7 and all(min(a[i],b[i])-1e-7 <= c[i] <= max(a[i],b[i])+1e-7 for i in (0,1))
    for i, a in enumerate(points):
        b = points[(i+1) % len(points)]
        for j in range(i+2, len(points)):
            if i == 0 and j == len(points)-1:
                continue
            c, d = points[j], points[(j+1) % len(points)]
            if (cross(a,b,c)*cross(a,b,d) < 0 and cross(c,d,a)*cross(c,d,b) < 0) or any((on(a,b,c),on(a,b,d),on(c,d,a),on(c,d,b))):
                raise ValueError("Profile edges must not intersect or touch")
    # Geometry Script's capped polygon expects counterclockwise winding.
    return points if area > 0 else list(reversed(points))


def _graph_spec(unreal, closed, miter_limit):
    identity = unreal.Transform().export_text()
    sampling = unreal.GeometryScriptSplineSamplingOptions(
        num_samples=33, sample_spacing=unreal.GeometryScriptSampleSpacing.ERROR_TOLERANCE,
        error_tolerance=0.1).export_text()
    nodes = [{"id":"entry", "function_entry":True}]
    nodes.extend({"id":key, "function_path":path} for key,path in _FUNCTIONS.items())
    nodes.extend(({"id":"path", "variable_get":"PathSpline"},
                  {"id":"profile", "variable_get":"SweepProfile"}))
    next(n for n in nodes if n["id"] == "sample")["pin_values"] = {
        "SamplingOptions":sampling, "RelativeTransform":identity, "bIncludeScale":"false"}
    next(n for n in nodes if n["id"] == "sweep")["pin_values"] = {
        "Transform":identity, "MiterLimit":str(miter_limit),
        "bCapped":"false" if closed else "true", "bLoop":"true" if closed else "false"}
    links = [
        ("entry","then","mesh","execute"),
        ("component","ReturnValue","mesh","self"),
        ("mesh","ReturnValue","reset","self"),
        ("mesh","then","reset","execute"),
        ("reset","then","sample","execute"),
        ("path","PathSpline","sample","Spline"),
        ("sample","then","sweep","execute"),
        ("reset","ReturnValue","sweep","TargetMesh"),
        ("sample","Frames","sweep","SweepPath"),
        ("profile","SweepProfile","sweep","PolygonVertices"),
    ]
    return {"nodes":nodes, "links":[dict(zip(
        ("source_node","source_pin","target_node","target_pin"), row)) for row in links]}


def inspect_spline_sweep_blueprint(asset_path):
    """Read native defaults and wiring; does not compile, save, spawn or run PIE."""
    import unreal
    asset = bp._load_blueprint(unreal, asset_path)
    if unreal.EditorAssetLibrary.get_metadata_tag(asset, _VERSION_TAG) != "1":
        raise ValueError("Asset is not a Tech Connector spline sweep Blueprint")
    component = next((row["component"] for row in bp._blueprint_component_rows(unreal,asset)
                      if row["variable_name"] == "PathSpline"), None)
    if component is None:
        raise RuntimeError("Spline component is missing")
    cdo = unreal.get_default_object(asset.generated_class())
    if component.get_number_of_spline_points() > 128:
        raise ValueError("Spline inspection is bounded to 128 control points")
    path = [component.get_location_at_spline_point(i,unreal.SplineCoordinateSpace.LOCAL)
            for i in range(component.get_number_of_spline_points())]
    profile = cdo.get_editor_property("SweepProfile")
    if len(profile) > 64:
        raise ValueError("Profile inspection is bounded to 64 vertices")
    graphs = []
    for name in ("RebuildSweep", "EventGraph"):
        editor = bp._graph_editor(unreal,asset,name)
        nodes = []
        graph_nodes = list(editor.list_all_nodes() or [])
        if len(graph_nodes) > 256:
            raise ValueError("Sweep graph inspection is bounded to 256 nodes per graph")
        for node in graph_nodes:
            pins = []
            native_pins = list(unreal.BlueprintEditorLibrary.list_all_pins(node) or [])
            if len(native_pins) > 64:
                raise ValueError("Sweep graph inspection is bounded to 64 pins per node")
            for pin in native_pins:
                pins.append({"name":str(unreal.BlueprintGraphPinLibrary.get_pin_name(pin)),
                             "links":[{"node":str(unreal.BlueprintGraphPinLibrary.get_owning_node(p).get_name()),
                                       "pin":str(unreal.BlueprintGraphPinLibrary.get_pin_name(p))}
                                      for p in unreal.BlueprintGraphPinLibrary.list_connected_pins(pin) or []]})
            nodes.append({"name":str(node.get_name()),"class":node.get_class().get_name(),"pins":pins})
        graphs.append({"name":name,"nodes":nodes})
    return json.dumps({"asset_path":asset_path,"compile_status":str(asset.get_editor_property("status")),
        "path_points":[[v.x,v.y,v.z] for v in path], "closed":bool(component.is_closed_loop()),
        "profile_points":[[v.x,v.y] for v in profile], "graphs":graphs,
        "runtime_geometry_evaluated":False,"rendered_visibility_verified":False,
        "limitations":["Runtime collision, navigation and packaged target support need separate qualification."]})


def create_spline_sweep_blueprint(asset_path, path_points, profile_points, closed=False, miter_limit=4.0, save=False):
    """Create a new native runtime Blueprint; never replace an existing asset.

    PathSpline is editable in the level. SweepProfile is an editable Vector2D
    array, measured across/right and up in Unreal units. BeginPlay generates the
    mesh; call RebuildSweep after runtime path/profile edits. No per-frame rebuild.
    Failed newly-created assets remain available for inspection, never silently
    overwritten or deleted through Unreal's global undo-clearing deletion API.
    """
    if not isinstance(asset_path,str) or not re.fullmatch(r"/Game/(?:[A-Za-z_][A-Za-z0-9_]*/)*[A-Za-z_][A-Za-z0-9_]*",asset_path):
        raise ValueError("Use an exact new /Game/Folder/BlueprintName package path")
    if type(closed) is not bool or type(save) is not bool:
        raise ValueError("closed and save must be Booleans")
    path = _points(path_points,3,3 if closed else 2,128,"path_points")
    if math.dist(path[0],path[-1]) < 1e-5:
        raise ValueError("Path ends must differ; use closed=true instead of repeating the first point")
    profile = _profile(profile_points)
    if isinstance(miter_limit,bool) or not isinstance(miter_limit,(int,float)) or not math.isfinite(miter_limit) or not 1 <= miter_limit <= 16:
        raise ValueError("miter_limit must be between 1 and 16")
    import unreal
    from unreal_tools.runtime import _is_commandlet

    bp._check_blueprint_save_preflight(unreal,save,asset_path)
    if not _is_commandlet(unreal) and unreal.EditorLevelLibrary.get_pie_worlds(False):
        raise RuntimeError("End PIE before creating an editor Blueprint; use its RebuildSweep function for runtime edits")
    if unreal.EditorAssetLibrary.does_asset_exist(asset_path) or unreal.find_object(None,asset_path+'.'+asset_path.rsplit('/',1)[-1]):
        raise ValueError("Target asset already exists; inspect it or choose a new path. Nothing was replaced.")
    missing = [value for value in _FUNCTIONS.values() if unreal.find_object(None,value) is None]
    if missing:
        raise RuntimeError("Enable Geometry Script and its runtime GeometryFramework dependencies before creation: "+', '.join(missing))
    owner = uuid.uuid4().hex
    asset = None
    try:
        bp.create_from_template("actor",asset_path,"/Script/GeometryFramework.DynamicMeshActor",save=False)
        asset = bp._load_blueprint(unreal,asset_path)
        unreal.EditorAssetLibrary.set_metadata_tag(asset,_OWNER_TAG,owner)
        bp.add_component(asset_path,"/Script/Engine.SplineComponent","PathSpline",save=False)
        bp.create_variable(asset_path,"SweepProfile","Vector2D",is_array=True,instance_editable=True,save=False)
        bp.add_function(asset_path,"RebuildSweep",save=False)
        spline = next(row["component"] for row in bp._blueprint_component_rows(unreal,asset)
                      if row["variable_name"] == "PathSpline")
        spline.set_spline_points([unreal.Vector(*p) for p in path],unreal.SplineCoordinateSpace.LOCAL,True)
        for i in range(len(path)):
            spline.set_spline_point_type(i,unreal.SplinePointType.LINEAR,False)
        spline.set_closed_loop(closed,True)
        unreal.get_default_object(asset.generated_class()).set_editor_property("SweepProfile",[unreal.Vector2D(*p) for p in profile])
        rebuilt = json.loads(bp.apply_graph_spec(asset_path,"RebuildSweep",_graph_spec(unreal,closed,miter_limit),save=False))
        # On a freshly-created factory Blueprint, BeginPlay is the unique event
        # with only the delegate/exec outputs; Tick and overlap have parameters.
        events = []
        for node in bp._graph_editor(unreal,asset,"EventGraph").list_all_nodes() or []:
            if node.get_class().get_name() == "K2Node_Event":
                names = {str(unreal.BlueprintGraphPinLibrary.get_pin_name(p)) for p in unreal.BlueprintEditorLibrary.list_all_pins(node) or []}
                if names == {"OutputDelegate","then"}:
                    events.append(node.get_name())
        if len(events) != 1:
            raise RuntimeError("Could not identify the factory's unique BeginPlay event; no guessed event binding was used")
        event_spec = {"nodes":[{"id":"begin","existing_node":events[0]},
            {"id":"rebuild","function_path":asset.generated_class().get_path_name()+":RebuildSweep"}],
            "links":[{"source_node":"begin","source_pin":"then","target_node":"rebuild","target_pin":"execute"}]}
        bp.apply_graph_spec(asset_path,"EventGraph",event_spec,save=False)
        unreal.EditorAssetLibrary.set_metadata_tag(asset,_VERSION_TAG,"1")
        # Read back before the only optional disk write.
        observed = json.loads(inspect_spline_sweep_blueprint(asset_path))
        if observed["path_points"] != [list(p) for p in path] or observed["profile_points"] != [list(p) for p in profile] or observed["closed"] != closed:
            raise RuntimeError("Generated defaults did not survive compilation")
        compiled = bp._compile_and_save(unreal,asset,save)
        return json.dumps({"ok":True,"created":True,"asset_path":asset_path,"owner":owner,
            "rebuild_function":"RebuildSweep","postconditions":compiled,
            "graph_links_read_back":rebuilt["postconditions"]["all_links_read_back"],
            "defaults_read_back":True,"runtime_geometry_evaluated":False,
            "rendered_visibility_verified":False})
    except Exception as exc:
        if asset is not None:
            raise RuntimeError(f"Sweep creation failed. Newly-created asset retained for inspection at {asset_path}; no existing asset was replaced. Requested save={save}. {exc}") from exc
        raise
