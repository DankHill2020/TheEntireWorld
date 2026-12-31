"""Edit rig joints, constraints and pose readers from the outliner."""

from __future__ import annotations

from PySide6.QtWidgets import QInputDialog, QMessageBox


class RigJointEditing:
    """Edit rig joints, constraints and pose readers from the outliner."""

    def selected_local_rig_node_ids(self) -> list[str]:
        tree = getattr(self, "scene_outliner", None)
        if tree is None:
            return []
        items = list(tree.selectedItems())
        current = tree.currentItem()
        if current in items:
            items = [item for item in items if item is not current] + [current]
        result = []
        for selected_item in items:
            selected_data = self._scene_outliner_item_data(selected_item)
            selected_kind = str(selected_data.get("kind") or "")
            value = (
                selected_data.get("joint_id") if selected_kind == "rig_joint"
                else selected_data.get("node_id") if selected_kind == "rig_node"
                else ""
            )
            if value and str(value) in self.editable_rig_graph.nodes and str(value) not in result:
                result.append(str(value))
        return result

    def prompt_local_rig_constraint(self, constraint_type: str) -> None:
        selected_ids = self.selected_local_rig_node_ids()
        if len(selected_ids) < 2:
            QMessageBox.information(self, "Create Constraint", "Select driver node(s), then select the driven node last.")
            return
        axis_label = "XYZ"
        if constraint_type != "aim":
            axis_label, ok = QInputDialog.getItem(
                self, "Create Constraint", "Constrained axes:", ["XYZ", "X", "Y", "Z", "XY", "XZ", "YZ"], 0, False
            )
            if not ok:
                return
        aim_vector, up_vector = (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)
        if constraint_type == "aim":
            aim_label, ok = QInputDialog.getItem(
                self, "Create Aim Constraint", "Aim axis:", ["+X", "-X", "+Y", "-Y", "+Z", "-Z"], 0, False
            )
            if not ok:
                return
            up_label, ok = QInputDialog.getItem(
                self, "Create Aim Constraint", "World up axis:", ["+Y", "-Y", "+Z", "-Z", "+X", "-X"], 0, False
            )
            if not ok:
                return
            aim_vector = self._axis_label_vector(aim_label)
            up_vector = self._axis_label_vector(up_label)
        offset_answer = QMessageBox.question(
            self,
            "Create Constraint",
            "Maintain the driven object's current offset?",
            QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
            QMessageBox.Yes,
        )
        if offset_answer == QMessageBox.Cancel:
            return
        self.create_local_rig_constraint(
            constraint_type,
            selected_ids[:-1],
            selected_ids[-1],
            axes=list(str(axis_label).lower()),
            aim_vector=aim_vector,
            world_up_vector=up_vector,
            maintain_offset=offset_answer == QMessageBox.Yes,
        )

    @staticmethod
    def _axis_label_vector(label: str) -> tuple[float, float, float]:
        text = str(label or "+X").strip().upper()
        sign = -1.0 if text.startswith("-") else 1.0
        axis = text[-1:]
        return (
            sign if axis == "X" else 0.0,
            sign if axis == "Y" else 0.0,
            sign if axis == "Z" else 0.0,
        )

    def create_local_rig_constraint(
        self,
        constraint_type: str,
        drivers: list[str],
        driven: str,
        *,
        axes: list[str] | None = None,
        aim_vector=(1.0, 0.0, 0.0),
        world_up_vector=(0.0, 1.0, 0.0),
        maintain_offset: bool = True,
    ) -> str:
        from tech_connector.game_engine.integration.rigging_host_adapter_service import create_rigging_adapter
        from tech_connector.game_engine.authoring.rigging_workspace_service import RiggingWorkspaceController

        self.push_rig_undo_state(f"Create {constraint_type} constraint")
        controller = RiggingWorkspaceController(create_rigging_adapter("tc", graph=self.editable_rig_graph))
        result = controller.run(
            "rig.create_constraint",
            type=str(constraint_type), drivers=list(drivers), driven=str(driven),
            axes=list(axes or ("x", "y", "z")), offset=bool(maintain_offset),
            aim_vector=list(aim_vector), up_vector=list(world_up_vector),
            world_up_vector=list(world_up_vector),
        )
        if not result.ok or not result.created_ids:
            raise RuntimeError(result.message or "Constraint creation failed.")
        self.refresh_scene_outliner()
        self._refresh_native_rig_after_authoring()
        return result.created_ids[0]

    def prompt_local_pose_reader(self, driver: str) -> None:
        axis, ok = QInputDialog.getItem(
            self, "Create Pose Reader", "Driver rotation axis:", [prefix + a for prefix in ("", "Local twist ") for a in ("X","Y","Z","-X","-Y","-Z")], 0, False
        )
        if not ok:
            return
        name, ok = QInputDialog.getText(self, "Create Pose Reader", "Reader name:", text=f"{driver}_pose_reader")
        if ok and str(name).strip():
            self.create_local_pose_reader(driver, name=str(name).strip(), axis=str(axis).split()[-1].lower(),
                rotation_mode="local_twist" if str(axis).startswith("Local twist ") else "world_euler")

    def create_local_pose_reader(
        self, driver: str, *, name: str = "", axis: str = "x", value_range=(-90.0, 90.0), rotation_mode: str = "world_euler"
    ) -> str:
        from tech_connector.game_engine.integration.rigging_host_adapter_service import create_rigging_adapter
        from tech_connector.game_engine.authoring.rigging_workspace_service import RiggingWorkspaceController

        self.push_rig_undo_state("Create pose reader")
        controller = RiggingWorkspaceController(create_rigging_adapter("tc", graph=self.editable_rig_graph))
        result = controller.run(
            "rig.create_pose_reader", driver=str(driver), name=str(name or f"{driver}_pose_reader"),
            axis=str(axis), range=list(value_range), rotation_mode=rotation_mode,
        )
        if not result.ok or not result.created_ids:
            raise RuntimeError(result.message or "Pose reader creation failed.")
        self.refresh_scene_outliner()
        self._refresh_native_rig_after_authoring()
        return result.created_ids[0]

    def set_local_rig_constraint_enabled(self, constraint_id: str, enabled: bool) -> None:
        constraint = self.editable_rig_graph.constraints.get(str(constraint_id))
        if constraint is None:
            return
        self.push_rig_undo_state("Enable constraint" if enabled else "Mute constraint")
        constraint["enabled"] = bool(enabled)
        self.refresh_scene_outliner()
        self._refresh_native_rig_after_authoring()

    def delete_local_rig_constraint(self, constraint_id: str) -> None:
        if str(constraint_id) not in self.editable_rig_graph.constraints:
            return
        self.push_rig_undo_state("Delete constraint")
        self.editable_rig_graph.constraints.pop(str(constraint_id), None)
        if str(constraint_id) in self.editable_rig_graph.nodes:
            self.editable_rig_graph.nodes.pop(str(constraint_id), None)
        self.refresh_scene_outliner()
        self._refresh_native_rig_after_authoring()

    def _refresh_native_rig_after_authoring(self) -> None:
        if "native_fbx" in (getattr(self, "_dcc_deformation_bindings", {}) or {}):
            try:
                self._refresh_native_fbx_rig_pose()
            except Exception as exc:
                self._resolved_shaded_status = f"Rig evaluation warning: {exc}"
        if hasattr(self, "canvas") and self.canvas:
            self.canvas.update()

    def add_editable_rig_joint(self, parent_id: str = "") -> None:
        name, ok = QInputDialog.getText(self, "Add Joint", "Joint name:", text="joint")
        if not ok or not str(name).strip():
            return
        try:
            self.push_rig_undo_state("Add joint")
            joint_id = self.editable_rig_graph.add_joint(str(name).strip(), parent_id=str(parent_id or ""))
            self._selected_rig_joint_id = joint_id
            self.refresh_scene_outliner()
            self._resolved_shaded_status = f"Added joint {name}"
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Add Joint Failed", str(exc))

    def rename_editable_rig_joint(self, joint_id: str) -> None:
        joint = self.editable_rig_graph.joints.get(joint_id)
        if joint is None:
            return
        name, ok = QInputDialog.getText(self, "Rename Joint", "Joint name:", text=str(joint.get("name") or "joint"))
        if ok and str(name).strip():
            self.push_rig_undo_state("Rename joint")
            joint["name"] = str(name).strip()
            if joint_id in self.editable_rig_graph.nodes:
                self.editable_rig_graph.nodes[joint_id]["name"] = str(name).strip()
            self.refresh_scene_outliner()

    def reparent_editable_rig_joint(self, joint_id: str) -> None:
        choices = ["World"] + [
            f"{joint.get('name') or key}  [{key}]"
            for key, joint in self.editable_rig_graph.joints.items()
            if key != joint_id
        ]
        choice, ok = QInputDialog.getItem(self, "Reparent Joint", "New parent:", choices, 0, False)
        if not ok:
            return
        parent_id = ""
        if choice != "World" and "[" in choice:
            parent_id = choice.rsplit("[", 1)[1].rstrip("]")
        try:
            self.push_rig_undo_state("Reparent joint")
            self.editable_rig_graph.reparent_joint(joint_id, parent_id)
            self.refresh_scene_outliner()
        except Exception as exc:
            QMessageBox.warning(self, "Reparent Joint Failed", str(exc))

    def delete_editable_rig_joint(self, joint_id: str) -> None:
        try:
            self.push_rig_undo_state("Delete joint")
            self.editable_rig_graph.remove_joint(joint_id)
            self._selected_rig_joint_id = ""
            self.refresh_scene_outliner()
        except Exception as exc:
            QMessageBox.warning(self, "Delete Joint Failed", str(exc))
