"""Draw and connect nodes, ports and links in a pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainterPath, QPen
from PySide6.QtWidgets import (
    QGraphicsEllipseItem,
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsRectItem,
    QGraphicsSimpleTextItem,
    QMenu,
    QStyle,
)
from tech_connector.ui.pipeline_node_types import (
    FLOW_PORT,
    display_param_default,
    display_output_type,
    display_param_type,
    infer_package,
)
from tech_connector.ui.pipeline_utility_nodes import add_dynamic_port, remove_last_dynamic_port

from .pipeline_tool_menu import (
    HOST_COLORS,
    pipeline_node_title,
)


@dataclass
class PipelineGraphNode:
    step_id: str
    step_data: dict[str, Any]
    symbol: dict[str, Any]
    params: list[dict[str, Any]]
    outputs: list[dict[str, Any]]
    x: float = 80
    y: float = 80


@dataclass
class PipelineGraphLink:
    from_step: str
    from_output: str
    to_step: str
    to_input: str
    link_type: str = "data"  # "data" or "flow"


class PipelinePortItem(QGraphicsEllipseItem):
    def __init__(self, node_item, name: str, direction: str, annotation: str = ""):
        super().__init__(-6, -6, 12, 12, node_item)
        self.node_item = node_item
        self.name = name
        self.direction = direction
        self.annotation = annotation or ""
        if direction == "flow_out":
            color = "#1e9bff"
        elif direction == "flow_in":
            color = "#5bd000"
        elif direction == "output":
            color = "#5bd000"
        else:
            color = "#d7dde5"
        self.setBrush(QColor(color))
        self.setPen(QPen(QColor("#02070a"), 1))
        readable = "Flow" if name == FLOW_PORT else name
        self.setToolTip(f"{direction}: {readable}: {self.annotation or 'Any'}")

    def scene_center(self):
        return self.mapToScene(self.rect().center())


class PipelineNodeItem(QGraphicsRectItem):
    WIDTH = 350
    HEADER = 54
    ROW = 36

    def __init__(self, view, graph_node: PipelineGraphNode):
        rows = max(len(graph_node.params), len(graph_node.outputs), 1)
        height = max(150, self.HEADER + 44 + rows * self.ROW + 20)
        super().__init__(0, 0, self.WIDTH, height)
        self.view = view
        self.graph_node = graph_node
        self.input_ports: dict[str, PipelinePortItem] = {}
        self.output_ports: dict[str, PipelinePortItem] = {}
        self.literal_labels: dict[str, QGraphicsSimpleTextItem] = {}
        self.literal_value_labels: dict[str, QGraphicsSimpleTextItem] = {}
        self._input_text_widths: dict[str, int] = {}
        self._validation_messages: list[str] = []

        package = infer_package(graph_node.symbol)
        host_key = package.lower().replace(" ", "_")
        color = HOST_COLORS.get(host_key, HOST_COLORS.get(graph_node.symbol.get("host", "general"), HOST_COLORS["general"]))
        self._base_color = color
        self.setPos(graph_node.x, graph_node.y)
        self.setBrush(QColor("#010507"))
        self.setPen(QPen(QColor(color), 2))
        self.setFlag(QGraphicsItem.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges, True)
        self.setFlag(QGraphicsItem.ItemIsSelectable, True)

        title_text = pipeline_node_title(graph_node.symbol)
        title = QGraphicsSimpleTextItem(title_text, self)
        title.setBrush(QColor("#ffffff"))
        title.setPos(10, 8)

        kind = graph_node.symbol.get("kind", "function")
        subtitle = QGraphicsSimpleTextItem(str(kind), self)
        subtitle.setBrush(QColor(color))
        subtitle.setPos(10, 30)

        # Package/source badge on top-right.
        badge_text = str(package or "Project")[:18]
        badge = QGraphicsSimpleTextItem(badge_text, self)
        badge.setBrush(QColor("#000711"))
        bw = badge.boundingRect().width() + 12
        badge_bg = QGraphicsRectItem(self.WIDTH - bw - 8, 8, bw, 20, self)
        badge_bg.setBrush(QColor(color))
        badge_bg.setPen(QPen(QColor(color), 1))
        badge.setParentItem(self)
        badge.setPos(self.WIDTH - bw - 2, 10)
        self._set_label_text(title, title_text, self.WIDTH - bw - 30)

        # Flow ports are order-of-operations only. They never pass data.
        flow_y = self.HEADER + 8
        flow_in = PipelinePortItem(self, FLOW_PORT, "flow_in", "execution order")
        flow_in.setPos(0, flow_y)
        self.input_ports[FLOW_PORT] = flow_in
        flow_lbl = QGraphicsSimpleTextItem("flow", self)
        flow_lbl.setBrush(QColor("#5bd000"))
        flow_lbl.setPos(13, flow_y - 8)

        flow_out = PipelinePortItem(self, FLOW_PORT, "flow_out", "execution order")
        flow_out.setPos(self.WIDTH, flow_y)
        self.output_ports[FLOW_PORT] = flow_out
        flow_out_lbl = QGraphicsSimpleTextItem("flow", self)
        flow_out_lbl.setBrush(QColor("#1e9bff"))
        flow_out_lbl.setPos(self.WIDTH - flow_out_lbl.boundingRect().width() - 13, flow_y - 8)

        y0 = self.HEADER + 38
        input_rows: list[tuple[str, QGraphicsSimpleTextItem]] = []
        output_labels: list[QGraphicsSimpleTextItem] = []
        for idx, param in enumerate(graph_node.params):
            name = param.get("name") or f"input_{idx + 1}"
            annotation = display_param_type(param)
            y = y0 + idx * self.ROW
            port = PipelinePortItem(self, name, "input", annotation)
            port.setPos(0, y)
            self.input_ports[name] = port
            label = QGraphicsSimpleTextItem("", self)
            label.setBrush(QColor("#ff9f1c") if self._input_is_missing(name) else QColor("#d7dde5"))
            label.setPos(13, y - 8)
            self.literal_labels[name] = label
            value_label = QGraphicsSimpleTextItem("", self)
            value_label.setPos(13, y + 9)
            self.literal_value_labels[name] = value_label
            input_rows.append((name, label))

        if graph_node.outputs:
            for idx, output in enumerate(graph_node.outputs):
                name = output.get("name") or ("result" if idx == 0 else f"output_{idx + 1}")
                annotation = display_output_type(output, graph_node.symbol)
                y = y0 + idx * self.ROW
                port = PipelinePortItem(self, name, "output", annotation)
                port.setPos(self.WIDTH, y)
                self.output_ports[name] = port
                label = QGraphicsSimpleTextItem("", self)
                label.setBrush(QColor("#5bd000"))
                self._set_label_text(label, f"{name}: {annotation}", int((self.WIDTH - 26) * 0.45))
                label.setPos(self.WIDTH - label.boundingRect().width() - 13, y - 8)
                output_labels.append(label)
        else:
            label = QGraphicsSimpleTextItem("no data return", self)
            label.setBrush(QColor("#777777"))
            label.setPos(self.WIDTH - label.boundingRect().width() - 13, y0 - 8)
            output_labels.append(label)
        # The name shares the port line with the output; its value gets a full line below.
        for idx, (name, label) in enumerate(input_rows):
            right_edge = output_labels[idx].pos().x() - 12 if idx < len(output_labels) else self.WIDTH - 13
            max_width = max(24, int(right_edge - 13))
            self._input_text_widths[name] = max_width
            param = graph_node.params[idx]
            self._set_literal_row(name, display_param_type(param))
        self._apply_visual_state()

    @staticmethod
    def _set_label_text(label: QGraphicsSimpleTextItem, text: str, max_width: int, elide_mode=Qt.ElideRight) -> None:
        full_text = str(text)
        preview = full_text[:2048]
        single_line = " ".join(preview.split())
        shortened = single_line[:512] + ("…" if len(single_line) > 512 else "")
        label.setText(QFontMetrics(label.font()).elidedText(shortened, elide_mode, max_width))
        label.setToolTip(preview + ("…" if len(full_text) > 2048 else ""))

    def _set_literal_row(self, name: str, annotation: str) -> None:
        full_text = self._literal_label_text(name, annotation)
        _, separator, value = full_text.partition(": ")
        name_label = self.literal_labels[name]
        value_label = self.literal_value_labels[name]
        self._set_label_text(name_label, f"{name}:", self._input_text_widths.get(name, self.WIDTH - 26))
        self._set_label_text(
            value_label,
            value if separator else full_text,
            self.WIDTH - 26,
            Qt.ElideMiddle if "path" in name.lower() else Qt.ElideRight,
        )
        value_label.setToolTip(full_text[:2048] + ("…" if len(full_text) > 2048 else ""))
        color = QColor("#ff9f1c") if self._input_is_missing(name) else QColor("#d7dde5")
        name_label.setBrush(color)
        value_label.setBrush(color)

    def set_validation_messages(self, messages: list[str] | None) -> None:
        self._validation_messages = [str(msg) for msg in (messages or []) if str(msg).strip()]
        if self._validation_messages:
            summary = "\n".join(f"- {msg}" for msg in self._validation_messages[:8])
            if len(self._validation_messages) > 8:
                summary += f"\n- {len(self._validation_messages) - 8} more issue(s)"
            self.setToolTip(f"Pipeline data-flow warning:\n{summary}")
        else:
            self.setToolTip("Pipeline data flow satisfied.")
        self._apply_visual_state()

    def _apply_visual_state(self) -> None:
        missing_required = any(
            self._input_is_missing(str(param.get("name") or ""))
            for param in self.graph_node.params or []
            if isinstance(param, dict) and param.get("name")
        )
        if self._validation_messages or missing_required:
            self.setPen(QPen(QColor("#ff9f1c"), 4))
            self.setBrush(QColor("#161006" if self.isSelected() else "#120804"))
        elif self.isSelected():
            self.setPen(QPen(QColor("#1e9bff"), 4))
            self.setBrush(QColor("#03131e"))
        else:
            self.setPen(QPen(QColor("#5bd000"), 3))
            self.setBrush(QColor("#010507"))

    def _literal_label_text(self, name: str, annotation: str = "") -> str:
        connection = self.view.input_connection(self.graph_node.step_id, name)
        if connection is not None:
            source_node = self.view.nodes.get(connection.from_step)
            source_name = str(
                ((source_node.symbol if source_node else {}) or {}).get("name")
                or connection.from_step
            )
            return f"{name}: <- {source_name}.{connection.from_output}"
        step_data = self.graph_node.step_data
        literals = step_data.get("literal_values") or {}
        param = next((row for row in self.graph_node.params if row.get("name") == name), {})
        if self._input_is_missing(name):
            return f"{name}: ! MISSING ({annotation or 'Any'})"
        if name not in literals:
            if "default" in param:
                return f"{name}: {display_param_default(param)}"
            return f"{name}: <optional / unset>"
        literal = literals.get(name)
        if literal in (None, "", [], {}):
            display_value = "<automatic / empty>"
        elif isinstance(literal, dict) and literal.get("$pipeline_context") in {
            "dcc_export_scope_v1", "dcc_input_context_v1",
        }:
            display_value = f"<auto: {literal.get('label') or literal.get('scope') or literal.get('context_kind')}>"
        elif isinstance(literal, (list, dict)):
            try:
                import json
                display_value = json.dumps(literal, ensure_ascii=False)
            except (TypeError, ValueError):
                display_value = str(literal)
        else:
            display_value = literal
        return f"{name}: {display_value}"

    def _input_is_missing(self, name: str) -> bool:
        if self.view.input_connection(self.graph_node.step_id, name) is not None:
            return False
        step_data = self.graph_node.step_data
        detail = dict((step_data.get("literal_value_details") or {}).get(name) or {})
        if detail.get("missing"):
            return True
        param = next((row for row in self.graph_node.params if row.get("name") == name), {})
        if "default" in param:
            return False
        if not bool(param.get("required")):
            return False
        literals = step_data.get("literal_values") or {}
        return name not in literals or literals.get(name) in (None, "", [], {})

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemSelectedHasChanged:
            self._apply_visual_state()
        if change == QGraphicsItem.ItemPositionHasChanged:
            self.graph_node.x = float(self.pos().x())
            self.graph_node.y = float(self.pos().y())
            if not getattr(self.view, "_suspend_position_notifications", False) and not getattr(
                self.view, "_restoring_undo", False
            ):
                self.view.schedule_node_geometry_refresh(self.graph_node.step_id)
        return super().itemChange(change, value)

    def paint(self, painter, option, widget=None):
        option.state &= ~QStyle.State_Selected
        super().paint(painter, option, widget)

    def mouseDoubleClickEvent(self, event):
        item = self.view.scene_obj.itemAt(event.scenePos(), self.view.transform())
        if isinstance(item, PipelinePortItem) and item.direction == "input":
            self.view.edit_literal_for_port(item)
            return
        # Double-clicking anywhere on the node should make its data visible
        # in the right-side attribute editor. This keeps node selection and
        # attribute inspection discoverable even when the user clicks the body
        # or text instead of a specific port.
        self.setSelected(True)
        self.view.nodeSelected.emit(self.graph_node.step_data)
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        step_data = self.graph_node.step_data
        symbol = step_data.get("symbol") or {}
        menu = QMenu()

        is_placeholder = "placeholders" in str(symbol.get("file_path", "")).lower()
        search_web = None
        replace_local = None

        if is_placeholder:
            search_web = menu.addAction("Search GitHub / Web for Tool...")
            replace_local = menu.addAction("Replace with Local Tool...")
            menu.addSeparator()

        add_dynamic = None
        remove_dynamic = None
        if symbol.get("utility_kind") in {"make_dict", "make_list"}:
            add_dynamic = menu.addAction("Add Input Port")
            remove_dynamic = menu.addAction("Remove Last Input Port")
            menu.addSeparator()
        focus = menu.addAction("Focus Node")
        action = menu.exec(event.screenPos())
        if action == add_dynamic:
            if add_dynamic_port(step_data):
                self.view.rebuild_node(step_data)
                self.view.statusMessage.emit("Added utility input port.")
        elif action == remove_dynamic:
            if remove_last_dynamic_port(step_data):
                self.view.rebuild_node(step_data)
                self.view.statusMessage.emit("Removed utility input port.")
        elif action == search_web:
            try:
                from tech_connector.ui.unreal_editor_dialogs import WebImportDialog
                import json
                dlg = WebImportDialog(self.view, initial_query=symbol.get("name", ""), workflow_goal=symbol.get("docstring", ""))
                if dlg.exec():
                    if hasattr(dlg, "saved_workflow") and dlg.saved_workflow:
                        new_sym = {
                            "name": dlg.saved_workflow.function_name,
                            "kind": "function",
                            "file_path": str(dlg.saved_workflow.module_path),
                            "signature": f"def {dlg.saved_workflow.function_name}()",
                            "params": [],
                            "outputs": []
                        }
                        try:
                            from tech_connector.services.tool_discovery_service import list_internal_functions
                            syms = list_internal_functions([str(dlg.saved_workflow.module_path.parent)])
                            for s in syms:
                                if s.get("name") == dlg.saved_workflow.function_name:
                                    new_sym = s
                                    break
                        except Exception as ex:
                            print(f"Failed to parse ingested symbols: {ex}")
                        self.view._push_undo_state("replace placeholder with ingested tool")
                        self.view.replace_node_symbol(self.graph_node.step_id, new_sym)
            except Exception as e:
                print(f"Error launching WebImportDialog: {e}")
        elif action == replace_local:
            try:
                from tech_connector.ui.node_search_dialog import ToolSearchDialog
                dlg = ToolSearchDialog(self.view)
                if dlg.exec():
                    new_sym = dlg.get_selected_symbol()
                    if new_sym:
                        self.view._push_undo_state("replace node tool")
                        self.view.replace_node_symbol(self.graph_node.step_id, new_sym)
            except Exception as e:
                print(f"Error replacing node: {e}")
        elif action == focus:
            self.view.fitInView(self.sceneBoundingRect().adjusted(-80, -80, 80, 80), Qt.KeepAspectRatio)

    def refresh_literal_label(self, name: str):
        label = self.literal_labels.get(name)
        if not label:
            return
        param = next((p for p in self.graph_node.params if (p.get("name") or "") == name), {})
        self._set_literal_row(name, display_param_type(param))
        self._apply_visual_state()


class PipelineLinkItem(QGraphicsPathItem):
    def __init__(self, view, link: PipelineGraphLink, source, target):
        super().__init__()
        self.view = view
        self.link = link
        self.source = source
        self.target = target
        self.setFlag(QGraphicsItem.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)
        self.setZValue(-10)
        self.update_pen()
        self.update_path()

    def update_pen(self):
        if self.link.link_type == "flow":
            color = "#1e9bff"
        else:
            color = "#5bd000" if self.isSelected() else "#3f8cff"
        self.setPen(QPen(QColor(color), 4 if self.isSelected() else 2, Qt.SolidLine if self.link.link_type == "data" else Qt.DashLine))

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemSelectedHasChanged:
            self.update_pen()
        return super().itemChange(change, value)

    def update_path(self):
        a = self.source.scene_center()
        b = self.target.scene_center()
        dx = max(80, abs(b.x() - a.x()) * 0.45)
        path = QPainterPath(a)
        path.cubicTo(QPointF(a.x() + dx, a.y()), QPointF(b.x() - dx, b.y()), b)
        self.setPath(path)

    def contextMenuEvent(self, event):
        menu = QMenu()
        delete = menu.addAction("Delete Connection")
        if menu.exec(event.screenPos()) == delete:
            self.view.remove_link(self.link)


class TempLinkItem(QGraphicsPathItem):
    def __init__(self, source):
        super().__init__()
        self.source = source
        self.end = source.scene_center()
        color = "#1e9bff" if source.direction == "flow_out" else "#5bd000"
        self.setPen(QPen(QColor(color), 2, Qt.DashLine))
        self.setZValue(-9)
        self.update_path()

    def set_end(self, end):
        self.end = end
        self.update_path()

    def update_path(self):
        a = self.source.scene_center()
        b = self.end
        dx = max(80, abs(b.x() - a.x()) * 0.45)
        path = QPainterPath(a)
        path.cubicTo(QPointF(a.x() + dx, a.y()), QPointF(b.x() - dx, b.y()), b)
        self.setPath(path)
