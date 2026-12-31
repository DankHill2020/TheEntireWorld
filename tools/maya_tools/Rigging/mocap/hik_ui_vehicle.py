"""Build and drive a vehicle rig from the vehicle tab."""

from maya_tools.Rigging.mocap.hik_ui_bindings import MAYA_HOST, QtWidgets, cmds

if MAYA_HOST:
    from maya_tools.Rigging import rig_template, vehicle_rig
else:
    from tech_connector.services.dcc.tc_hik_ui_host import rig_template
    vehicle_rig = None


class HIKVehicleMixin:
    def _build_vehicle_tab(self):
        vehicle_tab = QtWidgets.QWidget()
        outer_layout = QtWidgets.QVBoxLayout(vehicle_tab)

        intro = QtWidgets.QLabel(
            "Build a Maya vehicle control rig from the joint-only vehicle template. "
            "Ground meshes are raycast live in Maya. Wheel roll is accumulated from each wheel's "
            "signed travel using degrees = (distance / radius) × 180/π."
        )
        intro.setWordWrap(True)
        outer_layout.addWidget(intro)

        template_group = QtWidgets.QGroupBox("Vehicle Joint Template")
        template_layout = QtWidgets.QFormLayout(template_group)
        self.vehicle_template_path_field = QtWidgets.QLineEdit(
            rig_template.DEFAULT_VEHICLE_RIG_TEMPLATE
        )
        vehicle_template_browse = QtWidgets.QPushButton("Select")
        vehicle_template_browse.clicked.connect(self.pick_vehicle_template_path)
        template_path_row = QtWidgets.QHBoxLayout()
        template_path_row.addWidget(self.vehicle_template_path_field)
        template_path_row.addWidget(vehicle_template_browse)
        template_layout.addRow("Template:", template_path_row)
        load_template_btn = QtWidgets.QPushButton("Load Vehicle Joint Template")
        load_template_btn.clicked.connect(self.load_vehicle_joint_template)
        template_layout.addRow(load_template_btn)
        outer_layout.addWidget(template_group)

        build_group = QtWidgets.QGroupBox("Vehicle Rig")
        build_layout = QtWidgets.QVBoxLayout(build_group)
        self.vehicle_preview_geometry_checkbox = QtWidgets.QCheckBox("Create preview chassis and wheels")
        self.vehicle_preview_geometry_checkbox.setChecked(True)
        build_layout.addWidget(self.vehicle_preview_geometry_checkbox)
        build_btn = QtWidgets.QPushButton("Build Vehicle Rig")
        build_btn.setStyleSheet(
            "background-color: #1a4d1a; color: white; font-weight: bold; font-size: 12pt; height: 30px;"
        )
        build_btn.clicked.connect(self.build_vehicle_rig_from_template)
        build_layout.addWidget(build_btn)

        ground_row = QtWidgets.QHBoxLayout()
        assign_ground_btn = QtWidgets.QPushButton("Assign Selected Ground Meshes")
        assign_ground_btn.clicked.connect(self.assign_vehicle_ground)
        update_ground_btn = QtWidgets.QPushButton("Update Ground Now")
        update_ground_btn.clicked.connect(self.update_vehicle_ground)
        ground_row.addWidget(assign_ground_btn)
        ground_row.addWidget(update_ground_btn)
        build_layout.addLayout(ground_row)

        evaluation_row = QtWidgets.QHBoxLayout()
        enable_live_btn = QtWidgets.QPushButton("Enable Live Ground")
        enable_live_btn.clicked.connect(self.enable_vehicle_live_ground)
        reset_roll_btn = QtWidgets.QPushButton("Reset Wheel Roll")
        reset_roll_btn.clicked.connect(self.reset_vehicle_wheel_roll)
        bake_ground_btn = QtWidgets.QPushButton("Bake Playback Range")
        bake_ground_btn.clicked.connect(self.bake_vehicle_ground)
        evaluation_row.addWidget(enable_live_btn)
        evaluation_row.addWidget(reset_roll_btn)
        evaluation_row.addWidget(bake_ground_btn)
        build_layout.addLayout(evaluation_row)

        self.vehicle_auto_steering_checkbox = QtWidgets.QCheckBox(
            "Automatic steering from chassis yaw and path curvature"
        )
        self.vehicle_auto_steering_checkbox.setChecked(True)
        self.vehicle_auto_steering_checkbox.setToolTip(
            "Turn the front wheels from direct chassis yaw or mathematically "
            "derived path curvature. The Steering channel remains a manual offset."
        )
        self.vehicle_auto_steering_checkbox.toggled.connect(
            self.set_vehicle_auto_steering
        )
        build_layout.addWidget(self.vehicle_auto_steering_checkbox)

        self.vehicle_steering_drive_checkbox = QtWidgets.QCheckBox(
            "Steering drives forward/reverse vehicle path"
        )
        self.vehicle_steering_drive_checkbox.setChecked(True)
        self.vehicle_steering_drive_checkbox.setToolTip(
            "Use a no-slip bicycle model: moving the global control forward or "
            "backward follows the front-wheel steering angle and wheelbase."
        )
        self.vehicle_steering_drive_checkbox.toggled.connect(
            self.set_vehicle_steering_drive
        )
        build_layout.addWidget(self.vehicle_steering_drive_checkbox)

        self.vehicle_chassis_ground_checkbox = QtWidgets.QCheckBox(
            "Chassis follows suspension contact plane"
        )
        self.vehicle_chassis_ground_checkbox.setChecked(True)
        self.vehicle_chassis_ground_checkbox.setToolTip(
            "Fit a separate chassis driver to the four wheel contacts while "
            "leaving the animator chassis control free for offsets."
        )
        self.vehicle_chassis_ground_checkbox.toggled.connect(
            self.set_vehicle_chassis_ground_follow
        )
        build_layout.addWidget(self.vehicle_chassis_ground_checkbox)

        chassis_follow_row = QtWidgets.QHBoxLayout()
        for label, attribute, default in (
            ("Height", "chassisHeightFollow", 1.0),
            ("Pitch", "chassisPitchFollow", 0.65),
            ("Roll", "chassisRollFollow", 0.65),
        ):
            chassis_follow_row.addWidget(QtWidgets.QLabel(label))
            spin = QtWidgets.QDoubleSpinBox()
            spin.setRange(0.0, 1.0)
            spin.setSingleStep(0.05)
            spin.setDecimals(2)
            spin.setValue(default)
            spin.valueChanged.connect(
                lambda value, name=attribute: self.set_vehicle_chassis_follow_value(
                    name, value
                )
            )
            chassis_follow_row.addWidget(spin)
        build_layout.addLayout(chassis_follow_row)

        save_btn = QtWidgets.QPushButton("Save Vehicle Rig As...")
        save_btn.clicked.connect(self.save_vehicle_rig_file)
        build_layout.addWidget(save_btn)
        outer_layout.addWidget(build_group)
        outer_layout.addStretch()

        if self.host_mode != "maya" or vehicle_rig is None:
            vehicle_tab.setEnabled(False)
            intro.setText("Vehicle rig construction and Maya mesh raycasts require a live Maya session.")
        self.tabs.addTab(vehicle_tab, "Vehicle")

    def pick_vehicle_template_path(self):
        path, _selected_filter = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select Vehicle Joint Template",
            self.vehicle_template_path_field.text().strip() or rig_template.DEFAULT_VEHICLE_RIG_TEMPLATE,
            "Maya ASCII/Binary (*.ma *.mb);;All Files (*.*)",
        )
        if path:
            self.vehicle_template_path_field.setText(path.replace("\\", "/"))

    def load_vehicle_joint_template(self):
        try:
            result = rig_template.load_vehicle_rig_template(
                self.vehicle_template_path_field.text().strip() or rig_template.DEFAULT_VEHICLE_RIG_TEMPLATE
            )
            self._notify_operation(
                "Vehicle Template Loaded",
                "Loaded {} joints with {} wheel mounts.".format(
                    sum(len(nodes) for nodes in result["roles"].values()),
                    len(result["wheel_mounts"]),
                ),
                "success",
            )
        except Exception as exc:
            self._notify_operation("Vehicle Template Failed", str(exc), "error")

    def build_vehicle_rig_from_template(self):
        if self._manual_adjustment_in_progress():
            return
        try:
            self._reload_rig_stack()
            roots = vehicle_rig.find_template_roots()
            if not roots:
                loaded = rig_template.load_vehicle_rig_template(
                    self.vehicle_template_path_field.text().strip() or rig_template.DEFAULT_VEHICLE_RIG_TEMPLATE
                )
                roots = loaded["root_joints"]
            result = vehicle_rig.build_vehicle_rig(
                roots[0] if len(roots) == 1 else None,
                create_preview_geometry=self.vehicle_preview_geometry_checkbox.isChecked(),
            )
            self._notify_operation(
                "Vehicle Rig Built",
                "Created {} with {} wheel controls.".format(result["rig_root"], len(result["wheels"])),
                "success",
            )
        except Exception as exc:
            self._notify_operation("Vehicle Rig Failed", str(exc), "error")

    def assign_vehicle_ground(self):
        try:
            result = vehicle_rig.attach_selected_ground()
            self._notify_operation(
                "Vehicle Ground Assigned",
                "Assigned {} polygon ground mesh(es).".format(len(result["ground_meshes"])),
                "success",
            )
        except Exception as exc:
            self._notify_operation("Ground Assignment Failed", str(exc), "error")

    def update_vehicle_ground(self):
        try:
            result = vehicle_rig.update_ground()
            self._notify_operation(
                "Vehicle Ground Updated",
                "Updated {} wheels; {} grounded.".format(result["updated"], result["grounded"]),
                "success",
            )
        except Exception as exc:
            self._notify_operation("Ground Update Failed", str(exc), "error")

    def enable_vehicle_live_ground(self):
        try:
            callbacks = vehicle_rig.install_ground_callback()
            self._notify_operation(
                "Live Ground Enabled",
                "Installed {} real-time Maya evaluation callbacks (drag + playback).".format(
                    len(callbacks)
                ),
                "success",
            )
        except Exception as exc:
            self._notify_operation("Live Ground Failed", str(exc), "error")

    def reset_vehicle_wheel_roll(self):
        try:
            result = vehicle_rig.reset_wheel_roll()
            self._notify_operation(
                "Wheel Roll Reset", "Reset {} wheel accumulators.".format(result["reset"]), "success"
            )
        except Exception as exc:
            self._notify_operation("Wheel Roll Reset Failed", str(exc), "error")

    def set_vehicle_auto_steering(self, enabled):
        try:
            rig_root = vehicle_rig._find_rig_root()
            chassis_control = str(cmds.getAttr(rig_root + ".tcChassisControl") or "")
            vehicle_rig._ensure_auto_steer_attributes(rig_root, chassis_control)
            cmds.setAttr(chassis_control + ".autoSteering", bool(enabled))
            vehicle_rig.install_ground_callback(rig_root)
            vehicle_rig.update_ground(rig_root)
            self._notify_operation(
                "Automatic Steering",
                "Automatic chassis/path steering {}.".format(
                    "enabled" if enabled else "disabled"
                ),
                "success",
            )
        except Exception as exc:
            self._notify_operation("Automatic Steering Failed", str(exc), "error")

    def set_vehicle_steering_drive(self, enabled):
        try:
            rig_root = vehicle_rig._find_rig_root()
            chassis_control = str(cmds.getAttr(rig_root + ".tcChassisControl") or "")
            vehicle_rig._ensure_auto_steer_attributes(rig_root, chassis_control)
            cmds.setAttr(chassis_control + ".steeringDrivesMotion", bool(enabled))
            cmds.setAttr(rig_root + ".tcDriveInitialized", False)
            vehicle_rig.install_ground_callback(rig_root)
            vehicle_rig.update_ground(rig_root)
            self._notify_operation(
                "Steering Drive",
                "Steering-driven vehicle motion {}.".format(
                    "enabled" if enabled else "disabled"
                ),
                "success",
            )
        except Exception as exc:
            self._notify_operation("Steering Drive Failed", str(exc), "error")

    def set_vehicle_chassis_ground_follow(self, enabled):
        try:
            rig_root = vehicle_rig._find_rig_root()
            chassis_control = str(cmds.getAttr(rig_root + ".tcChassisControl") or "")
            vehicle_rig._ensure_auto_steer_attributes(rig_root, chassis_control)
            cmds.setAttr(chassis_control + ".chassisGroundFollow", bool(enabled))
            vehicle_rig.update_ground(rig_root)
        except Exception as exc:
            self._notify_operation("Chassis Ground Follow Failed", str(exc), "error")

    def set_vehicle_chassis_follow_value(self, attribute, value):
        try:
            rig_root = vehicle_rig._find_rig_root()
            chassis_control = str(cmds.getAttr(rig_root + ".tcChassisControl") or "")
            vehicle_rig._ensure_auto_steer_attributes(rig_root, chassis_control)
            cmds.setAttr(chassis_control + "." + str(attribute), float(value))
            vehicle_rig.update_ground(rig_root)
        except Exception as exc:
            self._notify_operation("Chassis Suspension Tuning Failed", str(exc), "error")

    def bake_vehicle_ground(self):
        try:
            result = vehicle_rig.bake_ground()
            self._notify_operation(
                "Vehicle Ground Baked",
                "Baked {} samples across frames {} to {}.".format(
                    result["samples"], result["range"][0], result["range"][1]
                ),
                "success",
            )
        except Exception as exc:
            self._notify_operation("Vehicle Bake Failed", str(exc), "error")

    def save_vehicle_rig_file(self):
        path, _selected_filter = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Save Vehicle Rig",
            vehicle_rig.DEFAULT_RIG_PATH,
            "Maya ASCII (*.ma);;Maya Binary (*.mb)",
        )
        if not path:
            return
        try:
            saved = vehicle_rig.save_vehicle_rig(path)
            self._notify_operation("Vehicle Rig Saved", saved, "success")
        except Exception as exc:
            self._notify_operation("Vehicle Save Failed", str(exc), "error")

    def _vehicle_live_tick(self):
        if vehicle_rig is None:
            return
        try:
            vehicle_rig.update_registered_live_rigs(refresh_viewport=True)
        except Exception:
            # Scene changes can invalidate a DAG path between timer ticks. The
            # callbacks are reinstalled when a rig is built or Live is enabled.
            pass
