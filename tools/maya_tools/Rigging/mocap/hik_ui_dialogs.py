"""Parent selection, control rig creation and skeletal mesh export dialogs."""

import copy

from maya_tools.Rigging.mocap.hik_ui_bindings import QtCore, QtWidgets
from unreal_tools import unreal_project_data as upd
from unreal_tools import unreal_subprocess as usp
from utilities.rig_naming import sanitize_rig_name


class ParentSelectionDialog(QtWidgets.QDialog):
    def __init__(self, msg, parent=None):
        super(ParentSelectionDialog, self).__init__(parent)
        self.setWindowTitle("Select Parent Control")
        self.setModal(True)
        self.resize(400, 150)

        layout = QtWidgets.QVBoxLayout(self)

        lbl = QtWidgets.QLabel(msg)
        lbl.setWordWrap(True)
        layout.addWidget(lbl)

        layout.addSpacing(10)

        self.checkbox = QtWidgets.QCheckBox(
            "Use this parent control for all remaining systems with missing parent control")
        self.checkbox.setChecked(False)
        layout.addWidget(self.checkbox)

        layout.addSpacing(15)

        btn_hl = QtWidgets.QHBoxLayout()
        self.ok_btn = QtWidgets.QPushButton("Assign & Build")
        self.ok_btn.clicked.connect(self.accept)
        self.cancel_btn = QtWidgets.QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.reject)
        btn_hl.addWidget(self.ok_btn)
        btn_hl.addWidget(self.cancel_btn)
        layout.addLayout(btn_hl)


class ControlRigPopup(QtWidgets.QDialog):
    def __init__(self, skeletal_meshes, joint_map, uproject, parent=None, quadruped_mapping=None):
        super(ControlRigPopup, self).__init__(parent)
        self.quadruped_mapping = copy.deepcopy(quadruped_mapping or {})
        self.setWindowTitle(
            "Create Quadruped IK Rig" if self.quadruped_mapping else "Create Control Rig"
        )
        self.skeletal_meshes = skeletal_meshes
        self.joint_map = joint_map
        self.uproject = uproject
        self.log_path = upd.get_latest_unreal_log(uproject)
        self.cmd_path = upd.get_unreal_cmd_exe(uproject)
        layout = QtWidgets.QVBoxLayout(self)

        layout.addWidget(QtWidgets.QLabel("Skeletal Meshes:"))
        self.mesh_filter_input = QtWidgets.QLineEdit()
        self.mesh_filter_input.setPlaceholderText("Filter Skeletal Meshes...")
        self.mesh_filter_input.setToolTip("Type here to filter the list of skeletal meshes shown below.")
        layout.addWidget(self.mesh_filter_input)

        self.mesh_input = QtWidgets.QComboBox()
        self.mesh_input.addItems(self.skeletal_meshes)
        self.mesh_input.setToolTip("Select the Skeletal Mesh to generate the Control Rig from.")
        layout.addWidget(self.mesh_input)

        self.mesh_filter_input.textChanged.connect(self.filter_meshes)

        # Control Rig Name
        layout.addWidget(QtWidgets.QLabel(
            "IK Rig Name:" if self.quadruped_mapping else "Control Rig Name:"
        ))
        self.cr_name_input = QtWidgets.QLineEdit()
        self.cr_name_input.setPlaceholderText("Enter Control Rig Name")
        self.cr_name_input.setToolTip("Specify the asset name for the new Control Rig (e.g. CR_MyCharacter).")
        layout.addWidget(self.cr_name_input)

        # Create Button
        self.create_button = QtWidgets.QPushButton(
            "Create Quadruped IK Rig" if self.quadruped_mapping else "Create Control Rig"
        )
        self.create_button.setToolTip(
            "Create an Unreal IK Rig with spine, neck, tail, four leg, and toe chains."
            if self.quadruped_mapping else
            "Initiate the Control Rig generation process in Unreal."
        )
        self.create_button.clicked.connect(self.create_control_rig)
        layout.addWidget(self.create_button)
        self.status_label = QtWidgets.QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.hide()
        layout.addWidget(self.status_label)

    def filter_meshes(self, text):
        self.mesh_input.clear()
        filtered = [s for s in self.skeletal_meshes if text.lower() in s.lower()]
        self.mesh_input.addItems(filtered)

    def create_control_rig(self):
        selected_mesh = self.mesh_input.currentText()
        rig_name = self.cr_name_input.text().strip()
        try:
            usp.run_create_modular_control_rig(
                selected_mesh, rig_name, self.joint_map, self.uproject,
                self.log_path, self.cmd_path,
                quadruped_mapping=self.quadruped_mapping or None,
            )
        except Exception as exc:
            self.status_label.setText("Control Rig creation failed: {}".format(exc))
            self.status_label.setStyleSheet("color: #ff9a9a; font-weight: bold;")
            self.status_label.show()


class UnrealSkeletalExportDialog(QtWidgets.QDialog):
    """Collect explicit Unreal update/create choices before destructive export."""

    CREATE_NEW_MESH = "Create New Skeletal Mesh"

    def __init__(self, rig_name, output_directory, asset_data, maya_meshes=None, selected_meshes=None, parent=None):
        super(UnrealSkeletalExportDialog, self).__init__(parent)
        self.setWindowTitle("Remove Rig and Send Skeletal Mesh to Unreal")
        self.resize(720, 430)
        self.asset_data = dict(asset_data or {})
        self.mesh_rows = list(self.asset_data.get("skeletal_meshes") or [])
        self.skeleton_rows = list(self.asset_data.get("skeletons") or [])
        self.maya_meshes = list(maya_meshes or [])
        selected_meshes = set(selected_meshes or [])

        layout = QtWidgets.QVBoxLayout(self)
        warning = QtWidgets.QLabel(
            "This removes the generated control rig, restores the checked skinned meshes to bind pose, "
            "exports FBX, and imports it into the connected Unreal Editor."
        )
        warning.setWordWrap(True)
        warning.setStyleSheet("color: #f1d37b; font-weight: bold;")
        layout.addWidget(warning)

        form = QtWidgets.QFormLayout()
        self.rig_name = QtWidgets.QLineEdit(str(rig_name or "Character"))
        form.addRow("Rig Name:", self.rig_name)

        output_row = QtWidgets.QHBoxLayout()
        self.output_directory = QtWidgets.QLineEdit(str(output_directory or ""))
        browse = QtWidgets.QPushButton("Browse")
        browse.clicked.connect(self._browse_output)
        output_row.addWidget(self.output_directory)
        output_row.addWidget(browse)
        form.addRow("FBX Folder:", output_row)

        self.destination = QtWidgets.QLineEdit("/Game/Characters")
        self.destination.setToolTip("Used only when creating a new Skeletal Mesh.")
        form.addRow("Unreal Folder:", self.destination)

        self.mesh_combo = QtWidgets.QComboBox()
        self.mesh_combo.addItem(self.CREATE_NEW_MESH, "")
        for row in self.mesh_rows:
            path = str(row.get("path") or "")
            self.mesh_combo.addItem("Overwrite Existing: " + (path or str(row.get("name"))), path)
        self.mesh_combo.currentIndexChanged.connect(self._mesh_changed)
        self.mesh_combo.currentIndexChanged.connect(self._update_preview)
        form.addRow("Skeletal Mesh:", self.mesh_combo)

        skeleton_mode = QtWidgets.QWidget()
        skeleton_mode_layout = QtWidgets.QHBoxLayout(skeleton_mode)
        skeleton_mode_layout.setContentsMargins(0, 0, 0, 0)
        self.new_skeleton = QtWidgets.QRadioButton("Create New Skeleton")
        self.existing_skeleton = QtWidgets.QRadioButton("Use Existing Skeleton")
        self.new_skeleton.setChecked(True)
        skeleton_mode_layout.addWidget(self.new_skeleton)
        skeleton_mode_layout.addWidget(self.existing_skeleton)
        skeleton_mode_layout.addStretch()
        form.addRow("Skeleton Policy:", skeleton_mode)

        self.skeleton_combo = QtWidgets.QComboBox()
        for row in self.skeleton_rows:
            self.skeleton_combo.addItem(str(row.get("path") or row.get("name")), str(row.get("path") or ""))
        self.skeleton_combo.setEnabled(False)
        self.existing_skeleton.toggled.connect(self.skeleton_combo.setEnabled)
        self.existing_skeleton.toggled.connect(self._update_preview)
        self.skeleton_combo.currentIndexChanged.connect(self._update_preview)
        form.addRow("Existing Skeleton:", self.skeleton_combo)

        self.create_physics = QtWidgets.QCheckBox("Create/retain Physics Asset")
        self.create_physics.setChecked(True)
        form.addRow("Physics:", self.create_physics)

        mesh_set = QtWidgets.QWidget()
        mesh_set_layout = QtWidgets.QVBoxLayout(mesh_set)
        mesh_set_layout.setContentsMargins(0, 0, 0, 0)
        self.export_meshes = QtWidgets.QListWidget()
        self.export_meshes.setMinimumHeight(110)
        check_all = not selected_meshes
        for mesh in self.maya_meshes:
            item = QtWidgets.QListWidgetItem(mesh)
            item.setData(QtCore.Qt.UserRole, mesh)
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Checked if check_all or mesh in selected_meshes else QtCore.Qt.Unchecked)
            self.export_meshes.addItem(item)
        mesh_buttons = QtWidgets.QHBoxLayout()
        select_all_meshes = QtWidgets.QPushButton("Select All")
        clear_meshes = QtWidgets.QPushButton("Clear")
        select_all_meshes.clicked.connect(lambda: self._set_all_export_meshes(True))
        clear_meshes.clicked.connect(lambda: self._set_all_export_meshes(False))
        mesh_buttons.addWidget(select_all_meshes)
        mesh_buttons.addWidget(clear_meshes)
        mesh_buttons.addStretch()
        mesh_set_layout.addWidget(self.export_meshes)
        mesh_set_layout.addLayout(mesh_buttons)
        form.addRow("Maya Meshes to Export:", mesh_set)
        layout.addLayout(form)

        self.naming_preview = QtWidgets.QLabel()
        self.naming_preview.setWordWrap(True)
        layout.addWidget(self.naming_preview)
        self.rig_name.textChanged.connect(self._update_preview)
        self.destination.textChanged.connect(self._update_preview)
        self._update_preview()

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        buttons.button(QtWidgets.QDialogButtonBox.Ok).setText("Confirm Export and Import")
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _browse_output(self):
        directory = QtWidgets.QFileDialog.getExistingDirectory(self, "Select FBX Export Folder", self.output_directory.text())
        if directory:
            self.output_directory.setText(directory.replace("\\", "/"))

    def _set_all_export_meshes(self, checked):
        state = QtCore.Qt.Checked if checked else QtCore.Qt.Unchecked
        for index in range(self.export_meshes.count()):
            self.export_meshes.item(index).setCheckState(state)

    def _checked_export_meshes(self):
        return [
            str(self.export_meshes.item(index).data(QtCore.Qt.UserRole) or "")
            for index in range(self.export_meshes.count())
            if self.export_meshes.item(index).checkState() == QtCore.Qt.Checked
        ]

    def _mesh_changed(self, *_args):
        path = str(self.mesh_combo.currentData() or "")
        updating = bool(path)
        self.destination.setEnabled(not updating)
        self.new_skeleton.setEnabled(not updating)
        if updating:
            self.existing_skeleton.setChecked(True)
            row = next((item for item in self.mesh_rows if str(item.get("path") or "") == path), {})
            skeleton_path = str(row.get("skeleton") or "")
            index = self.skeleton_combo.findData(skeleton_path)
            if index >= 0:
                self.skeleton_combo.setCurrentIndex(index)
            self.skeleton_combo.setEnabled(False)
            self.mesh_combo.setToolTip("The selected Unreal Skeletal Mesh will be overwritten in place.")
        else:
            self.skeleton_combo.setEnabled(self.existing_skeleton.isChecked())
            self.mesh_combo.setToolTip("Create a new Unreal Skeletal Mesh using SKM_<RigName>.")

    def _update_preview(self, *_args):
        try:
            clean = sanitize_rig_name(self.rig_name.text())
            destination = self.destination.text().strip().rstrip("/") or "/Game/Characters"
            character_folder = self._character_folder(destination, clean)
            mesh = str(self.mesh_combo.currentData() or "") or f"{character_folder}/SKM_{clean}"
            skeleton = (
                str(self.skeleton_combo.currentData() or "<Select Existing Skeleton>")
                if self.existing_skeleton.isChecked()
                else f"{character_folder}/SK_{clean}"
            )
            action = "OVERWRITE EXISTING" if self.mesh_combo.currentData() else "CREATE NEW"
            text = "{}\r\nMesh: {}\r\nSkeleton: {}\r\nPhysics: {}/PHYS_{}".format(
                action, mesh, skeleton, character_folder, clean
            )
        except ValueError:
            text = "Enter a valid rig name."
        self.naming_preview.setText(text)

    @staticmethod
    def _character_folder(parent, clean_name):
        parent = "/" + str(parent or "/Game/Characters").strip("/")
        return parent if parent.rsplit("/", 1)[-1].lower() == clean_name.lower() else parent + "/" + clean_name

    def _validate_and_accept(self):
        try:
            sanitize_rig_name(self.rig_name.text())
            if not self.output_directory.text().strip():
                raise ValueError("Choose an FBX output folder.")
            if self.existing_skeleton.isChecked() and not self.skeleton_combo.currentData():
                raise ValueError("Choose an existing Skeleton or select Create New Skeleton.")
            if not self._checked_export_meshes():
                raise ValueError("Choose at least one Maya mesh to export.")
        except ValueError as exc:
            QtWidgets.QMessageBox.warning(self, "Incomplete Unreal Export Settings", str(exc))
            return
        self.accept()

    def values(self):
        return {
            "rig_name": self.rig_name.text().strip(),
            "output_directory": self.output_directory.text().strip(),
            "destination_path": self.destination.text().strip(),
            "existing_skeletal_mesh_path": str(self.mesh_combo.currentData() or ""),
            "skeleton_mode": "use_existing" if self.existing_skeleton.isChecked() else "create_new",
            "existing_skeleton_path": str(self.skeleton_combo.currentData() or ""),
            "create_physics_asset": self.create_physics.isChecked(),
            "meshes": self._checked_export_meshes(),
        }
