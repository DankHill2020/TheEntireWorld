"""Build host commands for camera control, actor transforms and selection."""

from __future__ import annotations

from typing import Any


def _vector_values(values: tuple[float, float, float] | None) -> tuple[float, float, float] | None:
    if values is None:
        return None
    x, y, z = values
    return float(x), float(y), float(z)


def _actor_lookup_code(native_id: str) -> str:
    """Find the actor before changing transforms or selection in Unreal."""
    return f"""import unreal

target_path = {native_id!r}
actor = None
for candidate in unreal.EditorLevelLibrary.get_all_level_actors():
    try:
        if (candidate.get_path_name() == target_path
                or candidate.get_name() == target_path
                or candidate.get_actor_label() == target_path):
            actor = candidate
            break
    except (AttributeError, RuntimeError, ReferenceError):
        continue
if actor is None:
    raise RuntimeError("Actor does not exist: " + target_path)
"""


# Existing transform tools should still work when viewport selection is unavailable.
_SELECT_AFTER_MOVE = """
try:
    unreal.EditorLevelLibrary.set_selected_level_actors([actor])
except (AttributeError, RuntimeError):
    pass
print("OK")
"""


class HostViewportCommandsMixin:
    def _blender_read_camera_authority_code(self, native_id: str) -> str:
        from tech_connector.ui.dcc_viewer.camera_adapter_code_service import (
            build_camera_authority_code,
        )

        return build_camera_authority_code("blender", native_id)

    def _motionbuilder_read_camera_authority_code(self, native_id: str) -> str:
        from tech_connector.ui.dcc_viewer.camera_adapter_code_service import (
            build_camera_authority_code,
        )

        return build_camera_authority_code("motionbuilder", native_id)

    def _unreal_read_camera_authority_code(self, native_id: str) -> str:
        from tech_connector.ui.dcc_viewer.camera_adapter_code_service import (
            build_camera_authority_code,
        )

        return build_camera_authority_code("unreal", native_id)

    def _unreal_switch_camera_code(self, native_id: str) -> str:
        from tech_connector.ui.dcc_viewer.camera_adapter_code_service import (
            build_unreal_camera_switch_code,
        )

        return build_unreal_camera_switch_code(native_id)

    def _maya_possess_camera_code(self, payload: dict[str, Any]) -> str:
        from tech_connector.ui.dcc_viewer.camera_adapter_code_service import build_camera_possession_code

        return build_camera_possession_code("maya", payload)

    def _blender_possess_camera_code(self, payload: dict[str, Any]) -> str:
        from tech_connector.ui.dcc_viewer.camera_adapter_code_service import build_camera_possession_code

        return build_camera_possession_code("blender", payload)

    def _houdini_possess_camera_code(self, payload: dict[str, Any]) -> str:
        from tech_connector.ui.dcc_viewer.camera_adapter_code_service import build_camera_possession_code

        return build_camera_possession_code("houdini", payload)

    def _unity_possess_camera_code(self, payload: dict[str, Any]) -> str:
        eye = [float(value) for value in payload["eye"]]
        target = [float(value) for value in payload["target"]]
        up_target = [float(value) for value in payload.get("up_target", [target[0], target[1] + 1.0, target[2]])]

        def vector(values: list[float]) -> str:
            return "new UnityEngine.Vector3(" + ", ".join(f"{value!r}f" for value in values) + ")"

        fov = float(payload.get("fov_degrees", 45.0))
        aspect = max(0.01, float(payload.get("aspect_ratio", 16.0 / 9.0)))
        near_clip = float(payload.get("near_clip", 0.1))
        far_clip = float(payload.get("far_clip", 10000.0))
        return f"""((System.Func<string>)(() => {{
    var view = UnityEditor.SceneView.lastActiveSceneView;
    if (view == null) return "No active Unity Scene View";
    var eye = {vector(eye)};
    var target = {vector(target)};
    var up = {vector(up_target)} - target;
    var forward = target - eye;
    if (forward.sqrMagnitude < 0.000001f) return "Camera eye and target overlap";
    if (up.sqrMagnitude < 0.000001f) up = UnityEngine.Vector3.up;
    var rotation = UnityEngine.Quaternion.LookRotation(forward.normalized, up.normalized);
    view.LookAtDirect(target, rotation, UnityEngine.Mathf.Max(0.01f, forward.magnitude));
    if (view.camera != null) {{
        view.camera.transform.SetPositionAndRotation(eye, rotation);
        view.camera.fieldOfView = {fov!r}f;
        view.camera.aspect = {aspect!r}f;
        view.camera.nearClipPlane = {near_clip!r}f;
        view.camera.farClipPlane = {far_clip!r}f;
    }}
    view.Repaint();
    return "OK";
    }}))()"""

    def _unreal_possess_camera_code(self, payload: dict[str, Any]) -> str:
        from tech_connector.ui.dcc_viewer.camera_adapter_code_service import build_camera_possession_code

        return build_camera_possession_code("unreal", payload)

    def _motionbuilder_possess_camera_code(self, payload: dict[str, Any]) -> str:
        from tech_connector.ui.dcc_viewer.camera_adapter_code_service import build_camera_possession_code

        return build_camera_possession_code("motionbuilder", payload)

    def _unreal_translate_actor_code(self, native_id: str, native_delta: tuple[float, float, float]) -> str:
        return _actor_lookup_code(native_id) + f"""
delta = {_vector_values(native_delta)!r}
loc = actor.get_actor_location()
new_loc = unreal.Vector(loc.x + delta[0], loc.y + delta[1], loc.z + delta[2])
actor.set_actor_location(new_loc, False, False)
""" + _SELECT_AFTER_MOVE

    def _unreal_set_actor_transform_code(
        self,
        native_id: str,
        translation: tuple[float, float, float] | None,
        rotation: tuple[float, float, float] | None,
        scale: tuple[float, float, float] | None,
        look_at: tuple[float, float, float] | None,
        aim_axis: tuple[float, float, float],
        up_axis_vector: tuple[float, float, float],
    ) -> str:
        return _actor_lookup_code(native_id) + f"""
translation = {_vector_values(translation)!r}
rotation = {_vector_values(rotation)!r}
scale = {_vector_values(scale)!r}
look_at = {_vector_values(look_at)!r}
if translation is not None:
    actor.set_actor_location(unreal.Vector(*translation), False, False)
if rotation is not None:
    actor.set_actor_rotation(unreal.Rotator(rotation[1], rotation[2], rotation[0]), False)
if scale is not None:
    actor.set_actor_scale3d(unreal.Vector(*scale))
if look_at is not None:
    loc = actor.get_actor_location()
    target = unreal.Vector(*look_at)
    actor.set_actor_rotation(unreal.MathLibrary.find_look_at_rotation(loc, target), False)
""" + _SELECT_AFTER_MOVE

    def _unreal_select_actor_code(self, native_id: str) -> str:
        return _actor_lookup_code(native_id) + """
unreal.EditorLevelLibrary.set_selected_level_actors([actor])
print("OK")
"""
