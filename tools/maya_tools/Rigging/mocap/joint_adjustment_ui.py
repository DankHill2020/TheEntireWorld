"""Maya-only controls for the temporary anatomical adjustment session."""

import weakref

try:
    from PySide2 import QtCore, QtWidgets
except ImportError:
    from PySide6 import QtCore, QtWidgets

from maya_tools.Rigging import joint_adjustment as adjustment


class AdjustmentPanel(QtWidgets.QGroupBox):
    def __init__(self, window):
        super().__init__("Manual Anatomical Adjustment", window)
        self.window = window
        self.session = None
        self._watching = False
        layout = QtWidgets.QVBoxLayout(self)
        controls = QtWidgets.QHBoxLayout()
        layout.addLayout(controls)
        self.enable = QtWidgets.QCheckBox("Enable Adjustment Rig")
        self.enable.setToolTip(
            "Enable to select a handle and activate Move in Object space. "
            "Uncheck to validate, apply and restore your previous tool without capturing a baseline.")
        self.enable.clicked.connect(lambda on: self._run(lambda: self._toggle(on)))
        controls.addWidget(self.enable)
        self.symmetry = QtWidgets.QCheckBox("Symmetrical Adjustments")
        controls.addWidget(self.symmetry)
        self.mode = QtWidgets.QComboBox()
        self.mode.addItems(adjustment.MODES)
        self.mode.setToolTip("Delta preserves the existing asymmetry. Absolute reflects the actual position.")
        self.symmetry.clicked.connect(lambda on: self.mode.setCurrentIndex(1 if on else 0))
        self.mode.currentTextChanged.connect(self._mode)
        self.mode.setCurrentText(adjustment.DEFAULT_MODE)
        self.symmetry.setToolTip("Drag either side to mirror all paired handles, including the face.")
        controls.addWidget(self.mode)

        self.tools = QtWidgets.QWidget()
        layout.addWidget(self.tools)
        grid = QtWidgets.QGridLayout(self.tools)
        grid.setContentsMargins(0, 0, 0, 0)
        regions = QtWidgets.QHBoxLayout()
        regions.addWidget(QtWidgets.QLabel("Show controls"))
        self.visibility = {}

        def visibility_box(key, label):
            # Maya's PySide2 can dispatch the zero-argument clicked overload
            # for a lambda with a second, defaulted argument.
            box = QtWidgets.QCheckBox(label)
            box.setChecked(key in adjustment.DEFAULT_VISIBLE_REGIONS)
            box.clicked.connect(lambda on: self._display(key, on))
            self.visibility[key] = box
            return box

        for name in adjustment.REGIONS:
            regions.addWidget(visibility_box(name, name))
        self.visibility["Arms"].setToolTip(
            "Wrist rings move only the wrist. The arrow moves the wrist with a proportional "
            "elbow shift and leaves the fingers fixed. The box also carries the hand tip and "
            "fingers. Moving the hand tip alone leaves the wrist controls in place.")
        self.visibility["Legs"].setToolTip(
            "Ankle rings move only the ankle. The arrow adds proportional knee movement. "
            "The box also carries the toes. At the toe tip, rings move just the tip and "
            "the small arrow moves the toe proportionally while the ankle stays fixed.")
        self.visibility["Hands"].setToolTip(
            "Show smaller finger and thumb handles. Drag a tip or base knuckle "
            "to move the two in-between knuckles proportionally.")
        self.visibility["Face"].setToolTip(
            "Drag a diamond to shape the lip, eyelid or brow surface. The wide bars move "
            "a brow or the whole mouth. Use the small rings to move one joint at a time.")
        grid.addLayout(regions, 0, 0, 1, 3)

        self.scope = QtWidgets.QComboBox()
        self.scope.addItems(adjustment.SCOPES)
        self.region = QtWidgets.QComboBox()
        self.region.addItems(adjustment.REGIONS)
        self.region.setEnabled(False)
        self.scope.currentIndexChanged.connect(lambda index: self.region.setEnabled(index == 1))
        grid.addWidget(QtWidgets.QLabel("One-shot mirror (absolute)"), 1, 0)
        grid.addWidget(self.scope, 1, 1)
        grid.addWidget(self.region, 1, 2)

        def button(label, action, row, column, span=1):
            widget = QtWidgets.QPushButton(label)
            widget.setAutoDefault(False)
            widget.clicked.connect(lambda checked=False: self._run(action))
            grid.addWidget(widget, row, column, 1, span)

        for column, label in enumerate(adjustment.DIRECTIONS):
            button(label, lambda name=label: self.session.mirror(
                name, self.scope.currentText(), self.region.currentText()), 2, column)

        self.options = {}
        for i, (key, label, default) in enumerate((
                ("parent_aim", "Maintain Parent X Aim", True),
                ("child_aim", "Maintain Child X Aim", True),
                ("twists", "Update Twist Joints", True),
                ("planes", "Maintain Limb Planes", True),
                ("hinges", "Maintain Hinge Axes", True),
                ("preserve_distal", "Preserve Distal Joint Positions", True),
                ("move_face", "Move Face with Head", False),
                ("finger_section", "Constrain to Finger Cross-Section", False))):
            box = QtWidgets.QCheckBox(label)
            box.setChecked(default)
            box.clicked.connect(self._options)
            grid.addWidget(box, 3 + i // 3, i % 3)
            self.options[key] = box

        self.options["twists"].setToolTip(
            "Distribute changes in bone length along the parent’s local X axis. "
            "When off, keep the same distance from the parent as the bone turns.")
        self.options["preserve_distal"].setToolTip(
            "Keep downstream pivots fixed during ordinary limb edits. The wrist, ankle "
            "and tip controls always use the movement indicated by their shape.")
        self.plane = QtWidgets.QComboBox()
        self.plane.addItems(("Auto", "Preserve plane", "Manual", "Preserve roll"))
        self.plane.currentIndexChanged.connect(self._options)
        grid.addWidget(self.plane, 5, 2)
        for col, (key, label) in enumerate((("Planes", "Display Anatomical Planes"),
                                            ("Axes", "Display Local Joint Axes"))):
            grid.addWidget(visibility_box(key, label), 6, col)
        self.turn = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(self.turn)
        row.setContentsMargins(0, 0, 0, 0)
        self.angle = QtWidgets.QDoubleSpinBox()
        self.angle.setRange(-180, 180)
        self.angle.setValue(5)
        self.angle.setSuffix("°")
        row.addWidget(self.angle)
        rotate = QtWidgets.QPushButton("Rotate Plane")
        rotate.setToolTip("Rotate the selected elbow or knee about the line joining the two ends.")
        rotate.clicked.connect(lambda: self._run(lambda: self.session.rotate_plane(self.angle.value())))
        row.addWidget(rotate)
        grid.addWidget(self.turn, 6, 2)
        self.turn.hide()

        straightness = QtWidgets.QHBoxLayout()
        straightness.addWidget(QtWidgets.QLabel("Spine Straightness"))
        straightness.addWidget(QtWidgets.QLabel("Current curve"))
        self.spine_slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.spine_slider.setAccessibleName("Spine Straightness")
        self.spine_slider.setRange(0, 100)
        self.spine_slider.setPageStep(10)
        self.spine_slider.setToolTip(
            "Blend the current curve toward the line from Pelvis to Spine5_Tip. "
            "Drag a middle spine handle to define a new 0% curve.")
        self.spine_slider.sliderPressed.connect(lambda: self.session.begin_spine_drag())
        self.spine_slider.sliderReleased.connect(lambda: self.session.end_spine_drag())
        self.spine_slider.valueChanged.connect(self._set_spine_straightness)
        straightness.addWidget(self.spine_slider, 1)
        straightness.addWidget(QtWidgets.QLabel("Straight"))
        self.spine_value = QtWidgets.QLabel("0%")
        self.spine_value.setMinimumWidth(self.spine_value.fontMetrics().horizontalAdvance("100%") + 8)
        self.spine_value.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        straightness.addWidget(self.spine_value)
        grid.addLayout(straightness, 7, 0, 1, 3)

        button("Reset Selected Adjustment", lambda: self.session.reset_selected(), 8, 0)
        button("Discard All Adjustments", self._discard, 8, 1)
        grid.addWidget(QtWidgets.QLabel("Uncheck Enable Adjustment Rig to apply."), 8, 2)
        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        layout.addWidget(self.status)
        existing = adjustment.active_session()
        if existing:
            # Undoing a completed session can bring the same controls back
            # after their original dialog has already closed.
            self._watch(existing)
            self.mode.setCurrentText(existing.mode)
            for key, box in self.options.items():
                box.setChecked(existing.options.get(key, False))
            self.plane.setCurrentText(existing.options["plane_mode"])
            self._update("Resumed manual adjustment.")
        else:
            self._update("After fitting, enable the rig and drag a handle. Cyan is left, orange is right.")

    def _run(self, action):
        try:
            action()
        except Exception as exc:
            self._update(str(exc), error=True)

    def _update(self, message, error=False):
        active = bool(self.session and self.session.active)
        self.enable.setChecked(active)
        self.tools.setEnabled(active)
        self.spine_slider.setEnabled(active and self.session.has_spine_span)
        self._sync_spine_slider()
        if active != self._watching:
            app = QtWidgets.QApplication.instance()
            if active:
                app.installEventFilter(self)
            else:
                app.removeEventFilter(self)
            self._watching = active
        self.status.setText(message)
        self.status.setStyleSheet("color: #f5b370" if error else "")

    def eventFilter(self, watched, event):
        if self.session and self.session.active:
            if event.type() == QtCore.QEvent.MouseButtonPress:
                self.session.begin_drag()
            elif event.type() in (QtCore.QEvent.MouseButtonRelease, QtCore.QEvent.ApplicationDeactivate):
                self.session.end_drag()
                self.session.end_spine_drag()
        return False

    def _sync_spine_slider(self):
        value = self.session.spine_straightness if self.session and self.session.active else 0
        self.spine_value.setText(f"{value}%")
        blocked = self.spine_slider.blockSignals(True)
        try:
            self.spine_slider.setValue(value)
        finally:
            self.spine_slider.blockSignals(blocked)

    def _set_spine_straightness(self, value):
        if self.session and self.session.active:
            self._run(lambda: self.session.set_spine_straightness(value))
        self._sync_spine_slider()

    def _mode(self, value):
        self.symmetry.setChecked(value != "Off")
        if self.session:
            self.session.mode = value

    def _options(self, *_):
        self.turn.setVisible(self.plane.currentText() == "Manual")
        if self.session:
            self.session.options.update({k: box.isChecked() for k, box in self.options.items()})
            self.session.options["plane_mode"] = self.plane.currentText()

    def _display(self, key, on):
        self._run(lambda: self.session.set_visibility(key, on))

    def _toggle(self, on):
        if not on:
            self._apply()
            return
        if self.window._resolved_rig_mapping_mode() == "quadruped":
            raise ValueError("Manual anatomical adjustment requires the biped mapping.")
        body, face = self.window._placement_mapping(self.window.rig_template_namespace_field.text().strip())
        session = adjustment.AdjustmentSession(body, face)
        self._watch(session)
        self._options()
        if not session.plane or not session.pairs:
            self.mode.setCurrentText("Off")
        self._mode(self.mode.currentText())
        session.visible_regions = {name for name in adjustment.REGIONS
                                   if self.visibility[name].isChecked()}
        session.enable()
        for region, box in self.visibility.items():
            if region in adjustment.REGIONS:
                box.setChecked(region in session.visible_regions)
            elif box.isChecked():
                self._display(region, True)

    def _watch(self, session):
        panel = weakref.ref(self)

        def update(message):
            view = panel()
            if view:
                try:
                    if session.active:
                        view.session = session
                    view._update(message, bool(session.error))
                except RuntimeError:
                    # Qt may already have destroyed the dialog during scene teardown.
                    session.notify = None

        session.notify = update
        self.session = session

    def _apply(self):
        self.session.apply()
        self._update("Adjustments applied. Capture a baseline in Joint Placement when ready.")

    def _discard(self):
        self.session.discard()
        self._update("Restored the original skeleton.")

    def finish_for_close(self):
        if not self.session or not self.session.active:
            return True
        if self.session.history or self.session.manual_rotations:
            box = QtWidgets.QMessageBox
            result = box.question(self, "Finish Joint Adjustments", "Apply adjustments before closing?",
                                  box.Apply | box.Discard | box.Cancel, box.Cancel)
            if result == box.Cancel:
                return False
            self._run(self._apply if result == box.Apply else self._discard)
        else:
            self._run(self._discard)
        return not self.session.active
