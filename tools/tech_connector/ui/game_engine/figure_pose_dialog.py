"""Native pose draft for editable Garden figures. Work runs off the GUI thread."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, QRunnable, QSignalBlocker, Qt, QThreadPool, Signal, Slot
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout,
    QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)


def render_projections(source, result, check=None):
    """Project actual mesh triangles for rest, posed and side inspection. Flat studio light."""
    import numpy as np
    from tech_connector.game_engine.authoring.figure_asset_service import _garden, _geometry, _members

    colors = {m["name"]: m["color"] for m in source["materials"]}
    matrices = {p["name"]: np.array(p["matrix"]).reshape(4, 4) for p in result["parts"]}
    vertices, moved, colors_by_face = [], [], []
    for part, repeat, name in _members(source["parts"]):
        if check:
            check()
        offset = _garden([v + repeat*s for v, s in zip(part["location"], part.get("step", [0]*3))])
        mesh = _geometry(part)
        points = np.asarray(mesh.vertices) + offset
        faces = [(f[0], f[j], f[j+1]) for f in mesh.faces for j in range(1, len(f)-1)]
        m = matrices[name]
        vertices.append(points[faces])
        moved.append((points @ m[:3, :3] + m[3, :3])[faces])
        colors_by_face.extend([colors[part["material"]]] * len(faces))
    rest, posed = np.concatenate(vertices), np.concatenate(moved)
    palette = np.asarray(colors_by_face)[:, :3]
    views = (rest, posed, posed[:, :, [2, 1, 0]] * [1, 1, -1])
    combined = np.concatenate(views).reshape(-1, 3)
    scale = min(346 / np.ptp(combined[:, 0]), 420 / np.ptp(combined[:, 1]))
    middle = .5 * (combined[:, 1].min() + combined[:, 1].max())
    front_x = .5 * (combined[:2*rest.size//3, 0].max() + combined[:2*rest.size//3, 0].min())
    output = []
    for i, view in enumerate(views):
        if check:
            check()
        center = front_x if i != 2 else .5*(view[:, :, 0].max()+view[:, :, 0].min())
        points = (view[:, :, :2] - [center, middle]) * [scale, -scale] + [192, 232]
        normals = np.cross(view[:, 1]-view[:, 0], view[:, 2]-view[:, 0])
        normals /= np.maximum(1e-14, np.linalg.norm(normals, axis=1, keepdims=True))
        light = .38 + .62*np.maximum(0, normals @ [-.44, .64, .63])
        rgb = (255*np.clip(palette*light[:, None], 0, 1)**(1/2.2)).astype('uint8')
        output.append(_draw_surface(points, view[:, :, 2], normals[:, 2], rgb, check))
    return output


def _draw_surface(points, depth, facing, colors, check):
    """Resolve intersecting shells per sample, with bounded chunks for dense geometry."""
    import numpy as np

    width, height = 768, 928
    depth_buffer = np.full(width*height, -np.inf)
    pixels = np.empty((width*height, 3), dtype=np.uint8)
    pixels[:] = [18, 29, 41]
    xy = points*2
    low = np.maximum(0, np.floor(xy.min(axis=1)).astype(int))
    high = np.minimum([width, height], np.ceil(xy.max(axis=1)).astype(int))
    area = np.maximum(0, high-low).prod(axis=1)
    area[facing <= 1e-12] = 0
    offsets = np.concatenate(([0], np.cumsum(area)))
    for start in range(0, int(offsets[-1]), 65536):
        if check:
            check()
        sample = np.arange(start, min(start+65536, offsets[-1]))
        tri = np.searchsorted(offsets, sample, side="right")-1
        y, x = np.divmod(sample-offsets[tri], high[tri, 0]-low[tri, 0])
        x += low[tri, 0]
        y += low[tri, 1]
        a, b, c = xy[tri].transpose(1, 2, 0)
        u, v = b-a
        r, s = c-a
        dx, dy = x+.5-a[0], y+.5-a[1]
        det = u*s-v*r
        f = (dx*s-dy*r)/det
        g = (dy*u-dx*v)/det
        keep = (f >= -1e-9) & (g >= -1e-9) & (f+g <= 1+1e-9)
        ids = (x+y*width)[keep]
        z0, z1, z2 = depth[tri[keep]].T
        z = z0 + f[keep]*(z1-z0) + g[keep]*(z2-z0)
        np.maximum.at(depth_buffer, ids, z)
        visible = depth_buffer[ids] == z
        pixels[ids[visible]] = colors[tri[keep][visible]]
    image = QImage(pixels.data, width, height, width*3, QImage.Format_RGB888)
    return image.scaledToWidth(384, Qt.SmoothTransformation)


class _Signals(QObject):
    progress = Signal(str)
    finished = Signal(object, str)


class _Work(QRunnable):
    def __init__(self, root, name, links, pose, approved=None, *, template_id=None):
        super().__init__()
        self.root, self.name, self.links, self.pose = root, name, links, pose
        self.approved = approved
        self.template_id = template_id
        self.cancelled = Event()
        self.signals = _Signals()

    def check(self):
        if self.cancelled.is_set():
            raise InterruptedError("Preview cancelled. No assets changed.")

    def update(self, i, count, part):
        self.check()
        self.signals.progress.emit(f"{i+1} of {count}   ·   {part}")

    @Slot()
    def run(self):
        from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
        from tech_connector.game_engine.authoring.figure_rig import preview_figure_rig
        try:
            api = TCEditorAPI(self.root)
            if self.approved is None:
                options = {"template_id": self.template_id} if self.template_id else {}
                result = preview_figure_rig(self.name, self.links, self.pose, project_root=self.root,
                                            database=api.database, progress=self.update, **options)
                if self.template_id and result["document"]["capture_metadata"].get("template_id") != self.template_id:
                    raise ValueError("The rig template changed. Reopen the figure before continuing.")
                self.signals.progress.emit("Comparing the saved mesh and posed geometry…")
                images = render_projections(api.inspect_figure(self.name), result, self.check)
                self.check()
                output = (result, images)
            else:
                data = self.approved["document"]
                receipt = api.ingest_dcc_rig(self.approved["source_asset_id"], data)
                saved = api.export_rig_document(receipt["rig_definition_asset_id"])
                for field in ("joints", "controls", "deformers", "poses", "capture_metadata"):
                    if saved.get(field) != data[field]:
                        raise ValueError("Rig saved but readback differs. Inspect " + field + " before retrying.")
                output = (receipt, [])
        except Exception as exc:
            self.signals.finished.emit(None, str(exc) or type(exc).__name__)
        else:
            self.signals.finished.emit(output, "")


class _Projection(QWidget):
    image = None

    def paintEvent(self, event):
        if self.image is None:
            return
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            rect = self.contentsRect()
            size = self.image.size().scaled(rect.size(), Qt.KeepAspectRatio)
            rect.setSize(size)
            rect.moveCenter(self.contentsRect().center())
            painter.drawImage(rect, self.image)
        finally:
            painter.end()


class FigurePoseDialog(QDialog):
    """Explicitly review each change. Nothing is written while posing."""
    def __init__(self, parent, root, name):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.root, self.name = Path(root), name
        self.setWindowTitle("Check rigid motion · " + name)
        self.work = self.result = None
        self.links, self.pose, self.views = {}, {}, []
        outer = QVBoxLayout(self)
        self.template_id = None
        self.joints = {}
        self.hint = QLabel("Native Joint Placer  /  Rigid skinning")
        self.hint.setWordWrap(True)
        self.hint.setTextFormat(Qt.PlainText)
        outer.addWidget(self.hint)
        gallery = QHBoxLayout()
        for title in ("Rest", "Pose", "Side"):
            column = QVBoxLayout()
            column.addWidget(QLabel(title))
            panel = _Projection()
            panel.setAccessibleName(title)
            panel.setMinimumSize(150, 165)
            self.views.append(panel)
            column.addWidget(panel, 1)
            gallery.addLayout(column)
        outer.addLayout(gallery, 1)
        self.part, self.parent_part = QComboBox(), QComboBox()
        self.follows = QLabel("Follows")
        for box, label in ((self.part, "Part"), (self.parent_part, "Follows")):
            box.setAccessibleName(label)
            box.setMinimumContentsLength(10)
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            box.currentTextChanged.connect(box.setToolTip)
        self.detach = QCheckBox("Mark detachable")
        self.detach.setToolTip("Records a tag and collision bounds. Damage behavior requires a runtime setup.")
        self.part.currentTextChanged.connect(self.select_part)
        row = QHBoxLayout()
        for widget in (QLabel("Part"), self.part, self.follows, self.parent_part, self.detach):
            row.addWidget(widget)
        outer.addLayout(row)
        fields = QFormLayout()
        outer.addLayout(fields)
        self.channels = []
        for title, limit in (("Pivot in metres", 100000.), ("Rotate in degrees", 360.)):
            row = QHBoxLayout()
            for axis in "XYZ":
                spin = QDoubleSpinBox()
                spin.setRange(-limit, limit)
                spin.setDecimals(6 if limit > 360 else 1)
                spin.setSingleStep(.01 if limit > 360 else 5)
                spin.setPrefix(axis + "  ")
                spin.setAccessibleName(title + " " + axis)
                # Give each axis the same share. Large coordinate limits should
                # not force the whole dialog wider than the available screen.
                spin.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
                spin.setMinimumWidth(110)
                row.addWidget(spin)
                self.channels.append(spin)
            fields.addRow(title, row)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        outer.addWidget(self.status)
        bar = QHBoxLayout()
        self.refresh = QPushButton("Test pose")
        self.refresh.clicked.connect(self.preview)
        self.reset = QPushButton("Reset draft")
        self.reset.clicked.connect(lambda: self.start({}, {}))
        self.stop = QPushButton("Cancel check")
        self.stop.clicked.connect(self.cancel)
        self.save = QPushButton("Save separate rig")
        self.save.clicked.connect(lambda: self.start(self.links, self.pose, self.result))
        for b in (self.refresh, self.reset, self.stop, self.save):
            b.setAutoDefault(False)
            bar.addWidget(b)
        outer.addLayout(bar)
        for spin in self.channels:
            spin.valueChanged.connect(self.changed)
        self.parent_part.currentIndexChanged.connect(self.follow_changed)
        self.detach.toggled.connect(self.changed)
        self.resize(896, 660)
        self.start({}, {})

    def cancel(self):
        if self.work and not self.work.approved:
            self.work.cancelled.set()

    def changed(self):
        if self.work or not self.result or self.part.signalsBlocked():
            return
        self.save.setEnabled(False)
        self.part.setEnabled(False)
        if self.template_id:
            # A joint switch must not silently erase pending channel edits.
            self.parent_part.setEnabled([s.value() for s in self.channels] == self.loaded_values)
        self.status.setText("Test this change before switching parts or saving. Reset draft clears all edits.")

    def select_part(self, name):
        if not self.result or not name:
            return
        item = next(p for p in self.result["parts"] if p["name"] == name)
        with QSignalBlocker(self.part), QSignalBlocker(self.parent_part):
            self.parent_part.clear()
            if self.template_id:
                for joint in self.joints:
                    self.parent_part.addItem(joint, joint)
                target = item["joint"]
            else:
                self.parent_part.addItem("Root", "")
                for p in self.result["parts"]:
                    if p["name"] != name:
                        self.parent_part.addItem(p["name"], p["name"])
                target = item["parent"]
            self.parent_part.setCurrentIndex(self.parent_part.findData(target))
            self.parent_part.setToolTip(target or "Root")
            self.detach.setChecked(item["detachable"])
            if self.template_id:
                self.load_joint(target)
            else:
                self.load_channels(name, item["pivot"])

    def load_channels(self, target, pivot):
        rotation = self.pose.get(target, {}).get("rotate", [0., 0., 0.])
        for spin, value in zip(self.channels, list(pivot) + rotation):
            with QSignalBlocker(spin):
                spin.setValue(value)
        self.loaded_values = [s.value() for s in self.channels]

    def load_joint(self, joint):
        self.load_channels(joint, self.joints[joint]["position"])
        count = 1 + sum(p["name"] != self.part.currentText() and p["joint"] == joint
                        for p in self.result["parts"])
        message = (f"Pivot and rotation affect all {count} parts on this joint." if count > 1
                   else "Pivot and rotation affect this joint and its children.")
        label = self.hint.fontMetrics().elidedText(self.template_label, Qt.ElideMiddle, 230)
        self.hint.setText(f"Native Joint Placer  /  {label}     ·     {message}")
        self.hint.setToolTip(self.template_label)

    def follow_changed(self):
        if self.template_id and self.parent_part.currentData():
            self.load_joint(self.parent_part.currentData())
        self.changed()

    def template_links(self, links, name, joint, values):
        # Retain a single pivot override per joint. If the previous owner
        # moves away, a remaining part on that joint carries the edit.
        pivots = {link["joint"]: link.pop("pivot") for link in links.values() if "pivot" in link}
        links[name] = dict(part=name, joint=joint, detachable=self.detach.isChecked())
        if values[:3] != self.loaded_values[:3]:
            pivots[joint] = values[:3]
        for part in self.result["parts"]:
            key = part["name"]
            target = joint if key == name else part["joint"]
            if target in pivots:
                row = links.setdefault(key, dict(part=key, joint=target, detachable=part["detachable"]))
                row["pivot"] = pivots.pop(target)

    def preview(self):
        name = self.part.currentText()
        links, pose = deepcopy(self.links), deepcopy(self.pose)
        values = [s.value() for s in self.channels]
        if self.template_id:
            joint = self.parent_part.currentData()
            self.template_links(links, name, joint, values)
            if values[3:] != self.loaded_values[3:]:
                pose[joint] = dict(part=joint, rotate=values[3:])
            self.start(links, pose)
            return
        item = next(p for p in self.result["parts"] if p["name"] == name)
        row = dict(part=name, parent=self.parent_part.currentData(), detachable=self.detach.isChecked())
        if any(abs(a-b) > 5.1e-7 for a,b in zip(values, item["pivot"])) or "pivot" in links.get(name, {}):
            row["pivot"] = values[:3]
        links[name] = row
        pose[name] = dict(part=name, rotate=values[3:])
        self.start(links, pose)

    def start(self, links, pose, approved=None):
        if self.work:
            return
        if Path(self.parent().workspace.project_root).resolve() != self.root:
            self.status.setText("Project changed. Reopen the figure before continuing.")
            return
        self.pending = links, pose
        self.work = _Work(self.root, self.name, list(links.values()), list(pose.values()), approved,
                          template_id=self.template_id)
        for item in (self.part, self.parent_part, self.detach, *self.channels, self.refresh, self.reset, self.save):
            item.setEnabled(False)
        self.stop.setEnabled(approved is None)
        self.status.setText("Saving and reopening the new rig…" if approved else "Checking the saved mesh…")
        self.work.signals.progress.connect(self.status.setText, Qt.QueuedConnection)
        self.work.signals.finished.connect(self.finished_work, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(self.work)

    @Slot(object, str)
    def finished_work(self, output, error):
        self.work = None
        self.stop.setEnabled(False)
        if error:
            self.status.setText(error)
            self.reset.setEnabled(True)
            for item in (self.parent_part, self.detach, *self.channels, self.refresh):
                item.setEnabled(self.result is not None)
            if self.template_id:
                self.parent_part.setEnabled([s.value() for s in self.channels] == self.loaded_values)
            return
        result, images = output
        if not images:
            self.status.setText(f"Saved and reopened {len(result['asset_ids'])} rig assets. The original level stays static.")
            return
        self.links, self.pose = self.pending
        self.result = result
        document = result["document"]
        metadata = document.get("capture_metadata", {})
        self.template_id = metadata.get("template_id")
        self.template_label = metadata.get("template_name") or metadata.get("template_label") or self.template_id
        self.joints = {j["name"]: j for j in document["joints"]}
        self.follows.setText("Follows joint" if self.template_id else "Follows")
        if not self.template_id:
            self.hint.setText("Native Joint Placer  /  Rigid skinning     ·     One control per part. Check the hierarchy and motion before saving.")
        name = self.part.currentText()
        with QSignalBlocker(self.part):
            self.part.clear()
            self.part.addItems([p["name"] for p in result["parts"]])
            self.part.setCurrentText(name)
        self.select_part(self.part.currentText())
        for panel, image in zip(self.views, images):
            panel.image = image
            panel.update()
        for item in (self.part, self.parent_part, self.detach, *self.channels, self.refresh, self.reset, self.save):
            item.setEnabled(True)
        count = sum(p["moved_vertices"] for p in result["parts"])
        self.status.setText(
            f"{len(document['controls'])} controls  ·  {result['vertices']:,} vertices  ·  "
            f"{count:,} moved in this pose. Check alignment before saving."
        )

    def closeEvent(self, event):
        if self.work and self.work.approved:
            event.ignore()
            return
        self.cancel()
        super().closeEvent(event)
