"""Select scene meshes and send a skeletal mesh to Unreal."""

import os

from maya_tools.Rigging.mocap.hik_ui_bindings import MAYA_HOST, QtCore, QtWidgets, cmds
from unreal_tools import unreal_subprocess as usp

if MAYA_HOST:
    from maya_tools.Rigging import unreal_skeletal_export
    from maya_tools.Utilities import dag
else:
    from tech_connector.services.dcc.tc_hik_ui_host import dag
    unreal_skeletal_export = None


class HIKMeshExportMixin:
    def _build_mesh_tab(self):
        """Build the persistent Maya-to-Unreal mesh definition surface."""
        self._mesh_export_asset_data = {}
        scroll_area = QtWidgets.QScrollArea()
        scroll_area.setWidgetResizable(True)
        container = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(container)
        layout.setContentsMargins(10, 10, 10, 10)

        intro = QtWidgets.QLabel(
            "Define exactly which Maya skinned meshes belong to this export, then choose whether Unreal "
            "creates a new Skeletal Mesh or overwrites an existing one. Export removes the generated rig "
            "and restores the checked meshes to bind pose."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        maya_group = QtWidgets.QGroupBox("Maya Mesh Export Set")
        maya_layout = QtWidgets.QVBoxLayout(maya_group)
        self.mesh_export_mesh_list = QtWidgets.QListWidget()
        self.mesh_export_mesh_list.setMinimumHeight(150)
        maya_layout.addWidget(self.mesh_export_mesh_list)
        maya_buttons = QtWidgets.QHBoxLayout()
        refresh_scene = QtWidgets.QPushButton("Refresh Scene Meshes")
        use_selected = QtWidgets.QPushButton("Use Selected Meshes")
        select_all = QtWidgets.QPushButton("Select All")
        clear_all = QtWidgets.QPushButton("Clear")
        refresh_scene.clicked.connect(self.refresh_mesh_export_scene_meshes)
        use_selected.clicked.connect(self.use_selected_meshes_for_export)
        select_all.clicked.connect(lambda: self._set_all_mesh_export_items(True))
        clear_all.clicked.connect(lambda: self._set_all_mesh_export_items(False))
        for button in (refresh_scene, use_selected, select_all, clear_all):
            maya_buttons.addWidget(button)
        maya_buttons.addStretch()
        maya_layout.addLayout(maya_buttons)
        layout.addWidget(maya_group)

        unreal_group = QtWidgets.QGroupBox("Unreal Skeletal Mesh Definition")
        form = QtWidgets.QFormLayout(unreal_group)
        self.mesh_export_rig_name = QtWidgets.QLineEdit(self.char_name.text().strip() or "Character")
        self.mesh_export_rig_name.setToolTip("Used for SKM_, SK_, and PHYS_ names when creating new assets.")
        form.addRow("Rig / Asset Name:", self.mesh_export_rig_name)

        output_row = QtWidgets.QHBoxLayout()
        default_folder = os.path.dirname(self.export_path.text().strip()) or os.path.dirname(self._default_mesh_export_path())
        self.mesh_export_output_directory = QtWidgets.QLineEdit(default_folder.replace("\\", "/"))
        output_browse = QtWidgets.QPushButton("Browse")
        output_browse.clicked.connect(self.browse_mesh_export_directory)
        output_row.addWidget(self.mesh_export_output_directory)
        output_row.addWidget(output_browse)
        form.addRow("FBX Folder:", output_row)

        self.mesh_export_destination = QtWidgets.QLineEdit("/Game/Characters")
        self.mesh_export_destination.setToolTip(
            "Parent folder. A child folder named from Rig / Asset Name is created automatically."
        )
        form.addRow("New Asset Parent Folder:", self.mesh_export_destination)

        target_row = QtWidgets.QHBoxLayout()
        self.mesh_export_target = QtWidgets.QComboBox()
        self.mesh_export_target.addItem("Create New Skeletal Mesh", "")
        refresh_unreal = QtWidgets.QPushButton("Refresh Unreal Assets")
        refresh_unreal.clicked.connect(self.refresh_mesh_export_unreal_assets)
        target_row.addWidget(self.mesh_export_target, 1)
        target_row.addWidget(refresh_unreal)
        form.addRow("Skeletal Mesh:", target_row)

        skeleton_policy = QtWidgets.QWidget()
        skeleton_policy_layout = QtWidgets.QHBoxLayout(skeleton_policy)
        skeleton_policy_layout.setContentsMargins(0, 0, 0, 0)
        self.mesh_export_new_skeleton = QtWidgets.QRadioButton("Create New Skeleton")
        self.mesh_export_existing_skeleton = QtWidgets.QRadioButton("Use Existing Skeleton")
        self.mesh_export_new_skeleton.setChecked(True)
        skeleton_policy_layout.addWidget(self.mesh_export_new_skeleton)
        skeleton_policy_layout.addWidget(self.mesh_export_existing_skeleton)
        skeleton_policy_layout.addStretch()
        form.addRow("Skeleton Policy:", skeleton_policy)

        self.mesh_export_skeleton = QtWidgets.QComboBox()
        self.mesh_export_skeleton.setEnabled(False)
        form.addRow("Existing Skeleton:", self.mesh_export_skeleton)

        self.mesh_export_create_physics = QtWidgets.QCheckBox("Create new or retain existing Physics Asset")
        self.mesh_export_create_physics.setChecked(True)
        form.addRow("Physics:", self.mesh_export_create_physics)
        layout.addWidget(unreal_group)

        self.mesh_export_preview = QtWidgets.QLabel()
        self.mesh_export_preview.setWordWrap(True)
        self.mesh_export_preview.setStyleSheet(
            "background-color: #292929; border: 1px solid #555; padding: 8px;"
        )
        layout.addWidget(self.mesh_export_preview)

        send_unreal = QtWidgets.QPushButton("Remove Rig, Export Defined Meshes && Import to Unreal")
        send_unreal.setStyleSheet(
            "background-color: #46356f; color: white; font-weight: bold; font-size: 11pt; height: 34px;"
        )
        send_unreal.clicked.connect(self.send_skeletal_mesh_to_unreal)
        if self.host_mode != "maya":
            send_unreal.setEnabled(False)
            send_unreal.setToolTip("Skeletal FBX preparation currently requires Maya.")
        layout.addWidget(send_unreal)
        layout.addStretch()

        self.mesh_export_target.currentIndexChanged.connect(self._mesh_export_target_changed)
        self.mesh_export_new_skeleton.toggled.connect(self._update_mesh_export_preview)
        self.mesh_export_existing_skeleton.toggled.connect(self._mesh_export_skeleton_policy_changed)
        self.mesh_export_skeleton.currentIndexChanged.connect(self._update_mesh_export_preview)
        self.mesh_export_rig_name.textChanged.connect(self._update_mesh_export_preview)
        self.mesh_export_destination.textChanged.connect(self._update_mesh_export_preview)
        self.mesh_export_create_physics.toggled.connect(self._update_mesh_export_preview)
        self.mesh_export_mesh_list.itemChanged.connect(self._update_mesh_export_preview)
        self.char_name.textChanged.connect(self._sync_mesh_export_rig_name)

        scroll_area.setWidget(container)
        self.tabs.addTab(scroll_area, "Mesh")
        self._update_mesh_export_preview()

    def _sync_mesh_export_rig_name(self, value):
        if not self.mesh_export_rig_name.hasFocus():
            self.mesh_export_rig_name.setText(str(value or ""))

    def browse_mesh_export_directory(self):
        directory = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Select FBX Export Folder", self.mesh_export_output_directory.text()
        )
        if directory:
            self.mesh_export_output_directory.setText(directory.replace("\\", "/"))

    def _set_all_mesh_export_items(self, checked):
        state = QtCore.Qt.Checked if checked else QtCore.Qt.Unchecked
        for index in range(self.mesh_export_mesh_list.count()):
            self.mesh_export_mesh_list.item(index).setCheckState(state)

    def _checked_mesh_export_items(self):
        return [
            str(self.mesh_export_mesh_list.item(index).data(QtCore.Qt.UserRole) or "")
            for index in range(self.mesh_export_mesh_list.count())
            if self.mesh_export_mesh_list.item(index).checkState() == QtCore.Qt.Checked
        ]

    def refresh_mesh_export_scene_meshes(self, *_args):
        if self.host_mode != "maya" or unreal_skeletal_export is None:
            return
        previous = set(self._checked_mesh_export_items())
        selected = set(cmds.ls(selection=True, long=True) or [])
        meshes = unreal_skeletal_export.list_skinned_meshes()
        selected_meshes = set()
        for mesh in meshes:
            shapes = cmds.listRelatives(mesh, shapes=True, noIntermediate=True, fullPath=True) or []
            if mesh in selected or any(shape in selected for shape in shapes):
                selected_meshes.add(mesh)
        checked = previous or selected_meshes or set(meshes)
        self.mesh_export_mesh_list.clear()
        for mesh in meshes:
            item = QtWidgets.QListWidgetItem(mesh)
            item.setData(QtCore.Qt.UserRole, mesh)
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Checked if mesh in checked else QtCore.Qt.Unchecked)
            self.mesh_export_mesh_list.addItem(item)
        self._update_mesh_export_preview()

    def use_selected_meshes_for_export(self):
        selected = set(cmds.ls(selection=True, long=True) or []) if self.host_mode == "maya" else set()
        matched = 0
        for index in range(self.mesh_export_mesh_list.count()):
            item = self.mesh_export_mesh_list.item(index)
            mesh = str(item.data(QtCore.Qt.UserRole) or "")
            shapes = cmds.listRelatives(mesh, shapes=True, noIntermediate=True, fullPath=True) or []
            checked = mesh in selected or any(shape in selected for shape in shapes)
            item.setCheckState(QtCore.Qt.Checked if checked else QtCore.Qt.Unchecked)
            matched += int(checked)
        if not matched:
            self._notify_operation("No Export Meshes Selected", "Select one or more skinned meshes in Maya.", "warning")

    def refresh_mesh_export_unreal_assets(self):
        try:
            assets = usp.run_list_skeletal_import_targets("/Game")
        except Exception as exc:
            self._notify_operation(
                "Unreal Asset Discovery Failed",
                "Connect the Unreal Tech Connector bridge, then retry.\r\n\r\n{}".format(exc),
                "error",
            )
            return
        previous_mesh = str(self.mesh_export_target.currentData() or "")
        previous_skeleton = str(self.mesh_export_skeleton.currentData() or "")
        self._mesh_export_asset_data = dict(assets or {})
        self.mesh_export_target.clear()
        self.mesh_export_target.addItem("Create New Skeletal Mesh", "")
        for row in self._mesh_export_asset_data.get("skeletal_meshes") or []:
            path = str(row.get("path") or "")
            self.mesh_export_target.addItem("Overwrite Existing: " + (path or str(row.get("name") or "")), path)
        self.mesh_export_skeleton.clear()
        for row in self._mesh_export_asset_data.get("skeletons") or []:
            path = str(row.get("path") or "")
            self.mesh_export_skeleton.addItem(path or str(row.get("name") or ""), path)
        mesh_index = self.mesh_export_target.findData(previous_mesh)
        self.mesh_export_target.setCurrentIndex(mesh_index if mesh_index >= 0 else 0)
        skeleton_index = self.mesh_export_skeleton.findData(previous_skeleton)
        if skeleton_index >= 0:
            self.mesh_export_skeleton.setCurrentIndex(skeleton_index)
        self._mesh_export_target_changed()
        self._notify_operation(
            "Unreal Assets Refreshed",
            "Found {} Skeletal Meshes and {} Skeletons.".format(
                len(self._mesh_export_asset_data.get("skeletal_meshes") or []),
                len(self._mesh_export_asset_data.get("skeletons") or []),
            ),
            "success",
        )

    def _mesh_export_target_changed(self, *_args):
        path = str(self.mesh_export_target.currentData() or "")
        overwriting = bool(path)
        self.mesh_export_destination.setEnabled(not overwriting)
        self.mesh_export_new_skeleton.setEnabled(not overwriting)
        if overwriting:
            self.mesh_export_existing_skeleton.setChecked(True)
            rows = getattr(self, "_mesh_export_asset_data", {}).get("skeletal_meshes") or []
            row = next((item for item in rows if str(item.get("path") or "") == path), {})
            skeleton_path = str(row.get("skeleton") or "")
            index = self.mesh_export_skeleton.findData(skeleton_path)
            if index >= 0:
                self.mesh_export_skeleton.setCurrentIndex(index)
            self.mesh_export_skeleton.setEnabled(False)
        else:
            self.mesh_export_skeleton.setEnabled(self.mesh_export_existing_skeleton.isChecked())
        self._update_mesh_export_preview()

    def _mesh_export_skeleton_policy_changed(self, *_args):
        overwriting = bool(self.mesh_export_target.currentData())
        self.mesh_export_skeleton.setEnabled(self.mesh_export_existing_skeleton.isChecked() and not overwriting)
        self._update_mesh_export_preview()

    def _update_mesh_export_preview(self, *_args):
        try:
            clean = unreal_skeletal_export.sanitize_rig_name(self.mesh_export_rig_name.text())
            destination = self.mesh_export_destination.text().strip().rstrip("/") or "/Game/Characters"
            character_folder = self._mesh_export_character_folder(destination, clean)
            existing_mesh = str(self.mesh_export_target.currentData() or "")
            mesh = existing_mesh or "{}/SKM_{}".format(character_folder, clean)
            skeleton = (
                str(self.mesh_export_skeleton.currentData() or "<Select Existing Skeleton>")
                if self.mesh_export_existing_skeleton.isChecked()
                else "{}/SK_{}".format(character_folder, clean)
            )
            action = "OVERWRITE EXISTING" if existing_mesh else "CREATE NEW"
            count = len(self._checked_mesh_export_items())
            physics = (
                "Retain existing assignment"
                if existing_mesh and self.mesh_export_create_physics.isChecked()
                else "{}/PHYS_{}".format(character_folder, clean)
                if self.mesh_export_create_physics.isChecked()
                else "Do not create"
            )
            self.mesh_export_preview.setText(
                "{} | {} Maya mesh(es)\r\nSkeletal Mesh: {}\r\nSkeleton: {}\r\nPhysics: {}".format(
                    action,
                    count,
                    mesh,
                    skeleton,
                    physics,
                )
            )
        except (AttributeError, ValueError):
            self.mesh_export_preview.setText("Enter a valid Rig / Asset Name.")

    @staticmethod
    def _mesh_export_character_folder(parent, clean_name):
        parent = "/" + str(parent or "/Game/Characters").strip("/")
        return parent if parent.rsplit("/", 1)[-1].lower() == clean_name.lower() else parent + "/" + clean_name

    def _mesh_export_settings(self):
        clean = unreal_skeletal_export.sanitize_rig_name(self.mesh_export_rig_name.text())
        meshes = self._checked_mesh_export_items()
        if not meshes:
            raise ValueError("Choose at least one Maya skinned mesh to export.")
        output_directory = self.mesh_export_output_directory.text().strip()
        if not output_directory:
            raise ValueError("Choose an FBX output folder.")
        existing_mesh = str(self.mesh_export_target.currentData() or "")
        existing_skeleton = str(self.mesh_export_skeleton.currentData() or "")
        skeleton_mode = "use_existing" if self.mesh_export_existing_skeleton.isChecked() else "create_new"
        if skeleton_mode == "use_existing" and not existing_skeleton:
            raise ValueError("Refresh Unreal assets and choose an existing Skeleton.")
        return {
            "rig_name": clean,
            "output_directory": output_directory,
            "destination_path": self.mesh_export_destination.text().strip(),
            "existing_skeletal_mesh_path": existing_mesh,
            "skeleton_mode": skeleton_mode,
            "existing_skeleton_path": existing_skeleton,
            "create_physics_asset": self.mesh_export_create_physics.isChecked(),
            "meshes": meshes,
        }

    def _sync_export_joint_maps(self):
        for slot in self.default_map:
            self.default_map[slot]["joint"] = self.fields.get(slot, "")
        for key_path, list_widget in self.face_lists.items():
            items = [list_widget.item(i).text().split(" ")[0] for i in range(list_widget.count())]
            data = self.default_face_map
            for key in key_path[:-1]:
                data = data[key]
            final_key = key_path[-1]
            data[final_key] = items if isinstance(data[final_key], list) else (items[0] if items else "")
        return self.default_map, self.default_face_map

    def send_skeletal_mesh_to_unreal(self):
        """Run the Maya-to-Unreal workflow from the persistent Mesh tab definition."""
        if self._manual_adjustment_in_progress():
            return
        if self.host_mode != "maya" or unreal_skeletal_export is None:
            self._notify_operation("Unreal Export Unavailable", "This workflow requires Maya.", "warning")
            return
        try:
            settings = self._mesh_export_settings()
        except ValueError as exc:
            self._notify_operation("Incomplete Mesh Export Definition", str(exc), "warning")
            return
        clean_name = settings["rig_name"]
        existing_mesh_path = settings["existing_skeletal_mesh_path"]
        export_mesh_name = (
            existing_mesh_path.rstrip("/").rsplit("/", 1)[-1]
            if existing_mesh_path else "SKM_" + clean_name
        )

        body_map, face_map = self._sync_export_joint_maps()
        dag.disable_evaluation()
        cmds.undoInfo(openChunk=True, chunkName="Remove Rig and Send to Unreal")
        try:
            export_result = unreal_skeletal_export.remove_rig_restore_bind_pose_and_export(
                body_map,
                face_map,
                clean_name,
                settings["output_directory"],
                meshes=settings["meshes"],
                skeletal_mesh_name=export_mesh_name,
            )
            import_result = usp.run_import_skeletal_mesh_fbx(
                export_result["fbx_path"],
                clean_name,
                settings["destination_path"],
                settings["existing_skeletal_mesh_path"],
                settings["skeleton_mode"],
                settings["existing_skeleton_path"],
                settings["create_physics_asset"],
            )
            warnings = list(import_result.get("warnings") or []) if isinstance(import_result, dict) else []
            message = (
                "FBX: {0}\r\nSkeletal Mesh: {1}\r\nSkeleton: {2}\r\nPhysics Asset: {3}".format(
                    export_result["fbx_path"],
                    import_result.get("skeletal_mesh_path", ""),
                    import_result.get("skeleton_path", ""),
                    import_result.get("physics_asset_path", "") or "Not created",
                )
            )
            if warnings:
                message += "\r\n\r\nWarnings:\r\n" + "\r\n".join(warnings)
            self._notify_operation("Skeletal Mesh Sent to Unreal", message, "warning" if warnings else "success")
        except Exception as exc:
            self._notify_operation(
                "Skeletal Mesh Export Failed",
                "The Maya scene may already have its control rig removed. Undo in Maya if needed.\r\n\r\n{}".format(exc),
                "error",
            )
            cmds.warning("Skeletal Mesh export/import failed: {}".format(exc))
        finally:
            cmds.undoInfo(closeChunk=True)
            dag.enable_evaluation()
            self._load_module_metadata_from_scene()
            self._refresh_all_module_details()
