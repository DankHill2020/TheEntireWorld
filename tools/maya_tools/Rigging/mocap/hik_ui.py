import os
import json
import traceback
import re
import importlib
import sys
import time
import copy
import inspect
import weakref

from maya_tools.Rigging import mapping_utils

# Maya tools are routinely reloaded in-place while the host remains open.
# Refresh this small pure helper module before resolving newly added symbols.
importlib.reload(mapping_utils)
from maya_tools.Rigging.mocap.hik_ui_bindings import (
    MAYA_HOST, QtCore, QtGui, QtWidgets, _maya_major_version, cmds, omui, wrapInstance,
)
if MAYA_HOST:
    from maya_tools.Rigging.mocap import setup_hik
    from maya_tools.Rigging import enum_attrs
    from maya_tools.Rigging import create_rig_core
    from maya_tools.Rigging import create_rig_modules
    from maya_tools.Rigging import create_rig
    from maya_tools.Rigging import joint_placement_ml, joint_placement_reference_builder, joint_placement_topology
    from maya_tools.Rigging import joint_placer
    from maya_tools.Rigging import joint_placement_regression
    from maya_tools.Rigging import quadruped_joint_placer
    from maya_tools.Rigging import rig_template
    from maya_tools.Rigging import vehicle_rig
    from maya_tools.Rigging import skinning_utils
    from maya_tools.Rigging import unreal_skeletal_export
    from maya_tools.Utilities import joints, dag
else:
    from tech_connector.services.dcc.tc_hik_ui_host import (
        create_rig, dag, joints, rig_template, setup_hik, skinning_utils,
    )
    joint_placer = None
    joint_placement_regression = None
    quadruped_joint_placer = None
    vehicle_rig = None
    unreal_skeletal_export = None
from unreal_tools import unreal_subprocess as usp
from utilities import p4_utils
importlib.reload(p4_utils)
from unreal_tools import unreal_project_data as upd
from maya_tools.Rigging.mocap.hik_ui_specialized_tabs import HIKSpecializedTabsMixin

importlib.reload(usp)
importlib.reload(upd)

# Refresh the UI classes when Maya re-executes this module from its menu.
from maya_tools.Rigging.mocap import (
    hik_ui_mesh_export as _mesh_export,
    hik_ui_vehicle as _vehicle,
    hik_ui_skinning as _skinning,
    hik_ui_module_actions as _module_actions,
)
if "_hik_dialogs" in globals():
    for _module in (
        _hik_dialogs, _module_details, _scene_controls,
        _mesh_export, _vehicle, _skinning, _module_actions,
    ):
        importlib.reload(_module)
from maya_tools.Rigging.mocap import (
    hik_ui_dialogs as _hik_dialogs,
    hik_ui_module_details as _module_details,
    hik_ui_scene_controls as _scene_controls,
)
from maya_tools.Rigging.mocap.hik_ui_mesh_export import HIKMeshExportMixin as _HIKMeshExportMixin
from maya_tools.Rigging.mocap.hik_ui_vehicle import HIKVehicleMixin as _HIKVehicleMixin
from maya_tools.Rigging.mocap.hik_ui_skinning import HIKSkinningMixin as _HIKSkinningMixin
from maya_tools.Rigging.mocap.hik_ui_module_actions import HIKModuleActionsMixin as _HIKModuleActionsMixin
from maya_tools.Rigging.mocap.hik_ui_dialogs import (
    ControlRigPopup as ControlRigPopup,
    ParentSelectionDialog as ParentSelectionDialog,
    UnrealSkeletalExportDialog as UnrealSkeletalExportDialog,
)
from maya_tools.Rigging.mocap.hik_ui_module_details import HIKModuleDetailsMixin
from maya_tools.Rigging.mocap.hik_ui_scene_controls import HIKSceneControlsMixin

_RIG_STACK_SIGNATURE = None


def _rig_modules_in_reload_order():
    """Refresh the helpers before the modules that import them by name."""
    return (
        enum_attrs,
        skinning_utils,
        joints,
        dag,
        rig_template,
        vehicle_rig,
        joint_placement_topology,
        joint_placement_ml,
        joint_placement_reference_builder,
        setup_hik,
        *getattr(create_rig_core, "_RIG_MODULES", ()),
        create_rig_core,
        *getattr(create_rig, "_RIG_BUILD_MODULES", ()),
        *getattr(joint_placer, "_PLACEMENT_MODULES", ()),
        joint_placer,
        joint_placement_regression,
        quadruped_joint_placer,
        unreal_skeletal_export,
    )


def _rig_stack_source_signature():
    """Return a cheap signature that changes when a rig module changes on disk."""
    if not MAYA_HOST:
        return ()
    rows = []
    for module in (*_rig_modules_in_reload_order(), create_rig_modules, create_rig):
        path = os.path.abspath(str(getattr(module, "__file__", "") or ""))
        try:
            stat = os.stat(path)
            rows.append((path, stat.st_mtime_ns, stat.st_size))
        except OSError:
            rows.append((path, 0, 0))
    return tuple(rows)


def reload_rig_function_stack(force=False):
    """Reload changed Maya rig modules; skip the expensive no-change path."""
    global _RIG_STACK_SIGNATURE
    if not MAYA_HOST:
        return "non-maya-host"

    current_signature = _rig_stack_source_signature()
    if not force and _RIG_STACK_SIGNATURE == current_signature:
        return getattr(create_rig_core, "RIG_BUILD_REVISION", "unknown")

    importlib.invalidate_caches()

    # Reload leaf dependencies before the modules that import their functions.
    # create_rig must be last: its import binds the refreshed core helpers into
    # create_rig_modules and republishes the complete legacy function surface.
    for module in _rig_modules_in_reload_order():
        importlib.reload(module)

    # Older bind_runtime implementations copied create_rig's __name__/__spec__
    # into this bridge module. Repair an already-running Maya session by
    # replacing that poisoned cache entry before reloading the public facade.
    global create_rig_modules
    modules_name = "maya_tools.Rigging.create_rig_modules"
    if (
            sys.modules.get(modules_name) is not create_rig_modules
            or getattr(create_rig_modules, "__name__", None) != modules_name
    ):
        sys.modules.pop(modules_name, None)
        create_rig_modules = importlib.import_module(modules_name)
    else:
        importlib.reload(create_rig_modules)

    importlib.reload(create_rig)
    _RIG_STACK_SIGNATURE = _rig_stack_source_signature()
    return getattr(create_rig_core, "RIG_BUILD_REVISION", "unknown")


if MAYA_HOST:
    reload_rig_function_stack()

script_dir = os.path.dirname(__file__).replace('\\', '/')


def get_default_export_path():
    scene_path = cmds.file(q=True, sn=True)
    if scene_path:
        dir_name = os.path.dirname(scene_path)
        base_name = os.path.basename(scene_path).rsplit('.')[0]
        final_name = os.path.join(dir_name, "mocap_rigs", base_name).replace('\\', '/')
        return final_name + ".fbx"
    else:
        return "C:/temp/mocap_rigs/Character1.fbx"


def get_main_window_pointer():
    """
    Get the Maya main window pointer
    :return:
    """
    main_window_ptr = omui.MQtUtil.mainWindow()
    return int(main_window_ptr)


def _adjustment_in_progress(window):
    if MAYA_HOST and window.host_mode == "maya":
        from maya_tools.Rigging.joint_adjustment import active_session
        if active_session():
            window._notify_operation(
                "Manual Anatomical Adjustment",
                "Uncheck Enable Adjustment Rig to apply, or discard the edits before continuing.", "warning")
            return True
    return False


class HIKDefinitionUI(
    _HIKMeshExportMixin, _HIKVehicleMixin, _HIKSkinningMixin, _HIKModuleActionsMixin,
    HIKSpecializedTabsMixin, HIKModuleDetailsMixin, HIKSceneControlsMixin, QtWidgets.QDialog,
):
    def __init__(self, parent=None, *, host_mode="maya"):
        self.host_mode = str(host_mode or ("maya" if MAYA_HOST else "tech_connector"))
        self._initial_refresh = None
        if parent is None and MAYA_HOST:
            parent = wrapInstance(get_main_window_pointer(), QtWidgets.QMainWindow)
        super(HIKDefinitionUI, self).__init__(parent)

        self.setWindowTitle("HIK & Rig Builder")
        self.setMinimumSize(900, 600)
        self.setLayout(QtWidgets.QVBoxLayout())

        self.char_name = QtWidgets.QLineEdit("Character1")
        self.char_name.setToolTip("The name of the HumanIK character definition in Maya.")
        self.export_path = QtWidgets.QLineEdit(get_default_export_path())
        self.export_path.setToolTip("The directory path where character mappings and definitions will be exported.")
        namespace = os.path.basename(self.export_path.text()).rsplit('.')[0] + "_retarget"
        self.namespace = QtWidgets.QLineEdit(namespace)
        self.namespace.setToolTip(
            "The namespace prefix applied to character joints and animation nodes during retargeting.")

        self.fields = {key: "" for key in setup_hik.DEFAULT_JOINT_MAP.keys()}
        self.fields["HipSwing"] = ""
        self.face_fields = {key: "" for key in setup_hik.DEFAULT_FACE_JOINT_MAP.keys()}
        self.buttons = {}
        self.module_create_buttons = {}
        self.module_remove_buttons = {}
        self.quadruped_module_create_buttons = {}
        self.quadruped_module_remove_buttons = {}
        self._quadruped_module_status_labels = {}
        self._quadruped_module_catalog = []
        self.quadruped_mapping = {}
        self.default_map = copy.deepcopy(setup_hik.DEFAULT_JOINT_MAP)
        self.default_map["HipSwing"] = {"index": -1, "joint": ""}
        # Studio labels are search hints. Only put resolved or authored paths
        # into the editable mapping, especially for unnamed custom skeletons.
        self.default_face_map = copy.deepcopy(setup_hik.DEFAULT_FACE_JOINT_MAP)
        self.current_slot = None
        self._module_detail_widgets = {}  # {module_id: {"container", "status_lbl", "parent_btn", "spaces_widget"}}
        self._additional_systems_layout = None
        self.face_lists = {}
        self._slot_edit_widgets = {}
        self._session_parent_override = None
        self._use_override_for_all = False

        # During full-rig builds, collect missing saved-joint references and
        # report them once at the end instead of interrupting every module.
        self._defer_module_discrepancy_warnings = False
        self._pending_module_discrepancies = set()

        # ---------- Tabs ----------
        self.tabs = QtWidgets.QTabWidget()
        self.layout().addWidget(self.tabs)

        self._build_hik_tab()
        self._build_rigging_tab()
        self._build_skinning_tab()
        self._build_mesh_tab()
        self._build_facial_authoring_tab()
        if self.host_mode == "maya":
            self._build_vehicle_tab()

        # Maya can defer scriptJob updates until a manipulator releases. This
        # heartbeat keeps registered vehicle rigs evaluating while the mouse is
        # down as well as during normal animation playback.
        self._vehicle_live_timer = QtCore.QTimer(self)
        self._vehicle_live_timer.setInterval(16)
        self._vehicle_live_timer.setTimerType(QtCore.Qt.PreciseTimer)
        self._vehicle_live_timer.timeout.connect(self._vehicle_live_tick)
        if MAYA_HOST and vehicle_rig is not None and getattr(
            vehicle_rig, "_GROUND_CALLBACK_IDS", None
        ):
            self._vehicle_live_timer.start()

        # One persistent result surface replaces one-button Maya/Qt dialogs.
        # Updating a child label does not create a native window or force Maya
        # to flush the post-operation DAG again when the user dismisses it.
        self.operation_status_label = QtWidgets.QLabel("")
        self.operation_status_label.setWordWrap(True)
        self.operation_status_label.setTextInteractionFlags(
            QtCore.Qt.TextSelectableByMouse
        )
        self.operation_status_label.hide()
        self.layout().addWidget(self.operation_status_label)
        self._install_missing_tooltips()

        # Refresh detail widgets when the Rigging tab becomes active
        self.tabs.currentChanged.connect(self._on_tab_changed)

        # Auto-populate module states from scene metadata without showing
        # stale saved-joint warnings when the UI first opens.
        self._load_module_metadata_from_scene(
            report_missing=False, refresh_details=False
        )
        # A retired TC window must never query the next window's bound rig.
        if self.host_mode == "tech_connector":
            self.setAttribute(QtCore.Qt.WA_DeleteOnClose)
            self._initial_refresh = QtCore.QTimer(self)
            self._initial_refresh.setSingleShot(True)
            self._initial_refresh.timeout.connect(self._refresh_visible_rig)
        else:
            # Let Maya paint before querying module DAG/connection state.
            QtCore.QTimer.singleShot(100, self._refresh_all_module_details)

    def showEvent(self, event):
        super().showEvent(event)
        if self._initial_refresh is not None:
            self._initial_refresh.start(100)

    def hideEvent(self, event):
        if self._initial_refresh is not None:
            self._initial_refresh.stop()
        super().hideEvent(event)

    def _refresh_visible_rig(self):
        self._initial_refresh = None
        self._refresh_all_module_details()

    # Tab handlers use this dialog's active host, including direct script launches.
    def _manual_adjustment_in_progress(self):
        return _adjustment_in_progress(self)

    @staticmethod
    def _reload_rig_stack():
        return reload_rig_function_stack()

    @staticmethod
    def _default_mesh_export_path():
        return get_default_export_path()

    def _install_missing_tooltips(self):
        """Fill tooltip gaps for interactive controls across every UI tab."""
        interactive_types = (
            QtWidgets.QAbstractButton,
            QtWidgets.QComboBox,
            QtWidgets.QLineEdit,
            QtWidgets.QAbstractSpinBox,
            QtWidgets.QSlider,
        )

        def _context(widget):
            parent = widget.parentWidget()
            if parent:
                layout = parent.layout()
                if isinstance(layout, QtWidgets.QFormLayout):
                    label = layout.labelForField(widget)
                    if label and label.text().strip():
                        return label.text().replace(":", "").strip().lower()
            current = parent
            while current:
                if isinstance(current, QtWidgets.QGroupBox):
                    title = current.title().strip()
                    if title:
                        return title.lower()
                current = current.parentWidget()
            return ""

        for widget in self.findChildren(QtWidgets.QWidget):
            if not isinstance(widget, interactive_types) or widget.toolTip().strip():
                continue
            context = _context(widget)
            accessible = widget.accessibleName().strip()
            object_name = widget.objectName().replace("_", " ").strip()
            if isinstance(widget, QtWidgets.QAbstractButton):
                label = (widget.text() or accessible or object_name).strip()
                if not label and context:
                    label = context
                if isinstance(widget, QtWidgets.QCheckBox):
                    description = "Toggle {} on or off.".format(
                        label.replace("&", "").strip().lower() or "this option"
                    )
                elif label in ("⌖", "...", "…"):
                    description = "Choose or map the {}.".format(context or "target")
                else:
                    description = "Click to {}.".format(
                        label.replace("&", "").strip().rstrip(".").lower()
                        or "run this action"
                    )
            elif isinstance(widget, QtWidgets.QComboBox):
                label = context or accessible or object_name or "setting"
                description = "Choose the {} option.".format(label)
            elif isinstance(widget, QtWidgets.QLineEdit):
                label = (
                    widget.placeholderText().strip()
                    or context
                    or accessible
                    or object_name
                    or "value"
                )
                description = "Enter {} here.".format(label.rstrip(".").lower())
            else:
                label = context or accessible or object_name or "setting"
                description = "Set the {} value.".format(label.rstrip(".").lower())
            widget.setToolTip(description)

    def _notify_operation(self, title, message, severity="info"):
        """Report an operation result without creating a top-level window."""
        severity = str(severity or "info").lower()
        styles = {
            "info": ("#20344a", "#a9d5ff", "#477da8", "ℹ"),
            "success": ("#203b29", "#9ee6ad", "#3b825c", "✓"),
            "warning": ("#493d1d", "#f1d37b", "#9d7d2d", "⚠"),
            "error": ("#4a2424", "#ffaaaa", "#a84c4c", "✕"),
        }
        background, foreground, border, icon = styles.get(
            severity, styles["info"]
        )
        full_message = str(message or "")
        compact = " ".join(full_message.split())
        if len(compact) > 320:
            compact = compact[:317].rstrip() + "..."
        label = self.operation_status_label
        label.setText("{} {}: {}".format(icon, title, compact))
        label.setToolTip(full_message)
        label.setStyleSheet(
            "background-color: {}; color: {}; border: 1px solid {}; "
            "border-radius: 3px; padding: 5px; font-weight: bold;".format(
                background, foreground, border
            )
        )
        label.show()
        print("[HIK UI][{}] {}: {}".format(severity, title, full_message))

    def _build_hik_tab(self):
        hik_tab = QtWidgets.QWidget()
        hik_layout = QtWidgets.QVBoxLayout(hik_tab)

        # ----- Top Form -----
        top_form = QtWidgets.QFormLayout()
        top_form.addRow("Character Name", self.char_name)
        top_form.addRow("Export Path", self.export_path)
        top_form.addRow("Namespace", self.namespace)
        hik_layout.addLayout(top_form)

        # ----- Grid -----
        layout_widget = QtWidgets.QWidget()
        grid = QtWidgets.QGridLayout(layout_widget)
        hik_layout.addWidget(layout_widget)

        # ----- Single Selector -----
        self.single_selector_widget = QtWidgets.QWidget()
        self.single_selector_layout = QtWidgets.QHBoxLayout(self.single_selector_widget)
        self.selector_field = QtWidgets.QLineEdit()
        self.selector_field.setToolTip("Displays the currently selected joint for the active HIK slot mapping.")
        self.selector_button = QtWidgets.QPushButton("Pick Selected")
        self.selector_button.setToolTip("Map the selected joint in the viewport/outliner to the active HIK slot.")
        self.selector_button.clicked.connect(self.pick_selected_joint)
        self.single_selector_layout.addWidget(self.selector_field)
        self.single_selector_layout.addWidget(self.selector_button)
        hik_layout.addWidget(self.single_selector_widget)
        self.single_selector_widget.hide()

        positions = {
            "Head": (0, 5),
            "Neck1": (1, 5),
            "Neck": (2, 5),
            "Spine3": (3, 5),
            "Spine2": (4, 5),
            "Spine1": (5, 5),
            "Spine": (6, 5),
            "Hips": (7, 5),
            "Reference": (13, 5),

            "LeftShoulder": (1, 4),
            "LeftArm": (1, 3),
            "LeftForeArm": (1, 2),
            "LeftHand": (1, 1),

            "LeftArmRoll": (2, 3),
            "LeafLeftArmRoll1": (3, 3),
            "LeafLeftArmRoll2": (4, 3),
            "LeafLeftArmRoll3": (5, 3),
            "LeftForeArmRoll": (2, 2),
            "LeafLeftForearmRoll1": (3, 2),
            "LeafLeftForearmRoll2": (4, 2),
            "LeafLeftForearmRoll3": (5, 2),

            "LeftInHandIndex": (14, 1),
            "LeftInHandMiddle": (14, 2),
            "LeftInHandRing": (14, 3),
            "LeftInHandPinky": (14, 4),

            "LeftHandThumb1": (15, 0),
            "LeftHandThumb2": (16, 0),
            "LeftHandThumb3": (17, 0),
            "LeftHandThumb4": (18, 0),

            "LeftHandIndex1": (15, 1),
            "LeftHandIndex2": (16, 1),
            "LeftHandIndex3": (17, 1),
            "LeftHandIndex4": (18, 1),

            "LeftHandMiddle1": (15, 2),
            "LeftHandMiddle2": (16, 2),
            "LeftHandMiddle3": (17, 2),
            "LeftHandMiddle4": (18, 2),

            "LeftHandRing1": (15, 3),
            "LeftHandRing2": (16, 3),
            "LeftHandRing3": (17, 3),
            "LeftHandRing4": (18, 3),

            "LeftHandPinky1": (15, 4),
            "LeftHandPinky2": (16, 4),
            "LeftHandPinky3": (17, 4),
            "LeftHandPinky4": (18, 4),

            "LeftUpLeg": (7, 4),
            "LeftLeg": (8, 4),
            "LeftFoot": (9, 4),
            "LeftToeBase": (10, 4),

            "LeftUpLegRoll": (7, 3),
            "LeafLeftUpLegRoll1": (7, 2),
            "LeafLeftUpLegRoll2": (7, 1),
            "LeafLeftUpLegRoll3": (7, 0),
            "LeftLegRoll": (8, 3),
            "LeafLeftLegRoll1": (8, 2),
            "LeafLeftLegRoll2": (8, 1),

        }

        right_side_slots = [
            ("RightShoulder", 1, 6),
            ("RightArm", 1, 7),
            ("RightForeArm", 1, 8),
            ("RightHand", 1, 9),

            ("RightArmRoll", 2, 7),
            ("LeafRightArmRoll1", 3, 7),
            ("LeafRightArmRoll2", 4, 7),
            ("LeafRightArmRoll3", 5, 7),
            ("RightForeArmRoll", 2, 8),
            ("LeafRightForearmRoll1", 3, 8),
            ("LeafRightForearmRoll2", 4, 8),
            ("LeafRightForearmRoll3", 5, 8),

            ("RightInHandIndex", 14, 9),
            ("RightInHandMiddle", 14, 8),
            ("RightInHandRing", 14, 7),
            ("RightInHandPinky", 14, 6),

            ("RightHandThumb1", 15, 10),
            ("RightHandThumb2", 16, 10),
            ("RightHandThumb3", 17, 10),
            ("RightHandThumb4", 18, 10),

            ("RightHandIndex1", 15, 9),
            ("RightHandIndex2", 16, 9),
            ("RightHandIndex3", 17, 9),
            ("RightHandIndex4", 18, 9),

            ("RightHandMiddle1", 15, 8),
            ("RightHandMiddle2", 16, 8),
            ("RightHandMiddle3", 17, 8),
            ("RightHandMiddle4", 18, 8),

            ("RightHandRing1", 15, 7),
            ("RightHandRing2", 16, 7),
            ("RightHandRing3", 17, 7),
            ("RightHandRing4", 18, 7),

            ("RightHandPinky1", 15, 6),
            ("RightHandPinky2", 16, 6),
            ("RightHandPinky3", 17, 6),
            ("RightHandPinky4", 18, 6),

            ("RightUpLeg", 7, 6),
            ("RightLeg", 8, 6),
            ("RightFoot", 9, 6),
            ("RightToeBase", 10, 6),

            ("RightUpLegRoll", 7, 7),
            ("LeafRightUpLegRoll1", 7, 8),
            ("LeafRightUpLegRoll2", 7, 9),
            ("LeafRightUpLegRoll3", 7, 10),
            ("RightLegRoll", 8, 7),
            ("LeafRightLegRoll1", 8, 8),
            ("LeafRightLegRoll2", 8, 9),
        ]

        for slot, row, col in right_side_slots:
            positions[slot] = (row, col)

        for slot, pos in positions.items():
            btn = QtWidgets.QPushButton(slot)
            btn.clicked.connect(self.make_selector_callback(slot))
            grid.addWidget(btn, *pos)
            self.buttons[slot] = btn
            self.update_button_color(slot)

        btn_layout = QtWidgets.QHBoxLayout()

        load_btn = QtWidgets.QPushButton("Load Definition")
        load_btn.setToolTip("Load a previously saved HumanIK character definition JSON file from disk.")
        load_btn.clicked.connect(self.load_definition)

        save_btn = QtWidgets.QPushButton("Save Definition")
        save_btn.setToolTip("Save the current HumanIK character definition mapping to a JSON file on disk.")
        save_btn.clicked.connect(self.save_definition)

        detect_btn = QtWidgets.QPushButton("Auto Detect")
        detect_btn.setToolTip(
            "Attempt to automatically discover and map joints in the scene based on naming conventions.")
        detect_btn.clicked.connect(self.auto_detect)

        self.unreal_checkbox = QtWidgets.QCheckBox("Create Unreal Rig")
        if self.host_mode == "tech_connector":
            self.unreal_checkbox.setEnabled(False)
            self.export_path.setEnabled(False)
        self.unreal_checkbox.setToolTip(
            "When checked, automatically generates the Unreal modular control rig for the built skeleton.")

        create_btn = QtWidgets.QPushButton("Create HIK Character")
        create_btn.setToolTip("Generate the HumanIK character definition in Maya using the current mappings.")
        create_btn.clicked.connect(self.create_hik_character)

        btn_layout.addWidget(load_btn)
        btn_layout.addWidget(save_btn)
        btn_layout.addWidget(detect_btn)
        btn_layout.addWidget(self.unreal_checkbox)
        btn_layout.addWidget(create_btn)

        hik_layout.addLayout(btn_layout)

        self.current_slot = None
        self.tabs.addTab(hik_tab, "Human IK")

    def _build_rigging_tab(self):
        scroll_area = QtWidgets.QScrollArea()
        scroll_area.setWidgetResizable(True)

        rig_container = QtWidgets.QWidget()
        self.rig_layout = QtWidgets.QVBoxLayout(rig_container)
        rig_container.setLayout(self.rig_layout)

        scroll_area.setWidget(rig_container)

        # ------------------------------------------------------------
        # Create Control Section
        # ------------------------------------------------------------
        ctrl_group = QtWidgets.QGroupBox("Create Control")
        ctrl_layout = QtWidgets.QVBoxLayout(ctrl_group)

        self.ctrl_module_name_field = QtWidgets.QLineEdit()
        self.ctrl_module_name_field.setPlaceholderText("Auto: Controls - first selected joint")
        self.ctrl_module_name_field.setToolTip(
            "Persistent module name used to remove and rebuild these controls with the full rig."
        )
        ctrl_name_row = QtWidgets.QHBoxLayout()
        ctrl_name_row.addWidget(QtWidgets.QLabel("Module Name:"))
        ctrl_name_row.addWidget(self.ctrl_module_name_field)
        ctrl_layout.addLayout(ctrl_name_row)

        self.ctrl_parent_field = QtWidgets.QLineEdit()
        self.ctrl_parent_field.setToolTip("Optional: Parent node/control for the new control.")
        parent_btn = QtWidgets.QPushButton("Select Parent")
        parent_btn.setToolTip("Set the selected viewport object as the control's parent.")
        parent_btn.clicked.connect(lambda: self._pick_parent(self.ctrl_parent_field))

        parent_row = QtWidgets.QHBoxLayout()
        parent_row.addWidget(QtWidgets.QLabel("Parent:"))
        parent_row.addWidget(self.ctrl_parent_field)
        parent_row.addWidget(parent_btn)

        shape_row = QtWidgets.QHBoxLayout()
        shape_label = QtWidgets.QLabel("Control Shape:")

        self.ctrl_shape_combo = QtWidgets.QComboBox()
        self.ctrl_shape_combo.addItems([
            "Cube",
            "Circle",
            "Diamond",
            "Double Arrow",
            "Sphere",
            "Prism",
        ])
        self.ctrl_shape_combo.setToolTip("Choose the 3D shape configuration for the control curve.")

        shape_row.addWidget(shape_label)
        shape_row.addWidget(self.ctrl_shape_combo)

        create_ctrl_btn = QtWidgets.QPushButton("Create Control")
        create_ctrl_btn.setToolTip("Create a control curve on the selected joint hierarchy.")
        create_ctrl_btn.clicked.connect(self.create_single_control)

        ctrl_layout.addLayout(parent_row)
        ctrl_layout.addLayout(shape_row)
        ctrl_layout.addWidget(create_ctrl_btn)

        self.rig_layout.addWidget(ctrl_group)

        # ------------------------------------------------------------
        # Additional Limb Modules
        # ------------------------------------------------------------
        limb_group = QtWidgets.QGroupBox("Additional Arm / Leg Module")
        limb_layout = QtWidgets.QVBoxLayout(limb_group)

        self.extra_limb_name_field = QtWidgets.QLineEdit()
        self.extra_limb_name_field.setPlaceholderText("Required unique module name")
        limb_name_row = QtWidgets.QHBoxLayout()
        limb_name_row.addWidget(QtWidgets.QLabel("Module Name:"))
        limb_name_row.addWidget(self.extra_limb_name_field)
        limb_layout.addLayout(limb_name_row)

        self.extra_limb_parent_field = QtWidgets.QLineEdit()
        self.extra_limb_parent_field.setPlaceholderText("Parent control")
        extra_limb_parent_btn = QtWidgets.QPushButton("Select Parent")
        extra_limb_parent_btn.clicked.connect(
            lambda: self._pick_parent(self.extra_limb_parent_field)
        )
        limb_parent_row = QtWidgets.QHBoxLayout()
        limb_parent_row.addWidget(QtWidgets.QLabel("Parent:"))
        limb_parent_row.addWidget(self.extra_limb_parent_field)
        limb_parent_row.addWidget(extra_limb_parent_btn)
        limb_layout.addLayout(limb_parent_row)

        limb_help = QtWidgets.QLabel(
            "Select an ordered, contiguous joint chain: 3 joints for an arm; "
            "4–5 joints for a leg."
        )
        limb_help.setWordWrap(True)
        limb_layout.addWidget(limb_help)

        limb_buttons = QtWidgets.QHBoxLayout()
        add_arm_btn = QtWidgets.QPushButton("Add Arm Module")
        add_arm_btn.clicked.connect(lambda: self.create_additional_limb_module("arm"))
        add_leg_btn = QtWidgets.QPushButton("Add Leg Module")
        add_leg_btn.clicked.connect(lambda: self.create_additional_limb_module("leg"))
        limb_buttons.addWidget(add_arm_btn)
        limb_buttons.addWidget(add_leg_btn)
        limb_layout.addLayout(limb_buttons)
        self.rig_layout.addWidget(limb_group)

        # ------------------------------------------------------------
        # Joints Along Curve Section
        # ------------------------------------------------------------
        curve_joint_group = QtWidgets.QGroupBox("Create Joints Along Curve")
        curve_joint_layout = QtWidgets.QVBoxLayout(curve_joint_group)

        curve_joint_row = QtWidgets.QHBoxLayout()
        curve_joint_row.addWidget(QtWidgets.QLabel("Joint Count:"))
        self.curve_joint_count_spin = QtWidgets.QSpinBox()
        self.curve_joint_count_spin.setRange(1, 500)
        self.curve_joint_count_spin.setValue(5)
        self.curve_joint_count_spin.setToolTip("Number of equally spaced joints to create on the selected curve.")
        curve_joint_row.addWidget(self.curve_joint_count_spin)

        self.curve_joint_keep_attached = QtWidgets.QCheckBox("Keep Attached to Curve")
        self.curve_joint_keep_attached.setChecked(True)
        self.curve_joint_keep_attached.setToolTip(
            "Keep live motion-path attachments. Turn this off to bake the joint layout and remove helpers."
        )
        curve_joint_row.addWidget(self.curve_joint_keep_attached)
        curve_joint_row.addStretch()
        curve_joint_layout.addLayout(curve_joint_row)

        create_curve_joints_btn = QtWidgets.QPushButton("Create Joints From Selected Curve")
        create_curve_joints_btn.setToolTip(
            "Select one curve, then create evenly spaced joints along its full arc length."
        )
        create_curve_joints_btn.clicked.connect(self.create_joints_from_selected_curve)
        curve_joint_layout.addWidget(create_curve_joints_btn)
        self.rig_layout.addWidget(curve_joint_group)

        # ------------------------------------------------------------
        # Surface Rig Section
        # ------------------------------------------------------------
        surf_group = QtWidgets.QGroupBox("Create Surface Rig With Drivers")
        surf_layout = QtWidgets.QVBoxLayout(surf_group)

        self.surface_parent_field = QtWidgets.QLineEdit()
        self.surface_parent_field.setToolTip("Specify the parent node for the generated surface rig controls.")
        surf_parent_btn = QtWidgets.QPushButton("Select Parent")
        surf_parent_btn.setToolTip("Pick selected viewport node as the surface rig parent.")
        surf_parent_btn.clicked.connect(lambda: self._pick_parent(self.surface_parent_field))

        parent_row = QtWidgets.QHBoxLayout()
        parent_row.addWidget(QtWidgets.QLabel("Parent:"))
        parent_row.addWidget(self.surface_parent_field)
        parent_row.addWidget(surf_parent_btn)
        surf_layout.addLayout(parent_row)

        self.surf_name_field = QtWidgets.QLineEdit("eyelid")
        self.surf_name_field.setToolTip("Base suffix name for naming the generated surface meshes/nodes.")
        name_row = QtWidgets.QHBoxLayout()
        name_row.addWidget(QtWidgets.QLabel("Loft Name:"))
        name_row.addWidget(self.surf_name_field)
        surf_layout.addLayout(name_row)

        self.surf_module_name_field = QtWidgets.QLineEdit()
        self.surf_module_name_field.setPlaceholderText("Auto: Surface Rig - loft name")
        self.surf_module_name_field.setToolTip(
            "Persistent module name used to remove and rebuild this surface rig."
        )
        surf_module_row = QtWidgets.QHBoxLayout()
        surf_module_row.addWidget(QtWidgets.QLabel("Module Name:"))
        surf_module_row.addWidget(self.surf_module_name_field)
        surf_layout.addLayout(surf_module_row)

        self.surf_region_combo = QtWidgets.QComboBox()
        self.surf_region_combo.addItems(["eyelid", "center_eyelid", "mouth", "brow", "other"])
        self.surf_region_combo.setToolTip("Choose the facial anatomical region this surface rig is built for.")

        self.surf_side_combo = QtWidgets.QComboBox()
        self.surf_side_combo.addItems(["r", "l", "c"])
        self.surf_side_combo.setToolTip(
            "Select l/r for a sided surface or c for a centered eyelid surface."
        )

        region_side_row = QtWidgets.QHBoxLayout()
        region_side_row.addWidget(QtWidgets.QLabel("Region:"))
        region_side_row.addWidget(self.surf_region_combo)
        region_side_row.addWidget(QtWidgets.QLabel("Side:"))
        region_side_row.addWidget(self.surf_side_combo)
        surf_layout.addLayout(region_side_row)

        self.surf_offset_spin = QtWidgets.QDoubleSpinBox()
        self.surf_offset_spin.setValue(0.5)
        self.surf_offset_spin.setSingleStep(0.1)
        self.surf_offset_spin.setToolTip("Adjust the scaling factor offset distance for control CV offsets.")

        self.surf_indices_field = QtWidgets.QLineEdit("0, 9, 6, 3, 12, 15, 18, 20")
        self.surf_indices_field.setPlaceholderText("Comma-separated indices e.g. 0, 9, 6")
        self.surf_indices_field.setToolTip("Specific follicle index placement indices along the loft spline path.")

        auto_detect_indices_btn = QtWidgets.QPushButton("Auto Detect")
        auto_detect_indices_btn.setToolTip(
            "Automatically populate matching indices based on the selected region profile.")
        auto_detect_indices_btn.clicked.connect(self.auto_detect_indices)

        offset_indices_row = QtWidgets.QHBoxLayout()
        offset_indices_row.addWidget(QtWidgets.QLabel("Offset:"))
        offset_indices_row.addWidget(self.surf_offset_spin)
        offset_indices_row.addWidget(QtWidgets.QLabel("Driver Indices:"))
        offset_indices_row.addWidget(self.surf_indices_field)
        offset_indices_row.addWidget(auto_detect_indices_btn)
        surf_layout.addLayout(offset_indices_row)

        self.surf_region_combo.currentTextChanged.connect(lambda text: self.auto_detect_indices())

        create_surf_btn = QtWidgets.QPushButton("Create Surface Rig With Drivers")
        create_surf_btn.setToolTip(
            "Generate a lofted surface and follicle-driven secondary control setup for facial regions.")
        create_surf_btn.clicked.connect(self.create_surface_rig_with_drivers)

        surf_layout.addWidget(create_surf_btn)
        self.rig_layout.addWidget(surf_group)

        # ------------------------------------------------------------
        # Space Switch Section
        # ------------------------------------------------------------
        self.rig_layout.addSpacing(20)

        space_group = QtWidgets.QGroupBox("Space Switch")
        space_layout = QtWidgets.QVBoxLayout(space_group)

        self.space_switch_orient_rb = QtWidgets.QRadioButton("Orient")
        self.space_switch_orient_rb.setToolTip(
            "Use an orientConstraint for space switching (changes rotation space only).")
        self.space_switch_parent_rb = QtWidgets.QRadioButton("Parent")
        self.space_switch_parent_rb.setToolTip(
            "Use a parentConstraint for space switching (changes translation and rotation spaces).")
        self.space_switch_orient_rb.setChecked(True)

        rb_row = QtWidgets.QHBoxLayout()
        rb_row.addWidget(self.space_switch_orient_rb)
        rb_row.addWidget(self.space_switch_parent_rb)
        rb_row.addStretch()

        create_space_switch_btn = QtWidgets.QPushButton("Create Space Switch")
        create_space_switch_btn.setToolTip("Build a custom space switch connection for a control group target.")
        create_space_switch_btn.clicked.connect(self.create_space_switch)

        space_layout.addLayout(rb_row)
        space_layout.addWidget(create_space_switch_btn)

        self.rig_layout.addWidget(space_group)

        # ------------------------------------------------------------
        # Skinning Section
        # ------------------------------------------------------------
        self.rig_layout.addSpacing(20)

        self.skin_group = QtWidgets.QGroupBox("Skinning Tools")
        skin_layout = QtWidgets.QVBoxLayout(self.skin_group)

        export_skin_btn = QtWidgets.QPushButton("Export Skin Weights")
        export_skin_btn.setToolTip("Export the skin weights of all selected skinned meshes to JSON files.")
        import_skin_btn = QtWidgets.QPushButton("Import Skin Weights")
        import_skin_btn.setToolTip(
            "Import skin weights to matching meshes without moving reverse-foot helpers."
        )
        self.allow_skin_topology_mismatch_checkbox = QtWidgets.QCheckBox(
            "Override vertex-count mismatch"
        )
        self.allow_skin_topology_mismatch_checkbox.setChecked(False)
        self.allow_skin_topology_mismatch_checkbox.setToolTip(
            "Opt in to index-based skin import when vertex counts differ. "
            "Shared vertex indices are imported; extra target vertices copy "
            "weights from their nearest connected imported vertex. Leave "
            "disabled for unrelated topology."
        )
        transfer_skin_btn = QtWidgets.QPushButton("Transfer Skin Weights")
        transfer_skin_btn.setToolTip(
            "Transfer skin weights from selected source mesh(es) to the last selected target mesh. The target must not already have a skinCluster.")

        export_skin_btn.clicked.connect(self.export_skin_weights)
        import_skin_btn.clicked.connect(self.import_skin_weights)
        transfer_skin_btn.clicked.connect(self.transfer_skin_weights_from_selection)

        spatial_settings = QtWidgets.QGridLayout()
        self.spatial_smooth_radius = QtWidgets.QDoubleSpinBox()
        self.spatial_smooth_radius.setDecimals(3)
        self.spatial_smooth_radius.setRange(0.001, 1000000.0)
        self.spatial_smooth_radius.setValue(1.0)
        self.spatial_smooth_radius.setToolTip(
            "World-space radius for the optional paint brush. Automatic whole-mesh smoothing chooses its own radius."
        )
        self.spatial_smooth_iterations = QtWidgets.QSpinBox()
        self.spatial_smooth_iterations.setRange(1, 50)
        self.spatial_smooth_iterations.setValue(4)
        self.spatial_smooth_strength = QtWidgets.QDoubleSpinBox()
        self.spatial_smooth_strength.setRange(0.01, 1.0)
        self.spatial_smooth_strength.setSingleStep(0.05)
        self.spatial_smooth_strength.setValue(0.45)
        self.spatial_smooth_max_influences = QtWidgets.QSpinBox()
        self.spatial_smooth_max_influences.setRange(1, 32)
        self.spatial_smooth_max_influences.setValue(8)
        self.spatial_smooth_normal_angle = QtWidgets.QDoubleSpinBox()
        self.spatial_smooth_normal_angle.setRange(0.0, 180.0)
        self.spatial_smooth_normal_angle.setValue(75.0)
        self.spatial_smooth_normal_angle.setSuffix("°")
        self.spatial_smooth_normal_angle.setToolTip(
            "Maximum normal difference for sharing weights; lower values prevent bleeding across folded surfaces."
        )
        self.spatial_smooth_max_neighbors = QtWidgets.QSpinBox()
        self.spatial_smooth_max_neighbors.setRange(2, 256)
        self.spatial_smooth_max_neighbors.setValue(64)
        self.spatial_smooth_max_neighbors.setToolTip(
            "Maximum nearby surface samples per vertex. This keeps very dense meshes responsive."
        )
        self.spatial_smooth_cross_region = QtWidgets.QDoubleSpinBox()
        self.spatial_smooth_cross_region.setRange(0.0, 0.49)
        self.spatial_smooth_cross_region.setSingleStep(0.05)
        self.spatial_smooth_cross_region.setValue(0.10)
        self.spatial_smooth_cross_region.setToolTip(
            "Minimum share reserved for nearby different weight regions. Increase for a stronger visible blend."
        )
        spatial_settings.addWidget(QtWidgets.QLabel("Brush Radius:"), 0, 0)
        spatial_settings.addWidget(self.spatial_smooth_radius, 0, 1)
        spatial_settings.addWidget(QtWidgets.QLabel("Iterations:"), 0, 2)
        spatial_settings.addWidget(self.spatial_smooth_iterations, 0, 3)
        spatial_settings.addWidget(QtWidgets.QLabel("Strength:"), 1, 0)
        spatial_settings.addWidget(self.spatial_smooth_strength, 1, 1)
        spatial_settings.addWidget(QtWidgets.QLabel("Max Influences:"), 1, 2)
        spatial_settings.addWidget(self.spatial_smooth_max_influences, 1, 3)
        spatial_settings.addWidget(QtWidgets.QLabel("Normal Gate:"), 2, 0)
        spatial_settings.addWidget(self.spatial_smooth_normal_angle, 2, 1)
        spatial_settings.addWidget(QtWidgets.QLabel("Neighbor Limit:"), 2, 2)
        spatial_settings.addWidget(self.spatial_smooth_max_neighbors, 2, 3)
        spatial_settings.addWidget(QtWidgets.QLabel("Cross-Region Mix:"), 3, 0)
        spatial_settings.addWidget(self.spatial_smooth_cross_region, 3, 1)

        spatial_smooth_btn = QtWidgets.QPushButton("Auto Hammer Weight Spikes")
        spatial_smooth_btn.setToolTip(
            "Find isolated weight discontinuities and repair only those vertices using connected-neighbor consensus. Preserves coherent gradients to avoid noodle-like deformation."
        )
        spatial_smooth_btn.clicked.connect(self.auto_hammer_weight_spikes)
        spatial_full_smooth_btn = QtWidgets.QPushButton("Auto Smooth Whole Mesh / Selected Verts")
        spatial_full_smooth_btn.setToolTip(
            "Smooth the entire selected mesh, or only the selected vertices when component vertices are selected. Uses connected surface flow with spatial gap bridging."
        )
        spatial_full_smooth_btn.clicked.connect(self.smooth_skin_weights_spatially)
        brush_row = QtWidgets.QHBoxLayout()
        spatial_brush_btn = QtWidgets.QPushButton("Activate Surface Smooth Brush")
        spatial_brush_btn.setToolTip(
            "Paint topology-independent skin smoothing on the visible surface. Hold B and drag to resize."
        )
        spatial_brush_btn.clicked.connect(self.activate_spatial_skin_smooth_brush)
        spatial_brush_exit_btn = QtWidgets.QPushButton("Exit Brush")
        spatial_brush_exit_btn.clicked.connect(self.deactivate_spatial_skin_smooth_brush)
        brush_row.addWidget(spatial_brush_btn)
        brush_row.addWidget(spatial_brush_exit_btn)

        skin_layout.addWidget(export_skin_btn)
        skin_layout.addWidget(import_skin_btn)
        skin_layout.addWidget(self.allow_skin_topology_mismatch_checkbox)
        skin_layout.addWidget(transfer_skin_btn)
        skin_layout.addSpacing(8)
        skin_layout.addLayout(spatial_settings)
        skin_layout.addWidget(spatial_smooth_btn)
        skin_layout.addWidget(spatial_full_smooth_btn)
        skin_layout.addLayout(brush_row)

        if self.host_mode != "maya":
            self.allow_skin_topology_mismatch_checkbox.setEnabled(False)
            spatial_smooth_btn.setEnabled(False)
            spatial_full_smooth_btn.setEnabled(False)
            spatial_brush_btn.setEnabled(False)
            spatial_brush_exit_btn.setEnabled(False)
            spatial_smooth_btn.setToolTip(
                "Surface-spatial smoothing currently requires live Maya mesh vertex and skinCluster data."
            )
            spatial_full_smooth_btn.setToolTip(
                "Skin-weight smoothing currently requires live Maya mesh vertex and skinCluster data."
            )

        # Constructed here to keep the existing callbacks/settings together;
        # _build_skinning_tab reparents the complete panel into its own tab.
        self.rig_layout.addWidget(self.skin_group)

        # ------------------------------------------------------------
        # Joint Placement Section
        # ------------------------------------------------------------
        self.rig_layout.addSpacing(20)
        placement_group = QtWidgets.QGroupBox("Joint Placement")
        placement_layout = QtWidgets.QVBoxLayout(placement_group)

        template_form = QtWidgets.QFormLayout()
        self.rig_template_path_field = QtWidgets.QLineEdit(rig_template.DEFAULT_BIPED_RIG_TEMPLATE)
        self.rig_template_path_field.setToolTip("Path to the biped rig template scene that includes the RFL joints.")
        template_path_btn = QtWidgets.QPushButton("Select")
        template_path_btn.setToolTip("Choose a Maya .ma/.mb rig template file.")
        template_path_btn.clicked.connect(self.pick_rig_template_path)
        template_path_row = QtWidgets.QHBoxLayout()
        template_path_row.addWidget(self.rig_template_path_field)
        template_path_row.addWidget(template_path_btn)
        template_form.addRow("Biped Template:", template_path_row)

        self.quadruped_template_path_field = QtWidgets.QLineEdit(
            rig_template.DEFAULT_QUADRUPED_RIG_TEMPLATE
        )
        self.quadruped_template_path_field.setToolTip(
            "Path to a four-legged Maya skeleton template with quadruped role metadata."
        )
        quadruped_template_path_btn = QtWidgets.QPushButton("Select")
        quadruped_template_path_btn.setToolTip("Choose a quadruped Maya .ma/.mb template.")
        quadruped_template_path_btn.clicked.connect(self.pick_quadruped_rig_template_path)
        quadruped_template_path_row = QtWidgets.QHBoxLayout()
        quadruped_template_path_row.addWidget(self.quadruped_template_path_field)
        quadruped_template_path_row.addWidget(quadruped_template_path_btn)
        template_form.addRow("Quadruped Template:", quadruped_template_path_row)

        self.rig_template_namespace_field = QtWidgets.QLineEdit("")
        self.rig_template_namespace_field.setToolTip("Optional namespace for referencing or importing the template.")
        template_form.addRow("Namespace:", self.rig_template_namespace_field)
        placement_layout.addLayout(template_form)

        template_btn_row = QtWidgets.QHBoxLayout()
        import_template_btn = QtWidgets.QPushButton("Import Biped Template")
        import_template_btn.setToolTip("Import the studio biped template into the current Maya scene and report RFL joints.")
        import_template_btn.clicked.connect(lambda: self.load_biped_rig_template(reference=False))
        reference_template_btn = QtWidgets.QPushButton("Reference Biped Template")
        reference_template_btn.setToolTip("Reference the studio biped template into the current Maya scene and report RFL joints.")
        reference_template_btn.clicked.connect(lambda: self.load_biped_rig_template(reference=True))
        template_btn_row.addWidget(import_template_btn)
        template_btn_row.addWidget(reference_template_btn)
        placement_layout.addLayout(template_btn_row)

        quadruped_template_btn_row = QtWidgets.QHBoxLayout()
        import_quadruped_template_btn = QtWidgets.QPushButton("Import Quadruped Template")
        import_quadruped_template_btn.setToolTip(
            "Import a validated four-legged skeleton template into the current Maya scene."
        )
        import_quadruped_template_btn.clicked.connect(
            lambda: self.load_quadruped_rig_template(reference=False)
        )
        reference_quadruped_template_btn = QtWidgets.QPushButton("Reference Quadruped Template")
        reference_quadruped_template_btn.setToolTip(
            "Reference a validated four-legged skeleton template into the current Maya scene."
        )
        reference_quadruped_template_btn.clicked.connect(
            lambda: self.load_quadruped_rig_template(reference=True)
        )
        quadruped_template_btn_row.addWidget(import_quadruped_template_btn)
        quadruped_template_btn_row.addWidget(reference_quadruped_template_btn)
        placement_layout.addLayout(quadruped_template_btn_row)

        quadruped_placement_row = QtWidgets.QHBoxLayout()
        fit_quadruped_btn = QtWidgets.QPushButton("Fit Quadruped Joints to Selected Mesh")
        fit_quadruped_btn.setToolTip(
            "Place the imported quadruped skeleton, including eyes and ears, from the "
            "selected body mesh. This uses the separate quadruped placer; inspect the "
            "result before rigging."
        )
        fit_quadruped_btn.clicked.connect(self.fit_quadruped_joints_to_selected_mesh)
        quadruped_placement_row.addWidget(fit_quadruped_btn)
        placement_layout.addLayout(quadruped_placement_row)

        placement_btn_row = QtWidgets.QHBoxLayout()
        preview_placement_btn = QtWidgets.QPushButton("Preview Joint Placement")
        preview_placement_btn.setToolTip(
            "Analyze the selected mesh and create color-coded placement guides without creating joints."
        )
        preview_placement_btn.clicked.connect(self.preview_selected_joint_placement)
        fit_template_btn = QtWidgets.QPushButton("Fit Mapped Skeleton / Default Template")
        fit_template_btn.setToolTip(
            "Fit the active Rig Mapping hierarchy when mapped joints exist; otherwise load and fit the 280-joint studio template."
        )
        fit_template_btn.clicked.connect(self.fit_template_to_selected_mesh)
        placement_btn_row.addWidget(preview_placement_btn)
        placement_btn_row.addWidget(fit_template_btn)
        placement_layout.addLayout(placement_btn_row)

        regression_btn_row = QtWidgets.QHBoxLayout()
        capture_baseline_btn = QtWidgets.QPushButton("Capture Approved Baseline")
        capture_baseline_btn.setToolTip(
            "Save normalized golden joint positions from the selected mesh and approved fitted skeleton."
        )
        capture_baseline_btn.clicked.connect(self.capture_joint_placement_baseline)
        validate_baseline_btn = QtWidgets.QPushButton("Validate Selected Placement")
        validate_baseline_btn.setToolTip(
            "Compare the selected mesh's proposed placement with a golden baseline without changing the skeleton."
        )
        validate_baseline_btn.clicked.connect(self.validate_joint_placement_baseline)
        run_regression_btn = QtWidgets.QPushButton("Run Placement Regression Suite")
        run_regression_btn.setToolTip(
            "Run every manifest case in a separate Maya batch process and write a JSON report."
        )
        run_regression_btn.clicked.connect(self.run_joint_placement_regression_suite)
        regression_btn_row.addWidget(capture_baseline_btn)
        regression_btn_row.addWidget(validate_baseline_btn)
        regression_btn_row.addWidget(run_regression_btn)
        placement_layout.addLayout(regression_btn_row)
        atlas_update_btn = QtWidgets.QPushButton("Update Reference Atlas")
        atlas_update_btn.setToolTip("Recapture missing training features in a separate Maya process and stage a candidate model. Live atlas is unchanged.")
        atlas_update_btn.clicked.connect(self.update_reference_atlas)
        atlas_update_btn.setEnabled(self.host_mode == "maya")
        placement_layout.addWidget(atlas_update_btn)
        self._atlas_update_button = atlas_update_btn
        self._atlas_progress_label = QtWidgets.QLabel("Atlas update idle")
        self._atlas_progress_label.setWordWrap(True)
        placement_layout.addWidget(self._atlas_progress_label)
        self._atlas_progress_bar = QtWidgets.QProgressBar()
        self._atlas_progress_bar.setRange(0, 1)
        self._atlas_progress_bar.setValue(0)
        placement_layout.addWidget(self._atlas_progress_bar)
        self._atlas_progress_log = QtWidgets.QPlainTextEdit()
        self._atlas_progress_log.setReadOnly(True)
        self._atlas_progress_log.setMaximumHeight(130)
        self._atlas_progress_log.document().setMaximumBlockCount(300)
        self._atlas_progress_log.hide()
        placement_layout.addWidget(self._atlas_progress_log)
        atlas_stats_btn = QtWidgets.QPushButton("Atlas & ML Statistics")
        atlas_stats_btn.clicked.connect(self.show_atlas_statistics)
        atlas_stats_btn.setEnabled(self.host_mode == "maya")
        placement_layout.addWidget(atlas_stats_btn)


        if self.host_mode != "maya":
            import_template_btn.setText("Load TC Biped Template")
            import_template_btn.setToolTip("Instantiate the selected TC-native skeleton template in this scene.")
            reference_template_btn.hide()
            import_quadruped_template_btn.setText("Load TC Quadruped Template")
            import_quadruped_template_btn.setToolTip("Load four leg chains, paws, reverse-foot guides and facial joints.")
            reference_quadruped_template_btn.hide()
            self.quadruped_template_path_field.setToolTip("Portable TC quadruped skeleton with four leg chains.")
            quadruped_template_path_btn.setToolTip("Choose a TC quadruped .tcrig.json skeleton template.")
            template_path_btn.setToolTip("Choose the studio biped .ma or a TC .tcrig.json template.")
            self.rig_template_path_field.setToolTip("Use the studio biped when available, or choose a portable TC template.")
            self.rig_template_namespace_field.setToolTip("Optional namespace for loading another template instance.")
            fit_template_btn.setText("Fit Mapped Skeleton")
            fit_quadruped_btn.setText("Fit Mapped Quadruped Body")
            capture_baseline_btn.setEnabled(False)
            validate_baseline_btn.setEnabled(False)
            run_regression_btn.setEnabled(False)
            preview_placement_btn.setToolTip("Preview world positions for mapped body joints on one closed TC mesh.")
            fit_template_btn.setToolTip("Fit the mapped body to one closed TC mesh. Select joints to limit the fit.")
            fit_quadruped_btn.setToolTip("Fit the mapped quadruped body using closed mesh sections. Paws and tails require separate review.")

        self.rig_layout.addWidget(placement_group)
        self.adjustment_panel = None
        if MAYA_HOST and self.host_mode == "maya":
            from maya_tools.Rigging.mocap.joint_adjustment_ui import AdjustmentPanel
            self.adjustment_panel = AdjustmentPanel(self)
            self.rig_layout.addWidget(self.adjustment_panel)

        # ------------------------------------------------------------
        # Full Rig Actions Section
        # ------------------------------------------------------------
        self.rig_layout.addSpacing(20)
        actions_group = QtWidgets.QGroupBox("Full Rig Actions")
        actions_layout = QtWidgets.QVBoxLayout(actions_group)

        # 1. Create Rig Mapping & Build Full Rig Buttons
        mapping_btn = QtWidgets.QPushButton("Create Rig Mapping")
        mapping_btn.setToolTip("Synchronize and cache the active HumanIK body and face mapping settings.")
        mapping_btn.setStyleSheet(
            "background-color: #3b825c; color: white; font-weight: bold; font-size: 11pt; height: 28px;")
        mapping_btn.clicked.connect(self.create_rig_mapping)
        actions_layout.addWidget(mapping_btn)
        self.rig_mapping_button = mapping_btn
        self.quadruped_mapping_status_label = QtWidgets.QLabel("")
        self.quadruped_mapping_status_label.setWordWrap(True)
        self.quadruped_mapping_status_label.setTextInteractionFlags(
            QtCore.Qt.TextSelectableByMouse
        )
        self.quadruped_mapping_status_label.setStyleSheet(
            "color: #8fc7a5; margin: 2px 4px 6px 4px;"
        )
        self.quadruped_mapping_status_label.hide()
        actions_layout.addWidget(self.quadruped_mapping_status_label)

        self.snap_rfl_checkbox = QtWidgets.QCheckBox(
            "Snap RFL helpers during T-pose"
        )
        self.snap_rfl_checkbox.setChecked(True)
        self.snap_rfl_checkbox.setToolTip(
            "Fit reverse-foot heel and bank pivots when you explicitly run Set T-Pose."
        )
        actions_layout.addWidget(self.snap_rfl_checkbox)

        shoe_mesh_row = QtWidgets.QHBoxLayout()
        shoe_mesh_label = QtWidgets.QLabel("Footwear mesh(es) (optional):")
        shoe_mesh_label.setToolTip(
            "Select one shoe mesh containing both shoes, or select separate left and right shoe meshes."
        )
        shoe_mesh_row.addWidget(shoe_mesh_label)
        self.rfl_shoe_mesh_field = QtWidgets.QLineEdit()
        self.rfl_shoe_mesh_field.setPlaceholderText(
            "Use selected shoe mesh(es) to fit heel and bank pivots"
        )
        self.rfl_shoe_mesh_field.setToolTip(
            "Optional mesh transform(s) for footwear-aware heel, inner-bank, and outer-bank placement. "
            "Leave blank to use the mapped body mesh. Separate meshes with semicolons."
        )
        shoe_mesh_row.addWidget(self.rfl_shoe_mesh_field, 1)
        select_shoe_mesh_btn = QtWidgets.QPushButton("Use Selected")
        select_shoe_mesh_btn.setToolTip(
            "Use the selected mesh transform(s) as footwear for RFL pivot fitting."
        )
        select_shoe_mesh_btn.clicked.connect(self.set_rfl_shoe_mesh_from_selection)
        shoe_mesh_row.addWidget(select_shoe_mesh_btn)
        clear_shoe_mesh_btn = QtWidgets.QPushButton("Clear")
        clear_shoe_mesh_btn.setToolTip(
            "Clear the footwear override and let RFL fitting use the mapped body mesh."
        )
        clear_shoe_mesh_btn.clicked.connect(self.rfl_shoe_mesh_field.clear)
        shoe_mesh_row.addWidget(clear_shoe_mesh_btn)
        actions_layout.addLayout(shoe_mesh_row)
        if self.host_mode != "maya":
            self.snap_rfl_checkbox.setEnabled(False)
            self.rfl_shoe_mesh_field.setEnabled(False)
            select_shoe_mesh_btn.setEnabled(False)
            clear_shoe_mesh_btn.setEnabled(False)

        t_pose_btn = QtWidgets.QPushButton("Set T-Pose")
        t_pose_btn.setToolTip(
            "Align mapped arms and legs; optionally fit reverse-foot helpers using the selected footwear mesh."
        )
        t_pose_btn.clicked.connect(self.set_t_pose_from_mapping)
        actions_layout.addWidget(t_pose_btn)
        self.t_pose_button = t_pose_btn
        if self.host_mode != "maya":
            t_pose_btn.setToolTip(
                "Set the explicit characterization pose through the active DCC scene adapter."
            )

        rig_type_row = QtWidgets.QHBoxLayout()
        rig_type_label = QtWidgets.QLabel("Rig Type:")
        rig_type_label.setToolTip(
            "Biped preserves the established HumanIK workflow. Quadruped builds "
            "the four-legged module plan. Auto chooses from scene topology and metadata."
        )
        rig_type_row.addWidget(rig_type_label)
        self.rig_build_mode_combo = QtWidgets.QComboBox()
        self.rig_build_mode_combo.addItem("Biped (Default)", "biped")
        self.rig_build_mode_combo.addItem("Quadruped", "quadruped")
        self.rig_build_mode_combo.addItem("Auto Detect", "auto")
        self.rig_build_mode_combo.setCurrentIndex(0)
        self.rig_build_mode_combo.setToolTip(rig_type_label.toolTip())
        rig_type_row.addWidget(self.rig_build_mode_combo, 1)
        actions_layout.addLayout(rig_type_row)

        body_btn = QtWidgets.QPushButton("Build Full Rig")
        body_btn.setToolTip(
            "Construct the complete animation control rig using the selected Biped, "
            "Quadruped, or Auto Detect module workflow."
        )
        body_btn.setStyleSheet(
            "background-color: #1a4d1a; color: white; font-weight: bold; font-size: 12pt; height: 30px;")
        body_btn.clicked.connect(self.build_full_rig)
        actions_layout.addWidget(body_btn)
        self.full_rig_build_button = body_btn

        def update_build_button_for_rig_type():
            mode = str(self.rig_build_mode_combo.currentData() or "biped")
            body_btn.setText({
                "biped": "Build Full Biped Rig",
                "quadruped": "Build Quadruped Modules",
                "auto": "Build Auto-Detected Rig",
            }.get(mode, "Build Full Biped Rig"))
            self._update_rig_module_catalog(mode)

        self.rig_build_mode_combo.currentIndexChanged.connect(
            update_build_button_for_rig_type
        )
        update_build_button_for_rig_type()

        remove_rig_btn = QtWidgets.QPushButton("Remove Full Rig")
        remove_rig_btn.setToolTip(
            "Teardown the control rig setup, delete constraints/pads, and restore default skeletons.")
        remove_rig_btn.setStyleSheet(
            "background-color: #8a1a1a; color: white; font-weight: bold; font-size: 12pt; height: 30px;")
        remove_rig_btn.clicked.connect(self.remove_full_rig)
        actions_layout.addWidget(remove_rig_btn)

        store_load_row = QtWidgets.QHBoxLayout()
        global_store_btn = QtWidgets.QPushButton("Store Connections & Switches")
        global_store_btn.setToolTip(
            "Capture and cache all custom parent constraints and space switch states on the controls.")
        global_store_btn.setStyleSheet("background-color: #3b5b82; color: white; font-weight: bold;")
        global_store_btn.clicked.connect(self.store_all_face_connections)

        load_selection_btn = QtWidgets.QPushButton("Load From Selection")
        load_selection_btn.setToolTip("Quickly select parent and target settings using the active scene selection.")
        load_selection_btn.setStyleSheet("background-color: #5c5c5c; color: white; font-weight: bold;")
        load_selection_btn.clicked.connect(self.load_settings_from_selection)

        refresh_details_btn = QtWidgets.QPushButton("↻ Refresh Module Details")
        refresh_details_btn.setToolTip(
            "Query the scene to update the status and parent connection fields for all modules.")
        refresh_details_btn.setStyleSheet("background-color: #4a4a2a; color: #ddcc66; font-weight: bold;")
        refresh_details_btn.clicked.connect(self._refresh_all_module_details)

        store_load_row.addWidget(global_store_btn)
        store_load_row.addWidget(load_selection_btn)
        store_load_row.addWidget(refresh_details_btn)
        actions_layout.addLayout(store_load_row)

        self.rig_layout.addWidget(actions_group)

        # ------------------------------------------------------------
        # Body Modules Setup Section
        # ------------------------------------------------------------
        self.rig_layout.addSpacing(20)
        body_modules_group = QtWidgets.QGroupBox("Body Modules Setup (Granular Controls)")
        self._body_modules_group = body_modules_group
        body_modules_layout = QtWidgets.QVBoxLayout(body_modules_group)

        body_form = QtWidgets.QFormLayout()
        self.body_parent_field = QtWidgets.QLineEdit()
        self.body_parent_field.setPlaceholderText("e.g. clavicle_ctrl / pelvis_ctrl (Optional)")
        self.body_parent_field.setToolTip(
            "Optional: Parent control for body modules. If left empty, resolves to optimal scene defaults.")
        body_parent_btn = QtWidgets.QPushButton("Select")
        body_parent_btn.setToolTip("Map selected viewport node as the parent control for body modules.")
        body_parent_btn.clicked.connect(lambda: self._pick_parent(self.body_parent_field))
        body_parent_row = QtWidgets.QHBoxLayout()
        body_parent_row.addWidget(self.body_parent_field)
        body_parent_row.addWidget(body_parent_btn)
        body_form.addRow("Parent Control:", body_parent_row)
        body_modules_layout.addLayout(body_form)
        body_modules_layout.addSpacing(5)

        body_grid = QtWidgets.QGridLayout()
        body_grid.setHorizontalSpacing(10)
        body_grid.setVerticalSpacing(5)
        body_grid.addWidget(QtWidgets.QLabel("<b>Module Name</b>"), 0, 0)
        body_grid.addWidget(QtWidgets.QLabel("<b>Create Setup</b>"), 0, 1)
        body_grid.addWidget(QtWidgets.QLabel("<b>Remove Setup</b>"), 0, 2)
        body_grid.setColumnStretch(3, 3)

        body_list = [
            ("Root / Origin", "root"),
            ("Pelvis & Hips", "pelvis"),
            ("Spine", "spine"),
            ("Left Clavicle", "l_clavicle"),
            ("Right Clavicle", "r_clavicle"),
            ("Neck", "neck"),
            ("Head", "head"),
            ("Left Arm", "l_arm"),
            ("Right Arm", "r_arm"),
            ("Left Leg", "l_leg"),
            ("Right Leg", "r_leg")
        ]
        for idx, (label_text, m_id) in enumerate(body_list, start=1):
            lbl_layout = QtWidgets.QHBoxLayout()
            lbl_layout.setContentsMargins(0, 0, 0, 0)

            toggle_btn = QtWidgets.QToolButton()
            toggle_btn.setText("▶")
            toggle_btn.setFixedSize(16, 16)
            toggle_btn.setStyleSheet("border: none; font-weight: bold; color: #aaaaaa;")

            sel_btn = QtWidgets.QPushButton("⌖")
            sel_btn.setFixedSize(20, 20)
            sel_btn.setToolTip(f"Select root control for {label_text}")
            sel_btn.setStyleSheet("border: none; color: #aaaaaa; font-weight: bold;")
            sel_btn.clicked.connect(lambda checked=False, m=label_text: self._select_module_root(m))

            status_lbl = QtWidgets.QLabel("●")
            status_lbl.setFixedWidth(14)
            status_lbl.setStyleSheet("color: #555555; font-size: 10pt;")
            status_lbl.setToolTip("Module build status: green (built), gray (unbuilt/removed).")

            lbl = QtWidgets.QLabel(label_text)
            lbl.setStyleSheet("font-weight: bold;")

            lbl_layout.addWidget(toggle_btn)
            lbl_layout.addWidget(sel_btn)
            lbl_layout.addWidget(status_lbl)
            lbl_layout.addWidget(lbl)
            lbl_layout.addStretch()
            lbl_container = QtWidgets.QWidget()
            lbl_container.setLayout(lbl_layout)

            c_btn = QtWidgets.QPushButton("Create")
            c_btn.setToolTip(f"Build the {label_text} module setup.")
            c_btn.setStyleSheet("background-color: #2e6930; color: white; font-weight: bold;")
            c_btn.clicked.connect(lambda checked=False, m=label_text: self.create_body_module_setup(m))
            self.module_create_buttons[label_text] = c_btn
            r_btn = QtWidgets.QPushButton("Remove")
            r_btn.setToolTip(f"Remove the {label_text} module setup.")
            r_btn.setStyleSheet("background-color: #7d2a2a; color: white; font-weight: bold;")
            r_btn.clicked.connect(lambda checked=False, m=label_text: self.remove_body_module_setup(m))
            self.module_remove_buttons[label_text] = r_btn

            detail_widget = self._make_module_detail_widget(label_text, status_lbl)

            toggle_btn.clicked.connect(
                lambda checked=False, tw=detail_widget, tb=toggle_btn:
                (tw.setVisible(not tw.isVisible()), tb.setText("▼" if tw.isVisible() else "▶"))
            )

            row = idx * 2
            body_grid.addWidget(lbl_container, row, 0)
            body_grid.addWidget(c_btn, row, 1)
            body_grid.addWidget(r_btn, row, 2)
            body_grid.addWidget(detail_widget, row + 1, 0, 1, 3)

        self._biped_body_modules_widget = QtWidgets.QWidget()
        self._biped_body_modules_widget.setLayout(body_grid)
        body_modules_layout.addWidget(self._biped_body_modules_widget)

        self._quadruped_body_modules_widget = QtWidgets.QWidget()
        self._quadruped_body_modules_layout = QtWidgets.QVBoxLayout(
            self._quadruped_body_modules_widget
        )
        self._quadruped_body_modules_layout.setContentsMargins(0, 0, 0, 0)
        self._quadruped_body_modules_widget.hide()
        body_modules_layout.addWidget(self._quadruped_body_modules_widget)

        additional_header = QtWidgets.QLabel("<b>Additional Rig Systems</b>")
        additional_header.setToolTip(
            "Tool-authored added modules and user-authored systems retained across full rig rebuilds."
        )
        body_modules_layout.addSpacing(8)
        body_modules_layout.addWidget(additional_header)
        self._additional_systems_container = QtWidgets.QWidget()
        self._additional_systems_layout = QtWidgets.QVBoxLayout(
            self._additional_systems_container
        )
        self._additional_systems_layout.setContentsMargins(16, 0, 0, 0)
        self._additional_systems_layout.setSpacing(3)
        body_modules_layout.addWidget(self._additional_systems_container)
        self.rig_layout.addWidget(body_modules_group)

        # ------------------------------------------------------------
        # Face Modules Setup Section
        # ------------------------------------------------------------
        self.rig_layout.addSpacing(20)
        face_modules_group = QtWidgets.QGroupBox("Face Modules Setup (Granular Controls)")
        self._face_modules_group = face_modules_group
        face_modules_layout = QtWidgets.QVBoxLayout(face_modules_group)

        face_form = QtWidgets.QFormLayout()
        self.module_parent_field = QtWidgets.QLineEdit("head1_ctrl")
        self.module_parent_field.setToolTip(
            "Optional: Parent control for face modules (e.g. head1_ctrl). If left empty, resolves to optimal scene defaults.")
        face_parent_btn = QtWidgets.QPushButton("Select")
        face_parent_btn.setToolTip("Map selected viewport node as parent control for face modules.")
        face_parent_btn.clicked.connect(lambda: self._pick_parent(self.module_parent_field))
        face_parent_row = QtWidgets.QHBoxLayout()
        face_parent_row.addWidget(self.module_parent_field)
        face_parent_row.addWidget(face_parent_btn)
        face_form.addRow("Parent Control:", face_parent_row)

        self.module_jaw_ctrl_field = QtWidgets.QLineEdit("jaw_ctrl")
        self.module_jaw_ctrl_field.setToolTip("Name of the jaw control node (e.g. jaw_ctrl).")
        face_jaw_btn = QtWidgets.QPushButton("Select")
        face_jaw_btn.setToolTip("Map selected viewport node as jaw control.")
        face_jaw_btn.clicked.connect(lambda: self._pick_parent(self.module_jaw_ctrl_field))
        face_jaw_row = QtWidgets.QHBoxLayout()
        face_jaw_row.addWidget(self.module_jaw_ctrl_field)
        face_jaw_row.addWidget(face_jaw_btn)
        face_form.addRow("Jaw Control:", face_jaw_row)

        self.module_jaw_jnt_field = QtWidgets.QLineEdit("jaw")
        self.module_jaw_jnt_field.setToolTip("Name of the jaw joint node (e.g. jaw).")
        face_jaw_jnt_btn = QtWidgets.QPushButton("Select")
        face_jaw_jnt_btn.setToolTip("Map selected viewport node as jaw joint.")
        face_jaw_jnt_btn.clicked.connect(lambda: self._pick_parent(self.module_jaw_jnt_field))
        face_jaw_jnt_row = QtWidgets.QHBoxLayout()
        face_jaw_jnt_row.addWidget(self.module_jaw_jnt_field)
        face_jaw_jnt_row.addWidget(face_jaw_jnt_btn)
        face_form.addRow("Jaw Joint:", face_jaw_jnt_row)
        face_modules_layout.addLayout(face_form)
        face_modules_layout.addSpacing(5)

        face_grid = QtWidgets.QGridLayout()
        face_grid.setHorizontalSpacing(10)
        face_grid.setVerticalSpacing(5)
        face_grid.addWidget(QtWidgets.QLabel("<b>Module Name</b>"), 0, 0)
        face_grid.addWidget(QtWidgets.QLabel("<b>Create Setup</b>"), 0, 1)
        face_grid.addWidget(QtWidgets.QLabel("<b>Remove Setup</b>"), 0, 2)
        face_grid.setColumnStretch(3, 3)

        modules = [
            "Brows (Left)",
            "Brows (Right)",
            "Eyelids (Left)",
            "Eyelids (Right)",
            "Mouth & Lips",
            "Eyes Aim",
            "Tongue",
            "Teeth",
            "Other Face Joints"
        ]
        for idx, label_text in enumerate(modules, start=1):
            lbl_layout = QtWidgets.QHBoxLayout()
            lbl_layout.setContentsMargins(0, 0, 0, 0)

            toggle_btn = QtWidgets.QToolButton()
            toggle_btn.setText("▶")
            toggle_btn.setFixedSize(16, 16)
            toggle_btn.setStyleSheet("border: none; font-weight: bold; color: #aaaaaa;")

            sel_btn = QtWidgets.QPushButton("⌖")
            sel_btn.setFixedSize(20, 20)
            sel_btn.setToolTip(f"Select root control for {label_text}")
            sel_btn.setStyleSheet("border: none; color: #aaaaaa; font-weight: bold;")
            sel_btn.clicked.connect(lambda checked=False, m=label_text: self._select_module_root(m))

            status_lbl = QtWidgets.QLabel("●")
            status_lbl.setFixedWidth(14)
            status_lbl.setStyleSheet("color: #555555; font-size: 10pt;")
            status_lbl.setToolTip("Module build status: green (built), gray (unbuilt/removed).")

            lbl = QtWidgets.QLabel(label_text)
            lbl.setStyleSheet("font-weight: bold;")
            lbl_layout.addWidget(toggle_btn)
            lbl_layout.addWidget(sel_btn)
            lbl_layout.addWidget(status_lbl)
            lbl_layout.addWidget(lbl)
            lbl_layout.addStretch()
            lbl_container = QtWidgets.QWidget()
            lbl_container.setLayout(lbl_layout)
            c_btn = QtWidgets.QPushButton("Create")
            c_btn.setToolTip(f"Build the {label_text} face module setup.")
            c_btn.setStyleSheet("background-color: #2e6930; color: white; font-weight: bold;")
            c_btn.clicked.connect(lambda checked=False, m=label_text: self.create_face_module_setup(m))
            self.module_create_buttons[label_text] = c_btn
            r_btn = QtWidgets.QPushButton("Remove")
            r_btn.setToolTip(f"Remove the {label_text} face module setup.")
            r_btn.setStyleSheet("background-color: #7d2a2a; color: white; font-weight: bold;")
            r_btn.clicked.connect(lambda checked=False, m=label_text: self.remove_face_module_setup(m))
            self.module_remove_buttons[label_text] = r_btn

            detail_widget = self._make_module_detail_widget(label_text, status_lbl)

            toggle_btn.clicked.connect(
                lambda checked=False, tw=detail_widget, tb=toggle_btn:
                (tw.setVisible(not tw.isVisible()), tb.setText("▼" if tw.isVisible() else "▶"))
            )

            row = idx * 2
            face_grid.addWidget(lbl_container, row, 0)
            face_grid.addWidget(c_btn, row, 1)
            face_grid.addWidget(r_btn, row, 2)
            face_grid.addWidget(detail_widget, row + 1, 0, 1, 3)

        face_modules_layout.addLayout(face_grid)
        self.rig_layout.addWidget(face_modules_group)

        # The selector is created above the granular sections. Apply it again
        # now that both catalogs exist so Quadruped never displays biped rows.
        self._update_rig_module_catalog(
            str(self.rig_build_mode_combo.currentData() or "biped")
        )

        self.rig_layout.addStretch()

        # ---------- End of Tab ----------

        self.rig_layout.addSpacing(15)
        self.tabs.addTab(scroll_area, "Rigging")

    @staticmethod
    def _default_quadruped_module_catalog():
        """Stable catalog shown even before a role-tagged skeleton is loaded."""
        return [
            {"id": "quadruped_root", "label": "Root / Origin", "kind": "root", "joints": []},
            {"id": "quadruped_spine", "label": "Spine", "kind": "controls", "joints": []},
            {"id": "quadruped_neck_head", "label": "Neck / Head", "kind": "controls", "joints": []},
            {"id": "quadruped_tail", "label": "Tail", "kind": "controls", "joints": []},
            {"id": "front_l_limb", "label": "Left Front Leg", "kind": "ik_fk_limb", "joints": []},
            {"id": "front_r_limb", "label": "Right Front Leg", "kind": "ik_fk_limb", "joints": []},
            {"id": "hind_l_limb", "label": "Left Hind Leg", "kind": "ik_fk_limb", "joints": []},
            {"id": "hind_r_limb", "label": "Right Hind Leg", "kind": "ik_fk_limb", "joints": []},
            {"id": "quadruped_head_features", "label": "Head Features", "kind": "controls", "joints": []},
        ]

    def _scene_quadruped_module_catalog(self):
        try:
            if MAYA_HOST:
                from maya_tools.Rigging import skeleton_detection
                plan = skeleton_detection.quadruped_module_plan()
            else:
                plan = setup_hik.quadruped_module_plan()
            detected = {
                str(module.get("id") or ""): module
                for module in plan.get("modules") or []
            }
            catalog = []
            for fallback in self._default_quadruped_module_catalog():
                catalog.append(detected.pop(fallback["id"], fallback))
            catalog.extend(detected.values())
            return catalog, None
        except Exception as exc:
            return self._default_quadruped_module_catalog(), exc

    def _update_rig_module_catalog(self, requested_mode):
        """Switch granular controls with the rig-type selector."""
        if not hasattr(self, "_biped_body_modules_widget"):
            return
        requested_mode = str(requested_mode or "biped")
        display_mode = requested_mode
        if requested_mode == "auto":
            display_mode = "biped"
            try:
                if MAYA_HOST:
                    from maya_tools.Rigging import skeleton_detection
                    detection = skeleton_detection.detect_scene_skeleton()
                else:
                    detection = setup_hik.detect_scene_skeleton()
                if detection.get("skeleton_type") == "quadruped":
                    display_mode = "quadruped"
            except Exception:
                pass

        quadruped = display_mode == "quadruped"
        self._biped_body_modules_widget.setVisible(not quadruped)
        self._quadruped_body_modules_widget.setVisible(quadruped)
        self._face_modules_group.setVisible(not quadruped)
        self._body_modules_group.setTitle(
            "Quadruped Modules Setup (Granular Controls)"
            if quadruped else "Body Modules Setup (Granular Controls)"
        )
        self.body_parent_field.setPlaceholderText(
            "e.g. origin_ctrl / spine_ctrl (Optional)"
            if quadruped else "e.g. clavicle_ctrl / pelvis_ctrl (Optional)"
        )
        if quadruped:
            self._rebuild_quadruped_module_grid()
            self.rig_mapping_button.setText("Auto-Detect Quadruped Mapping")
            self.t_pose_button.setText("Set Quadruped HIK T-Pose")
            self.t_pose_button.setToolTip(
                "Explicitly flatten the mapped front limbs and align the hind limbs for "
                "HumanIK characterization. Quadruped rig builds do not run this operation."
            )
            self._auto_detect_quadruped_mapping(silent=True)
        else:
            self.rig_mapping_button.setText("Create Rig Mapping")
            self.t_pose_button.setText("Set T-Pose")
            self.t_pose_button.setToolTip(
                "Align mapped arms and legs; optionally fit reverse-foot helpers using the selected footwear mesh."
            )
            self.quadruped_mapping_status_label.hide()

    def _rebuild_quadruped_module_grid(self):
        layout = self._quadruped_body_modules_layout
        self._clear_widget_layout(layout)
        self.quadruped_module_create_buttons.clear()
        self.quadruped_module_remove_buttons.clear()
        self._quadruped_module_status_labels.clear()

        catalog, catalog_error = self._scene_quadruped_module_catalog()
        self._quadruped_module_catalog = catalog
        if catalog_error:
            note = QtWidgets.QLabel(
                "Quadruped skeleton roles are incomplete. The module catalog is "
                "shown, but Create requires a detected role-tagged quadruped."
            )
            note.setWordWrap(True)
            note.setStyleSheet("color: #d6a85f; font-style: italic;")
            note.setToolTip(str(catalog_error))
            layout.addWidget(note)

        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(5)
        grid.addWidget(QtWidgets.QLabel("<b>Quadruped Module</b>"), 0, 0)
        grid.addWidget(QtWidgets.QLabel("<b>Create Setup</b>"), 0, 1)
        grid.addWidget(QtWidgets.QLabel("<b>Remove Setup</b>"), 0, 2)
        grid.setColumnStretch(3, 3)

        try:
            from maya_tools.Rigging import quadruped_rig
            importlib.reload(quadruped_rig)
        except Exception:
            quadruped_rig = None

        for index, module in enumerate(catalog, start=1):
            module_id = str(module.get("id") or "")
            label_text = str(module.get("label") or module_id)
            joints = [str(joint) for joint in module.get("joints") or []]

            label_layout = QtWidgets.QHBoxLayout()
            label_layout.setContentsMargins(0, 0, 0, 0)
            toggle_btn = QtWidgets.QToolButton()
            toggle_btn.setText("▶")
            toggle_btn.setFixedSize(16, 16)
            toggle_btn.setStyleSheet("border: none; font-weight: bold; color: #aaaaaa;")
            select_btn = QtWidgets.QPushButton("⌖")
            select_btn.setFixedSize(20, 20)
            select_btn.setToolTip("Select source joints or generated nodes for {}".format(label_text))
            select_btn.setStyleSheet("border: none; color: #aaaaaa; font-weight: bold;")
            select_btn.clicked.connect(
                lambda checked=False, module_key=module_id: self._select_quadruped_module(module_key)
            )
            status_label = QtWidgets.QLabel("●")
            status_label.setFixedWidth(14)
            built = bool(
                quadruped_rig.module_is_built(module_id)
                if quadruped_rig else create_rig.quadruped_module_is_built(module_id)
            )
            status_label.setStyleSheet(
                "color: #51b765; font-size: 10pt;" if built
                else "color: #555555; font-size: 10pt;"
            )
            name_label = QtWidgets.QLabel(label_text)
            name_label.setStyleSheet("font-weight: bold;")
            label_layout.addWidget(toggle_btn)
            label_layout.addWidget(select_btn)
            label_layout.addWidget(status_label)
            label_layout.addWidget(name_label)
            label_layout.addStretch()
            label_widget = QtWidgets.QWidget()
            label_widget.setLayout(label_layout)

            create_btn = QtWidgets.QPushButton("Create")
            create_btn.setStyleSheet("background-color: #2e6930; color: white; font-weight: bold;")
            minimum_joints = {
                "root": 1,
                "controls": 1,
                "ik_fk_limb": 3,
                "reverse_foot": 6,
            }.get(str(module.get("kind") or "controls"), 1)
            module_available = len(joints) >= minimum_joints
            create_btn.setEnabled(module_available)
            if not module_available:
                create_btn.setToolTip(
                    "This module is visible but cannot build until its quadruped "
                    "role joints are mapped ({}/{} found).".format(
                        len(joints), minimum_joints
                    )
                )
            create_btn.clicked.connect(
                lambda checked=False, module_key=module_id: self.create_quadruped_module_setup(module_key)
            )
            remove_btn = QtWidgets.QPushButton("Remove")
            remove_btn.setStyleSheet("background-color: #7d2a2a; color: white; font-weight: bold;")
            remove_btn.clicked.connect(
                lambda checked=False, module_key=module_id: self.remove_quadruped_module_setup(module_key)
            )

            detail = QtWidgets.QLabel(
                "Module ID: {}\nType: {}\nJoints: {}\nReverse foot: {}".format(
                    module_id,
                    module.get("kind") or "controls",
                    ", ".join(joints) if joints else "waiting for quadruped role detection",
                    (
                        "integrated ({} helpers)".format(len(module.get("rfl_joints") or []))
                        if module.get("kind") == "ik_fk_limb"
                        else "not applicable"
                    ),
                )
            )
            detail.setWordWrap(True)
            detail.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            detail.setStyleSheet("color: #aaaaaa; margin-left: 36px;")
            detail.hide()
            toggle_btn.clicked.connect(
                lambda checked=False, widget=detail, button=toggle_btn: (
                    widget.setVisible(not widget.isVisible()),
                    button.setText("▼" if widget.isVisible() else "▶"),
                )
            )

            row = index * 2
            grid.addWidget(label_widget, row, 0)
            grid.addWidget(create_btn, row, 1)
            grid.addWidget(remove_btn, row, 2)
            grid.addWidget(detail, row + 1, 0, 1, 3)
            self.quadruped_module_create_buttons[module_id] = create_btn
            self.quadruped_module_remove_buttons[module_id] = remove_btn
            self._quadruped_module_status_labels[module_id] = status_label

        layout.addLayout(grid)

    def _select_quadruped_module(self, module_id):
        module = next((
            row for row in self._quadruped_module_catalog
            if row.get("id") == module_id
        ), {})
        if MAYA_HOST:
            from maya_tools.Rigging import quadruped_rig
            candidates = quadruped_rig.module_nodes(module_id) or list(module.get("joints") or [])
        else:
            candidates = list(module.get("joints") or [])
        existing = [node for node in candidates if cmds.objExists(node)]
        if existing:
            cmds.select(existing, replace=True)

    def create_quadruped_module_setup(self, module_id):
        try:
            if MAYA_HOST:
                reload_rig_function_stack(force=True)
                from maya_tools.Rigging import quadruped_rig, skeleton_detection
                importlib.reload(skeleton_detection)
                importlib.reload(quadruped_rig)
                plan = skeleton_detection.quadruped_module_plan()
                result = quadruped_rig.build_quadruped_rig(
                plan=plan, module_ids=[module_id]
                )
            else:
                plan = setup_hik.quadruped_module_plan()
                result = create_rig.build_quadruped_rig(plan=plan, module_ids=[module_id])
            self._rebuild_quadruped_module_grid()
            self._notify_operation(
                "Quadruped Module Created",
                "Built: {}".format(", ".join(result.get("built_modules") or [module_id])),
                "success",
            )
            return result
        except Exception as exc:
            self._notify_operation("Quadruped Module Build Failed", str(exc), "error")
            raise

    def remove_quadruped_module_setup(self, module_id):
        if MAYA_HOST:
            reload_rig_function_stack(force=True)
            from maya_tools.Rigging import quadruped_rig
            importlib.reload(quadruped_rig)
            result = quadruped_rig.remove_quadruped_modules([module_id])
        else:
            result = create_rig.remove_quadruped_modules([module_id])
        self._rebuild_quadruped_module_grid()
        level = "success" if result.get("deleted_count") else "warning"
        self._notify_operation(
            "Quadruped Module Removed",
            "Deleted {} node(s) for {}.".format(result.get("deleted_count", 0), module_id),
            level,
        )
        return result

    def get_space_switch_mode(self):
        return "orient" if self.space_switch_orient_rb.isChecked() else "parent"

    def _get_joint_status_display(self, jnt):
        if not jnt:
            return ""
        if not cmds.objExists(jnt):
            return " (Not in scene)"

        # Check constraints
        relatives = cmds.listRelatives(jnt, children=True, type="constraint") or []
        has_constraint = len(relatives) > 0

        # Check connections
        has_connection = False
        connections = cmds.listConnections(jnt, source=True, destination=False) or []
        for n in connections:
            if not cmds.objExists(n):
                continue
            ct = cmds.objectType(n)
            if "Constraint" in ct or ct in ["blendColors", "multiplyDivide", "plusMinusAverage", "reverse", "condition",
                                            "choice", "animCurve"]:
                has_connection = True
                break

        if not has_connection:
            for attr in ["tx", "ty", "tz", "rx", "ry", "rz", "sx", "sy", "sz"]:
                if cmds.connectionInfo(f"{jnt}.{attr}", isDestination=True):
                    has_connection = True
                    break

        if has_constraint:
            return " [Constrained]"
        if has_connection:
            return " [Connected]"
        return " [Clean]"

    def _update_list_widget(self, list_widget, items):
        """Replace all items in a QListWidget with the given items, appending status color cues."""
        list_widget.clear()
        for jnt in items:
            if not jnt:
                continue
            jnt_clean = jnt.split(" ")[0]
            status = self._get_joint_status_display(jnt_clean)
            item = QtWidgets.QListWidgetItem(jnt_clean + status)
            if "Not in scene" in status:
                item.setForeground(QtGui.QColor("#ff6666"))
            elif "Constrained" in status:
                item.setForeground(QtGui.QColor("#d8b4fe"))  # Sleek purple
            elif "Connected" in status:
                item.setForeground(QtGui.QColor("#fdba74"))  # Warm orange
            else:
                item.setForeground(QtGui.QColor("#86efac"))  # Clean light green
            list_widget.addItem(item)

    def create_space_switch(self):
        sel = cmds.ls(sl=True)

        if len(sel) > 1:
            driven = sel[-1]
            targets = sel[:-1]
            create_rig.create_space_switch(
                driven,
                targets,
                attr_name="space",
                dup_suffix="_spaceTarget",
                constraint_type=self.get_space_switch_mode()
            )

    def create_joints_from_selected_curve(self):
        selection = cmds.ls(selection=True, long=True) or []
        if not selection:
            cmds.warning("Select a curve before creating joints.")
            return

        curve = None
        if self.host_mode == "maya":
            for node in selection:
                if cmds.nodeType(node) == "nurbsCurve":
                    curve = node
                    break
                shapes = cmds.listRelatives(
                    node,
                    shapes=True,
                    noIntermediate=True,
                    type="nurbsCurve",
                    fullPath=True,
                ) or []
                if shapes:
                    curve = node
                    break
        else:
            curve = selection[0]

        if not curve:
            cmds.warning("The selection does not contain a curve.")
            return

        try:
            result = create_rig.create_joints_along_curve(
                curve,
                joint_count=self.curve_joint_count_spin.value(),
                keep_attached=self.curve_joint_keep_attached.isChecked(),
            )
            created = result.get("joints", []) if isinstance(result, dict) else []
            self._notify_operation(
                "Joints Along Curve",
                f"Created {len(created)} evenly spaced joints.",
                "success",
            )
        except Exception as exc:
            self._notify_operation(
                "Joints Along Curve Failed",
                f"Failed to create joints along the curve:\r\n{exc}",
                "error",
            )

    def populate_default_face_map_from_scene(self):
        """Fill default_face_map with scene joints under HIK head reference."""
        self.default_face_map = setup_hik.populate_default_face_map_from_scene(self.default_face_map)

    def assign_face_from_selection(self, list_widget):
        # Get the current selection of joints in Maya
        selection = cmds.ls(sl=True, type="joint") or []

        if not selection:
            cmds.warning("No joints selected. clearing section")

        # Populate the list widget with the selection
        self._update_list_widget(list_widget, selection)

        # Sync the mapping dict immediately so detail panels can reflect changes
        self.create_rig_mapping()
        self._refresh_all_module_details()

    def pick_rig_template_path(self):
        file_filter = "Maya Files (*.ma *.mb);;All Files (*.*)"
        title = "Select Biped Rig Template"
        if self.host_mode != "maya":
            file_filter = "Biped Skeletons (*.tcrig.json *.ma);;JSON Files (*.json);;All Files (*.*)"
            title = "Select TC Biped Skeleton Template"
        path, _filter = QtWidgets.QFileDialog.getOpenFileName(
            self,
            title,
            self.rig_template_path_field.text().strip() or rig_template.DEFAULT_BIPED_RIG_TEMPLATE,
            file_filter,
        )
        if path:
            self.rig_template_path_field.setText(path.replace("\\", "/"))

    def pick_quadruped_rig_template_path(self):
        path, _filter = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select Quadruped Rig Template",
            self.quadruped_template_path_field.text().strip()
            or rig_template.DEFAULT_QUADRUPED_RIG_TEMPLATE,
            ("Maya Files (*.ma *.mb);;All Files (*.*)" if self.host_mode == "maya"
             else "Quadruped Skeletons (*.tcrig.json);;JSON Files (*.json)"),
        )
        if path:
            self.quadruped_template_path_field.setText(path.replace("\\", "/"))

    def load_biped_rig_template(self, reference=False):
        template_path = self.rig_template_path_field.text().strip() or rig_template.DEFAULT_BIPED_RIG_TEMPLATE
        namespace = self.rig_template_namespace_field.text().strip()
        try:
            cmds.undoInfo(openChunk=True, chunkName="Load Biped Rig Template")
            result = rig_template.load_biped_rig_template(
                template_path=template_path,
                namespace=namespace,
                reference=reference,
            )
            if self.host_mode != "maya":
                for slot, row in dict(result.get("joint_map") or {}).items():
                    joint = str((row or {}).get("joint") or "")
                    if slot in self.fields and joint:
                        self.fields[slot] = joint
                        self.update_button_color(slot)
                if isinstance(result.get("face_map"), dict):
                    self.default_face_map = result["face_map"]
                    for key_path, list_widget in self.face_lists.items():
                        data = self.default_face_map
                        for key in key_path:
                            data = data[key]
                        values = data if isinstance(data, list) else [data] if data else []
                        self._update_list_widget(list_widget, values)
            self.create_rig_mapping()
            self._load_module_metadata_from_scene(report_missing=False)
            self._refresh_all_module_details()
            self._notify_operation(
                "TC Biped Template Loaded" if self.host_mode != "maya" else "Biped Template Loaded",
                ("Loaded TC-native biped skeleton template.\r\n\r\n" if self.host_mode != "maya" else "Loaded biped rig template.\r\n\r\n")
                +
                f"Root joints: {len(result.get('root_joints') or [])}\r\n"
                f"RFL joints: {result.get('rfl_joint_count', 0)}\r\n"
                f"New nodes: {result.get('new_node_count', 0)}",
                "success",
            )
            return result
        except Exception as e:
            traceback.print_exc()
            self._notify_operation("Biped Template Load Failed", str(e), "error")
            raise
        finally:
            try:
                cmds.undoInfo(closeChunk=True)
            except Exception:
                pass

    def load_quadruped_rig_template(self, reference=False):
        template_path = (
            self.quadruped_template_path_field.text().strip()
            or rig_template.DEFAULT_QUADRUPED_RIG_TEMPLATE
        )
        namespace = self.rig_template_namespace_field.text().strip()
        try:
            cmds.undoInfo(openChunk=True, chunkName="Load Quadruped Rig Template")
            result = rig_template.load_quadruped_rig_template(
                template_path=template_path,
                namespace=namespace,
                reference=reference,
            )
            if self.host_mode == "tech_connector":
                self._auto_detect_quadruped_mapping(silent=False)
            self._notify_operation(
                "Quadruped Template Loaded",
                "Loaded a validated four-legged skeleton template.\r\n\r\n"
                f"Legs: {result.get('leg_count', 4)}\r\n"
                f"Joints: {result.get('joint_count', 0)}\r\n"
                f"New nodes: {result.get('new_node_count', 0)}",
                "success",
            )
            return result
        except Exception as e:
            traceback.print_exc()
            self._notify_operation("Quadruped Template Load Failed", str(e), "error")
            raise
        finally:
            try:
                cmds.undoInfo(closeChunk=True)
            except Exception:
                pass

    def _place_native_mapped_joints(self, *, preview=False, quadruped=False):
        title = "Preview Joint Placement" if preview else "Fit Mapped Skeleton"
        try:
            body, _ = self._mapping_values_from_ui()
            if quadruped:
                if not self.quadruped_mapping or self.quadruped_mapping.get("skeleton_type") != "quadruped":
                    raise ValueError("Load or detect a quadruped and review its HIK assignments first.")
                body = {slot: {"joint": node} for slot, node in
                        self._quadruped_mapping_values_from_ui()["hik_slots"].items()}
            result = setup_hik.place_joints(body, preview=preview)
            sections = result["sections"]
            rows = ["{} mapped body joint(s) on {}. {}".format(
                len(sections), result["mesh"],
                "Preview only. No edits made." if preview else "World transforms verified."
            )]
            for slot in sorted(sections):
                x, y, z = result["positions"][slot]
                rows.append(f"{slot}  ({x:.4g}, {y:.4g}, {z:.4g})")
            self._notify_operation(title, "\n".join(rows), "info" if preview else "success")
            return result
        except (KeyError, ValueError, RuntimeError, PermissionError) as exc:
            self._notify_operation(title, str(exc), "error")
            return None

    def fit_quadruped_joints_to_selected_mesh(self):
        """Run the isolated quadruped placer on the selected body mesh."""
        if _adjustment_in_progress(self):
            return
        if self.host_mode == "tech_connector":
            return self._place_native_mapped_joints(quadruped=True)
        if not MAYA_HOST or quadruped_joint_placer is None:
            raise RuntimeError("Quadruped joint placement is available only in Maya.")
        try:
            importlib.reload(quadruped_joint_placer)
            result = quadruped_joint_placer.place_quadruped_joints_on_selected_mesh()
            message = (
                "Placed {0} quadruped joints on {1}.\r\n\r\n{2}"
            ).format(
                result.get("joint_count", 0),
                result.get("mesh", "selected mesh"),
                result.get("message", "Review placement before rigging."),
            )
            self._notify_operation(
                "Quadruped Joint Placement",
                message,
                "warning" if result.get("requires_review") else "success",
            )
            return result
        except Exception as exc:
            traceback.print_exc()
            self._notify_operation("Quadruped Joint Placement Failed", str(exc), "error")
            raise

    def reject(self):
        panel = getattr(self, "adjustment_panel", None)
        if not panel or panel.finish_for_close():
            super().reject()

    def preview_selected_joint_placement(self):
        """Create confidence-colored guides without modifying the skeleton."""
        if _adjustment_in_progress(self):
            return
        if self.host_mode == "tech_connector":
            return self._place_native_mapped_joints(preview=True)
        reload_rig_function_stack()
        preview_chunk_open = False
        template_path = self.rig_template_path_field.text().strip() or rig_template.DEFAULT_BIPED_RIG_TEMPLATE
        try:
            placement_map, _ = self._placement_mapping(self.rig_template_namespace_field.text().strip())
            studio_namespace = joint_placer.mapped_studio_template_namespace(placement_map)
            if studio_namespace is not None:
                placement_map = None
            cmds.undoInfo(openChunk=True, chunkName="Preview Joint Placement")
            preview_chunk_open = True
            preview_fn = joint_placer.preview_selected_mesh_joint_placement
            preview_kwargs = {
                "solver": "production",
                "template_path": template_path,
                "create_guides": True,
                "joint_map": placement_map,
            }
            if (
                not joint_placer.mapped_hierarchy_requested(placement_map)
                and "use_topology_reference" in inspect.signature(preview_fn).parameters
            ):
                preview_kwargs["use_topology_reference"] = True
            preview = preview_fn(**preview_kwargs)
            details = []
            if preview.outside_joints:
                details.append("Outside/unverified: {0}".format(", ".join(preview.outside_joints)))
            if preview.anatomical_issues:
                details.append("Anatomy issues: {0}".format("; ".join(preview.anatomical_issues)))
            message = (
                "Created {0} placement guides.\r\nPlacement source: {1}\r\nReview required: {2}".format(
                    len(preview.guides),
                    "Active Rig Mapping" if joint_placer.mapped_hierarchy_requested(placement_map) else preview.template_path,
                    preview.requires_review,
                )
            )
            if details:
                message += "\r\n\r\n" + "\r\n".join(details)
            self._notify_operation(
                "Joint Placement Preview",
                message,
                "warning" if preview.requires_review else "success",
            )
            return preview
        except Exception as exc:
            traceback.print_exc()
            self._notify_operation("Joint Placement Preview Failed", str(exc), "error")
            raise
        finally:
            if preview_chunk_open:
                cmds.undoInfo(closeChunk=True)

    def fit_template_to_selected_mesh(self):
        """Fit the active mapped hierarchy, or the studio template as fallback."""
        if _adjustment_in_progress(self):
            return
        if self.host_mode == "tech_connector":
            return self._place_native_mapped_joints()
        action_started = time.perf_counter()
        fit_chunk_name = "Fit Mapped Skeleton {}".format(time.perf_counter_ns())
        fit_chunk_opened = False
        fit_failed = False
        fit_progress_open = False
        previous_fit_callback = None
        fit_progress_installed = False
        fit_cancelled = False
        stage_times = []
        stage_state = [None, time.perf_counter()]
        selection_before_reload = cmds.ls(selection=True, long=True) or []
        reload_rig_function_stack()
        reload_elapsed = time.perf_counter() - action_started
        surviving_selection = [
            node for node in selection_before_reload if cmds.objExists(node)
        ]
        selection = cmds.ls(selection=True, long=True) or []
        if surviving_selection and selection != surviving_selection:
            cmds.select(surviving_selection, replace=True)
            selection = surviving_selection
        selected_joints = [
            node for node in selection
            if cmds.objExists(node) and cmds.nodeType(node) == "joint"
        ]
        selected_meshes = []
        for node in selection:
            if not cmds.objExists(node) or cmds.nodeType(node) == "joint":
                continue
            try:
                mesh_node = joint_placer._as_mesh_transform(node)
            except Exception:
                continue
            if mesh_node and mesh_node not in selected_meshes:
                selected_meshes.append(mesh_node)

        def _linked_placement_mesh():
            reference = self.fields.get("Reference")
            if reference:
                roots = cmds.ls(reference, type="joint", long=True) or []
            else:
                roots = [node for node in cmds.ls(type="joint", long=True) or []
                         if node.rsplit("|", 1)[-1].rsplit(":", 1)[-1] == "origin"]
            if selected_joints:
                roots = [root for root in roots if all(
                    joint == root or joint.startswith(root + "|") for joint in selected_joints
                )]
            if len(roots) != 1:
                return None
            root_node = roots[0]
            message = root_node + "." + joint_placer.PLACEMENT_MESH_MESSAGE_ATTR
            stored_path = root_node + "." + joint_placer.PLACEMENT_MESH_ATTR
            candidates = []
            if cmds.objExists(message):
                candidates.extend(cmds.listConnections(
                    message, source=True, destination=False, shapes=False,
                ) or [])
            if cmds.objExists(stored_path):
                candidates.append(cmds.getAttr(stored_path))
            for candidate in candidates:
                if candidate and cmds.objExists(candidate):
                    try:
                        return joint_placer._as_mesh_transform(candidate)
                    except (RuntimeError, ValueError) as exc:
                        cmds.warning(f"Invalid linked placement mesh {candidate}: {exc}")
            return None

        if len(selected_meshes) > 1:
            self._notify_operation("Fit Template", "Select just one body mesh to fit.", "warning")
            return None
        selected_mesh = selected_meshes[0] if selected_meshes else _linked_placement_mesh()
        if not selected_mesh:
            self._notify_operation(
                "Fit Template", "Select a mesh or use a skeleton with a stored source-mesh link.",
                "warning",
            )
            return None
        template_path = self.rig_template_path_field.text().strip() or rig_template.DEFAULT_BIPED_RIG_TEMPLATE
        namespace = self.rig_template_namespace_field.text().strip()
        fit_started = time.perf_counter()
        try:
            # Native Maya progress window avoids pumping arbitrary Qt events
            # while the scene is being modified. Cancellation is cooperative.
            if hasattr(joint_placer, "FIT_PROGRESS_CALLBACK"):
                # Maya 2023 can create the global window and return None.
                # Check our unique initial status before editing or ending it.
                opening_status = "Preparing placement... " + fit_chunk_name.rsplit(" ", 1)[-1]
                created = cmds.progressWindow(
                    title="Fit Mapped Skeleton", progress=0, maxValue=100,
                    status=opening_status, isInterruptable=True,
                )
                fit_progress_open = (
                    cmds.progressWindow(query=True, status=True) == opening_status
                    if created is None else bool(created)
                )
                previous_fit_callback = joint_placer.FIT_PROGRESS_CALLBACK

                def fit_progress(percent, label):
                    nonlocal fit_cancelled
                    now = time.perf_counter()
                    if stage_state[0] is not None:
                        duration = now - stage_state[1]
                        stage_times.append((stage_state[0], duration))
                        print("[Joint Placement][timing] {}: {:.3f}s".format(stage_state[0], duration))
                    stage_state[:] = [label, now]
                    if fit_progress_open:
                        if cmds.progressWindow(query=True, isCancelled=True):
                            fit_cancelled = True
                            raise RuntimeError("Joint placement cancelled at a safe checkpoint.")
                        cmds.progressWindow(edit=True, progress=percent,
                            status="{} | {:.1f}s elapsed".format(label, now - fit_started))
                        # Flush paint events without dispatching arbitrary user actions.
                        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.UpdateRequest)
                    print("[Joint Placement] {}% {}".format(percent, label))

                joint_placer.FIT_PROGRESS_CALLBACK = fit_progress
                fit_progress_installed = True
                fit_progress(1, "Resolving skeleton mapping")
            placement_map, placement_face_map = self._placement_mapping(namespace)
            studio_namespace = joint_placer.mapped_studio_template_namespace(placement_map)
            if selected_joints:
                cmds.undoInfo(openChunk=True, chunkName=fit_chunk_name)
                fit_chunk_opened = True
                selected_report = joint_placer.fit_selected_mapped_joints(
                    selected_mesh, placement_map, selected_joints, face_joint_map=placement_face_map,
                )
                placed_count = int(selected_report.get("placed_count", 0))
                unmatched_count = len(selected_report.get("unmatched") or [])
                print(
                    "[HIK UI] Selected joint placement: {0} placed, {1} unmatched.".format(
                        placed_count, unmatched_count
                    )
                )
                self._notify_operation(
                    "Selected Joints Placed",
                    "Placed {0} selected joint(s) from the active mesh; {1} had no mesh target. "
                    "No rig was built and the scene was not saved.".format(
                        placed_count, unmatched_count
                    ),
                    "success" if placed_count else "warning",
                )
                return selected_report
            if studio_namespace is not None:
                namespace = studio_namespace
            mapped_request_fn = getattr(
                joint_placer, "mapped_hierarchy_requested", None
            )
            use_mapping = (
                studio_namespace is None and bool(mapped_request_fn(placement_map))
                if callable(mapped_request_fn) else False
            )
            builder = joint_placer.build_basic_biped_skeleton
            builder_parameters = inspect.signature(builder).parameters
            supports_template_fit = {
                "solver", "template_path", "template_namespace", "joint_map"
            }.issubset(builder_parameters)
            if not supports_template_fit:
                # The GitHub-compatible legacy placer only creates a fresh
                # basic skeleton. It cannot fit an existing studio hierarchy,
                # and its replace guard correctly protects non-generated rigs.
                existing_origins = cmds.ls(
                    "origin", "*:origin", type="joint", long=True
                ) or []
                protected_origins = []
                for root in existing_origins:
                    has_generated_tag = cmds.attributeQuery(
                        joint_placer.GENERATED_ATTR, node=root, exists=True
                    )
                    is_generated = (
                        bool(cmds.getAttr(root + "." + joint_placer.GENERATED_ATTR))
                        if has_generated_tag else False
                    )
                    if not is_generated:
                        protected_origins.append(root)
                if protected_origins:
                    self._notify_operation(
                        "Template Fit Unavailable",
                        "This GitHub-compatible placer can only build a new basic "
                        "skeleton; it cannot fit the existing rig hierarchy. "
                        "The existing origin was preserved and no scene changes "
                        "were made. Use the production template-fit placer to fit "
                        "this rig.",
                        "warning",
                    )
                    return None
            cmds.undoInfo(openChunk=True, chunkName=fit_chunk_name)
            fit_chunk_opened = True
            if supports_template_fit:
                builder_kwargs = {
                    "mesh": selected_mesh,
                    "solver": "production",
                    "template_path": template_path,
                    "template_namespace": namespace,
                    "create_guides": True,
                    # Match direct production placement: uncertain containment is
                    # reported for review, not promoted to a UI-only hard failure.
                    "require_interior": False,
                    "joint_map": placement_map,
                    "import_skin_weights": False,
                }
                if (
                    not use_mapping
                    and "use_topology_reference" in builder_parameters
                ):
                    # Exact (or proven index-compatible) production topology
                    # should always use the approved project-rig landmarks.
                    # The solver abstains safely on unrelated meshes, so this
                    # must not depend on an already-mapped studio namespace.
                    builder_kwargs["use_topology_reference"] = True
                if "face_joint_map" in builder_parameters:
                    builder_kwargs["face_joint_map"] = placement_face_map
                elif studio_namespace is not None:
                    builder_kwargs["joint_map"] = None
                result = builder(**builder_kwargs)
            else:
                # The GitHub placer has a smaller API: it generates its
                # mesh-based biped directly and does not accept template or
                # mapped-hierarchy options.
                use_mapping = False
                result = builder(
                    mesh=selected_mesh,
                    orient=True,
                    replace_existing=True,
                    create_guides=True,
                )
            if fit_progress_installed:
                fit_progress(99, "Refreshing placement UI")
            solve_elapsed = time.perf_counter() - fit_started
            refresh_started = time.perf_counter()
            updates_enabled = self.updatesEnabled()
            if updates_enabled:
                self.setUpdatesEnabled(False)
            try:
                self._apply_rig_mapping_to_ui(result.body_joint_map, result.face_joint_map or {})
                self._load_module_metadata_from_scene(report_missing=False)
            finally:
                if updates_enabled:
                    self.setUpdatesEnabled(True)
            refresh_elapsed = time.perf_counter() - refresh_started
            if fit_progress_open:
                cmds.progressWindow(endProgress=True)
                fit_progress_open = False
            print(
                "[HIK UI][timing] Reload={0:.3f}s, solve={1:.3f}s, "
                "UI refresh={2:.3f}s, dialog ready={3:.3f}s".format(
                    reload_elapsed,
                    solve_elapsed,
                    refresh_elapsed,
                    time.perf_counter() - action_started,
                )
            )
            detail_report = getattr(result, "detail_placement_report", None) or {}
            detail_message = ""
            if detail_report.get("metahuman_style"):
                skipped_count = len(detail_report.get("skipped_driven_or_locked") or [])
                detail_message = (
                    "\r\nMetaHuman detail placement: {0} twists, {1} corrective roots, "
                    "{2} twist correctives, {3} surface correctives; "
                    "{4}/{5} detected correctives verified; "
                    "{6} facial DNA joints protected; {7} driven/locked joints skipped."
                ).format(
                    detail_report.get("twist_joints_placed", 0),
                    detail_report.get("corrective_roots_placed", 0),
                    detail_report.get("twist_correctives_placed", 0),
                    detail_report.get("surface_correctives_placed", 0),
                    detail_report.get("verified_corrective_joint_count", 0),
                    detail_report.get("detected_corrective_joint_count", 0),
                    detail_report.get("protected_facial_joints", 0),
                    skipped_count,
                )
                unverified = detail_report.get("skipped_unverified") or []
                validation_errors = detail_report.get("corrective_validation_errors") or []
                twist_errors = detail_report.get("twist_validation_errors") or []
                unclassified = detail_report.get("unclassified_corrective_joints") or []
                if unverified or validation_errors or twist_errors or unclassified:
                    detail_message += (
                        "\r\nDisable or remove RigLogic/RBF drivers in neutral-pose editing mode, "
                        "then run the fit again for any unverified corrective or twist joints."
                    )
            if supports_template_fit:
                outside_joints = getattr(result, "outside_joints", []) or []
                requires_review = bool(getattr(result, "requires_review", False))
                preserved_pose = bool(
                    detail_report.get("approved_same_mesh_pose_preserved")
                    or detail_report.get("mapped_pose_preserved_due_locked_details")
                )
                final = detail_report.get("final_readback") or {}
                if requires_review:
                    for issue in getattr(result, "anatomical_issues", ()) or ():
                        detail_message += "\r\n" + str(issue)
                verified = len(result.points) - len(outside_joints)
                if final.get("joints"):
                    verified = sum(not row["outside"] for row in final["joints"].values())
                    drift = final.get("max_accepted_delta")
                    if drift is not None:
                        detail_message += f"\r\nLargest movement after body fit was {drift:.6g} scene units."
                self._notify_operation(
                    (
                        "Existing Placement Preserved"
                        if preserved_pose else
                        ("Mapped Skeleton Fitted" if use_mapping else "Studio Template Fitted")
                    ),
                    "{0} {1} {2} skeleton joints using {3} verified anchors.\r\n"
                    "Reverse-foot helpers: {4} (snapping deferred to Set T-Pose)\r\n"
                    "Review required: {5}{6}".format(
                        "Preserved" if preserved_pose else "Fitted",
                        result.template_joint_count,
                        "mapped" if use_mapping else "high-resolution template",
                        verified,
                        getattr(result, "reverse_foot_joint_count", 0),
                        requires_review,
                        detail_message,
                    ),
                    "warning" if requires_review else "success",
                )
            else:
                self._notify_operation(
                    "Automatic Skeleton Placed",
                    "The GitHub-compatible placer generated {0} mesh-based joints. "
                    "Template-specific fitting and review checks are not available "
                    "in this placer version.".format(len(getattr(result, "points", {}))),
                    "info",
                )
            return result
        except Exception as exc:
            fit_failed = True
            if fit_progress_open:
                cmds.progressWindow(endProgress=True)
                fit_progress_open = False
            if fit_cancelled:
                print("[Joint Placement] Cancelled; rolling back fit.")
                return None
            traceback.print_exc()
            self._notify_operation("Template Fit Failed", str(exc), "error")
            raise
        finally:
            if fit_progress_installed:
                joint_placer.FIT_PROGRESS_CALLBACK = previous_fit_callback
                if stage_state[0] is not None:
                    duration = time.perf_counter() - stage_state[1]
                    print("[Joint Placement][timing] {}: {:.3f}s".format(stage_state[0], duration))
            try:
                if fit_progress_open:
                    cmds.progressWindow(endProgress=True)
            finally:
                if fit_chunk_opened:
                    cmds.undoInfo(closeChunk=True)
                    # Empty chunks leave the artist's previous command on top.
                    if fit_failed and cmds.undoInfo(query=True, undoName=True) == fit_chunk_name:
                        cmds.undo()

    def capture_joint_placement_baseline(self):
        """Commit only after explicit approval and a chosen baseline destination."""
        if _adjustment_in_progress(self):
            return
        default_dir = os.path.join(
            os.path.dirname(joint_placement_regression.__file__),
            "joint_placement_regression_cases",
            "baselines",
        ).replace("\\", "/")
        path, _filter = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Capture Approved Joint Placement Baseline",
            default_dir,
            "Joint Placement Baseline (*.json)",
        )
        if not path:
            return None
        if not path.lower().endswith(".json"):
            path += ".json"
        try:
            case_id = os.path.splitext(os.path.basename(path))[0]
            from maya_tools.Rigging.joint_adjustment import applied_for_selection
            adjustment = applied_for_selection(self.rig_template_namespace_field.text().strip())
            if adjustment is not None:
                anchors = {name: adjustment["nodes"][role]
                           for name, role in joint_placer.TEMPLATE_CORE_JOINTS.items()
                           if role in adjustment["nodes"] and name in joint_placer.BUILD_ORDER}
                data = joint_placement_regression.capture_anchor_baseline(
                    adjustment["mesh"], path, anchors, case_id=case_id, adjustment=adjustment)
            else:
                data = joint_placement_regression.capture_selected_baseline(
                    path, case_id=case_id, namespace=self.rig_template_namespace_field.text().strip(),
                )
            training_status = None
            try:
                source_scene = str(cmds.file(query=True, sceneName=True) or "")
                source_parts = [part for part in source_scene.replace("\\", "/").split("/") if part]
                family = os.path.basename(os.path.dirname(source_scene)) if source_scene else "approved_scene"
                for index, part in enumerate(source_parts[:-1]):
                    if part.casefold() == "chars" and index + 1 < len(source_parts) - 1:
                        family = source_parts[index + 1]
                        break
                training_status = joint_placement_ml.record_approved_scene(
                    case_id=case_id, family=family, adjustment=adjustment,
                )
            except Exception as train_exc:
                # The regression baseline remains safely captured even when a
                # candidate is too small or fails regional validation.
                traceback.print_exc()
                training_status = {"accepted": False, "error": str(train_exc)}
            if training_status and training_status.get("accepted"):
                metrics = training_status.get("region_metrics", {})
                summary = ", ".join(
                    "{} {:.3f}{}".format(
                        region,
                        values.get("grouped_holdout_mean_error_over_height", 0.0),
                        " active" if values.get("active") else " held",
                    )
                    for region, values in sorted(metrics.items())
                )
                message = "Captured {0} anchors; trained model improved and passed regional gates ({1}).".format(
                    len(data["skeleton"]["anchors"]), summary
                )
                title = "Placement Captured and Model Updated"
                level = "success"
            else:
                error = training_status.get("error") if training_status else "candidate did not pass regional improvement checks"
                held = training_status.get("rejected_regressions", {}) if training_status else {}
                detail = " Candidate rejected regions: {}.".format(held) if held else ""
                message = "Captured {0} baseline anchors; the active model was kept. {1}{2}".format(
                    len(data["skeleton"]["anchors"]), error, detail
                )
                title = "Placement Captured; Model Kept"
                level = "warning"
            self._notify_operation(
                title,
                "{0}\r\n{1}".format(message, path),
                level,
            )
            return data
        except Exception as exc:
            traceback.print_exc()
            self._notify_operation("Baseline Capture Failed", str(exc), "error")
            raise

    def validate_joint_placement_baseline(self):
        """Run non-destructive placement QA against one approved baseline."""
        path, _filter = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select Joint Placement Baseline",
            os.path.join(
                os.path.dirname(joint_placement_regression.__file__),
                "joint_placement_regression_cases",
                "baselines",
            ).replace("\\", "/"),
            "Joint Placement Baseline (*.json)",
        )
        if not path:
            return None
        template_path = self.rig_template_path_field.text().strip() or rig_template.DEFAULT_BIPED_RIG_TEMPLATE
        try:
            report = joint_placement_regression.evaluate_selected_mesh(path, template_path)
            metrics = report["metrics"]
            message = (
                "{0}\r\nMean anchor error: {1:.5f}\r\nMax anchor error: {2:.5f}\r\n"
                "Max plane deviation: {3:.8f}".format(
                    "PASS" if report["passed"] else "FAIL",
                    metrics["mean_anchor_error"],
                    metrics["max_anchor_error"],
                    metrics["max_plane_deviation"],
                )
            )
            if report["failures"]:
                message += "\r\n\r\n" + "\r\n".join(report["failures"])
            self._notify_operation(
                "Joint Placement Validation",
                message,
                "success" if report["passed"] else "warning",
            )
            return report
        except Exception as exc:
            traceback.print_exc()
            self._notify_operation("Placement Validation Failed", str(exc), "error")
            raise

    def show_atlas_statistics(self):
        folder = os.path.join(os.path.dirname(joint_placer.__file__), "joint_placement_reference_atlas")
        try:
            with open(os.path.join(folder, "trained_profile_model.json"), encoding="utf-8") as stream:
                model = json.load(stream)
            text = "Active: {}\nExamples: {}\nFamilies: {}\nProfile regions: {}\nLandmark regions: {}".format(
                model.get("active"), len(model.get("approved_examples", [])),
                len(model.get("approved_families", [])), model.get("active_regions", {}),
                model.get("landmark_active_regions", {}))
            QtWidgets.QMessageBox.information(self, "Atlas & ML Statistics", text)
        except Exception as exc:
            self._notify_operation("Atlas Statistics", str(exc), "error")

    def update_reference_atlas(self):
        """Stage reference migration without modifying the open Maya scene."""
        if getattr(self, "_atlas_update_process", None) is not None:
            return
        from datetime import datetime
        folder = os.path.dirname(joint_placer.__file__)
        atlas = os.path.join(folder, "joint_placement_reference_atlas")
        runner = os.path.join(folder, "train_existing_references.py")
        mayapy = os.path.join(os.path.dirname(sys.executable), "mayapy.exe" if os.name == "nt" else "mayapy")
        if not all(os.path.isfile(p) for p in (runner, mayapy, os.path.join(atlas, "training_registry.json"))):
            self._notify_operation("Atlas Update", "Missing mayapy, training utility or registry.", "error")
            return
        if QtWidgets.QMessageBox.question(self, "Update Reference Atlas", "Stage approved reference updates, including John Healthy, Tay Infant and Coolaid? This will not replace the active model.") != QtWidgets.QMessageBox.Yes:
            return
        stage = os.path.join(folder, "atlas_stage_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f"))
        process = QtCore.QProcess(self)
        self._atlas_update_process = process
        process.setProgram(mayapy)
        process.setArguments([runner, atlas, stage, "--recapture", "--approve-new"])
        process.setWorkingDirectory(folder)
        env = QtCore.QProcessEnvironment.systemEnvironment()
        root = os.path.dirname(os.path.dirname(folder))
        env.insert("PYTHONPATH", root + os.pathsep + env.value("PYTHONPATH"))
        env.insert("MAYA_SKIP_USERSETUP_PY", "1")
        process.setProcessEnvironment(env)
        import json
        self._atlas_update_button.setEnabled(False)
        self._atlas_progress_label.setText("Starting Maya standalone...")
        self._atlas_progress_bar.setRange(0, 0)
        self._atlas_progress_log.clear()
        self._atlas_progress_log.show()
        buffers = {"stdout": b"", "stderr": b""}
        tail = []

        def consume_line(raw, channel):
            line = raw.decode("utf-8", errors="replace").rstrip()
            if not line:
                return
            if channel == "stdout" and line.startswith("ATLAS_PROGRESS "):
                try:
                    event = json.loads(line[len("ATLAS_PROGRESS "):])
                    self._atlas_progress_label.setText(event["message"])
                    if event.get("busy"):
                        self._atlas_progress_bar.setRange(0, 0)
                    else:
                        total = max(1, int(event["total"]))
                        self._atlas_progress_bar.setRange(0, total)
                        self._atlas_progress_bar.setValue(int(event["done"]))
                    line = event["message"]
                except (ValueError, KeyError, TypeError):
                    pass
            self._atlas_progress_log.appendPlainText(line)
            tail.append(line)
            del tail[:-40]

        def drain(channel, final=False):
            reader = process.readAllStandardOutput if channel == "stdout" else process.readAllStandardError
            chunks = (buffers[channel] + bytes(reader())).split(b"\n")
            buffers[channel] = chunks.pop()
            for line in chunks:
                consume_line(line, channel)
            if final and buffers[channel]:
                consume_line(buffers[channel], channel)
                buffers[channel] = b""

        process.readyReadStandardOutput.connect(lambda: drain("stdout"))
        process.readyReadStandardError.connect(lambda: drain("stderr"))

        def finished(code, status):
            if self._atlas_update_process is not process:
                return
            drain("stdout", True)
            drain("stderr", True)
            ok = code == 0 and status == QtCore.QProcess.NormalExit
            self._atlas_update_process = None
            self._atlas_update_button.setEnabled(True)
            self._atlas_progress_bar.setRange(0, 1)
            self._atlas_progress_bar.setValue(1 if ok else 0)
            message, severity = "Update failed", "error"
            if ok:
                try:
                    with open(os.path.join(stage, "review.json"), encoding="utf-8") as stream:
                        review = json.load(stream)
                    if review.get("eligible_for_scene_review"):
                        message, severity = "Candidate staged for Maya review", "info"
                    else:
                        message = "Candidate held ({} skipped, {} regressions)".format(
                            len(review["failures"]), len(review["regressions"]))
                        severity = "warning"
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    message = "Missing or invalid candidate review: {}".format(exc)
            self._atlas_progress_label.setText(message + ": " + stage)
            process.deleteLater()
            self._notify_operation("Atlas Update", message + "\n" + stage + "\n" + "\n".join(tail)[-2500:], severity)

        def failed(error):
            if error == QtCore.QProcess.FailedToStart:
                consume_line(process.errorString().encode("utf-8"), "stderr")
                finished(1, QtCore.QProcess.CrashExit)
        process.finished.connect(finished)
        process.errorOccurred.connect(failed)
        process.start()
        return stage

    def run_joint_placement_regression_suite(self):
        """Launch the manifest suite in mayapy so the artist scene is untouched."""
        default_manifest = os.path.join(
            os.path.dirname(joint_placement_regression.__file__),
            "joint_placement_regression_cases",
            "manifest.json",
        ).replace("\\", "/")
        manifest, _filter = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select Joint Placement Regression Manifest",
            default_manifest,
            "Regression Manifest (*.json)",
        )
        if not manifest:
            return None
        report_path = os.path.join(os.path.dirname(manifest), "latest_report.json").replace("\\", "/")
        runner = os.path.join(
            os.path.dirname(joint_placement_regression.__file__),
            "joint_placement_regression_runner.py",
        ).replace("\\", "/")
        executable_dir = os.path.dirname(sys.executable)
        mayapy = os.path.join(executable_dir, "mayapy.exe")
        if not os.path.exists(mayapy):
            mayapy = sys.executable

        process = QtCore.QProcess(self)
        self._joint_regression_process = process
        process.setProgram(mayapy)
        process.setArguments([runner, "--manifest", manifest, "--report", report_path])

        def finished(exit_code, _exit_status):
            stdout = bytes(process.readAllStandardOutput()).decode("utf-8", errors="replace").strip()
            stderr = bytes(process.readAllStandardError()).decode("utf-8", errors="replace").strip()
            message = "Report: {0}".format(report_path)
            if stdout:
                message += "\r\n\r\n" + stdout[-1200:]
            if stderr and exit_code:
                message += "\r\n\r\n" + stderr[-1200:]
            self._notify_operation(
                "Placement Regression Suite",
                message,
                "success" if exit_code == 0 else "warning",
            )
            process.deleteLater()
            self._joint_regression_process = None

        process.finished.connect(finished)
        process.start()
        self._notify_operation(
            "Placement Regression Suite",
            "Regression suite started in Maya batch mode. Your current scene will not be modified.",
            "info",
        )
        return report_path

    def _resolved_rig_mapping_mode(self):
        combo = getattr(self, "rig_build_mode_combo", None)
        requested = str(combo.currentData() or "biped") if combo else "biped"
        if requested != "auto":
            return requested
        try:
            if MAYA_HOST:
                from maya_tools.Rigging import skeleton_detection
                detection = skeleton_detection.detect_scene_skeleton()
            else:
                detection = setup_hik.detect_scene_skeleton()
            return str(detection.get("skeleton_type") or "biped")
        except Exception:
            return "biped"

    def _auto_detect_quadruped_mapping(self, silent=False):
        try:
            if MAYA_HOST:
                from maya_tools.Rigging import skeleton_detection
                importlib.reload(skeleton_detection)
                mapping = skeleton_detection.quadruped_mapping()
            else:
                mapping = setup_hik.quadruped_mapping()
            self.quadruped_mapping = mapping
            body_joint_map = copy.deepcopy(self.default_map)
            for slot_data in body_joint_map.values():
                if isinstance(slot_data, dict) and "joint" in slot_data:
                    slot_data["joint"] = ""
            for slot, joint in dict(mapping.get("hik_slots") or {}).items():
                if slot in body_joint_map:
                    body_joint_map[slot]["joint"] = joint
            self._apply_rig_mapping_to_ui(body_joint_map, self.default_face_map)
            modules = list(mapping.get("modules") or [])
            limbs = [module for module in modules if module.get("kind") == "ik_fk_limb"]
            rfl_limbs = [module for module in limbs if len(module.get("rfl_joints") or []) == 6]
            missing = list((mapping.get("detection") or {}).get("missing_quadruped_roles") or [])
            self.quadruped_mapping_status_label.setText(
                "Auto-detected quadruped mapping: {} joints, {} modules, "
                "{}/4 limbs with integrated reverse-foot helpers, {} HIK slots.{}".format(
                    len(mapping.get("deformation_joints") or []),
                    len(modules),
                    len(rfl_limbs),
                    len(mapping.get("hik_slots") or {}),
                    " Missing roles: {}.".format(", ".join(missing)) if missing else "",
                )
            )
            self.quadruped_mapping_status_label.setStyleSheet(
                "color: #8fc7a5; margin: 2px 4px 6px 4px;"
            )
            self.quadruped_mapping_status_label.show()
            return mapping
        except Exception as exc:
            self.quadruped_mapping = {}
            self.quadruped_mapping_status_label.setText(
                "Quadruped mapping was not detected: {}".format(exc)
            )
            self.quadruped_mapping_status_label.setStyleSheet(
                "color: #d6a85f; margin: 2px 4px 6px 4px;"
            )
            self.quadruped_mapping_status_label.show()
            if not silent:
                self._notify_operation("Quadruped Mapping", str(exc), "warning")
            return None

    def _placement_mapping(self, namespace):
        body, face = self._mapping_values_from_ui()
        if not any(row.get("joint") for row in body.values()):
            body = None
            if not any(widget.count() for widget in self.face_lists.values()):
                face = None
        root = joint_placer._find_template_joint("origin", namespace) if body is None else None
        return joint_placer.resolve_placement_mapping(body, face, root)[:2]

    def _mapping_values_from_ui(self):
        """Return artist-authored body/face values without auto-detection."""
        body_joint_map = copy.deepcopy(self.default_map)
        for slot in body_joint_map:
            body_joint_map[slot]["joint"] = self.fields.get(slot, "")

        face_joint_map = copy.deepcopy(self.default_face_map)
        for key_path, list_widget in self.face_lists.items():
            items = [list_widget.item(i).text().split(" ")[0] for i in range(list_widget.count())]
            data = face_joint_map
            for key in key_path[:-1]:
                data = data[key]
            last_key = key_path[-1]
            if isinstance(data[last_key], list):
                data[last_key] = items
            else:
                data[last_key] = items[0] if items else ""
        return body_joint_map, face_joint_map

    def _quadruped_mapping_values_from_ui(self):
        """Return the artist-authored quadruped HIK slots shown in this window.

        ``self.quadruped_mapping`` may contain useful detection metadata, but its
        cached HIK slots are not authoritative after an artist edits a slot.  The
        visible fields are the source of truth for actions launched from this UI.
        """
        mapping = copy.deepcopy(self.quadruped_mapping or {})
        mapping["skeleton_type"] = "quadruped"
        mapping["hik_slots"] = {
            slot: self.fields.get(slot, "")
            for slot in self.default_map
            if self.fields.get(slot, "")
        }
        mapping["mapping_source"] = "user_defined_hik_ui"
        return mapping

    def _apply_rig_mapping_to_ui(self, body_joint_map, face_joint_map):
        """Synchronize a completed mapping into the window's model/widgets."""
        self.default_map = body_joint_map
        self.default_face_map = face_joint_map
        for slot, data in self.default_map.items():
            joint = (data or {}).get("joint", "")
            self.fields[slot] = joint
            self.update_button_color(slot)
        for key_path, list_widget in self.face_lists.items():
            data = self.default_face_map
            try:
                for key in key_path:
                    data = data[key]
            except (KeyError, TypeError):
                data = None
            if isinstance(data, dict):
                values = data.get("joints") or (
                    [data.get("joint")] if data.get("joint") else []
                )
            elif isinstance(data, list):
                values = data
            else:
                values = [data] if data else []
            self._update_list_widget(list_widget, values)

    def create_rig_mapping(self, refresh_details=True):
        if self._resolved_rig_mapping_mode() == "quadruped":
            mapping = self._auto_detect_quadruped_mapping(silent=False)
            if mapping and hasattr(self, "_quadruped_body_modules_layout"):
                self._rebuild_quadruped_module_grid()
            return bool(mapping)

        # Capture every artist-authored UI value before completing missing
        # body and face slots through the same public operation pipelines use.
        body_joint_map, face_joint_map = self._mapping_values_from_ui()
        try:
            reference = (body_joint_map.get("Reference") or {}).get("joint")
            detected_body_map, detected_face_map = setup_hik.create_rig_mapping(root_joint=reference or None)
            if not detected_body_map:
                self._notify_operation("Create Rig Mapping", "Load a skeleton or assign its Reference joint.", "warning")
                return False
            body_joint_map = mapping_utils.overlay_authored_mapping_values(
                detected_body_map,
                body_joint_map,
            )
            face_joint_map = mapping_utils.overlay_authored_mapping_values(
                detected_face_map,
                face_joint_map,
            )
        except Exception as exc:
            print(f"[Warning] Auto-population failed: {exc}")
            traceback.print_exc()
            return False

        self._apply_rig_mapping_to_ui(body_joint_map, face_joint_map)

        if refresh_details:
            self._refresh_all_module_details()

        return True

    def _rfl_shoe_meshes_from_ui(self):
        if self.host_mode != "maya":
            return []
        return [
            mesh.strip()
            for mesh in self.rfl_shoe_mesh_field.text().split(";")
            if mesh.strip()
        ]

    def set_rfl_shoe_mesh_from_selection(self):
        """Store selected mesh transforms for footwear-aware RFL fitting."""
        if self.host_mode != "maya":
            return []
        selection = cmds.ls(selection=True, long=True, objectsOnly=True) or []
        meshes = []
        for node in selection:
            try:
                mesh = joint_placer._as_mesh_transform(node)
            except Exception:
                continue
            if mesh not in meshes:
                meshes.append(mesh)
        if not meshes:
            self._notify_operation(
                "Footwear Mesh",
                "Select one or more shoe mesh transforms first.",
                "warning",
            )
            return []
        self.rfl_shoe_mesh_field.setText("; ".join(meshes))
        return meshes

    def set_t_pose_from_mapping(self):
        """Set the mapped deformation skeleton to T-pose as one undoable action."""
        if _adjustment_in_progress(self):
            return
        if self._resolved_rig_mapping_mode() == "quadruped":
            mapping = self._quadruped_mapping_values_from_ui()
            if MAYA_HOST:
                from maya_tools.Rigging import quadruped_joint_placer
                importlib.reload(setup_hik)
                importlib.reload(quadruped_joint_placer)
                try:
                    quadruped_joint_placer.set_quadruped_hik_t_pose(
                        mapping=mapping, preview=True
                    )
                except Exception as exc:
                    self._notify_operation(
                        "Select Missing Quadruped Mapping",
                        (
                            "The user-defined HIK mapping is incomplete or invalid. "
                            "Select the missing joints in HIK & Rig Builder, then try "
                            "Set T-Pose again.\r\n\r\n{}"
                        ).format(exc),
                        "warning",
                    )
                    return None
                pose_chunk = "Set Quadruped HIK T-Pose {}".format(time.perf_counter_ns())
                cmds.undoInfo(openChunk=True, chunkName=pose_chunk)
                try:
                    result = quadruped_joint_placer.set_quadruped_hik_t_pose(
                        mapping=mapping, preview=False
                    )
                except Exception as exc:
                    traceback.print_exc()
                    cmds.undoInfo(closeChunk=True)
                    if cmds.undoInfo(query=True, undoName=True) == pose_chunk:
                        cmds.undo()
                    self._notify_operation(
                        "Set Quadruped T-Pose Failed",
                        "The skeleton was restored.\r\n\r\n{}".format(exc),
                        "error",
                    )
                    return None
                cmds.undoInfo(closeChunk=True)
            else:
                try:
                    result = setup_hik.set_quadruped_t_pose(mapping)
                except Exception as exc:
                    self._notify_operation("Set Quadruped T-Pose Failed", str(exc), "error")
                    return None
            self._notify_operation(
                "Set Quadruped T-Pose Complete",
                (
                    "Quadruped HumanIK characterization pose applied.\r\n"
                    "Spine: upright in world Y.\r\n"
                    "Front limbs: extended outward horizontally with original lengths.\r\n"
                    "Hind feet: validated on the shared ground plane.\r\n"
                    "This pose is not applied by quadruped rig builds."
                ).format(
                ),
                "success",
            )
            return result

        if self.host_mode != "maya":
            if not self.create_rig_mapping():
                return None
            result = setup_hik.set_t_pose(self.default_map)
            self._notify_operation(
                "Set T-Pose Complete",
                "Biped characterization pose applied through the active DCC adapter.",
                "success",
            )
            return result

        reload_rig_function_stack()
        if not self.create_rig_mapping():
            return None
        mapped_joints = [
            value.get("joint")
            for value in self.default_map.values()
            if isinstance(value, dict) and value.get("joint")
            and cmds.objExists(value.get("joint"))
        ]
        if not mapped_joints:
            self._notify_operation(
                "Set T-Pose",
                "No valid mapped joints were found. Create or auto-detect the rig mapping first.",
                "warning",
            )
            return None

        try:
            mapped_body, _, _ = joint_placer.resolve_placement_mapping(self.default_map)
            setup_hik.validate_t_pose_channels(mapped_body)
        except Exception as exc:
            self._notify_operation(
                "Set T-Pose Blocked",
                str(exc),
                "error",
            )
            return None

        pose_chunk = "Set T-Pose {}".format(time.perf_counter_ns())
        cmds.undoInfo(openChunk=True, chunkName=pose_chunk)
        try:
            result = setup_hik.set_t_pose(
                joint_map=mapped_body,
                snap_rfl=self.snap_rfl_checkbox.isChecked(),
                shoe_meshes=self._rfl_shoe_meshes_from_ui(),
            )
        except Exception as exc:
            traceback.print_exc()
            cmds.undoInfo(closeChunk=True)
            if cmds.undoInfo(query=True, undoName=True) == pose_chunk:
                cmds.undo()
            self._notify_operation(
                "Set T-Pose Failed",
                "The skeleton was restored.\r\n\r\n{0}".format(exc),
                "error",
            )
            return None
        cmds.undoInfo(closeChunk=True)

        if (result or {}).get("skipped"):
            rfl_report = dict((result or {}).get("rfl_snap") or {})
            if rfl_report.get("skipped"):
                message = (
                    "The mapped skeleton already matches the stored T-pose. "
                    "No joint transforms or RFL helpers were changed."
                )
            else:
                snapped_sides = sum(
                    len(report.get("snapped_sides") or [])
                    for report in rfl_report.get("reports") or []
                )
                message = (
                    "The mapped skeleton already matches the stored T-pose. "
                    "RFL sides snapped: {0}."
                ).format(snapped_sides)
            self._notify_operation(
                "Set T-Pose Complete",
                message,
                "success",
            )
            return result

        leg_report = dict((result or {}).get("legs") or {})
        side_count = len(leg_report.get("sides") or {})
        rfl_report = dict((result or {}).get("rfl_snap") or {})
        snapped_sides = sum(
            len(report.get("snapped_sides") or [])
            for report in rfl_report.get("reports") or []
        )
        rotated_count = len(leg_report.get("rotated_joints") or [])
        translates_preserved = bool(leg_report.get("translation_preserved", False))
        message = (
            "T-pose applied to the current mapping.\r\n"
            "Leg sides aligned: {0}.\r\n"
            "Leg joints rotated: {1}.\r\n"
            "Deformation translations preserved: {2}."
        ).format(side_count, rotated_count, translates_preserved)
        if rfl_report.get("skipped"):
            message += "\r\nReverse-foot snapping was disabled."
        else:
            message += "\r\nReverse-foot sides snapped: {0}.".format(snapped_sides)
        if rfl_report.get("error"):
            message += "\r\n\r\nRFL warning: {0}".format(rfl_report["error"])
        self._notify_operation("Set T-Pose Complete", message, "success")
        return result

    def build_full_rig(self):
        if _adjustment_in_progress(self):
            return
        build_started = time.perf_counter()
        build_revision = reload_rig_function_stack(force=True)
        print("[HIK UI] Full Build reloaded rig stack: {}".format(build_revision))
        # Biped remains the explicit UI default. Quadruped is an opt-in module
        # workflow, while Auto Detect routes role-tagged four-legged skeletons
        # without changing the established HumanIK behavior for other scenes.
        build_mode = "biped"
        mode_combo = getattr(self, "rig_build_mode_combo", None)
        if mode_combo is not None:
            build_mode = str(mode_combo.currentData() or "biped")
        if build_mode in {"quadruped", "auto"}:
            if MAYA_HOST:
                from maya_tools.Rigging import skeleton_detection
                detection = skeleton_detection.detect_scene_skeleton()
            else:
                detection = setup_hik.detect_scene_skeleton()
            print("[HIK UI] Automatic skeleton detection: {}".format(detection))
            use_quadruped = build_mode == "quadruped" or (
                build_mode == "auto" and detection.get("skeleton_type") == "quadruped"
            )
            if use_quadruped:
                if detection.get("skeleton_type") != "quadruped":
                    raise RuntimeError(
                        "Quadruped build was selected, but the scene does not contain "
                        "a complete quadruped role topology. Import/map a quadruped "
                        "skeleton or choose Biped."
                    )
                if MAYA_HOST:
                    from maya_tools.Rigging import quadruped_rig
                    importlib.reload(quadruped_rig)
                    result = quadruped_rig.build_quadruped_rig()
                else:
                    result = create_rig.build_quadruped_rig()
                elapsed = time.perf_counter() - build_started
                message = (
                    "Quadruped Rig Build Completed!\r\n\r\n"
                    "Detected: quadruped ({0:.0%} confidence)\r\n"
                    "Built Modules ({1}):\r\n{2}\r\n\r\n"
                    "Controls: {3}\r\nBuild time: {4:.2f}s"
                ).format(
                    float(detection.get("confidence") or 0.0),
                    len(result.get("built_modules") or []),
                    ", ".join(result.get("built_modules") or []) or "None",
                    result.get("control_count", 0),
                    elapsed,
                )
                self._rebuild_quadruped_module_grid()
                self._notify_operation("Build Full Rig Complete", message, "success")
                return result
        body_joint_map, face_joint_map = self._mapping_values_from_ui()
        reference = (body_joint_map.get("Reference") or {}).get("joint")
        try:
            detected_body_map, detected_face_map = setup_hik.create_rig_mapping(root_joint=reference or None)
            if not detected_body_map:
                raise ValueError("Load a skeleton or assign its Reference joint.")
        except (ValueError, KeyError, RuntimeError) as exc:
            self._notify_operation("Full Rig Build Failed", str(exc), "error")
            return None
        mapping_utils.overlay_authored_mapping_values(
            detected_body_map, body_joint_map
        )
        mapping_utils.overlay_authored_mapping_values(
            detected_face_map, face_joint_map
        )
        if self.host_mode == "tech_connector":
            try:
                result = create_rig.create_rig_from_mapping(detected_body_map, detected_face_map)
            except (ValueError, KeyError, RuntimeError, PermissionError) as exc:
                self._notify_operation("Full Rig Build Failed", str(exc), "error")
                return None
            self._apply_rig_mapping_to_ui(detected_body_map, detected_face_map)
            self._refresh_all_module_details()
            self._notify_operation("Full Rig Built", result["message"], "success")
            return result
        # Run the exact public pipeline boundary before the UI's richer
        # transactional module builder.  Add From Context can now discover the
        # real create_rig_mapping -> create_rig_from_mapping HIK workflow.
        prepared_body_map, prepared_face_map = create_rig.create_rig_from_mapping(
            detected_body_map,
            detected_face_map,
            mapping_only=True,
        )
        self._apply_rig_mapping_to_ui(prepared_body_map, prepared_face_map)
        repaired_slots = create_rig.repair_preserved_extension_body_mapping(
            self.default_map
        )
        for slot, joint in repaired_slots.items():
            self.fields[slot] = joint
            self.update_button_color(slot)
        if repaired_slots:
            print(
                "[HIK UI] Restored standard mappings excluded from preserved "
                "extensions: {}".format(repaired_slots)
            )

        # Reset session overrides.
        self._session_parent_override = None
        self._use_override_for_all = False

        # Suppress repeated metadata discrepancy dialogs while individual
        # modules build. Missing saved references are collected and reported
        # once in the final summary.
        self._defer_module_discrepancy_warnings = True
        self._pending_module_discrepancies.clear()

        still_empty = [slot for slot in self.default_map if not self.fields.get(slot)]
        if still_empty:
            msg = (
                    "The following HumanIK slots are still unmapped:\r\n"
                    + ", ".join(still_empty)
                    + "\r\n\r\nDo you want to proceed and build the rig anyway?"
            )
            res = cmds.confirmDialog(
                title="Unmapped Slots Notice",
                message=msg,
                button=["Proceed", "Cancel"],
                defaultButton="Proceed",
                cancelButton="Cancel"
            )
            if res == "Cancel":
                self._defer_module_discrepancy_warnings = False
                self._pending_module_discrepancies.clear()
                return

        all_modules = [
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
            "Brows (Left)",
            "Brows (Right)",
            "Eyes Aim",
            "Eyelids (Left)",
            "Eyelids (Right)",
            "Mouth & Lips",
            "Tongue",
            "Teeth",
            "Other Face Joints"
        ]

        # Force eyelids to build last.
        eyelid_modules = ["Eyelids (Left)", "Eyelids (Right)"]
        all_modules = [m for m in all_modules if m not in eyelid_modules]
        all_modules.extend(eyelid_modules)

        face_modules = {
            "Brows (Left)",
            "Brows (Right)",
            "Eyes Aim",
            "Eyelids (Left)",
            "Eyelids (Right)",
            "Mouth & Lips",
            "Tongue",
            "Teeth",
            "Other Face Joints",
        }

        chunk_name = "Build Full Rig"
        cmds.undoInfo(openChunk=True, chunkName=chunk_name)
        built_modules = []
        skipped_modules = []
        build_error = None
        build_traceback = ""
        rollback = "Full Rig build failed"
        success_summary = ""

        try:
            for module in all_modules:
                if module in face_modules:
                    mapped_joints = self._get_face_module_joints(module)
                else:
                    mapped_joints = self._get_module_joints(module)

                existing_joints = [
                    joint for joint in mapped_joints
                    if joint and cmds.objExists(joint)
                ]

                # A brow ribbon needs two points. Skip incomplete optional
                # brows instead of reporting them as built or aborting the body.
                minimum = 2 if module in ("Brows (Left)", "Brows (Right)") else 1
                if len(existing_joints) < minimum:
                    skipped_modules.append(module)
                    continue

                if module in face_modules:
                    def built_ctrl_for_joint(joint_name, fallback):
                        candidate = create_rig._existing_joint_control(joint_name)
                        if candidate:
                            return candidate
                        return fallback if fallback and cmds.objExists(fallback) else None

                    head_parent = built_ctrl_for_joint(
                        self.fields.get("Head"), "head1_ctrl"
                    )
                    jaw_joint = (
                        (self.default_face_map.get("Jaw") or {}).get("joint")
                        or self.fields.get("Jaw")
                        or "jaw"
                    )
                    jaw_parent = built_ctrl_for_joint(jaw_joint, "jaw_ctrl")
                    parent_override = head_parent
                    if module == "Tongue":
                        parent_override = jaw_parent or head_parent
                    elif module in {"Eyelids (Left)", "Eyelids (Right)"}:
                        eye_key = "LeftEye" if module.endswith("(Left)") else "RightEye"
                        eye_joint = (self.default_face_map.get(eye_key) or {}).get("joint")
                        parent_override = built_ctrl_for_joint(eye_joint, "") or head_parent

                    self.create_face_module_setup(
                        module,
                        silent=True,
                        parent_override=parent_override,
                        jaw_ctrl_override=jaw_parent,
                        jaw_joint_override=jaw_joint,
                    )
                else:
                    self.create_body_module_setup(module, silent=True)

                built_modules.append(module)

            # Recreate all spaces and composite spaces once at the end.
            self._refresh_limb_spaces()

            create_rig.delete_unused_scaffold_nodes()
            self.store_all_face_connections(silent=True)
            create_rig.restore_all_control_cv_positions()
            dynamic_restore = create_rig.rebuild_dynamic_rig_modules()
            create_rig.record_rig_owned_nodes()
            extension_restore = create_rig.restore_post_build_extensions()
            if self.host_mode == "maya":
                create_rig.hide_post_build_face_nodes()
            for ikh in cmds.ls(type="ikHandle") or []:
                try:
                    cmds.setAttr(f"{ikh}.visibility", 0)
                except Exception:
                    pass

            if cmds.objExists("Do_Not_Touch"):
                cmds.setAttr("Do_Not_Touch.visibility", 0)

            summary = (
                    f"Full Rig Build Completed!\r\n\r\n"
                    f"Built Modules ({len(built_modules)}):\r\n"
                    + (", ".join(built_modules) if built_modules else "None")
            )

            if skipped_modules:
                summary += (
                        f"\r\n\r\nSkipped Modules (insufficient mapped joints in scene) "
                        f"({len(skipped_modules)}):\r\n"
                        + ", ".join(skipped_modules)
                )

            if dynamic_restore.get("rebuilt"):
                summary += (
                    "\r\n\r\nRebuilt Additional Modules:\r\n"
                    + ", ".join(dynamic_restore["rebuilt"])
                )
            if dynamic_restore.get("failed"):
                summary += (
                    "\r\n\r\nAdditional Modules Needing Attention:\r\n"
                    + ", ".join(
                        item.get("module_id", "Unnamed")
                        for item in dynamic_restore["failed"]
                    )
                )

            restored_extensions = extension_restore.get("roots", [])
            if restored_extensions:
                summary += (
                    "\r\n\r\nRestored Post-Build Systems ({0}):\r\n{1}".format(
                        len(restored_extensions), ", ".join(restored_extensions)
                    )
                )

            if self._pending_module_discrepancies:
                summary += (
                    f"\r\n\r\nIgnored Missing Saved Joint References "
                    f"({len(self._pending_module_discrepancies)}):\r\n"
                )
                summary += "\r\n".join(
                    f"• [{module_name}] {joint_name}"
                    for module_name, joint_name
                    in sorted(self._pending_module_discrepancies)
                )

            success_summary = summary

        except Exception as e:
            build_error = e
            build_traceback = traceback.format_exc()
            print(build_traceback)

        finally:
            cmds.undoInfo(closeChunk=True)

            if build_error is not None:
                try:
                    # An empty chunk must never undo the artist's previous edit.
                    if cmds.undoInfo(query=True, undoName=True) == chunk_name:
                        cmds.undo()
                        rollback += " and was rolled back"
                except Exception as undo_error:
                    rollback += f" and rollback failed ({undo_error})"
                    cmds.warning(f"Failed to roll back the incomplete full rig: {undo_error}")

            # Failed/partial Maya operations can leave evaluation or the global
            # IK solver disabled. Always restore both before returning control
            # to the animator.
            dag.enable_evaluation()
            try:
                # Even a no-op edit queues an unnamed undo above Build Full Rig.
                if not cmds.ikSystem(query=True, solve=True):
                    cmds.ikSystem(edit=True, solve=True)
            except Exception:
                pass

            # Keep warning deferral enabled for the final metadata refresh so it
            # cannot reopen the same discrepancy dialog after the summary.
            updates_enabled = self.updatesEnabled()
            if updates_enabled:
                self.setUpdatesEnabled(False)
            try:
                # This method already performs one complete detail refresh.
                self._load_module_metadata_from_scene()
            finally:
                if updates_enabled:
                    self.setUpdatesEnabled(True)

            self._defer_module_discrepancy_warnings = False
            self._pending_module_discrepancies.clear()

        print(
            "[HIK UI][timing] Full rig {0} in {1:.3f}s".format(
                "failed" if build_error is not None else "ready", time.perf_counter() - build_started
            )
        )
        if build_error is not None:
            self._notify_operation(
                "Full Rig Build Failed",
                f"{rollback}:\r\n{build_error}\r\n\r\n"
                + "\r\n".join(build_traceback.strip().splitlines()[-4:]),
                "error",
            )
            cmds.warning(f"Failed to create full rig: {build_error}")
            return None

        # Never create a completion popup here. Even a non-modal QMessageBox
        # has a native show/close lifecycle that can make Maya flush a large
        # post-build DAG twice. Keep the detailed result as a tooltip and show
        # a compact, persistent status directly beside the build action.
        self._notify_operation("Full Rig Built", success_summary, "success")
        return built_modules

    def remove_full_rig(self):
        reload_rig_function_stack()
        dag.disable_evaluation()

        self.default_map, self.default_face_map = self._mapping_values_from_ui()

        cmds.undoInfo(openChunk=True, chunkName="Remove Full Rig")
        try:

            if MAYA_HOST:
                create_rig.store_all_control_cv_positions()
            create_rig.remove_full_rig(self.default_map, self.default_face_map)
            self._notify_operation("Full Rig Removed", "Full Rig removed successfully!", "success")
        except Exception as e:
            self._notify_operation("Remove Full Rig Failed", f"Failed to remove full rig:\r\n{e}", "error")
            cmds.warning(f"Failed to remove full rig: {e}")
        finally:
            cmds.undoInfo(closeChunk=True)
            self._load_module_metadata_from_scene()
            self._refresh_all_module_details()
            dag.enable_evaluation()

    def auto_detect_face_joints(self, key_path, list_widget):
        slot = key_path[0]
        all_joints = cmds.ls(type="joint") or []
        detected = []

        if slot in ["LeftBrow", "RightBrow"]:
            prefix = "l_brow" if "Left" in slot else "r_brow"
            detected = [j for j in all_joints if j.lower().startswith(prefix)]
            detected.sort()
        elif slot in ["LeftEyelid", "RightEyelid"]:
            prefix = "l_eyelid" if "Left" in slot else "r_eyelid"
            if len(key_path) > 2 and key_path[1] in ["inner", "outer"]:
                target_suffix = "inner_eyelidTip" if key_path[1] == "inner" else "outer_eyelidTip"
                detected = [j for j in all_joints if prefix in j.lower() and target_suffix in j]
            else:
                detected = [j for j in all_joints if prefix in j.lower() and "fol" not in j.lower()]
                detected.sort()
        elif slot == "LipChain":
            detected = [j for j in all_joints if "lip" in j.lower() or "corner" in j.lower()]
            detected.sort()
        elif slot == "Jaw":
            detected = [j for j in all_joints if "jaw" in j.lower()]
        elif slot == "TongueChain":
            detected = [j for j in all_joints if "tongue" in j.lower()]
            detected.sort()
        elif slot in ["UpperTeeth", "LowerTeeth"]:
            term = "upper_teeth" if "Upper" in slot else "lower_teeth"
            detected = [j for j in all_joints if term in j.lower()]
        elif slot in ["LeftEye", "RightEye"]:
            term = "l_eye" if "Left" in slot else "r_eye"
            detected = [j for j in all_joints if j.lower() == term or j.lower() == term + "1"]
        elif slot == "NoseRoot":
            detected = [j for j in all_joints if "nose_root" in j.lower()]

        if detected:
            self._update_list_widget(list_widget, detected)

            # Sync the mapping dict immediately so detail panels can reflect changes
            self.create_rig_mapping()
            self._refresh_all_module_details()

    def create_single_control(self):
        sel = cmds.ls(sl=True, type="joint")
        if not sel:
            cmds.warning("Please select at least one joint to create controls for.")
            return

        parent = self.ctrl_parent_field.text().strip() or None
        shape = self.ctrl_shape_combo.currentText().lower()
        if shape == "double arrow":
            shape = "arrow"

        try:
            module_id = self.ctrl_module_name_field.text().strip()
            if not module_id:
                module_id = "Controls - {}".format(sel[0].split("|")[-1])
            spec = create_rig.dynamic_module_spec(
                sel,
                parent=parent,
                control_shape=shape,
                sub_ctrls=False,
                keep_constraint=True,
            )
            create_rig.register_dynamic_rig_module(
                module_id, "controls", spec, build_now=True
            )
            self._notify_operation(
                "Controls Created",
                "Control module '{}' created and registered for rebuild.".format(module_id),
                "success",
            )
        except Exception as e:
            self._notify_operation("Control Creation Failed", f"Failed to create control(s):\r\n{e}", "error")
            cmds.warning(f"Failed to create control(s): {e}")

    def create_additional_limb_module(self, module_type):
        """Build and register an arbitrary additional arm or leg chain."""
        if _adjustment_in_progress(self):
            return
        reload_rig_function_stack()
        joints = cmds.ls(selection=True, type="joint", long=True) or []
        module_id = self.extra_limb_name_field.text().strip()
        parent = self.extra_limb_parent_field.text().strip() or None
        required = 3 if module_type == "arm" else 4
        maximum = 3 if module_type == "arm" else 5
        if not module_id:
            cmds.warning("Enter a unique module name for the additional limb.")
            return
        if len(joints) < required or len(joints) > maximum:
            cmds.warning(
                "Select {} ordered joints for an arm or 4–5 for a leg; received {}.".format(
                    required if module_type == "arm" else "4–5", len(joints)
                )
            )
            return
        for parent_joint, child_joint in zip(joints[:-1], joints[1:]):
            actual = cmds.listRelatives(child_joint, parent=True, type="joint", fullPath=True) or []
            expected = (cmds.ls(parent_joint, long=True) or [parent_joint])[0]
            if not actual or actual[0] != expected:
                cmds.warning("Selected limb joints must be a direct parent-to-child chain.")
                return
        if not parent or not cmds.objExists(parent):
            cmds.warning("Choose an existing parent control for the additional limb.")
            return
        try:
            spec = create_rig.dynamic_module_spec(joints, parent=parent)
            create_rig.register_dynamic_rig_module(
                module_id, module_type, spec, build_now=True
            )
            self._notify_operation(
                "Additional Limb Created",
                "{} module '{}' created and registered for full-rig rebuild.".format(
                    module_type.title(), module_id
                ),
                "success",
            )
        except Exception as exc:
            traceback.print_exc()
            self._notify_operation(
                "Additional Limb Failed",
                "Failed to create '{}':\r\n{}".format(module_id, exc),
                "error",
            )

    def create_surface_rig_with_drivers(self):
        reload_rig_function_stack()
        sel = cmds.ls(sl=True, type="joint")
        if not sel:
            cmds.warning("Please select a joint chain to create a surface rig.")
            return

        parent = self.surface_parent_field.text().strip() or None
        loft_name = self.surf_name_field.text().strip() or "eyelid"
        region = self.surf_region_combo.currentText()
        side = "c" if region == "center_eyelid" else self.surf_side_combo.currentText()
        offset = self.surf_offset_spin.value()

        indices_text = self.surf_indices_field.text().strip()
        driver_indices = None
        if indices_text:
            try:
                driver_indices = [int(x.strip()) for x in indices_text.split(",") if x.strip()]
            except ValueError:
                cmds.warning("Invalid driver indices format. Using None.")

        try:
            module_id = self.surf_module_name_field.text().strip()
            if not module_id:
                module_id = "Surface Rig - {}".format(loft_name)
            spec = create_rig.dynamic_module_spec(
                sel,
                parent=parent,
                loft_name=loft_name,
                offset=offset,
                driver_follicle_indices=driver_indices,
                side=side,
                region=region,
            )
            create_rig.register_dynamic_rig_module(
                module_id, "surface_rig", spec, build_now=True
            )
            self._notify_operation(
                "Surface Rig Created",
                "Surface module '{}' created and registered for rebuild.".format(module_id),
                "success",
            )
        except Exception as e:
            traceback.print_exc()
            self._notify_operation("Surface Rig Failed", f"Failed to create surface rig:\r\n{e}", "error")
            cmds.warning(f"Failed to create surface rig: {e}")

    def sort_joints_by_bounding_box(self, joints):
        if not joints:
            return []
        if len(joints) <= 1:
            return joints

        positions = []
        for j in joints:
            try:
                positions.append(cmds.xform(j, q=True, ws=True, t=True))
            except (RuntimeError, TypeError, ValueError):
                positions.append([0.0, 0.0, 0.0])

        xs = [p[0] for p in positions]
        ys = [p[1] for p in positions]
        zs = [p[2] for p in positions]

        var_x = max(xs) - min(xs)
        var_y = max(ys) - min(ys)
        var_z = max(zs) - min(zs)

        if var_x >= var_y and var_x >= var_z:
            axis_idx = 0
        elif var_y >= var_x and var_y >= var_z:
            axis_idx = 1
        else:
            axis_idx = 2

        sorted_pairs = sorted(zip(joints, positions), key=lambda x: x[1][axis_idx])
        return [p[0] for p in sorted_pairs]

    def auto_detect_indices(self):
        sel = cmds.ls(sl=True, type="joint")
        region = self.surf_region_combo.currentText()
        if not sel:
            if region == "eyelid":
                self.surf_indices_field.setText("0, 9, 6, 3, 12, 15, 18, 20")
            elif region == "center_eyelid":
                self.surf_indices_field.setText("0, 2, 5, 8, 10, 12, 15, 18")
            elif region == "mouth":
                self.surf_indices_field.setText("0, 2, 5, 8, 10, 12, 15, 18")
            elif region == "brow":
                self.surf_indices_field.setText("0, 1, 2, 3, 4")
            else:
                self.surf_indices_field.setText("0, 1, 2")
            return

        sorted_joints = self.sort_joints_by_bounding_box(sel)
        N = len(sorted_joints)

        if N <= 2:
            self.surf_indices_field.setText(", ".join(map(str, range(N))))
            return

        indices = set()
        indices.add(0)
        indices.add(N - 1)

        for idx, jnt in enumerate(sorted_joints):
            name_lower = jnt.lower()
            if any(k in name_lower for k in ["corner", "inner", "outer", "mid", "center", "main"]):
                indices.add(idx)

        if region == "eyelid":
            target_count = 8
            if N == 21:
                self.surf_indices_field.setText("0, 9, 6, 3, 12, 15, 18, 20")
                return
        elif region == "center_eyelid":
            target_count = 8
            if N == 20:
                self.surf_indices_field.setText("0, 2, 5, 8, 10, 12, 15, 18")
                return
        elif region == "mouth":
            target_count = 8
            if N == 20:
                self.surf_indices_field.setText("0, 2, 5, 8, 10, 12, 15, 18")
                return
        elif region == "brow":
            target_count = 5
        else:
            target_count = 3

        if len(indices) < target_count:
            even_indices = [int(round(i * (N - 1) / (target_count - 1))) for i in range(target_count)]
            for val in even_indices:
                indices.add(val)

        final_indices = sorted(list(indices))
        self.surf_indices_field.setText(", ".join(map(str, final_indices)))

    def _pick_parent(self, field):
        sel = cmds.ls(sl=True)
        if sel:
            field.setText(sel[0])

    def make_selector_callback(self, slot):
        def callback():
            self.current_slot = slot
            self.selector_field.setText(self.fields.get(slot, ""))
            self.single_selector_widget.show()
            self.selector_button.setText("Pick " + slot)

        return callback

    def update_button_color(self, slot):
        if slot not in self.buttons:
            return
        joint_data = self.fields.get(slot, "")
        joint = joint_data["joint"] if isinstance(joint_data, dict) else joint_data

        if joint and cmds.objExists(joint):
            self.buttons[slot].setStyleSheet("background-color: green;")
        else:
            self.buttons[slot].setStyleSheet("background-color: lightcoral;")

    def get_opposite_slot(self, slot):
        if slot.startswith("Left"):
            return slot.replace("Left", "Right", 1)
        elif slot.startswith("Right"):
            return slot.replace("Right", "Left", 1)
        return None

    def mirror_joint_name(self, name: str) -> str:
        # 1. Suffix-based swaps (_l / _r / _L / _R at END only)
        if re.search(r'_[lL]$', name):
            suffix = name[-1]
            opp = 'r' if suffix == 'l' else 'R' if suffix == 'L' else suffix
            return name[:-2] + '_' + opp
        if re.search(r'_[rR]$', name):
            suffix = name[-1]
            opp = 'l' if suffix == 'r' else 'L' if suffix == 'R' else suffix
            return name[:-2] + '_' + opp

        # 2. Prefix-based swaps (L_ / R_ / l_ / r_ at START only)
        if re.match(r'^[lL]_', name):
            prefix = name[0]
            opp = 'r' if prefix == 'l' else 'R' if prefix == 'L' else prefix
            return opp + '_' + name[2:]
        if re.match(r'^[rR]_', name):
            prefix = name[0]
            opp = 'l' if prefix == 'r' else 'L' if prefix == 'R' else prefix
            return opp + '_' + name[2:]

        # 3. Whole-word swaps (Left / Right)
        word_swaps = {
            r'\bLeft\b': 'Right',
            r'\bRight\b': 'Left',
            r'\bleft\b': 'right',
            r'\bright\b': 'left',
        }

        for pattern, replacement in word_swaps.items():
            if re.search(pattern, name):
                return re.sub(pattern, replacement, name)

        return name

    def pick_selected_joint(self):
        sel = cmds.ls(selection=True, type="joint")
        if sel and self.current_slot:
            self.selector_field.setText(sel[0])
            self.fields[self.current_slot] = sel[0]
            self.update_button_color(self.current_slot)
            opposite_slot = self.get_opposite_slot(self.current_slot)
            if opposite_slot and opposite_slot in self.fields:
                mirrored = self.mirror_joint_name(sel[0])
                if cmds.objExists(mirrored):
                    self.fields[opposite_slot] = mirrored
                    self.update_button_color(opposite_slot)
            self._refresh_all_module_details()

    def load_definition(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Load Joint Map", "", "JSON Files (*.json)")
        if not path:
            return
        body, face = self._mapping_values_from_ui()

        def overlay(current, incoming, prefix):
            if not isinstance(incoming, dict):
                raise ValueError(f"Expected slot records in {prefix}")
            for key, value in incoming.items():
                if key not in current or key == "index":
                    continue
                if isinstance(current[key], dict):
                    overlay(current[key], value, prefix + "." + key)
                elif key == "joint" and isinstance(value, str):
                    current[key] = value.strip()
                elif key == "joints" and isinstance(value, list) and all(
                    isinstance(node, str) and node.strip() for node in value
                ):
                    current[key] = [node.strip() for node in value]
                elif key in ("joint", "joints"):
                    raise ValueError(f"Invalid joint assignment in {prefix}.{key}")

        try:
            with open(path, encoding="utf-8-sig") as stream:
                data = json.load(stream)
            if not isinstance(data, dict):
                raise ValueError("Expected a HIK mapping object.")
            mapping = data.get("mapping", data)
            if not isinstance(mapping, dict) or not (mapping.keys() & body.keys()):
                raise ValueError("No recognized HIK body slots found.")
            overlay(body, mapping, "body")
            overlay(face, data.get("face_mapping", {}), "face")
        except (OSError, ValueError) as exc:
            self._notify_operation("Load Joint Map", str(exc), "error")
            return
        self._apply_rig_mapping_to_ui(body, face)
        self._refresh_all_module_details()
        self._notify_operation("Load Joint Map", "Loaded joint assignments from " + path, "success")
        return body, face

    def save_definition(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save Joint Map", "", "JSON Files (*.json)")
        if not path:
            return
        body, face = self._mapping_values_from_ui()
        # Use the profile envelope already understood by hik_mapping.load_profile.
        data = {"mapping": body, "face_mapping": face}
        output = QtCore.QSaveFile(path)
        try:
            encoded = json.dumps(data, indent=4, ensure_ascii=False).encode("utf-8")
            if not output.open(QtCore.QIODevice.WriteOnly):
                raise OSError(output.errorString())
            if output.write(encoded) != len(encoded) or not output.commit():
                raise OSError(output.errorString())
        except (OSError, TypeError, ValueError) as exc:
            output.cancelWriting()
            self._notify_operation("Save Joint Map", str(exc), "error")
            return
        self._notify_operation("Save Joint Map", "Saved body and face assignments to " + path, "success")
        return path

    def auto_detect(self):
        roots = joints.find_skinned_or_top_joints(namespace='') or []
        if not roots:
            self._notify_operation(
                "Auto Detect Bones",
                "No skinned or top-level joint hierarchy was found in the scene.",
                "warning",
            )
            return
        root_joint = roots[0]
        try:
            if MAYA_HOST:
                from maya_tools.Rigging import skeleton_detection
                detection = skeleton_detection.detect_scene_skeleton()
            else:
                detection = setup_hik.detect_scene_skeleton()
            if detection.get("skeleton_type") == "quadruped":
                if not self._auto_detect_quadruped_mapping(silent=False):
                    raise RuntimeError("Quadruped HumanIK mapping could not be completed.")
                self._notify_operation(
                    "Auto Detect Bones",
                    "Mapped the quadruped torso, all four legs, paws, and front digits from {}.".format(
                        root_joint
                    ),
                    "success",
                )
                return
        except Exception as exc:
            print("[Warning] Quadruped HIK auto-detection failed: {}".format(exc))
        if not self.create_rig_mapping(refresh_details=False):
            self._notify_operation(
                "Auto Detect Bones",
                "The scene mapping could not be completed. See the Script Editor for details.",
                "error",
            )
            return
        self._notify_operation(
            "Auto Detect Bones",
            "Mapped body and face joints from {}. Existing manual assignments were preserved.".format(
                root_joint
            ),
            "success",
        )

    def get_uproject(self, directory):
        file_name, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Select Unreal Project", directory,
                                                             "Unreal Project (*.uproject)")
        if file_name:
            return file_name.replace('\\', '/')
        return None

    def guess_joint_map_from_root(self, root_joint):
        result = setup_hik.guess_joint_map_from_root(root_joint, self.default_map)
        if MAYA_HOST:
            paths = setup_hik.hierarchy_joint_paths(root_joint)
            self.default_face_map = setup_hik.resolve_face_mapping(
                setup_hik.populate_default_face_map_from_scene(), lambda name: paths.get(name, "")
            )
        return result

    def create_hik_character(self):
        if _adjustment_in_progress(self):
            return
        char_name = self.char_name.text()
        export_path = self.export_path.text()

        def is_valid_hik_slot(slot):
            # Exclude roll / twist / leaf / HipSwing slots entirely
            banned = ["Roll", "HipSwing"]
            return not any(b in slot for b in banned)

        if self._resolved_rig_mapping_mode() == "quadruped":
            # A built quadruped rig can temporarily put generated IK/FK driver
            # joints in the visible mapping fields. Those nodes disappear when
            # HIK export removes the rig, so refresh generated/stale entries
            # from the role-tagged deformation skeleton before validation.
            from maya_tools.Rigging import skeleton_detection

            detected_slots = dict(
                (skeleton_detection.quadruped_mapping() if MAYA_HOST
                 else setup_hik.quadruped_mapping()).get("hik_slots") or {}
            )
            for slot, detected_joint in detected_slots.items():
                current = str(self.fields.get(slot) or "")
                leaf = current.rsplit("|", 1)[-1].casefold()
                generated = (
                    "_driver" in leaf
                    or "_ctrl" in leaf
                    or "_ik_" in leaf
                    or "_fk_" in leaf
                )
                if detected_joint and (
                    not current or not cmds.objExists(current) or generated
                ):
                    self.fields[slot] = detected_joint
                    if slot in self.default_map:
                        self.default_map[slot]["joint"] = detected_joint

        joint_map = {
            slot: [self.fields.get(slot), self.default_map[slot].get("index")]
            for slot in self.default_map
            if self.fields.get(slot) and is_valid_hik_slot(slot)
        }

        if len(joint_map) < 5:
            cmds.warning("Not enough joints assigned to create a valid character.")
            return

        try:
            definition = setup_hik.setup_hik_character(
                char_name, joint_map, export_path, self.namespace.text()
            )
        except (KeyError, RuntimeError, ValueError) as exc:
            self._notify_operation("Character Definition Failed", str(exc), "error")
            return None
        if self.host_mode == "tech_connector":
            self._notify_operation("Character Defined", "Stored the joint assignments and reference pose in the native scene. No FBX was exported.", "success")
            return definition

        if self.unreal_checkbox.isChecked():
            uproject = self.get_uproject("C:/")
            if uproject:
                http_server_path = os.path.join(
                    os.path.dirname(os.path.dirname(os.path.dirname(script_dir))),
                    "unreal_tools",
                    "http_server.py"
                ).replace('\\', '/')

                upd.add_unreal_startup_script(uproject, http_server_path)
                log_path = upd.get_latest_unreal_log(uproject)
                cmd_path = upd.get_unreal_cmd_exe(uproject)

                try:
                    skel_meshes = usp.run_get_skeletons(
                        uproject, log_path, cmd_path, "SkeletalMesh"
                    )
                except Exception as exc:
                    self._notify_operation("Unreal Asset Discovery Failed", str(exc), "error")
                    return
                if not skel_meshes:
                    self._notify_operation(
                        "No Skeletal Meshes",
                        "No SkeletalMesh assets were found under /Game in Unreal.",
                        "warning",
                    )
                    return

                quadruped_mapping = None
                if self._resolved_rig_mapping_mode() == "quadruped":
                    quadruped_mapping = (
                        self.quadruped_mapping
                        or self._auto_detect_quadruped_mapping(silent=False)
                    )
                    if not quadruped_mapping:
                        return
                self.popup = ControlRigPopup(
                    skel_meshes, joint_map, uproject,
                    quadruped_mapping=quadruped_mapping,
                )
                self.popup.exec_()

    def load_settings_from_selection(self):
        sel = cmds.ls(sl=True)
        if not sel:
            self._notify_operation(
                "Load Settings",
                "Please select a control or joint in the scene first.",
                "warning",
            )
            return

        node = sel[0]
        node_lower = node.lower()
        is_body = any(t in node_lower for t in
                      ["upperarm", "lowerarm", "hand", "clavicle", "thigh", "knee", "ankle", "toe", "foot", "leg",
                       "arm"])

        parent_ctrl = ""
        jaw_ctrl = ""
        jaw_jnt = ""

        ctrl = None
        if node.endswith("_ctrl"):
            ctrl = node
        elif cmds.objExists(node + "_ctrl"):
            ctrl = node + "_ctrl"
        elif cmds.objectType(node) == "joint":
            if cmds.objExists(node + "_ctrl"):
                ctrl = node + "_ctrl"
            elif node.startswith("l_") or node.startswith("r_"):
                side = node[0]
                part = node[2:]
                for suffix in ["_fk_ctrl", "_ik_ctrl", "_ctrl"]:
                    if cmds.objExists(f"{side}_{part}{suffix}"):
                        ctrl = f"{side}_{part}{suffix}"
                        break

        if ctrl:
            pad = ctrl + "_pad"
            if not cmds.objExists(pad):
                pad = ctrl + "_main_ctrl_pad"
            if not cmds.objExists(pad):
                parents = cmds.listRelatives(ctrl, p=True)
                if parents:
                    pad = parents[0]

            if cmds.objExists(pad):
                p = cmds.listRelatives(pad, p=True)
                if p:
                    parent_ctrl = p[0]
                    # Strip pad suffixes to get the clean control node itself
                    for suffix in ["_ctrl_sdk_pad", "_sdk_pad", "_ctrl_pad", "_pad"]:
                        if parent_ctrl.endswith(suffix):
                            parent_ctrl = parent_ctrl[:-len(suffix)]
                            if suffix in ["_ctrl_sdk_pad", "_ctrl_pad"]:
                                parent_ctrl += "_ctrl"
                            break

        for j_c in ["jaw_ctrl", "mandible_ctrl"]:
            if cmds.objExists(j_c):
                jaw_ctrl = j_c
                break

        self.create_rig_mapping()
        jaw_jnt = self.fields.get("Jaw", {}).get("joint") or self.default_face_map.get("Jaw", {}).get("joint") or "jaw"
        if not cmds.objExists(jaw_jnt):
            jaw_jnt = "jaw"

        if parent_ctrl:
            if is_body:
                self.body_parent_field.setText(parent_ctrl)
            else:
                self.module_parent_field.setText(parent_ctrl)

        if not is_body:
            if jaw_ctrl:
                self.module_jaw_ctrl_field.setText(jaw_ctrl)
            if jaw_jnt and cmds.objExists(jaw_jnt):
                self.module_jaw_jnt_field.setText(jaw_jnt)

        msg = f"Loaded settings from selection (detected as {'Body' if is_body else 'Face'}):"
        if parent_ctrl: msg += f"\r\n• Parent: {parent_ctrl}"
        if not is_body:
            if jaw_ctrl: msg += f"\r\n• Jaw Control: {jaw_ctrl}"
            if jaw_jnt: msg += f"\r\n• Jaw Joint: {jaw_jnt}"
        self._notify_operation("Settings Loaded", msg, "success")
        self._refresh_all_module_details()

    def _on_tab_changed(self, index):
        """Handle lightweight tab activation without rescanning the scene.

        Module status already refreshes after build/remove operations and via
        the explicit Refresh Module Details button. A tab click must remain a
        pure UI operation; live extension discovery walks the Maya graph and
        is intentionally not run here.
        """
        return None

    def _load_module_metadata_from_scene(
        self, report_missing=True, refresh_details=True
    ):
        """
        Read rig_module_store and refresh all detail widgets.

        When report_missing is False, stale saved-joint references are ignored
        silently. This is used during initial UI startup.
        """
        try:
            all_meta = create_rig.get_all_module_metadata()
        except Exception as e:
            cmds.warning(f"[HIK UI] Could not read module metadata: {e}")
            return

        # Key normalisation map — attr key → display name
        key_to_display = {
            "root___origin": "Root / Origin",
            "pelvis___hips": "Pelvis & Hips",
            "spine": "Spine",
            "left_clavicle": "Left Clavicle",
            "right_clavicle": "Right Clavicle",
            "neck": "Neck",
            "head": "Head",
            "left_arm": "Left Arm",
            "right_arm": "Right Arm",
            "left_leg": "Left Leg",
            "right_leg": "Right Leg",
            "brows__left_": "Brows (Left)",
            "brows__right_": "Brows (Right)",
            "eyelids__left_": "Eyelids (Left)",
            "eyelids__right_": "Eyelids (Right)",
            "mouth___lips": "Mouth & Lips",
            "eyes_aim": "Eyes Aim",
            "tongue": "Tongue",
            "teeth": "Teeth",
            "other_face_joints": "Other Face Joints",
        }

        missing_joints = []
        for attr_key, data in all_meta.items():
            display_name = key_to_display.get(attr_key)
            if display_name is None:
                for k, v in key_to_display.items():
                    if attr_key.startswith(k) or k.startswith(attr_key):
                        display_name = v
                        break
            if display_name is None:
                continue
            if data.get("built"):
                for jnt in data.get("joints", []):
                    if jnt and not cmds.objExists(jnt):
                        missing_joints.append((display_name, jnt))

        if missing_joints and report_missing:
            unique_missing = {
                (module_name, joint_name)
                for module_name, joint_name in missing_joints
                if joint_name
            }

            self._pending_module_discrepancies.update(unique_missing)

            if not self._defer_module_discrepancy_warnings:
                lines = [
                    f"  • [{module_name}] {joint_name}"
                    for module_name, joint_name in sorted(unique_missing)
                ]
                msg = (
                        "The following joints referenced by saved rig modules were "
                        "not found in the current scene:\r\n\r\n"
                        + "\r\n".join(lines)
                        + "\r\n\r\nThese missing references will be ignored."
                )
                cmds.warning("[HIK UI] Module discrepancy detected.")
                self._notify_operation(
                    "Module Discrepancy Warning", msg, "warning"
                )

        # Refreshing each module's live DAG/connection state is optional so UI
        # construction can defer that work until after the window first paints.
        if refresh_details:
            self._refresh_all_module_details()


def launch_hik_ui(
    parent=None,
    *,
    graph=None,
    selection_provider=None,
    undo_callback=None,
    refresh_callback=None,
):
    global hik_ui_instance
    if graph is not None and MAYA_HOST:
        raise RuntimeError("A TC rig graph cannot be bound inside Maya's HIK host mode.")
    previous_instance = globals().get("hik_ui_instance")
    if previous_instance is not None:
        try:
            if previous_instance.close() is False:
                return previous_instance
        except (RuntimeError, AttributeError):
            pass

    if graph is None:
        hik_ui_instance = HIKDefinitionUI(parent, host_mode="maya")
    else:
        # Bind only after a previous editor has accepted the close request.
        from tech_connector.services.dcc.tc_hik_ui_host import bind_tc_hik_host
        context = bind_tc_hik_host(
            graph,
            selection_provider=selection_provider,
            undo_callback=undo_callback,
            refresh_callback=refresh_callback,
        )
        try:
            hik_ui_instance = HIKDefinitionUI(parent, host_mode="tech_connector")
        except Exception:
            context.release()
            raise
        window = weakref.ref(hik_ui_instance)

        def forget_window():
            global hik_ui_instance
            if hik_ui_instance is window():
                hik_ui_instance = None

        hik_ui_instance.finished.connect(context.release)
        hik_ui_instance.destroyed.connect(context.release)
        hik_ui_instance.destroyed.connect(forget_window)
    hik_ui_instance.show()
    return hik_ui_instance


if __name__ == "__main__":
    launch_hik_ui()
