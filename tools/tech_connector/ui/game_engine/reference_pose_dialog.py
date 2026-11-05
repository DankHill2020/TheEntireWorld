"""Reference/retarget pose source selection; all edits remain staged until Save."""
from __future__ import annotations
from typing import Any
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QFormLayout,QComboBox,QDoubleSpinBox,QCheckBox,
                              QLineEdit,QLabel,QPushButton,QDialogButtonBox,QScrollArea,QWidget)
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.reference_pose_service import POSE_SCHEMA


class ReferencePoseDialog(QDialog):
    def __init__(self, api: TCEditorAPI, skeleton_id: str, values: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent);self.api=api;self.skeleton_id=skeleton_id;self.values=values;self.result_values=None
        self.setWindowTitle("Update Skeleton Pose from Asset");self.resize(590,480)
        root=QVBoxLayout(self);scroll=QScrollArea(self);scroll.setWidgetResizable(True);body=QWidget();form=QFormLayout(body);scroll.setWidget(body);root.addWidget(scroll)
        self.source=QComboBox();self.source.addItem("Select animation or pose asset","")
        for record in api.database.list_assets():
            if record.asset_type not in {"tc.animation_clip","tc.data"}:continue
            props=api.properties(record.asset_id)
            if props.get("skeleton_id")!=skeleton_id:continue
            if record.asset_type=="tc.data" and props.get("pose_schema")!=POSE_SCHEMA:continue
            self.source.addItem(record.source_path.stem+" — "+record.asset_type,record.asset_id)
        form.addRow("Source asset",self.source)
        self.frame=QDoubleSpinBox();self.frame.setRange(0,10000000);self.frame.setDecimals(3);form.addRow("Animation frame (fractional allowed)",self.frame)
        self.target=QComboBox();self.target.addItem("Reference pose","reference");self.target.addItem("Retarget pose","retarget");form.addRow("Update",self.target)
        self.translation=QCheckBox("Translation");self.translation.setChecked(True);self.rotation=QCheckBox("Rotation (Euler degrees)");self.rotation.setChecked(True);self.scale=QCheckBox("Scale")
        for box in [self.translation,self.rotation,self.scale]:form.addRow(box)
        self.bones=QLineEdit();self.bones.setPlaceholderText("All matching bones, or comma-separated names");form.addRow("Bone selection",self.bones)
        self.partial=QCheckBox("Keep unmatched target bones unchanged");self.partial.setChecked(True);form.addRow(self.partial)
        warning=QLabel("Local absolute transforms only. Retarget a source assigned to another skeleton first. Reference-pose changes do not rebind meshes or update inverse bind matrices. Changes are staged until you Save the skeleton.");warning.setWordWrap(True);form.addRow(warning)
        self.preview_button=QPushButton("Preview changes");form.addRow(self.preview_button)
        self.summary=QLabel("");self.summary.setWordWrap(True);form.addRow(self.summary)
        buttons=QDialogButtonBox(QDialogButtonBox.Apply|QDialogButtonBox.Cancel);root.addWidget(buttons)
        self.apply_button=buttons.button(QDialogButtonBox.Apply);self.apply_button.setText("Stage pose update");self.apply_button.setEnabled(False);self.apply_button.clicked.connect(self.accept);buttons.rejected.connect(self.reject)
        self.preview_button.clicked.connect(self.preview)
        for widget in [self.source,self.target]:widget.currentIndexChanged.connect(self.invalidate)
        self.frame.valueChanged.connect(self.invalidate);self.bones.textChanged.connect(self.invalidate)
        for widget in [self.translation,self.rotation,self.scale,self.partial]:widget.toggled.connect(self.invalidate)

    def invalidate(self, *args: Any) -> None:
        self.result_values=None;self.apply_button.setEnabled(False);self.summary.setText("Preview required after changing options.")
        source_id=self.source.currentData()
        source=self.api.database.asset(source_id) if source_id else None
        self.frame.setEnabled(source is not None and source.asset_type=="tc.animation_clip")

    def preview(self) -> None:
        try:
            channels=[key for key,box in [("translation",self.translation),("rotation",self.rotation),("scale",self.scale)] if box.isChecked()]
            bones=[name.strip() for name in self.bones.text().split(",") if name.strip()] or None
            result=self.api.preview_skeleton_pose_update(self.skeleton_id,str(self.source.currentData() or ""),frame=self.frame.value(),target=str(self.target.currentData()),channels=channels,bones=bones,allow_partial=self.partial.isChecked(),skeleton_properties=self.values)
            self.result_values=result["properties"]
            self.summary.setText("Update: "+", ".join(result["updated_bones"])+"\nUnchanged: "+", ".join(result["unchanged_bones"])+"\nIgnored source bones: "+", ".join(result["ignored_source_bones"])+"\n"+"\n".join(result["warnings"]))
            self.apply_button.setEnabled(True)
        except (ValueError,TypeError,KeyError) as exc:
            self.result_values=None;self.apply_button.setEnabled(False);self.summary.setText(str(exc))


def stage_reference_pose_update(editor: Any) -> None:
    api=TCEditorAPI(editor.project_root,database=editor.database)
    dialog=ReferencePoseDialog(api,editor.asset_id,editor._collect_editor_values(),editor)
    try:
        if dialog.exec()==QDialog.Accepted and dialog.result_values is not None:
            editor._capture_edit_snapshot()
            editor._apply_editor_values(dialog.result_values)
            editor._mark_specialized_dirty()
    finally:
        dialog.deleteLater()
