"""Build and refresh the rig editor's joint slots, connections and module controls."""

from maya_tools.Rigging.mocap.hik_ui_bindings import MAYA_HOST, QtCore, QtWidgets, cmds

if MAYA_HOST:
    from maya_tools.Rigging import create_rig
else:
    from tech_connector.services.dcc.tc_hik_ui_host import create_rig


class HIKModuleDetailsMixin:
    """Show the editable fields for each rig module and its additional systems."""

    def _create_joint_slots_group(self, title, slots, module_id):
        group = QtWidgets.QGroupBox(title)
        layout = QtWidgets.QFormLayout(group)
        layout.setContentsMargins(5, 5, 5, 5)
        layout.setSpacing(3)
        for label, slot_key in slots:
            row = QtWidgets.QHBoxLayout()
            edit = QtWidgets.QLineEdit()
            edit.setReadOnly(True)
            edit.setText(self.fields.get(slot_key, ""))

            # Register in self._slot_edit_widgets
            self._slot_edit_widgets[slot_key] = edit

            btn = QtWidgets.QPushButton("⌖")
            btn.setFixedSize(20, 20)
            btn.setToolTip(f"Map selected joint to {label}")
            btn.clicked.connect(lambda checked=False, sk=slot_key, e=edit: self._assign_joint_to_slot(sk, e))
            row.addWidget(edit)
            row.addWidget(btn)
            layout.addRow(label + ":", row)
        return group

    def _assign_joint_to_slot(self, slot_key, line_edit):
        sel = cmds.ls(sl=True, type="joint")
        if sel:
            joint_name = sel[0]
            line_edit.setText(joint_name)
            self.fields[slot_key] = joint_name
            self.update_button_color(slot_key)

            opposite_slot = self.get_opposite_slot(slot_key)
            if opposite_slot and opposite_slot in self.fields:
                mirrored = self.mirror_joint_name(joint_name)
                if cmds.objExists(mirrored):
                    self.fields[opposite_slot] = mirrored
                    self._update_edit_view_slot_ui(opposite_slot, mirrored)
                    self.update_button_color(opposite_slot)

            self.create_rig_mapping()
        else:
            cmds.warning("Please select a joint in the scene first.")

    def _update_edit_view_slot_ui(self, slot_key, joint_name):
        widget = self._slot_edit_widgets.get(slot_key)
        if widget:
            widget.setText(joint_name)

    def _create_space_switch_edit_row(self, ctrl_name, default_targets, module_id):
        row = QtWidgets.QHBoxLayout()
        edit = QtWidgets.QLineEdit()

        meta = create_rig.load_module_metadata(module_id)
        custom_sw = meta.get("custom_space_switches", {})
        targets = custom_sw.get(ctrl_name, default_targets)
        edit.setText(", ".join(targets))

        btn = QtWidgets.QPushButton("⌖")
        btn.setFixedSize(20, 20)
        btn.setToolTip("Set targets from selection")

        def assign_targets():
            sel = cmds.ls(sl=True)
            if sel:
                edit.setText(", ".join(sel))
                self._save_custom_space_switches(module_id, ctrl_name, sel)
            else:
                cmds.warning("Nothing selected in viewport.")

        btn.clicked.connect(assign_targets)
        edit.textChanged.connect(lambda text: self._save_custom_space_switches(module_id, ctrl_name,
                                                                               [t.strip() for t in text.split(",") if
                                                                                t.strip()]))

        row.addWidget(edit)
        row.addWidget(btn)
        return row

    def _save_custom_space_switches(self, module_id, ctrl_name, targets):
        meta = create_rig.load_module_metadata(module_id)
        if "custom_space_switches" not in meta:
            meta["custom_space_switches"] = {}
        meta["custom_space_switches"][ctrl_name] = targets
        create_rig.save_module_metadata(module_id, meta)

    def _create_face_list_block(self, label, key_path):
        box = QtWidgets.QGroupBox(label)
        v = QtWidgets.QVBoxLayout(box)
        v.setContentsMargins(5, 5, 5, 5)
        v.setSpacing(3)

        lst = QtWidgets.QListWidget()
        lst.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)

        data = self.default_face_map
        try:
            for key in key_path:
                data = data[key]

            if isinstance(data, dict):
                if "joints" in data:
                    items = data["joints"]
                elif "joint" in data and data["joint"]:
                    items = [data["joint"]]
                else:
                    items = []
            elif isinstance(data, list):
                items = data
            elif isinstance(data, str):
                items = [data] if data else []
            else:
                items = []

            lst.setMinimumHeight(80)
            lst.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            self._update_list_widget(lst, items)
        except Exception as e:
            print(f"[ERROR] {label} - Error populating list: {e}")

        assign_btn = QtWidgets.QPushButton("Assign Selected")
        assign_btn.setStyleSheet("height: 18px; font-size: 8pt;")
        auto_btn = QtWidgets.QPushButton("Auto Detect")
        auto_btn.setStyleSheet("height: 18px; font-size: 8pt;")

        assign_btn.clicked.connect(lambda checked=False, l=lst: self.assign_face_from_selection(l))
        auto_btn.clicked.connect(
            lambda checked=False, kp=key_path, l=lst: self.auto_detect_face_joints(kp, l)
        )

        v.addWidget(lst)
        v.addWidget(assign_btn)
        v.addWidget(auto_btn)

        self.face_lists[key_path] = lst
        return box

    def _make_module_detail_widget(self, module_id, status_lbl):
        """Create a collapsible detail widget for a module grid row."""
        container = QtWidgets.QFrame()
        container.setStyleSheet("QFrame { background-color: #2b2b2b; border: 1px solid #1a1a1a; border-radius: 4px; }")
        container.setVisible(False)
        vl = QtWidgets.QVBoxLayout(container)
        vl.setContentsMargins(8, 8, 8, 8)
        vl.setSpacing(5)

        # ------------------ 1. Built View (Read-Only) ------------------
        built_view = QtWidgets.QWidget()
        b_vl = QtWidgets.QVBoxLayout(built_view)
        b_vl.setContentsMargins(0, 0, 0, 0)
        b_vl.setSpacing(5)

        # Parent row
        parent_row = QtWidgets.QHBoxLayout()
        parent_hdr = QtWidgets.QLabel("Parent:")
        parent_hdr.setFixedWidth(50)
        parent_hdr.setStyleSheet("color: #999999; font-size: 8pt; border: none;")
        parent_row.addWidget(parent_hdr)

        parent_btn = QtWidgets.QPushButton("\u2014")
        parent_btn.setFlat(True)
        parent_btn.setEnabled(False)
        parent_btn.setStyleSheet("color: #777777; font-size: 8pt; border: none; padding: 0 2px; text-align: left;")
        parent_btn.setCursor(QtCore.Qt.PointingHandCursor)
        parent_btn.setToolTip("Displays the active parent control for this module. Click to select in Maya.")
        parent_row.addWidget(parent_btn)
        parent_row.addStretch()
        b_vl.addLayout(parent_row)

        # Face Jaw Control section
        jaw_ctrl_btn = None
        jaw_jnt_btn = None
        if module_id in ["Mouth & Lips", "Teeth", "Tongue", "Other Face Joints"]:
            jaw_ctrl_row = QtWidgets.QHBoxLayout()
            jaw_ctrl_hdr = QtWidgets.QLabel("Jaw Ctrl:")
            jaw_ctrl_hdr.setFixedWidth(50)
            jaw_ctrl_hdr.setStyleSheet("color: #999999; font-size: 8pt; border: none;")
            jaw_ctrl_row.addWidget(jaw_ctrl_hdr)
            jaw_ctrl_btn = QtWidgets.QPushButton("\u2014")
            jaw_ctrl_btn.setFlat(True)
            jaw_ctrl_btn.setEnabled(False)
            jaw_ctrl_btn.setStyleSheet(
                "color: #777777; font-size: 8pt; border: none; padding: 0 2px; text-align: left;")
            jaw_ctrl_btn.setCursor(QtCore.Qt.PointingHandCursor)
            jaw_ctrl_row.addWidget(jaw_ctrl_btn)
            jaw_ctrl_row.addStretch()
            b_vl.addLayout(jaw_ctrl_row)

            jaw_jnt_row = QtWidgets.QHBoxLayout()
            jaw_jnt_hdr = QtWidgets.QLabel("Jaw Jnt:")
            jaw_jnt_hdr.setFixedWidth(50)
            jaw_jnt_hdr.setStyleSheet("color: #999999; font-size: 8pt; border: none;")
            jaw_jnt_row.addWidget(jaw_jnt_hdr)
            jaw_jnt_btn = QtWidgets.QPushButton("\u2014")
            jaw_jnt_btn.setFlat(True)
            jaw_jnt_btn.setEnabled(False)
            jaw_jnt_btn.setStyleSheet("color: #777777; font-size: 8pt; border: none; padding: 0 2px; text-align: left;")
            jaw_jnt_btn.setCursor(QtCore.Qt.PointingHandCursor)
            jaw_jnt_row.addWidget(jaw_jnt_btn)
            jaw_jnt_row.addStretch()
            b_vl.addLayout(jaw_jnt_row)

        # Mapped Joints row
        mapped_joints_row = QtWidgets.QHBoxLayout()
        mapped_joints_hdr = QtWidgets.QLabel("Mapped:")
        mapped_joints_hdr.setFixedWidth(50)
        mapped_joints_hdr.setStyleSheet("color: #999999; font-size: 8pt; border: none;")
        mapped_joints_row.addWidget(mapped_joints_hdr)

        mapped_joints_lbl = QtWidgets.QLabel("\u2014")
        mapped_joints_lbl.setStyleSheet("color: #99cc99; font-size: 8pt; border: none;")
        mapped_joints_lbl.setWordWrap(True)
        mapped_joints_row.addWidget(mapped_joints_lbl, 1)
        b_vl.addLayout(mapped_joints_row)

        # Spaces / connections row
        spaces_row = QtWidgets.QHBoxLayout()
        spaces_hdr = QtWidgets.QLabel("Spaces:")
        spaces_hdr.setFixedWidth(50)
        spaces_hdr.setStyleSheet("color: #999999; font-size: 8pt; border: none;")
        spaces_row.addWidget(spaces_hdr)

        spaces_container = QtWidgets.QWidget()
        spaces_layout = QtWidgets.QHBoxLayout(spaces_container)
        spaces_layout.setContentsMargins(0, 0, 0, 0)
        spaces_layout.setSpacing(3)
        spaces_row.addWidget(spaces_container)
        spaces_row.addStretch()
        b_vl.addLayout(spaces_row)

        vl.addWidget(built_view)

        # ------------------ 2. Edit View (Editable when unbuilt) ------------------
        edit_view = QtWidgets.QWidget()
        e_vl = QtWidgets.QVBoxLayout(edit_view)
        e_vl.setContentsMargins(0, 0, 0, 0)
        e_vl.setSpacing(8)

        body_list_names = ["Root / Origin", "Pelvis & Hips", "Spine", "Left Clavicle", "Right Clavicle", "Neck", "Head",
                           "Left Arm", "Right Arm", "Left Leg", "Right Leg"]
        is_body = module_id in body_list_names

        # Common Parameters (Parent Control, and Jaw settings if applicable)
        params_group = QtWidgets.QGroupBox("Parameters")
        params_layout = QtWidgets.QFormLayout(params_group)
        params_layout.setContentsMargins(5, 5, 5, 5)
        params_layout.setSpacing(3)

        parent_edit = QtWidgets.QLineEdit()
        parent_edit.setPlaceholderText("Parent control node name")
        parent_pick_btn = QtWidgets.QPushButton("Select")
        parent_pick_btn.setFixedSize(50, 20)
        parent_pick_btn.clicked.connect(lambda: self._pick_parent(parent_edit))
        parent_row_edit = QtWidgets.QHBoxLayout()
        parent_row_edit.addWidget(parent_edit)
        parent_row_edit.addWidget(parent_pick_btn)
        params_layout.addRow("Parent Control:", parent_row_edit)

        jaw_ctrl_edit = None
        jaw_jnt_edit = None
        if module_id in ["Mouth & Lips", "Teeth", "Tongue", "Other Face Joints"]:
            jaw_ctrl_edit = QtWidgets.QLineEdit()
            jaw_ctrl_edit.setPlaceholderText("jaw_ctrl")
            jaw_ctrl_pick_btn = QtWidgets.QPushButton("Select")
            jaw_ctrl_pick_btn.setFixedSize(50, 20)
            jaw_ctrl_pick_btn.clicked.connect(lambda: self._pick_parent(jaw_ctrl_edit))
            jaw_ctrl_row_edit = QtWidgets.QHBoxLayout()
            jaw_ctrl_row_edit.addWidget(jaw_ctrl_edit)
            jaw_ctrl_row_edit.addWidget(jaw_ctrl_pick_btn)
            params_layout.addRow("Jaw Control:", jaw_ctrl_row_edit)

            if module_id == "Other Face Joints":
                jaw_jnt_edit = QtWidgets.QLineEdit()
                jaw_jnt_edit.setPlaceholderText("jaw")
                jaw_jnt_pick_btn = QtWidgets.QPushButton("Select")
                jaw_jnt_pick_btn.setFixedSize(50, 20)
                jaw_jnt_pick_btn.clicked.connect(lambda: self._pick_parent(jaw_jnt_edit))
                jaw_jnt_row_edit = QtWidgets.QHBoxLayout()
                jaw_jnt_row_edit.addWidget(jaw_jnt_edit)
                jaw_jnt_row_edit.addWidget(jaw_jnt_pick_btn)
                params_layout.addRow("Jaw Joint:", jaw_jnt_row_edit)

        e_vl.addWidget(params_group)

        # Slot Mappings layout (body) or Face list widget blocks (face)
        if is_body:
            # Create joint slot editors
            slots_hl = QtWidgets.QHBoxLayout()
            e_vl.addLayout(slots_hl)

            # Determine slots based on module
            if module_id == "Root / Origin":
                slots_hl.addWidget(
                    self._create_joint_slots_group("Main Joints", [("Reference", "Reference")], module_id))
            elif module_id == "Pelvis & Hips":
                slots_hl.addWidget(
                    self._create_joint_slots_group("Main Joints", [("Hips", "Hips"), ("Hip Swing", "HipSwing")],
                                                   module_id))
            elif module_id == "Spine":
                slots_hl.addWidget(self._create_joint_slots_group("Spine Chain", [
                    ("Spine", "Spine"), ("Spine 1", "Spine1"), ("Spine 2", "Spine2"), ("Spine 3", "Spine3")
                ], module_id))
            elif module_id == "Neck":
                slots_hl.addWidget(self._create_joint_slots_group("Neck Chain", [
                    ("Neck", "Neck"), ("Neck 1", "Neck1")
                ], module_id))
            elif module_id == "Head":
                slots_hl.addWidget(self._create_joint_slots_group("Main Joints", [("Head", "Head")], module_id))
            elif module_id in ["Left Clavicle", "Right Clavicle"]:
                sp = "Left" if "Left" in module_id else "Right"
                slots_hl.addWidget(
                    self._create_joint_slots_group("Main Joints", [("Clavicle", f"{sp}Shoulder")], module_id))
            elif module_id in ["Left Arm", "Right Arm"]:
                side = "l" if "Left" in module_id else "r"
                sp = "Left" if "Left" in module_id else "Right"

                main_slots = [
                    ("Arm (Upper)", f"{sp}Arm"),
                    ("Forearm (Lower)", f"{sp}ForeArm"),
                    ("Hand", f"{sp}Hand")
                ]
                upper_twist = [
                    ("Arm Roll", f"{sp}ArmRoll"),
                    ("Leaf 1", f"Leaf{sp}ArmRoll1"),
                    ("Leaf 2", f"Leaf{sp}ArmRoll2"),
                    ("Leaf 3", f"Leaf{sp}ArmRoll3")
                ]
                lower_twist = [
                    ("Forearm Roll", f"{sp}ForeArmRoll"),
                    ("Leaf 1", f"Leaf{sp}ForearmRoll1"),
                    ("Leaf 2", f"Leaf{sp}ForearmRoll2"),
                    ("Leaf 3", f"Leaf{sp}ForearmRoll3")
                ]

                slots_hl.addWidget(self._create_joint_slots_group("Main Joints", main_slots, module_id))
                slots_hl.addWidget(self._create_joint_slots_group("Twist Upper", upper_twist, module_id))
                slots_hl.addWidget(self._create_joint_slots_group("Twist Lower", lower_twist, module_id))

                # Add space switch targets box
                sw_group = QtWidgets.QGroupBox("Space Switch Options")
                sw_lay = QtWidgets.QFormLayout(sw_group)
                sw_lay.setContentsMargins(5, 5, 5, 5)
                sw_lay.setSpacing(3)

                sw_lay.addRow("PV Space Targets:", self._create_space_switch_edit_row(f"{side}_lowerarm_pv_ctrl",
                                                                                      ["pelvis_ctrl", "origin_ctrl",
                                                                                       f"{side}_clavicle_ctrl",
                                                                                       f"{side}_arm_pv_handClav_space"],
                                                                                      module_id))
                sw_lay.addRow("FK Space Targets:", self._create_space_switch_edit_row(f"{side}_upperarm_fk_ctrl",
                                                                                      [f"{side}_clavicle_ctrl",
                                                                                       "pelvis_ctrl", "origin_ctrl"],
                                                                                      module_id))
                sw_lay.addRow("IK Space Targets:", self._create_space_switch_edit_row(f"{side}_hand_ik_ctrl",
                                                                                      [f"{side}_clavicle_ctrl",
                                                                                       "spine5_Tip_ctrl", "pelvis_ctrl",
                                                                                       "origin_ctrl"], module_id))
                e_vl.addWidget(sw_group)

            elif module_id in ["Left Leg", "Right Leg"]:
                side = "l" if "Left" in module_id else "r"
                sp = "Left" if "Left" in module_id else "Right"

                main_slots = [
                    ("UpLeg", f"{sp}UpLeg"),
                    ("Leg", f"{sp}Leg"),
                    ("Foot", f"{sp}Foot"),
                    ("Toe Base", f"{sp}ToeBase")
                ]
                upper_twist = [
                    ("UpLeg Roll", f"{sp}UpLegRoll"),
                    ("Leaf 1", f"Leaf{sp}UpLegRoll1"),
                    ("Leaf 2", f"Leaf{sp}UpLegRoll2"),
                    ("Leaf 3", f"Leaf{sp}UpLegRoll3")
                ]
                lower_twist = [
                    ("Leg Roll", f"{sp}LegRoll"),
                    ("Leaf 1", f"Leaf{sp}LegRoll1"),
                    ("Leaf 2", f"Leaf{sp}LegRoll2")
                ]

                slots_hl.addWidget(self._create_joint_slots_group("Main Joints", main_slots, module_id))
                slots_hl.addWidget(self._create_joint_slots_group("Twist Upper", upper_twist, module_id))
                slots_hl.addWidget(self._create_joint_slots_group("Twist Lower", lower_twist, module_id))

                # Add space switch targets box
                sw_group = QtWidgets.QGroupBox("Space Switch Options")
                sw_lay = QtWidgets.QFormLayout(sw_group)
                sw_lay.setContentsMargins(5, 5, 5, 5)
                sw_lay.setSpacing(3)

                sw_lay.addRow("PV Space Targets:", self._create_space_switch_edit_row(f"{side}_knee_pv_ctrl",
                                                                                      ["pelvis_ctrl",
                                                                                       f"{side}_ankle_ik_ctrl",
                                                                                       "origin_ctrl",
                                                                                       f"{side}_leg_pv_footHip_space"],
                                                                                      module_id))
                sw_lay.addRow("FK Space Targets:", self._create_space_switch_edit_row(f"{side}_thigh_fk_ctrl",
                                                                                      ["pelvis_ctrl", "origin_ctrl"],
                                                                                      module_id))
                sw_lay.addRow("IK Space Targets:", self._create_space_switch_edit_row(f"{side}_ankle_ik_ctrl",
                                                                                      ["pelvis_ctrl", "origin_ctrl"],
                                                                                      module_id))
                e_vl.addWidget(sw_group)
        else:
            # Face module assignment lists
            lists_hl = QtWidgets.QHBoxLayout()
            e_vl.addLayout(lists_hl)

            if module_id == "Brows (Left)":
                lists_hl.addWidget(self._create_face_list_block("Left Brow Joints", ("LeftBrow", "joints")))
            elif module_id == "Brows (Right)":
                lists_hl.addWidget(self._create_face_list_block("Right Brow Joints", ("RightBrow", "joints")))
            elif module_id == "Eyelids (Left)":
                lists_hl.addWidget(self._create_face_list_block("Left Inner Eyelid", ("LeftEyelid", "inner", "joint")))
                lists_hl.addWidget(self._create_face_list_block("Left Outer Eyelid", ("LeftEyelid", "outer", "joint")))
                lists_hl.addWidget(self._create_face_list_block("Left Eyelids (Ordered)", ("LeftEyelid", "joints")))
            elif module_id == "Eyelids (Right)":
                lists_hl.addWidget(
                    self._create_face_list_block("Right Inner Eyelid", ("RightEyelid", "inner", "joint")))
                lists_hl.addWidget(
                    self._create_face_list_block("Right Outer Eyelid", ("RightEyelid", "outer", "joint")))
                lists_hl.addWidget(self._create_face_list_block("Right Eyelids (Ordered)", ("RightEyelid", "joints")))
            elif module_id == "Mouth & Lips":
                lists_hl.addWidget(self._create_face_list_block("Lip Joints (Ordered)", ("LipChain", "joints")))
            elif module_id == "Eyes Aim":
                lists_hl.addWidget(self._create_face_list_block("Left Eye", ("LeftEye", "joint")))
                lists_hl.addWidget(self._create_face_list_block("Right Eye", ("RightEye", "joint")))
            elif module_id == "Tongue":
                lists_hl.addWidget(self._create_face_list_block("Tongue Joints", ("TongueChain", "joints")))
            elif module_id == "Teeth":
                lists_hl.addWidget(self._create_face_list_block("Upper Teeth", ("UpperTeeth", "joint")))
                lists_hl.addWidget(self._create_face_list_block("Lower Teeth", ("LowerTeeth", "joint")))
            elif module_id == "Other Face Joints":
                lists_hl.addWidget(self._create_face_list_block("Other Face Joints", ("OtherFaceJoints", "joints")))

        vl.addWidget(edit_view)

        self._module_detail_widgets[module_id] = {
            "container": container,
            "built_view": built_view,
            "edit_view": edit_view,
            "status_lbl": status_lbl,
            "parent_btn": parent_btn,
            "jaw_ctrl_btn": jaw_ctrl_btn,
            "jaw_jnt_btn": jaw_jnt_btn,
            "mapped_joints_lbl": mapped_joints_lbl,
            "spaces_container": spaces_container,
            "parent_edit": parent_edit,
            "jaw_ctrl_edit": jaw_ctrl_edit,
            "jaw_jnt_edit": jaw_jnt_edit,
        }
        return container

    def _refresh_module_detail_widget(self, module_id):
        """Query live scene state and update the detail widget for one module."""
        module_widgets = self._module_detail_widgets.get(module_id)
        if not module_widgets:
            return

        metadata = create_rig.load_module_metadata(module_id) or {}
        was_built = metadata.get("built", False)

        main_control = self._get_first_existing_ctrl(module_id, metadata)
        module_exists = self._module_exists(module_id, was_built, main_control)

        self._set_module_view_state(module_widgets, module_exists)

        if not module_exists:
            self._refresh_module_edit_fields(module_id, module_widgets, metadata)

        self._refresh_create_remove_buttons(module_id, module_exists)
        self._refresh_module_status_label(module_widgets["status_lbl"], was_built, main_control)
        self._refresh_parent_button(module_widgets["parent_btn"], was_built, main_control)
        self._refresh_jaw_buttons(module_id, module_widgets, metadata, main_control)
        self._refresh_mapped_joints_label(module_id, module_widgets, metadata)
        self._refresh_spaces_and_connections(module_id, module_widgets, main_control)

    def _module_exists(self, module_id, was_built, main_control):
        if main_control:
            return True

        # Other Face Joints may not have one obvious main control.
        if module_id == "Other Face Joints" and was_built:
            return True

        return False

    def _set_module_view_state(self, module_widgets, module_exists):
        module_widgets["built_view"].setVisible(module_exists)
        module_widgets["edit_view"].setVisible(not module_exists)

    def _refresh_module_edit_fields(self, module_id, module_widgets, metadata):
        self._populate_fields_from_metadata(module_id, metadata)

        body_modules = {
            "Root / Origin",
            "Pelvis & Hips",
            "Spine",
            "Left Clavicle",
            "Right Clavicle",
            "Neck",
            "Head",
            "Left Arm",
            "Right Arm",
            "Left Leg",
            "Right Leg",
        }

        parent_edit = module_widgets.get("parent_edit")
        if parent_edit and not parent_edit.text().strip():
            default_parent = (
                self.body_parent_field.text().strip()
                if module_id in body_modules
                else self.module_parent_field.text().strip()
            )
            parent_edit.setText(default_parent)

        jaw_ctrl_edit = module_widgets.get("jaw_ctrl_edit")
        if jaw_ctrl_edit and not jaw_ctrl_edit.text().strip():
            jaw_ctrl_edit.setText(self.module_jaw_ctrl_field.text().strip())

        jaw_jnt_edit = module_widgets.get("jaw_jnt_edit")
        if jaw_jnt_edit and not jaw_jnt_edit.text().strip():
            jaw_jnt_edit.setText(self.module_jaw_jnt_field.text().strip())

        for slot_key, slot_widget in self._slot_edit_widgets.items():
            slot_widget.setText(self.fields.get(slot_key, ""))

    def _refresh_create_remove_buttons(self, module_id, module_exists):
        create_button = self.module_create_buttons.get(module_id)
        remove_button = self.module_remove_buttons.get(module_id)

        if create_button:
            create_button.setEnabled(not module_exists)

            if module_exists:
                create_button.setStyleSheet(
                    "background-color: #1e3a20; color: #557755; font-weight: bold; "
                    "border: 1px solid #335533;"
                )
                create_button.setToolTip("Module already exists in scene. Remove it first to rebuild.")
            else:
                create_button.setStyleSheet(
                    "background-color: #2e6930; color: white; font-weight: bold;"
                )
                create_button.setToolTip("Build this module setup.")

        if remove_button:
            remove_button.setEnabled(module_exists)

            if module_exists:
                remove_button.setStyleSheet(
                    "background-color: #7d2a2a; color: white; font-weight: bold;"
                )
                remove_button.setToolTip("Remove this module setup.")
            else:
                remove_button.setStyleSheet(
                    "background-color: #3a1e1e; color: #775555; font-weight: bold; "
                    "border: 1px solid #553333;"
                )
                remove_button.setToolTip("Module does not exist in scene — nothing to remove.")

    def _refresh_module_status_label(self, status_label, was_built, main_control):
        if main_control:
            status_label.setText("●")
            status_label.setStyleSheet("color: #55cc66; font-size: 10pt;")
        elif was_built:
            status_label.setText("⚠")
            status_label.setStyleSheet("color: #cc9933; font-size: 10pt;")
        else:
            status_label.setText("○")
            status_label.setStyleSheet("color: #555555; font-size: 10pt;")

    def _refresh_parent_button(self, parent_button, was_built, main_control):
        if not main_control:
            parent_button.setText("not in scene" if was_built else "—")
            parent_button.setEnabled(False)
            parent_button.setStyleSheet(
                "color: #666666; font-size: 8pt; font-style: italic; "
                "border: none; padding: 0 2px;"
            )
            return

        parent_node = self._get_ctrl_scene_parent(main_control)
        if not parent_node:
            parent_button.setText("—")
            parent_button.setEnabled(False)
            parent_button.setStyleSheet(
                "color: #777777; font-size: 8pt; border: none; padding: 0 2px;"
            )
            return

        exists = cmds.objExists(parent_node)
        color = "#6699cc" if exists else "#cc6666"

        parent_button.setText(parent_node)
        parent_button.setEnabled(True)
        parent_button.setStyleSheet(
            f"color: {color}; font-size: 8pt; border: none; padding: 0 2px; "
            f"text-decoration: underline; text-align: left;"
        )

        self._safe_reconnect_button(parent_button, lambda: self._select_node(parent_node))

    def _refresh_jaw_buttons(self, module_id, module_widgets, metadata, main_control):
        face_modules = {"Mouth & Lips", "Teeth", "Tongue", "Other Face Joints"}

        if not main_control or module_id not in face_modules:
            return

        self._set_scene_node_button(
            module_widgets.get("jaw_ctrl_btn"),
            metadata.get("jaw_ctrl"),
            missing_text="—",
            valid_color="#6699cc",
        )

        self._set_scene_node_button(
            module_widgets.get("jaw_jnt_btn"),
            metadata.get("jaw_jnt"),
            missing_text="—",
            valid_color="#6699cc",
        )

    def _refresh_mapped_joints_label(self, module_id, module_widgets, metadata):
        joint_names = metadata.get("joints", [])
        upper_twist_joints = []
        lower_twist_joints = []

        if "Arm" in module_id:
            upper_twist_joints = metadata.get("twist_upper", [])
            lower_twist_joints = metadata.get("twist_lower", [])
        elif "Leg" in module_id:
            upper_twist_joints = metadata.get("twist_thigh", [])
            lower_twist_joints = metadata.get("twist_knee", [])

        mapped_lines = []

        if joint_names:
            mapped_lines.append(f"Joints: {self._short_node_list(joint_names)}")

        if upper_twist_joints:
            mapped_lines.append(f"Upper Twist: {self._short_node_list(upper_twist_joints)}")

        if lower_twist_joints:
            mapped_lines.append(f"Lower Twist: {self._short_node_list(lower_twist_joints)}")

        module_widgets["mapped_joints_lbl"].setText("\r\n".join(mapped_lines) if mapped_lines else "—")

    def _refresh_spaces_and_connections(self, module_id, module_widgets, main_control):
        spaces_container = module_widgets["spaces_container"]
        spaces_layout = spaces_container.layout()

        self._clear_widget_layout(spaces_layout)

        controls_to_check = self._get_module_space_controls(module_id, main_control)

        has_added_section = False

        for control_name, control_label in controls_to_check:
            if not cmds.objExists(control_name):
                continue

            space_targets = self._get_space_targets(control_name)
            if not space_targets:
                continue

            self._add_spaces_section(
                spaces_layout,
                control_label,
                space_targets,
                add_separator=has_added_section,
            )
            has_added_section = True

        if main_control:
            driven_by_nodes = self._get_incoming_connections(main_control)
            if driven_by_nodes:
                self._add_driven_by_section(
                    spaces_layout,
                    driven_by_nodes,
                    add_separator=has_added_section,
                )

    def _get_module_space_controls(self, module_id, main_control):
        metadata = create_rig.load_module_metadata(module_id) or {}
        stored_controls = [
            ctrl for ctrl in metadata.get("controls", [])
            if ctrl and cmds.objExists(ctrl) and cmds.attributeQuery("space", node=ctrl, exists=True)
        ]
        if stored_controls:
            return [(ctrl, self._space_control_label(ctrl)) for ctrl in stored_controls]

        if "Arm" in module_id:
            side_prefix = "l" if "Left" in module_id else "r"
            return [
                (f"{side_prefix}_upperarm_fk_ctrl", "FK"),
                (f"{side_prefix}_hand_ik_ctrl", "IK"),
                (f"{side_prefix}_lowerarm_pv_ctrl", "PV"),
            ]

        if "Leg" in module_id:
            side_prefix = "l" if "Left" in module_id else "r"
            return [
                (f"{side_prefix}_thigh_fk_ctrl", "FK"),
                (f"{side_prefix}_ankle_ik_ctrl", "IK"),
                (f"{side_prefix}_knee_pv_ctrl", "PV"),
            ]

        return [(main_control, "")] if main_control else []

    def _space_control_label(self, ctrl_name):
        lower_name = ctrl_name.lower()
        if "_fk_ctrl" in lower_name:
            return "FK"
        if "_ik_ctrl" in lower_name:
            return "IK"
        if "_pv_ctrl" in lower_name:
            return "PV"
        return ctrl_name

    def _add_spaces_section(self, layout, control_label, space_targets, add_separator=False):
        if add_separator:
            separator = QtWidgets.QLabel("  ")
        else:
            separator = QtWidgets.QLabel("|")
            separator.setStyleSheet("color: #444444; font-size: 8pt;")

        layout.addWidget(separator)

        header_text = f"{control_label} Spaces →" if control_label else "Spaces →"
        header_label = QtWidgets.QLabel(header_text)
        header_label.setStyleSheet("color: #999999; font-weight: bold; font-size: 8pt;")
        layout.addWidget(header_label)

        for option_name, target_node in space_targets:
            target_button = QtWidgets.QPushButton(option_name)
            target_button.setFlat(True)

            target_exists = target_node and cmds.objExists(target_node)
            color = "#aa88cc" if target_exists else "#cc6666"

            target_button.setStyleSheet(
                f"color: {color}; font-size: 8pt; border: none; padding: 0 2px; "
                f"text-decoration: underline;"
            )
            target_button.setCursor(QtCore.Qt.PointingHandCursor)

            if target_exists:
                target_button.setToolTip(
                    f"Click to select the space switch target '{target_node}' in the Maya scene."
                )
                target_button.clicked.connect(
                    lambda checked=False, node=target_node: self._select_node(node)
                )
            else:
                target_button.setToolTip(f"Target node '{target_node}' does not exist in the scene.")
                target_button.setEnabled(False)

            layout.addWidget(target_button)

    def _add_driven_by_section(self, layout, driven_by_nodes, add_separator=False):
        if add_separator:
            separator = QtWidgets.QLabel("|")
            separator.setStyleSheet("color: #444444; font-size: 8pt;")
            layout.addWidget(separator)

        header_label = QtWidgets.QLabel("Driven by →")
        header_label.setStyleSheet("color: #999999; font-weight: bold; font-size: 8pt;")
        layout.addWidget(header_label)

        for node_name in driven_by_nodes[:3]:
            node_button = QtWidgets.QPushButton(node_name)
            node_button.setFlat(True)

            node_exists = cmds.objExists(node_name)
            color = "#cc8844" if node_exists else "#cc6666"

            node_button.setStyleSheet(
                f"color: {color}; font-size: 8pt; border: none; padding: 0 2px; "
                f"text-decoration: underline;"
            )
            node_button.setCursor(QtCore.Qt.PointingHandCursor)
            node_button.setToolTip(f"Click to select the driving node '{node_name}' in the Maya scene.")

            if node_exists:
                node_button.clicked.connect(
                    lambda checked=False, node=node_name: self._select_node(node)
                )
            else:
                node_button.setEnabled(False)

            layout.addWidget(node_button)

    def _set_scene_node_button(self, button, node_name, missing_text="—", valid_color="#6699cc"):
        if not button:
            return

        if not node_name:
            button.setText(missing_text)
            button.setEnabled(False)
            button.setStyleSheet("color: #777777; font-size: 8pt; border: none;")
            return

        node_exists = cmds.objExists(node_name)
        color = valid_color if node_exists else "#cc6666"

        button.setText(node_name)
        button.setEnabled(node_exists)
        button.setStyleSheet(
            f"color: {color}; font-size: 8pt; border: none; "
            f"text-decoration: underline; text-align: left;"
        )

        if node_exists:
            self._safe_reconnect_button(button, lambda: self._select_node(node_name))

    def _safe_reconnect_button(self, button, callback):
        try:
            button.clicked.disconnect()
        except RuntimeError:
            pass
        except TypeError:
            pass

        button.clicked.connect(lambda checked=False: callback())

    def _short_node_list(self, node_names):
        return ", ".join(node.split("|")[-1] for node in node_names if node)

    def _refresh_all_module_details(self):
        """Refresh the detail widget for every registered module."""
        for module_id in list(self._module_detail_widgets.keys()):
            try:
                self._refresh_module_detail_widget(module_id)
            except Exception as e:
                cmds.warning(f"[HIK UI] Could not refresh detail for '{module_id}': {e}")
        self._refresh_additional_systems()
        self._install_missing_tooltips()

    def _refresh_additional_systems(self):
        """Render registered and external additions below the body modules."""
        layout = self._additional_systems_layout
        if layout is None:
            return
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()

        systems = []
        try:
            for record in create_rig.get_dynamic_rig_modules():
                parent_ref = (record.get("build_spec") or {}).get("parent") or {}
                parent_name = (
                    parent_ref.get("name", "")
                    if isinstance(parent_ref, dict)
                    else str(parent_ref)
                )
                inspection = create_rig.inspect_dynamic_rig_module(record)
                systems.append({
                    "system_id": record.get("module_id"),
                    "label": record.get("module_id") or "Unnamed Module",
                    "kind": (record.get("module_type") or "Module").replace("_", " ").title(),
                    "state": "built" if record.get("built") else "recipe saved",
                    "root": "",
                    "parent": parent_name,
                    "managed": True,
                    "node_count": inspection["node_count"],
                    "constraints": inspection["constraints"],
                    "connections": inspection["connections"],
                })
            # Only Maya can discover extra arms embedded in its control hierarchy.
            if MAYA_HOST:
                systems.extend(create_rig.get_embedded_secondary_arm_systems())
            systems.extend(create_rig.get_external_rig_systems(discover_live=True))
        except Exception as exc:
            cmds.warning("[HIK UI] Could not refresh additional rig systems: {}".format(exc))

        if not systems:
            empty = QtWidgets.QLabel("No additional systems detected")
            empty.setStyleSheet("color: #777777; font-style: italic;")
            layout.addWidget(empty)
            return

        for system in systems:
            system_container = QtWidgets.QWidget()
            system_layout = QtWidgets.QVBoxLayout(system_container)
            system_layout.setContentsMargins(0, 0, 0, 0)
            system_layout.setSpacing(2)
            row = QtWidgets.QWidget()
            row_layout = QtWidgets.QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(7)

            toggle_btn = QtWidgets.QToolButton()
            toggle_btn.setText("▶")
            toggle_btn.setFixedSize(16, 16)
            toggle_btn.setToolTip("Expand or collapse the {} system details.".format(
                system.get("label", "additional")
            ))
            toggle_btn.setStyleSheet("border: none; color: #aaaaaa;")

            select_btn = QtWidgets.QPushButton("⌖")
            select_btn.setFixedSize(20, 20)
            root = system.get("root", "")
            select_btn.setEnabled(bool(root and cmds.objExists(root)))
            root_label = system.get("root_label") or root or system.get("label", "system")
            select_btn.setToolTip("Select {}".format(root_label))
            if root:
                select_btn.clicked.connect(
                    lambda checked=False, node=root: self._select_node(node)
                )

            state = system.get("state", "")
            status = QtWidgets.QLabel("●")
            status.setFixedWidth(12)
            status.setStyleSheet(
                "color: {}; font-size: 10pt;".format(
                    "#43b35b" if state in {"built", "attached"} else
                    "#d6a83c" if state in {"preserved", "recipe saved"} else
                    "#777777"
                )
            )
            name = QtWidgets.QLabel("<b>{}</b>".format(system.get("label", "System")))
            kind = QtWidgets.QLabel(system.get("kind", ""))
            kind.setMinimumWidth(80)
            kind.setStyleSheet("color: #aaaaaa;")
            parent = system.get("parent") or "World"
            details = QtWidgets.QLabel("{}".format(state))
            details.setStyleSheet("color: #888888;")
            parent_btn = QtWidgets.QPushButton("Parent: {}".format(parent))
            parent_btn.setFlat(True)
            parent_btn.setToolTip(
                "Select parent control {}".format(parent)
                if parent != "World" else "This system is parented to world."
            )
            parent_btn.setStyleSheet("border: none; color: #9ecbff; text-align: left;")
            parent_btn.setEnabled(bool(parent != "World" and cmds.objExists(parent)))
            if parent_btn.isEnabled():
                parent_btn.clicked.connect(
                    lambda checked=False, node=parent: self._select_node(node)
                )

            read_only = bool(system.get("read_only"))
            add_btn = QtWidgets.QPushButton("Add")
            add_btn.setFixedWidth(58)
            add_btn.setStyleSheet("background-color: #2e6930; color: white; font-weight: bold;")
            add_btn.setEnabled(not read_only and state in {"preserved", "recipe saved"})
            add_btn.setVisible(not read_only)
            add_btn.setToolTip(
                "This built-in system is part of the core rig; use its controls directly."
                if read_only else "Attach or build this additional system."
            )
            remove_btn = QtWidgets.QPushButton("Remove")
            remove_btn.setFixedWidth(64)
            remove_btn.setStyleSheet("background-color: #7d2a2a; color: white; font-weight: bold;")
            remove_btn.setEnabled(not read_only and state in {"attached", "built"})
            remove_btn.setVisible(not read_only)
            remove_btn.setToolTip(
                "This built-in system is part of the core rig and cannot be detached here."
                if read_only else "Detach or remove this additional system."
            )
            system_id = system.get("system_id", "")
            managed = bool(system.get("managed"))
            add_btn.clicked.connect(
                lambda checked=False, sid=system_id, is_managed=managed:
                self._set_additional_system_active(sid, is_managed, True)
            )
            remove_btn.clicked.connect(
                lambda checked=False, sid=system_id, is_managed=managed:
                self._set_additional_system_active(sid, is_managed, False)
            )

            row_layout.addWidget(toggle_btn)
            row_layout.addWidget(select_btn)
            row_layout.addWidget(status)
            row_layout.addWidget(name)
            row_layout.addStretch(1)
            row_layout.addWidget(kind)
            row_layout.addWidget(details)
            row_layout.addWidget(parent_btn)
            row_layout.addWidget(add_btn)
            row_layout.addWidget(remove_btn)
            system_layout.addWidget(row)

            detail_view = QtWidgets.QPlainTextEdit()
            detail_view.setReadOnly(True)
            detail_view.setMaximumHeight(150)
            detail_view.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
            constraints = system.get("constraints", [])
            connections = system.get("connections", [])
            lines = [
                "Root: {}".format(root_label or "Generated from saved recipe"),
                "Parent: {}".format(parent),
                "Nodes: {}".format(system.get("node_count", "managed by recipe")),
            ]
            if not system.get("inventory_only"):
                lines.append("Constraints ({}):".format(len(constraints)))
                lines.extend("  " + item for item in constraints)
                lines.append("Connections ({}):".format(len(connections)))
                lines.extend("  " + item for item in connections)
            detail_view.setPlainText("\r\n".join(lines))
            detail_view.hide()
            toggle_btn.clicked.connect(
                lambda checked=False, view=detail_view, button=toggle_btn:
                (view.setVisible(not view.isVisible()),
                 button.setText("▼" if view.isVisible() else "▶"))
            )
            system_layout.addWidget(detail_view)
            layout.addWidget(system_container)

    def _set_additional_system_active(self, system_id, managed, active):
        """Add/remove an extra system, preserving its recipe or live graph."""
        action = "Add" if active else "Remove"
        try:
            if managed:
                create_rig.set_dynamic_rig_module_active(system_id, active)
            else:
                root = str(system_id or "").split("external:", 1)[-1]
                create_rig.set_external_rig_system_active(root, active)
            self._notify_operation(
                "{} Additional System".format(action),
                "{} completed for {}.".format(action, system_id),
                "success",
            )
        except Exception as exc:
            self._notify_operation(
                "{} Additional System Failed".format(action), str(exc), "error"
            )
            cmds.warning(
                "[HIK UI] {} failed for '{}': {}".format(action, system_id, exc)
            )
        self._refresh_additional_systems()

    def _get_registered_module_ids(self):
        module_ids = []
        module_ids.extend(self._module_detail_widgets.keys())
        module_ids.extend(self.module_create_buttons.keys())
        module_ids.extend(self.module_remove_buttons.keys())
        return list(dict.fromkeys(module_ids))

    def _populate_fields_from_metadata(self, module_id, metadata):
        if not metadata:
            return

        module_widgets = self._module_detail_widgets.get(module_id)

        def set_hik_field_if_empty(field_name, joint_name):
            if field_name in self.fields and not self.fields[field_name]:
                self.fields[field_name] = joint_name

        def set_line_edit_if_empty(widget_key, value):
            if not module_widgets:
                return

            line_edit = module_widgets.get(widget_key)
            if line_edit and value and not line_edit.text().strip():
                line_edit.setText(value)

        def populate_chain_slots(slot_names, joint_names):
            for slot_name, joint_name in zip(slot_names, joint_names):
                set_hik_field_if_empty(slot_name, joint_name)

        def populate_numbered_slots(base_slot_name, joint_names):
            for index, joint_name in enumerate(joint_names):
                slot_name = base_slot_name if index == 0 else f"{base_slot_name}{index}"
                set_hik_field_if_empty(slot_name, joint_name)

        def populate_roll_slots(first_roll_slot, leaf_roll_prefix, roll_joints):
            if not roll_joints:
                return

            set_hik_field_if_empty(first_roll_slot, roll_joints[0])

            for index, joint_name in enumerate(roll_joints[1:], start=1):
                set_hik_field_if_empty(f"{leaf_roll_prefix}{index}", joint_name)

        parent_control = metadata.get("parent")
        if parent_control and cmds.objExists(parent_control):
            set_line_edit_if_empty("parent_edit", parent_control)

        if module_id in {"Mouth & Lips", "Teeth", "Tongue", "Other Face Joints"}:
            set_line_edit_if_empty("jaw_ctrl_edit", metadata.get("jaw_ctrl"))
            set_line_edit_if_empty("jaw_jnt_edit", metadata.get("jaw_jnt"))

        joint_names = metadata.get("joints", [])

        if module_id == "Root / Origin":
            populate_chain_slots(["Reference"], joint_names)

        elif module_id == "Pelvis & Hips":
            populate_chain_slots(["Hips", "HipSwing"], joint_names)

        elif module_id == "Spine":
            populate_numbered_slots("Spine", joint_names)

        elif module_id == "Neck":
            populate_numbered_slots("Neck", joint_names)

        elif module_id == "Head":
            populate_chain_slots(["Head"], joint_names)

        elif "Clavicle" in module_id:
            side_label = "Left" if "Left" in module_id else "Right"
            populate_chain_slots([f"{side_label}Shoulder"], joint_names)

        elif "Arm" in module_id:
            side_label = "Left" if "Left" in module_id else "Right"

            populate_chain_slots(
                [f"{side_label}Arm", f"{side_label}ForeArm", f"{side_label}Hand"],
                joint_names
            )

            populate_roll_slots(
                f"{side_label}ArmRoll",
                f"Leaf{side_label}ArmRoll",
                metadata.get("twist_upper", [])
            )

            populate_roll_slots(
                f"{side_label}ForeArmRoll",
                f"Leaf{side_label}ForearmRoll",
                metadata.get("twist_lower", [])
            )

        elif "Leg" in module_id:
            side_label = "Left" if "Left" in module_id else "Right"

            populate_chain_slots(
                [f"{side_label}UpLeg", f"{side_label}Leg", f"{side_label}Foot", f"{side_label}ToeBase"],
                joint_names
            )

            populate_roll_slots(
                f"{side_label}UpLegRoll",
                f"Leaf{side_label}UpLegRoll",
                metadata.get("twist_thigh", [])
            )

            populate_roll_slots(
                f"{side_label}LegRoll",
                f"Leaf{side_label}LegRoll",
                metadata.get("twist_knee", [])
            )

    def _clear_widget_layout(self, layout):
        """Remove and delete all widgets from a QLayout."""
        if layout is None:
            return
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()
                continue
            child_layout = item.layout()
            if child_layout is not None:
                self._clear_widget_layout(child_layout)

    def _select_node(self, node):
        """Select *node* in the Maya scene if it exists."""
        if node and cmds.objExists(node):
            cmds.select(node, replace=True)
