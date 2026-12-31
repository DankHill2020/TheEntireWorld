"""Connect step outputs, keep references up to date and show validation errors."""

from __future__ import annotations

import re
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QMessageBox
from tech_connector.ui.chat_worker_dialogs import WorkflowOutputSelectorDialog


class WorkflowConnections:
    """Connect step outputs, keep references up to date and show validation errors."""

    def _builder_output_supports_keying(self, annotation):
        anno = (annotation or "").lower()
        return "dict" in anno or "mapping" in anno

    def _builder_selector_tail_is_safe(self, selector_tail):
        if selector_tail is None:
            return False
        if selector_tail == "":
            return True
        return bool(re.fullmatch(r"(?:\[(?:\d+|'[^']*'|\"[^\"]*\")\])+", selector_tail))

    def _builder_output_ref_parts(self, output_ref):
        match = re.match(
            r"^(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?P<selectors>(?:\[(?:\d+|'[^']*'|\"[^\"]*\")\])*)$",
            output_ref or "",
        )
        if not match:
            return output_ref or "result", ""
        return match.group("name"), match.group("selectors") or ""

    def _builder_step_output_expr(self, prev_step_num, output_ref):
        output_name, selector_tail = self._builder_output_ref_parts(output_ref)
        base_expr = f"step{prev_step_num}_outputs.get('{output_name}', step{prev_step_num}_result)"
        if self._builder_selector_tail_is_safe(selector_tail):
            return f"{base_expr}{selector_tail}"
        return base_expr

    def _builder_step_ref_expr(self, step_ref):
        ref = (step_ref or "").strip()
        match = re.match(
            r"^(?P<num>\d+)(?P<selectors>(?:\[(?:\d+|'[^']*'|\"[^\"]*\")\])*)$", ref
        )
        if match and self._builder_selector_tail_is_safe(
                match.group("selectors") or ""
        ):
            return f"step{match.group('num')}_result{match.group('selectors') or ''}"
        if "." in ref:
            prev_step_num, out_var = ref.split(".", 1)
            return self._builder_step_output_expr(prev_step_num, out_var)
        return f"step{ref}_result"

    def _builder_combo_connection_value(self, combo):
        if not combo:
            return ""
        current_text = (combo.currentText() or "").strip()
        if current_text.startswith("$step"):
            return current_text
        data = combo.itemData(combo.currentIndex()) if combo.currentIndex() > 0 else ""
        return (data or current_text or "").strip()

    def _populate_builder_connection_combo(
            self, combo, param_annotation, max_prev_steps, selected_data=None
    ):
        combo.blockSignals(True)
        combo.setEditable(True)
        combo.clear()
        combo.addItem(f"Select step output ({param_annotation or 'Any'})...")
        combo.setToolTip(f"Expected type: {param_annotation or 'Any'}")
        selected_index = 0

        for prev_idx, prev_step in enumerate(
                self.wf_builder_steps[:max_prev_steps], start=1
        ):
            prev_sym = prev_step["symbol"]
            prev_outputs = self._normalized_builder_outputs(prev_sym)
            for out in prev_outputs:
                out_name = out.get("name", "result")
                out_anno = out.get("annotation", "")
                if (
                        self.are_types_compatible(param_annotation, out_anno)
                        or not param_annotation
                ):
                    label = f"Step {prev_idx} > {prev_sym.get('name')} -> {out_name}"
                    if out_anno:
                        label += f" ({out_anno})"
                    data = f"$step{prev_idx}.{out_name}"
                    combo.addItem(label, data)
                    if data == selected_data:
                        selected_index = combo.count() - 1
                if self._builder_output_supports_indexing(out_anno):
                    for index in range(6):
                        indexed_ref = f"{out_name}[{index}]"
                        label = (
                            f"Step {prev_idx} > {prev_sym.get('name')} -> {indexed_ref}"
                        )
                        if out_anno:
                            label += f" ({out_anno})"
                        data = f"$step{prev_idx}.{indexed_ref}"
                        combo.addItem(label, data)
                        if data == selected_data:
                            selected_index = combo.count() - 1
                if self._builder_output_supports_keying(out_anno):
                    label = (
                        f"Step {prev_idx} > {prev_sym.get('name')} -> {out_name}['key']"
                    )
                    if out_anno:
                        label += f" ({out_anno})"
                    data = f"$step{prev_idx}.{out_name}['key']"
                    combo.addItem(label, data)
                    if data == selected_data:
                        selected_index = combo.count() - 1

        combo.setCurrentIndex(selected_index)
        if (
                selected_data
                and selected_index == 0
                and str(selected_data).startswith("$step")
        ):
            combo.setEditText(str(selected_data))
        combo.blockSignals(False)

    def open_builder_output_picker(self, combo, conn_check, current_step_num):
        output_refs = []
        for prev_idx, prev_step in enumerate(
                self.wf_builder_steps[: max(0, current_step_num - 1)], start=1
        ):
            prev_sym = prev_step["symbol"]
            for out in self._normalized_builder_outputs(prev_sym):
                out_name = out.get("name", "result")
                out_anno = out.get("annotation", "")
                label = f"Step {prev_idx} > {prev_sym.get('name')} -> {out_name}"
                if out_anno:
                    label += f" ({out_anno})"
                output_refs.append(
                    {
                        "label": label,
                        "ref": f"$step{prev_idx}.{out_name}",
                        "annotation": out_anno,
                    }
                )

        if not output_refs:
            QMessageBox.information(
                self,
                "No Outputs",
                "Add an earlier pipeline step before linking this input.",
            )
            return

        dialog = WorkflowOutputSelectorDialog(
            output_refs,
            current_ref=self._builder_combo_connection_value(combo),
            parent=self,
        )
        if dialog.exec() != QDialog.Accepted:
            return

        selected_ref = dialog.selected_ref()
        if not selected_ref:
            return
        if not selected_ref.startswith("$step"):
            QMessageBox.warning(
                self,
                "Invalid Reference",
                "Pipeline output references must start with $step.",
            )
            return

        conn_check.setChecked(True)
        combo.setEditText(selected_ref)
        self.update_builder_code_preview()

    def _refresh_builder_connection_options(self, start_step=1):
        for step_idx, step in enumerate(self.wf_builder_steps, start=1):
            if step_idx < start_step:
                continue
            params_table = step["table"]
            for row in range(params_table.rowCount()):
                param_item = params_table.item(row, 0)
                cell_widget = params_table.cellWidget(row, 1)
                if not param_item or not cell_widget:
                    continue
                combo = cell_widget.findChild(QComboBox)
                if not combo:
                    continue
                selected_data = self._builder_combo_connection_value(combo)
                param_annotation = param_item.data(Qt.UserRole) or ""
                self._populate_builder_connection_combo(
                    combo, param_annotation, step_idx - 1, selected_data
                )

    def _builder_step_index_for_output_table(self, out_table):
        for idx, step in enumerate(self.wf_builder_steps, start=1):
            if step.get("outputs_table") is out_table:
                return idx
        return -1

    def _builder_step_index_for_widget(self, step_widget):
        for idx, step in enumerate(self.wf_builder_steps, start=1):
            if step.get("widget") is step_widget:
                return idx
        return -1

    def _builder_connection_records(self):
        records = []
        for target_idx, target_step in enumerate(self.wf_builder_steps, start=1):
            params_table = target_step["table"]
            for row in range(params_table.rowCount()):
                param_item = params_table.item(row, 0)
                cell_widget = params_table.cellWidget(row, 1)
                if not param_item or not cell_widget:
                    continue
                combo = cell_widget.findChild(QComboBox)
                check = cell_widget.findChild(QCheckBox)
                if not combo or not check or not check.isChecked():
                    continue
                data = self._builder_combo_connection_value(combo)
                if not data.startswith("$step"):
                    continue
                ref = data[len("$step"):].strip()
                if "." in ref:
                    source_num, output_name = ref.split(".", 1)
                else:
                    source_num, output_name = ref, "result"
                try:
                    source_idx = int(source_num)
                except ValueError:
                    continue
                if not 1 <= source_idx <= len(self.wf_builder_steps):
                    continue
                records.append(
                    {
                        "source_step": self.wf_builder_steps[source_idx - 1],
                        "output_name": output_name,
                        "target_step": target_step,
                        "target_row": row,
                    }
                )
        return records

    def _restore_builder_connection_records(self, records):
        for target_step in self.wf_builder_steps:
            params_table = target_step["table"]
            for row in range(params_table.rowCount()):
                cell_widget = params_table.cellWidget(row, 1)
                if not cell_widget:
                    continue
                check = cell_widget.findChild(QCheckBox)
                combo = cell_widget.findChild(QComboBox)
                if check and combo and check.isChecked():
                    check.setChecked(False)

        for record in records:
            if (
                    record["source_step"] not in self.wf_builder_steps
                    or record["target_step"] not in self.wf_builder_steps
            ):
                continue
            source_idx = self.wf_builder_steps.index(record["source_step"]) + 1
            target_step = record["target_step"]
            target_idx = self.wf_builder_steps.index(target_step) + 1
            if source_idx >= target_idx:
                continue
            params_table = target_step["table"]
            if record["target_row"] >= params_table.rowCount():
                continue
            cell_widget = params_table.cellWidget(record["target_row"], 1)
            if not cell_widget:
                continue
            check = cell_widget.findChild(QCheckBox)
            combo = cell_widget.findChild(QComboBox)
            if not check or not combo:
                continue
            wanted = f"$step{source_idx}.{record['output_name']}"
            for idx in range(combo.count()):
                if combo.itemData(idx) == wanted:
                    check.setChecked(True)
                    combo.setCurrentIndex(idx)
                    break
            else:
                check.setChecked(True)
                combo.setEditText(wanted)

    def _renumber_builder_steps(self):
        for idx, step in enumerate(self.wf_builder_steps, start=1):
            sym = step["symbol"]
            step["header_lbl"].setText(
                f"Step {idx}: {sym.get('kind')} {sym.get('name')} {step.get('dcc_tag', '')}"
            )
        self._refresh_builder_connection_options()
        for idx in range(1, len(self.wf_builder_steps) + 1):
            self._refresh_builder_output_consumers(idx)

    def _rename_builder_output_references(self, step_num, old_name, new_name):
        if not old_name or old_name == new_name:
            return
        old_ref = f"$step{step_num}.{old_name}"
        new_ref = f"$step{step_num}.{new_name}"
        for later_idx, later_step in enumerate(self.wf_builder_steps, start=1):
            if later_idx <= step_num:
                continue
            params_table = later_step["table"]
            for row in range(params_table.rowCount()):
                cell_widget = params_table.cellWidget(row, 1)
                if not cell_widget:
                    continue
                combo = cell_widget.findChild(QComboBox)
                if combo:
                    current_ref = self._builder_combo_connection_value(combo)
                    if current_ref == old_ref:
                        if combo.currentIndex() > 0:
                            combo.setItemData(combo.currentIndex(), new_ref)
                        combo.setEditText(new_ref)
                    elif current_ref.startswith(old_ref + "["):
                        renamed_ref = new_ref + current_ref[len(old_ref):]
                        if combo.currentIndex() > 0:
                            combo.setItemData(combo.currentIndex(), renamed_ref)
                        combo.setEditText(renamed_ref)

    def _refresh_builder_output_consumers(self, step_num):
        if step_num < 1 or step_num - 1 >= len(self.wf_builder_steps):
            return
        step = self.wf_builder_steps[step_num - 1]
        out_table = step.get("outputs_table")
        if not out_table:
            return
        outputs = self._normalized_builder_outputs(step["symbol"])
        out_table.blockSignals(True)
        for out_idx, out in enumerate(outputs):
            out_name = out.get("name", "result")
            key_item = out_table.item(out_idx, 2)
            if key_item:
                key_item.setText(f"$step{step_num}.{out_name}")

            consumers = []
            for later_idx, later_step in enumerate(self.wf_builder_steps, start=1):
                if later_idx <= step_num:
                    continue
                later_table = later_step["table"]
                for row in range(later_table.rowCount()):
                    p_item = later_table.item(row, 0)
                    cell_widget = later_table.cellWidget(row, 1)
                    if not p_item or not cell_widget:
                        continue
                    chk = cell_widget.findChild(QCheckBox)
                    combo = cell_widget.findChild(QComboBox)
                    if chk and chk.isChecked() and combo:
                        data = self._builder_combo_connection_value(combo)
                        if (
                                data == f"$step{step_num}.{out_name}"
                                or data.startswith(f"$step{step_num}.{out_name}[")
                                or data == f"$step{step_num}"
                        ):
                            consumers.append(f"Step {later_idx} > {p_item.text()}")
            used_item = out_table.item(out_idx, 3)
            if used_item:
                used_item.setText(", ".join(consumers) if consumers else "-")
                used_item.setForeground(Qt.cyan if consumers else Qt.gray)
        out_table.blockSignals(False)

    def _handle_builder_output_changed(self, item, out_table):
        step_num = self._builder_step_index_for_output_table(out_table)
        if item.column() not in (0, 1) or step_num - 1 >= len(self.wf_builder_steps):
            return
        step = self.wf_builder_steps[step_num - 1]
        outputs = self._normalized_builder_outputs(step["symbol"])
        row = item.row()
        if row >= len(outputs):
            return

        old_name = outputs[row].get("name", "result")
        new_text = item.text().strip()
        if item.column() == 0:
            import keyword

            if (
                    not new_text
                    or not new_text.isidentifier()
                    or keyword.iskeyword(new_text)
            ):
                item.setText(old_name)
                return
            duplicate = any(
                idx != row and out.get("name") == new_text
                for idx, out in enumerate(outputs)
            )
            if duplicate:
                item.setText(old_name)
                return
            outputs[row]["name"] = new_text
            item.setData(Qt.UserRole, new_text)
            self._rename_builder_output_references(step_num, old_name, new_text)
            self._refresh_builder_connection_options(start_step=step_num + 1)
        else:
            outputs[row]["annotation"] = new_text
            self._refresh_builder_connection_options(start_step=step_num + 1)

        self._refresh_builder_output_consumers(step_num)
        self.update_builder_code_preview()

    def _builder_output_validation_errors(self):
        import keyword

        errors = []
        for step_idx, step in enumerate(self.wf_builder_steps, start=1):
            seen = set()
            for out in self._normalized_builder_outputs(step["symbol"]):
                name = out.get("name", "")
                if not name or not name.isidentifier() or keyword.iskeyword(name):
                    errors.append(
                        f"Step {step_idx}: output '{name or '(blank)'}' must be a valid Python identifier."
                    )
                elif name in seen:
                    errors.append(f"Step {step_idx}: output '{name}' is duplicated.")
                seen.add(name)
        return errors
