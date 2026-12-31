"""Build and remove individual face and body modules with their parent and space settings."""

import traceback

from maya_tools.Rigging.mocap.hik_ui_bindings import MAYA_HOST, QtWidgets, cmds
from maya_tools.Rigging.mocap.hik_ui_dialogs import ParentSelectionDialog

if MAYA_HOST:
    from maya_tools.Rigging import create_rig, create_rig_core
    from maya_tools.Utilities import dag
else:
    from tech_connector.services.dcc.tc_hik_ui_host import create_rig, dag


class HIKModuleActionsMixin:
    def store_all_face_connections(self, silent=False):
        self.create_rig_mapping(refresh_details=not silent)

        stored_modules = []
        for name in self._get_registered_module_ids():
            ctrls = create_rig.get_module_controls(name)
            if not ctrls:
                metadata = create_rig.load_module_metadata(name) or {}
                main_control = self._get_first_existing_ctrl(name, metadata)
                ctrls = [main_control] if main_control else []
            if not ctrls:
                continue

            stored_data = create_rig.store_rig_connections(ctrls, name)
            if any(stored_data.values()):
                stored_modules.append(name)

        if not silent:
            message = "Rig connections and space switches stored successfully!"
            if stored_modules:
                message += "\r\n\r\nStored data for:\r\n" + "\r\n".join([f"• {m}" for m in stored_modules])
            else:
                message += "\r\n(No active space switches or custom external connections were found in the scene)."

            self._notify_operation("Global Store", message, "success")

    def _get_module_joints(self, module):
        if module == "Left Arm":
            return [self.fields.get("LeftArm"), self.fields.get("LeftForeArm"), self.fields.get("LeftHand")]
        elif module == "Right Arm":
            return [self.fields.get("RightArm"), self.fields.get("RightForeArm"), self.fields.get("RightHand")]
        elif module == "Left Clavicle":
            return [self.fields.get("LeftShoulder")]
        elif module == "Right Clavicle":
            return [self.fields.get("RightShoulder")]
        elif module == "Left Leg":
            return [self.fields.get("LeftUpLeg"), self.fields.get("LeftLeg"), self.fields.get("LeftFoot"),
                    self.fields.get("LeftToeBase")]
        elif module == "Right Leg":
            return [self.fields.get("RightUpLeg"), self.fields.get("RightLeg"), self.fields.get("RightFoot"),
                    self.fields.get("RightToeBase")]
        elif module == "Root / Origin":
            return [self.fields.get("Reference")]
        elif module == "Pelvis & Hips":
            return [self.fields.get("Hips"), self.fields.get("HipSwing")]
        elif module == "Spine":
            return [self.fields.get(f"Spine{i}" if i > 0 else "Spine") for i in range(4)]
        elif module == "Neck":
            return [self.fields.get(f"Neck{i}" if i > 0 else "Neck") for i in range(2)]
        elif module == "Head":
            return [self.fields.get("Head")]
        return []

    def _get_face_module_joints(self, module):
        dm = self.default_face_map
        if module == "Brows (Left)":
            return dm.get("LeftBrow", {}).get("joints", [])
        elif module == "Brows (Right)":
            return dm.get("RightBrow", {}).get("joints", [])
        elif module == "Eyes Aim":
            return [dm.get("LeftEye", {}).get("joint"), dm.get("RightEye", {}).get("joint")]
        elif module == "Eyelids (Left)":
            return dm.get("LeftEyelid", {}).get("joints", [])
        elif module == "Eyelids (Right)":
            return dm.get("RightEyelid", {}).get("joints", [])
        elif module == "Mouth & Lips":
            return dm.get("LipChain", {}).get("joints", [])
        elif module == "Tongue":
            return dm.get("TongueChain", {}).get("joints", [])
        elif module == "Teeth":
            return [dm.get("UpperTeeth", {}).get("joint"), dm.get("LowerTeeth", {}).get("joint")]
        elif module == "Other Face Joints":
            return dm.get("OtherFaceJoints", {}).get("joints", [])
        return []

    @staticmethod
    def _refresh_limb_spaces():
        for side in ("l", "r"):
            create_rig.create_arm_space_switches(side)
            create_rig.create_leg_space_switches(side)

    def create_body_module_setup(self, module, silent=False):
        if self._manual_adjustment_in_progress():
            return
        if not silent:
            self._reload_rig_stack()
        edit_info = self._module_detail_widgets.get(module)
        parent = None
        if edit_info and edit_info.get("parent_edit"):
            parent = edit_info["parent_edit"].text().strip() or None
        if not parent:
            parent = self.body_parent_field.text().strip() or None
        if module != "Root / Origin" and (not parent or not cmds.objExists(parent)):
            if self._use_override_for_all and self._session_parent_override and cmds.objExists(
                    self._session_parent_override):
                parent = self._session_parent_override
                if edit_info and edit_info.get("parent_edit"):
                    edit_info["parent_edit"].setText(parent)
            elif silent:
                # Silently fall back to body_parent_field, or None to let the module builder use its optimal defaults
                fallback = self.body_parent_field.text().strip()
                if fallback and cmds.objExists(fallback):
                    parent = fallback
                else:
                    parent = None
                if edit_info and edit_info.get("parent_edit") and parent:
                    edit_info["parent_edit"].setText(parent)
            else:
                msg_parent = f"'{parent}'" if parent else "None"
                msg = f"Parent control {msg_parent} for module '{module}' does not exist in the scene.\r\n\r\nPlease select the desired parent control in the viewport and click 'Assign & Build', or click 'Cancel'."
                while True:
                    dialog = ParentSelectionDialog(msg, parent=self)
                    res = dialog.exec_()
                    if res == QtWidgets.QDialog.Accepted:
                        sel = cmds.ls(sl=True)
                        if sel:
                            parent = sel[0]
                            if dialog.checkbox.isChecked():
                                self._session_parent_override = parent
                                self._use_override_for_all = True
                            if edit_info and edit_info.get("parent_edit"):
                                edit_info["parent_edit"].setText(parent)
                            break
                        else:
                            self._notify_operation(
                                "Parent Selection",
                                "Nothing selected. Please select a node in the scene.",
                                "warning",
                            )
                    else:
                        return

        if not silent:
            self.create_rig_mapping()
        else:
            # Batch and TC-host builds skip the full mapping refresh, but the
            # fields are the user's current assignments. Do not pass stale
            # template rows to the module builder.
            for slot, row in self.default_map.items():
                row["joint"] = self.fields.get(slot, "")
        owns_undo_chunk = not silent
        if owns_undo_chunk:
            cmds.undoInfo(openChunk=True, chunkName=f"Build Body Module: {module}")
        try:
            module_func = None
            module_args = []

            if module == "Left Arm":
                module_func = create_rig.rig_arm_module
                module_args = ("l", self.default_map, parent)
            elif module == "Right Arm":
                module_func = create_rig.rig_arm_module
                module_args = ("r", self.default_map, parent)
            elif module == "Left Clavicle":
                module_func = create_rig.rig_clavicle_module
                module_args = ("l", self.default_map, parent)
            elif module == "Right Clavicle":
                module_func = create_rig.rig_clavicle_module
                module_args = ("r", self.default_map, parent)
            elif module in ("Left Leg", "Right Leg"):
                module_func = create_rig.rig_leg_module
                side = "l" if module == "Left Leg" else "r"
                module_args = (side, self.default_map, parent)
                if self.host_mode == "maya":
                    module_args += (
                        self.snap_rfl_checkbox.isChecked(),
                        self._rfl_shoe_meshes_from_ui(),
                    )
            elif module == "Root / Origin":
                module_func = create_rig.rig_root_module
                module_args = (self.default_map,)
            elif module == "Pelvis & Hips":
                module_func = create_rig.rig_pelvis_module
                module_args = (self.default_map, parent)
            elif module == "Spine":
                module_func = create_rig.rig_spine_module
                module_args = (self.default_map, parent)
            elif module == "Neck":
                module_func = create_rig.rig_neck_module
                module_args = (self.default_map, parent)
            elif module == "Head":
                module_func = create_rig.rig_head_module
                module_args = (self.default_map, self.default_face_map, parent)

            if module_func is None:
                raise RuntimeError(f"Unknown body module '{module}'")

            module_func(*module_args)

            # Batch builds recreate all limb spaces once after every module.
            if not silent:
                if module == "Left Arm":
                    create_rig.create_arm_space_switches("l")
                elif module == "Right Arm":
                    create_rig.create_arm_space_switches("r")
                elif module == "Left Leg":
                    create_rig.create_leg_space_switches("l")
                elif module == "Right Leg":
                    create_rig.create_leg_space_switches("r")
                elif module in ("Pelvis & Hips", "Root / Origin", "Spine", "Left Clavicle", "Right Clavicle"):
                    # Update existing limb spaces for an individually rebuilt core module.
                    self._refresh_limb_spaces()

            identity_result = (
                create_rig.restore_module_rebuild_identity(module) if self.host_mode == "maya" else {}
            )
            restored = create_rig.restore_rig_connections(module)

            # The full build stores connections once after all modules exist.
            if not silent:
                self.store_all_face_connections(silent=False)

            if not silent:
                msg = f"Body Module '{module}' created successfully!"
                if restored > 0:
                    msg += f"\r\nRestored {restored} connections/space switches."
                renamed_count = len(identity_result.get("renamed", {}))
                shape_count = identity_result.get("shapes", 0)
                if renamed_count or shape_count:
                    msg += f"\r\nRestored {renamed_count} control name(s) and {shape_count} control shape(s)."
                self._notify_operation("Body Module Created", msg, "success")
            if not silent:
                create_rig.restore_all_control_cv_positions()
                if self.host_mode == "maya":
                    create_rig.hide_post_build_face_nodes()
                for ikh in cmds.ls(type="ikHandle") or []:
                    try:
                        cmds.setAttr(f"{ikh}.visibility", 0)
                    except Exception:
                        pass
        except Exception as e:
            print(f"[ERROR] create_body_module_setup failed for module={module} parent={parent}: {e}")
            traceback.print_exc()
            if silent:
                raise
            self._notify_operation(
                "Body Module Creation Failed",
                f"Failed to create body module setup:\r\n{e}",
                "error",
            )
        finally:
            if owns_undo_chunk:
                cmds.undoInfo(closeChunk=True)
            if not silent:
                self._load_module_metadata_from_scene()

    def remove_body_module_setup(self, module):
        self._reload_rig_stack()
        dag.disable_evaluation()
        self.create_rig_mapping()
        create_rig.store_all_control_cv_positions()
        cmds.undoInfo(openChunk=True, chunkName=f"Remove Body Module: {module}")
        try:
            deleted_count = 0
            if module == "Left Arm":
                deleted_count = create_rig.remove_arm_module("l", self.default_map)
            elif module == "Right Arm":
                deleted_count = create_rig.remove_arm_module("r", self.default_map)
            elif module == "Left Clavicle":
                deleted_count = create_rig.remove_clavicle_module("l", self.default_map)
            elif module == "Right Clavicle":
                deleted_count = create_rig.remove_clavicle_module("r", self.default_map)
            elif module == "Left Leg":
                deleted_count = create_rig.remove_leg_module("l", self.default_map)
            elif module == "Right Leg":
                deleted_count = create_rig.remove_leg_module("r", self.default_map)
            elif module == "Root / Origin":
                deleted_count = create_rig.remove_root_module(self.default_map)
            elif module == "Pelvis & Hips":
                deleted_count = create_rig.remove_pelvis_module(self.default_map)
            elif module == "Spine":
                deleted_count = create_rig.remove_spine_module(self.default_map)
            elif module == "Neck":
                deleted_count = create_rig.remove_neck_module(self.default_map)
            elif module == "Head":
                deleted_count = create_rig.remove_head_module(self.default_map)

            # Cleanup orphaned main/temp nodes
            create_rig.delete_unused_scaffold_nodes()

            self._notify_operation(
                "Body Module Removed",
                f"Body Module '{module}' removed successfully!\r\nDeleted {deleted_count} rig nodes.",
                "success",
            )
        except Exception as e:
            self._notify_operation(
                "Body Module Removal Failed",
                f"Failed to remove body module setup:\r\n{e}",
                "error",
            )
        finally:
            cmds.undoInfo(closeChunk=True)
            self._load_module_metadata_from_scene()
            self._refresh_all_module_details()
            dag.enable_evaluation()

    def create_face_module_setup(
            self, module, silent=False, parent_override=None,
            jaw_ctrl_override=None, jaw_joint_override=None):
        if self._manual_adjustment_in_progress():
            return
        if not silent:
            self._reload_rig_stack()
        edit_info = self._module_detail_widgets.get(module)
        parent = parent_override
        if not parent and edit_info and edit_info.get("parent_edit"):
            parent = edit_info["parent_edit"].text().strip() or None
        if not parent:
            parent = self.module_parent_field.text().strip() or None
        if not parent or not cmds.objExists(parent):
            if self._use_override_for_all and self._session_parent_override and cmds.objExists(
                    self._session_parent_override):
                parent = self._session_parent_override
                if edit_info and edit_info.get("parent_edit"):
                    edit_info["parent_edit"].setText(parent)
            elif silent:
                # Silently fall back to module_parent_field, or None to let the module builder use its optimal defaults
                fallback = self.module_parent_field.text().strip()
                if fallback and cmds.objExists(fallback):
                    parent = fallback
                else:
                    parent = None
                if edit_info and edit_info.get("parent_edit") and parent:
                    edit_info["parent_edit"].setText(parent)
            else:
                msg_parent = f"'{parent}'" if parent else "None"
                msg = f"Parent control {msg_parent} for module '{module}' does not exist in the scene.\r\n\r\nPlease select the desired parent control in the viewport and click 'Assign & Build', or click 'Cancel'."
                while True:
                    dialog = ParentSelectionDialog(msg, parent=self)
                    res = dialog.exec_()
                    if res == QtWidgets.QDialog.Accepted:
                        sel = cmds.ls(sl=True)
                        if sel:
                            parent = sel[0]
                            if dialog.checkbox.isChecked():
                                self._session_parent_override = parent
                                self._use_override_for_all = True
                            if edit_info and edit_info.get("parent_edit"):
                                edit_info["parent_edit"].setText(parent)
                            break
                        else:
                            self._notify_operation(
                                "Parent Selection",
                                "Nothing selected. Please select a node in the scene.",
                                "warning",
                            )
                    else:
                        return

        jaw_ctrl = jaw_ctrl_override
        if not jaw_ctrl and edit_info and edit_info.get("jaw_ctrl_edit"):
            jaw_ctrl = edit_info["jaw_ctrl_edit"].text().strip() or None
        if not jaw_ctrl:
            jaw_ctrl = self.module_jaw_ctrl_field.text().strip() or None

        jaw_jnt = jaw_joint_override
        if not jaw_jnt and edit_info and edit_info.get("jaw_jnt_edit"):
            jaw_jnt = edit_info["jaw_jnt_edit"].text().strip() or None
        if not jaw_jnt:
            jaw_jnt = self.module_jaw_jnt_field.text().strip() or None

        if not silent:
            self.create_rig_mapping()

        # Remove missing scene joints from this module's active mapping before
        # the builder or metadata store sees them.
        face_joints = [
            joint for joint in self._get_face_module_joints(module)
            if joint and cmds.objExists(joint)
        ]

        if not face_joints:
            if not silent:
                self._notify_operation(
                    "Face Module Skipped",
                    (
                        f"Face Module '{module}' was not built because none of "
                        "its mapped joints exist in the current scene."
                    ),
                    "warning",
                )
            return

        build_error = None
        build_traceback = ""
        owns_undo_chunk = not silent
        if owns_undo_chunk:
            cmds.undoInfo(openChunk=True, chunkName=f"Build Face Module: {module}")
        try:
            if module == "Brows (Left)":
                create_rig.rig_brows_module("l", self.default_face_map, parent)
            elif module == "Brows (Right)":
                create_rig.rig_brows_module("r", self.default_face_map, parent)
            elif module == "Eyes Aim":
                create_rig.rig_eyes_module(self.default_face_map, parent)
            elif module == "Eyelids (Left)":
                create_rig.rig_eyelids_module("l", self.default_face_map, parent)
            elif module == "Eyelids (Right)":
                create_rig.rig_eyelids_module("r", self.default_face_map, parent)
            elif module == "Mouth & Lips":
                create_rig.rig_mouth_module(self.default_face_map, parent, jaw_ctrl)
            elif module == "Tongue":
                create_rig.rig_tongue_module(self.default_face_map, parent)
            elif module == "Teeth":
                create_rig.rig_teeth_module(self.default_face_map, parent, jaw_ctrl)
            elif module == "Other Face Joints":
                create_rig.rig_other_face_module(self.default_face_map, parent, jaw_ctrl, jaw_jnt)

            identity_result = (
                create_rig.restore_module_rebuild_identity(module) if self.host_mode == "maya" else {}
            )
            restored = create_rig.restore_rig_connections(module)

            # Save only joints that actually exist in the current scene.
            create_rig.save_module_metadata(module, {
                "parent": parent or "",
                "jaw_ctrl": jaw_ctrl or "",
                "jaw_jnt": jaw_jnt or "",
                "joints": face_joints,
                "built": True
            })

            # The full build stores connections once after all modules exist.
            if not silent:
                self.store_all_face_connections(silent=False)

            if not silent:
                msg = f"Face Module '{module}' created successfully!"
                if restored > 0:
                    msg += f"\r\nRestored {restored} connections/space switches."
                renamed_count = len(identity_result.get("renamed", {}))
                shape_count = identity_result.get("shapes", 0)
                if renamed_count or shape_count:
                    msg += f"\r\nRestored {renamed_count} control name(s) and {shape_count} control shape(s)."
                self._notify_operation("Face Module Created", msg, "success")
            if not silent:
                create_rig.restore_all_control_cv_positions()
                if self.host_mode == "maya":
                    create_rig.hide_post_build_face_nodes()
        except Exception as e:
            build_traceback = traceback.format_exc()
            print(build_traceback)
            if silent:
                raise
            build_error = e
        finally:
            if owns_undo_chunk:
                cmds.undoInfo(closeChunk=True)

        if build_error is not None:
            try:
                # The entire module build is one undo chunk. Roll it back so a
                # retry cannot collide with a half-built mouth surface/control
                # hierarchy left behind by the failed attempt.
                chunk_name = f"Build Face Module: {module}"
                undo_name = cmds.undoInfo(query=True, undoName=True)
                if undo_name == chunk_name:
                    cmds.undo()
                else:
                    cmds.warning(
                        "Partial face module rollback was skipped because the current undo item is {!r}.".format(
                            undo_name
                        )
                    )
            except Exception as undo_error:
                cmds.warning(
                    "Failed to roll back partial face module '{}': {}".format(
                        module,
                        undo_error,
                    )
                )
            self._notify_operation(
                "Face Module Creation Failed",
                (
                    f"Failed to create face module setup:\r\n{build_error}\r\n\r\n"
                    f"Rig source: {getattr(create_rig_core, '__file__', 'unknown')}\r\n"
                    f"Revision: {getattr(create_rig_core, 'RIG_BUILD_REVISION', 'unknown')}\r\n\r\n"
                    + "\r\n".join(build_traceback.strip().splitlines()[-4:])
                ),
                "error",
            )

        if not silent:
            try:
                self._load_module_metadata_from_scene()
            except Exception as refresh_error:
                cmds.warning("Failed to refresh face module details: {}".format(refresh_error))

    def remove_face_module_setup(self, module):
        self._reload_rig_stack()
        dag.disable_evaluation()
        self.create_rig_mapping()
        create_rig.store_all_control_cv_positions()
        cmds.undoInfo(openChunk=True, chunkName=f"Remove Face Module: {module}")
        try:
            deleted_count = 0
            if module == "Brows (Left)":
                deleted_count = create_rig.remove_brows_module("l", self.default_face_map)
            elif module == "Brows (Right)":
                deleted_count = create_rig.remove_brows_module("r", self.default_face_map)
            elif module == "Eyelids (Left)":
                deleted_count = create_rig.remove_eyelids_module("l", self.default_face_map)
            elif module == "Eyelids (Right)":
                deleted_count = create_rig.remove_eyelids_module("r", self.default_face_map)
            elif module == "Mouth & Lips":
                deleted_count = create_rig.remove_mouth_module(self.default_face_map)
            elif module == "Eyes Aim":
                deleted_count = create_rig.remove_eyes_module(self.default_face_map)
            elif module == "Tongue":
                deleted_count = create_rig.remove_tongue_module(self.default_face_map)
            elif module == "Teeth":
                deleted_count = create_rig.remove_teeth_module(self.default_face_map)
            elif module == "Other Face Joints":
                deleted_count = create_rig.remove_other_face_module(self.default_face_map)

            # Clear face module metadata
            create_rig.clear_module_metadata(module)

            # Cleanup orphaned main/temp nodes
            create_rig.delete_unused_scaffold_nodes()

            self._notify_operation(
                "Face Module Removed",
                f"Face Module '{module}' removed successfully!\r\nDeleted {deleted_count} rig nodes.",
                "success",
            )
        except Exception as e:
            self._notify_operation(
                "Face Module Removal Failed",
                f"Failed to remove face module setup:\r\n{e}",
                "error",
            )
        finally:
            cmds.undoInfo(closeChunk=True)
            self._load_module_metadata_from_scene()
            self._refresh_all_module_details()
            dag.enable_evaluation()
