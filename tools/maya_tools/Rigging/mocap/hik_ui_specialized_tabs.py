"""Specialized FACS, corrective, ribbon, and QA tabs for the HIK UI."""

from __future__ import annotations

import json
import re

try:
    import maya.cmds as cmds
    from maya_tools.Rigging import create_rig
except ImportError:
    from tech_connector.services.dcc.tc_hik_ui_host import cmds, create_rig

try:
    maya_version_match = re.search(
        r"\d{4}", str(cmds.about(version=True))
    ) if hasattr(cmds, "about") else None
    maya_version = int(maya_version_match.group(0)) if maya_version_match else 0
    if maya_version and maya_version < 2025:
        from PySide2 import QtCore, QtWidgets
    else:
        from PySide6 import QtCore, QtWidgets
except (ImportError, RuntimeError):
    from PySide6 import QtCore, QtWidgets

try:
    from tech_connector.game_engine.authoring import facs_facial_rig_service
    from tech_connector.game_engine.authoring import pose_space_deformer_service
    from tech_connector.game_engine.authoring import ribbon_rig_service
except ImportError:
    facs_facial_rig_service = None
    pose_space_deformer_service = None
    ribbon_rig_service = None


class HIKSpecializedTabsMixin:
    """Provide specialized authoring and QA tabs for ``HIKDefinitionUI``."""

    def _build_facial_authoring_tab(self):
        tab = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(tab)
        intro = QtWidgets.QLabel(
            "Create animator-facing FACS Action Unit controls, connect matching facial shapes, "
            "and author combination correctives without replacing the current rig."
        )
        intro.setWordWrap(True); layout.addWidget(intro)
        self.facs_control_tree = QtWidgets.QTreeWidget()
        self.facs_control_tree.setHeaderLabels(["Control", "Action Unit", "Region", "Output Shape"])
        layout.addWidget(self.facs_control_tree, 1)
        buttons = QtWidgets.QHBoxLayout()
        create_button = QtWidgets.QPushButton("Create / Update Standard FACS Controls")
        connect_button = QtWidgets.QPushButton("Auto-Connect Matching Blend Shapes")
        corrective_button = QtWidgets.QPushButton("Build / Update Corrective Joint Rig")
        refresh_button = QtWidgets.QPushButton("Refresh")
        buttons.addWidget(create_button); buttons.addWidget(connect_button)
        buttons.addWidget(corrective_button); buttons.addWidget(refresh_button)
        buttons.addStretch(1); layout.addLayout(buttons)
        note = QtWidgets.QLabel(
            "Corrective shapes use the same multi-driver RBF contract in Tech Connector. "
            "Author or import the sculpted target, then add its driver pose in the Facial Rig asset editor."
        )
        note.setWordWrap(True); note.setStyleSheet("color:#9fc6dd; padding:4px;"); layout.addWidget(note)
        create_button.clicked.connect(self._create_standard_facs_controls)
        connect_button.clicked.connect(self._connect_facs_blend_shapes)
        corrective_button.clicked.connect(self._build_facial_corrective_joint_rig)
        refresh_button.clicked.connect(self._refresh_facs_controls)
        self.tabs.addTab(tab, "Facial FACS")
        self._refresh_facs_controls()

    def _facs_catalog(self):
        if facs_facial_rig_service is None:
            return ()
        return facs_facial_rig_service.default_facs_controls()

    def _refresh_facs_controls(self):
        tree = getattr(self, "facs_control_tree", None)
        if tree is None:
            return
        tree.clear()
        for control in self._facs_catalog():
            targets = ", ".join(output.target for output in control.outputs)
            item = QtWidgets.QTreeWidgetItem([
                control.control_id, control.action_unit, control.region, targets,
            ])
            tree.addTopLevelItem(item)
        for column in range(4):
            tree.resizeColumnToContents(column)

    def _facs_control_node(self, create=False):
        node = "TC_FACS_CTRL"
        if hasattr(cmds, "objExists") and cmds.objExists(node):
            return node
        if not create:
            return ""
        selected = cmds.ls(selection=True, transforms=True) or []
        node = selected[0] if selected else cmds.createNode("transform", name=node)
        if not cmds.objExists("FacialControls"):
            cmds.sets(name="FacialControls", empty=True)
        cmds.sets(node, add="FacialControls")
        return node

    def _create_standard_facs_controls(self):
        if facs_facial_rig_service is None:
            self._notify_operation("FACS Controls", "The shared facial authoring service is unavailable.", "error")
            return
        try:
            node = self._facs_control_node(create=True)
            created = 0
            for control in self._facs_catalog():
                attribute = control.control_id
                plug = "{}.{}".format(node, attribute)
                if not cmds.objExists(plug):
                    cmds.addAttr(
                        node, longName=attribute, attributeType="double",
                        minValue=control.minimum, maxValue=control.maximum,
                        defaultValue=0.0, keyable=True,
                    )
                    created += 1
            cmds.select(node, replace=True)
            self._notify_operation(
                "FACS Controls", "{} is ready with {} new Action Unit channels ({} total).".format(
                    node, created, len(self._facs_catalog())
                ), "success",
            )
        except Exception as exc:
            self._notify_operation("FACS Controls", str(exc), "error")

    @staticmethod
    def _normalized_facial_name(value):
        return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())

    def _connect_facs_blend_shapes(self):
        try:
            control_node = self._facs_control_node(create=False)
            if not control_node:
                raise RuntimeError("Create the standard FACS controls first.")
            selected = cmds.ls(selection=True, long=True) or []
            blend_shapes = []
            for node in selected:
                blend_shapes.extend(cmds.ls(cmds.listHistory(node) or [], type="blendShape") or [])
            if not blend_shapes:
                blend_shapes = cmds.ls(type="blendShape") or []
            connected = 0
            aliases = {}
            for deformer in dict.fromkeys(blend_shapes):
                values = cmds.aliasAttr(deformer, query=True) or []
                for index in range(0, len(values) - 1, 2):
                    aliases.setdefault(self._normalized_facial_name(values[index]), []).append(
                        "{}.{}".format(deformer, values[index])
                    )
            for control in self._facs_catalog():
                source = "{}.{}".format(control_node, control.control_id)
                candidates = []
                for output in control.outputs:
                    candidates.extend(aliases.get(self._normalized_facial_name(output.target), ()))
                for destination in candidates:
                    incoming = cmds.listConnections(destination, source=True, destination=False, plugs=True) or []
                    if incoming and source not in incoming:
                        continue
                    if source not in incoming:
                        cmds.connectAttr(source, destination, force=False)
                        connected += 1
            self._notify_operation(
                "FACS Blend Shapes", "Connected {} matching FACS channels across {} blend-shape deformers.".format(
                    connected, len(set(blend_shapes))
                ), "success" if connected else "warning",
            )
        except Exception as exc:
            self._notify_operation("FACS Blend Shapes", str(exc), "error")

    def _build_facial_corrective_joint_rig(self):
        """Create a non-destructive, skin-ready corrective skeleton and FACS drivers."""
        if facs_facial_rig_service is None:
            self._notify_operation("Facial Corrective Joints", "The shared facial authoring service is unavailable.", "error")
            return
        try:
            from tech_connector.game_engine.authoring import facial_corrective_joint_service

            contract = facial_corrective_joint_service.build_facial_corrective_joint_rig()
            control_node = self._facs_control_node(create=True)
            root_group = "TC_FacialCorrectives_GRP"
            if not cmds.objExists(root_group):
                root_group = cmds.createNode("transform", name=root_group)
            joints = {}
            created = 0
            for row in contract["joints"]:
                joint_id = str(row["joint_id"])
                if cmds.objExists(joint_id):
                    joint = joint_id
                else:
                    joint = cmds.createNode("joint", name=joint_id)
                    created += 1
                joints[joint_id] = joint
            for row in contract["joints"]:
                joint = joints[str(row["joint_id"])]
                parent_id = str(row.get("parent_id") or "")
                parent = joints.get(parent_id, root_group)
                current_parent = cmds.listRelatives(joint, parent=True, fullPath=False) or []
                if not current_parent or current_parent[0] != parent:
                    cmds.parent(joint, parent)
            connected = 0
            driven_channels = set()
            for row in contract["drivers"]:
                source = "{}.{}".format(control_node, row["control_id"])
                joint = joints[str(row["joint_id"])]
                if not cmds.objExists(source):
                    continue
                channel_groups = (
                    ("translate", row.get("translation") or (0.0, 0.0, 0.0), ("X", "Y", "Z"), 0.0),
                    ("rotate", row.get("rotation") or (0.0, 0.0, 0.0), ("X", "Y", "Z"), 0.0),
                    ("scale", row.get("scale") or (0.0, 0.0, 0.0), ("X", "Y", "Z"), 1.0),
                )
                for prefix, values, axes, base in channel_groups:
                    for axis, delta in zip(axes, values):
                        if abs(float(delta)) <= 1.0e-8:
                            continue
                        destination = "{}.{}{}".format(joint, prefix, axis)
                        key = (source, destination)
                        if key in driven_channels:
                            continue
                        driven_channels.add(key)
                        cmds.setDrivenKeyframe(destination, currentDriver=source, driverValue=0.0, value=base)
                        cmds.setDrivenKeyframe(
                            destination, currentDriver=source, driverValue=1.0,
                            value=base + float(delta) * float(row.get("weight", 1.0)),
                            inTangentType="spline", outTangentType="spline",
                        )
                        connected += 1
            metadata_plug = root_group + ".tcFacialCorrectiveRig"
            if not cmds.objExists(metadata_plug):
                cmds.addAttr(root_group, longName="tcFacialCorrectiveRig", dataType="string")
            cmds.setAttr(metadata_plug, json.dumps(contract, sort_keys=True), type="string")
            cmds.select(root_group, replace=True)
            self._notify_operation(
                "Facial Corrective Joints",
                "{} joints ready ({} created), with {} driven transform channels from {} FACS controls.".format(
                    len(joints), created, connected, len(self._facs_catalog())
                ),
                "success" if connected else "warning",
            )
        except Exception as exc:
            self._notify_operation("Facial Corrective Joints", str(exc), "error")
