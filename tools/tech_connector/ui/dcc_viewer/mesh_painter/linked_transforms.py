"""Link object transforms across applications and update the affected axes."""

from __future__ import annotations

from typing import Any
from PySide6.QtWidgets import QInputDialog
from tech_connector.ui.dcc_viewer.mesh_painter.workers import SceneProxyInstance
from tech_connector.ui.dcc_viewer.mesh_painter.geometry import dcc_provider_base_key


class LinkedTransforms:
    """Link object transforms across applications and update the affected axes."""

    def create_cross_dcc_transform_constraint_from_selection(self) -> tuple[bool, str]:
        target = getattr(self, "_selected_scene_proxy", None)
        if not isinstance(target, (dict, SceneProxyInstance)):
            return False, "Select a target scene object first."
        target_key = self._proxy_source_key(target)
        candidates = [
            proxy for proxy in getattr(self.mesh, "scene_proxy_objects", []) or []
            if isinstance(proxy, (dict, SceneProxyInstance))
            and self._proxy_source_key(proxy) != target_key
            and proxy.get("native_id")
            and proxy.get("provider_id")
        ]
        if not candidates:
            return False, "No source objects are available to constrain from."
        labels = [
            f"{proxy.get('provider_id')}:{proxy.get('name') or proxy.get('native_id')}"
            for proxy in candidates
        ]
        label, ok = QInputDialog.getItem(
            self,
            "Create Cross-DCC Constraint",
            "Source object",
            labels,
            0,
            False,
        )
        if not ok:
            return False, "Constraint creation cancelled."
        source = candidates[labels.index(label)]
        constraint_labels = ["Parent", "Point", "Rotate", "Scale", "Aim"]
        constraint_label, ok = QInputDialog.getItem(
            self,
            "Create Cross-DCC Constraint",
            "Constraint type",
            constraint_labels,
            0,
            False,
        )
        if not ok:
            return False, "Constraint creation cancelled."
        axis_labels = ["XYZ", "X", "Y", "Z", "XY", "XZ", "YZ"]
        axis_label = "XYZ"
        if str(constraint_label or "").strip().lower() in {"parent", "point", "rotate", "scale"}:
            axis_label, ok = QInputDialog.getItem(
                self,
                "Create Cross-DCC Constraint",
                "Constrained axes",
                axis_labels,
                0,
                False,
            )
            if not ok:
                return False, "Constraint creation cancelled."
        aim_axis_label = "+Z"
        up_axis_label = "+Y"
        if str(constraint_label or "").strip().lower() == "aim":
            maya_axis_labels = ["+Z", "-Z", "+X", "-X", "+Y", "-Y"]
            aim_axis_label, ok = QInputDialog.getItem(
                self,
                "Create Cross-DCC Aim",
                "Aim axis",
                maya_axis_labels,
                0,
                False,
            )
            if not ok:
                return False, "Constraint creation cancelled."
            up_axis_label, ok = QInputDialog.getItem(
                self,
                "Create Cross-DCC Aim",
                "Up axis",
                maya_axis_labels,
                4,
                False,
            )
            if not ok:
                return False, "Constraint creation cancelled."
        direction_labels = ["Source drives target", "Target drives source", "Toggleable, source starts", "Toggleable, target starts"]
        direction_label, ok = QInputDialog.getItem(
            self,
            "Create Cross-DCC Constraint",
            "Direction",
            direction_labels,
            0,
            False,
        )
        if not ok:
            return False, "Constraint creation cancelled."
        direction = {
            "Source drives target": "source_to_target",
            "Target drives source": "target_to_source",
            "Toggleable, source starts": "source_to_target",
            "Toggleable, target starts": "target_to_source",
        }.get(direction_label, "source_to_target")
        constraint = {
            "type": str(constraint_label or "Parent").strip().lower(),
            "direction": direction,
            "reversible": direction_label.startswith("Toggleable"),
            "axis_mask": self._axis_mask_from_label(axis_label),
            "aim_axis": self._axis_vector_from_label(aim_axis_label),
            "up_axis_vector": self._axis_vector_from_label(up_axis_label),
            "source_provider": str(source.get("provider_id") or ""),
            "source_native_id": str(source.get("native_id") or ""),
            "target_provider": str(target.get("provider_id") or ""),
            "target_native_id": str(target.get("native_id") or ""),
        }
        self._cross_dcc_transform_constraints.append(constraint)
        applied, message = self.apply_cross_dcc_transform_constraints()
        self._resolved_shaded_status = message if applied else f"Constraint pending: {message}"
        self.update_viewport_status()
        self.refresh_scene_outliner()
        return applied, message

    def apply_cross_dcc_transform_constraints(self) -> tuple[bool, str]:
        constraints = list(getattr(self, "_cross_dcc_transform_constraints", []) or [])
        if not constraints:
            return True, "No cross-DCC constraints."
        proxies = {
            self._proxy_source_key(proxy): proxy
            for proxy in getattr(self.mesh, "scene_proxy_objects", []) or []
            if isinstance(proxy, (dict, SceneProxyInstance))
        }
        failures = []
        applied = 0
        for constraint in constraints:
            source_key = f"{constraint.get('source_provider')}:{constraint.get('source_native_id')}"
            target_key = f"{constraint.get('target_provider')}:{constraint.get('target_native_id')}"
            source = proxies.get(source_key)
            target = proxies.get(target_key)
            if source is None or target is None:
                failures.append(f"{source_key}->{target_key}: missing proxy")
                continue
            constraint_type = str(constraint.get("type") or "parent").strip().lower()
            direction = str(constraint.get("direction") or "source_to_target").strip().lower()
            try:
                if direction == "target_to_source":
                    self._apply_one_cross_dcc_constraint(target, source, constraint_type, constraint)
                else:
                    self._apply_one_cross_dcc_constraint(source, target, constraint_type, constraint)
                applied += 1
            except Exception as exc:
                failures.append(f"{source_key}->{target_key}: {exc}")
        if failures:
            return False, "; ".join(failures)[:180]
        return True, f"Applied {applied} cross-DCC constraint update(s)."

    def flip_latest_cross_dcc_constraint_direction(self) -> tuple[bool, str]:
        constraints = list(getattr(self, "_cross_dcc_transform_constraints", []) or [])
        for constraint in reversed(constraints):
            if not bool(constraint.get("reversible")):
                continue
            current = str(constraint.get("direction") or "source_to_target")
            constraint["direction"] = "target_to_source" if current == "source_to_target" else "source_to_target"
            ok, message = self.apply_cross_dcc_transform_constraints()
            label = "target -> source" if constraint["direction"] == "target_to_source" else "source -> target"
            self._resolved_shaded_status = f"Constraint flipped: {label}. {message}"
            self.update_viewport_status()
            return ok, self._resolved_shaded_status
        self._resolved_shaded_status = "No reversible cross-DCC constraints to flip."
        self.update_viewport_status()
        return False, self._resolved_shaded_status

    def _apply_one_cross_dcc_constraint(
        self,
        source: SceneProxyInstance | dict[str, Any],
        target: SceneProxyInstance | dict[str, Any],
        constraint_type: str,
        constraint: dict[str, Any],
    ) -> None:
        source_center = self._proxy_center_shared(source)
        target_center = self._proxy_center_shared(target)
        if source_center is None or target_center is None:
            raise RuntimeError("missing proxy center")
        source_transform = dict(source.get("local_transform") or source.get("source_transform") or {})
        target_transform = dict(target.get("local_transform") or target.get("source_transform") or {})
        axis_mask = self._axis_mask_from_label(constraint.get("axis_mask") or "XYZ")
        apply_translation = constraint_type in {"point", "parent"}
        apply_rotation = constraint_type in {"rotate", "orient", "parent"}
        apply_scale = constraint_type in {"scale", "parent"}
        look_at = source_center if constraint_type == "aim" else None
        if not any((apply_translation, apply_rotation, apply_scale, look_at is not None)):
            raise RuntimeError(f"unsupported constraint type: {constraint_type}")
        self.apply_shared_transform_to_native_object(
            str(target.get("provider_id") or ""),
            str(target.get("native_id") or ""),
            translation_shared=self._merge_tuple_by_axis(source_center, target_center, axis_mask) if apply_translation else None,
            rotation=self._merge_tuple_by_axis(
                self._constraint_rotation_for_target(source, target, source_transform.get("rotation")),
                self._constraint_rotation_for_target(target, target, target_transform.get("rotation")),
                axis_mask,
            ) if apply_rotation else None,
            scale=self._merge_tuple_by_axis(
                self._constraint_scale_for_target(source_transform.get("scale")),
                self._constraint_scale_for_target(target_transform.get("scale")),
                axis_mask,
            ) if apply_scale else None,
            look_at_shared=look_at,
            aim_axis=self._axis_vector_from_label(constraint.get("aim_axis") or "+Z"),
            up_axis_vector=self._axis_vector_from_label(constraint.get("up_axis_vector") or "+Y"),
        )

    def _axis_mask_from_label(self, value: Any) -> tuple[bool, bool, bool]:
        if isinstance(value, (list, tuple)) and len(value) >= 3:
            return bool(value[0]), bool(value[1]), bool(value[2])
        label = str(value or "XYZ").strip().upper()
        return ("X" in label, "Y" in label, "Z" in label)

    def _axis_vector_from_label(self, value: Any) -> tuple[float, float, float]:
        if isinstance(value, (list, tuple)) and len(value) >= 3:
            return float(value[0]), float(value[1]), float(value[2])
        label = str(value or "+Z").strip().upper()
        sign = -1.0 if label.startswith("-") else 1.0
        axis = label[-1:] if label else "Z"
        if axis == "X":
            return sign, 0.0, 0.0
        if axis == "Y":
            return 0.0, sign, 0.0
        return 0.0, 0.0, sign

    def _merge_tuple_by_axis(
        self,
        source_values: tuple[float, float, float] | None,
        target_values: tuple[float, float, float] | None,
        axis_mask: tuple[bool, bool, bool],
    ) -> tuple[float, float, float] | None:
        if source_values is None:
            return None
        fallback = target_values if target_values is not None else source_values
        return tuple(float(source_values[i]) if axis_mask[i] else float(fallback[i]) for i in range(3))

    def _proxy_center_shared(self, proxy: SceneProxyInstance | dict[str, Any]) -> tuple[float, float, float] | None:
        center = proxy.get("center")
        if not isinstance(center, (list, tuple)) or len(center) < 3:
            return None
        local_shared = self.display_local_to_shared_local((float(center[0]), float(center[1]), float(center[2])))
        scene_center = getattr(self.mesh, "scene_center", (0.0, 0.0, 0.0))
        scene_scale = max(1.0e-6, float(getattr(self.mesh, "scene_scale", 1.0) or 1.0))
        return (
            float(local_shared[0]) / scene_scale + float(scene_center[0]),
            float(local_shared[1]) / scene_scale + float(scene_center[1]),
            float(local_shared[2]) / scene_scale + float(scene_center[2]),
        )

    def _constraint_scale_for_target(self, scale: Any) -> tuple[float, float, float] | None:
        if not isinstance(scale, (list, tuple)) or len(scale) < 3:
            return None
        return float(scale[0]), float(scale[1]), float(scale[2])

    def _constraint_rotation_for_target(
        self,
        source: SceneProxyInstance | dict[str, Any],
        target: SceneProxyInstance | dict[str, Any],
        rotation: Any,
    ) -> tuple[float, float, float] | None:
        if not isinstance(rotation, (list, tuple)) or len(rotation) < 3:
            return None
        source_provider = str(source.get("provider_id") or "").lower()
        target_provider = str(target.get("provider_id") or "").lower()
        source_base = dcc_provider_base_key(source_provider)
        target_base = dcc_provider_base_key(target_provider)
        if source_provider == target_provider or {source_base, target_base} <= {"maya", "motionbuilder"}:
            return float(rotation[0]), float(rotation[1]), float(rotation[2])
        return float(rotation[0]), float(rotation[1]), float(rotation[2])
