"""Ask for missing details and resume the request with the answers."""

from __future__ import annotations

import json
from types import SimpleNamespace
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QLineEdit, QPushButton


def _current_control(window, callback):
    """Ignore queued signals from replaced controls, including refreshed choices."""
    token = getattr(window, "_clarification_controls_token", None)
    pending_id = (getattr(window, "_pending_chat_continuation", None) or {}).get("continuation_id")

    def deliver(*_):
        pending = getattr(window, "_pending_chat_continuation", None) or {}
        if (token is getattr(window, "_clarification_controls_token", None)
                and pending_id == pending.get("continuation_id")):
            callback()

    return deliver


class ChatQuestions:
    """Ask for missing details and resume the request with the answers."""

    def _clear_chat_clarification_controls(self) -> None:
        widget = getattr(self, "clarification_controls_widget", None)
        layout = getattr(self, "clarification_controls_layout", None)
        self._clarification_controls_token = object()
        self._chat_clarification_widgets = {}
        self._chat_clarification_multi_control = False
        if layout is not None:
            while layout.count():
                item = layout.takeAt(0)
                child = item.widget()
                if child is not None:
                    child.deleteLater()
        if widget is not None:
            widget.setVisible(False)

    def _render_chat_clarification_controls(self, view_model: dict) -> None:
        layout = getattr(self, "clarification_controls_layout", None)
        widget = getattr(self, "clarification_controls_widget", None)
        if layout is None or widget is None:
            return
        self._clear_chat_clarification_controls()
        layout = getattr(self, "clarification_controls_layout", None)
        controls = list((view_model or {}).get("controls") or [])
        if not controls:
            return
        clarification_type = str((view_model or {}).get("clarification_type") or "")
        is_confirmation = clarification_type == "confirmation"
        self._chat_clarification_multi_control = bool(not is_confirmation and len(controls) > 1)
        waiting_for_choices = any(
            control.get("choice_provider_id")
            and not control.get("choices")
            and str(control.get("state") or "") in {"", "idle", "loading", "refreshing"}
            and control.get("inferred_value") in (None, "", [])
            and control.get("default_value") in (None, "", [])
            for control in controls
        )
        title = QLabel("Approval Required" if is_confirmation else "Confirm Context")
        title.setStyleSheet("color:#b9dcff; font-weight:bold; border:0px; background:transparent;")
        layout.addWidget(title)
        for control in controls[:6]:
            self._add_chat_clarification_control(layout, control)
        if not is_confirmation and not waiting_for_choices:
            approve_btn = QPushButton("Approve")
            approve_btn.setToolTip("Use the selected context and continue the pending operation")
            approve_btn.clicked.connect(_current_control(self, self._submit_chat_clarification_form))
            layout.addWidget(approve_btn)
        has_cancel_control = any(
            str(control.get("value") or "").strip().lower() in {"cancel", "deny"}
            for control in controls
            if str(control.get("type") or "") == "button"
        )
        if not has_cancel_control:
            cancel_btn = QPushButton("Deny" if not is_confirmation else "Cancel")
            cancel_btn.setToolTip("Cancel this pending operation")
            cancel_btn.clicked.connect(_current_control(self, lambda: self._submit_chat_clarification_value("cancel")))
            layout.addWidget(cancel_btn)
        layout.addStretch(1)
        widget.setVisible(True)
        for control in controls[:6]:
            if control.get("choice_provider_id") and str(control.get("state") or "") in {"", "idle"} and not control.get("choices"):
                QTimer.singleShot(0, _current_control(self, lambda c=dict(control): self._refresh_chat_clarification_choices(c)))

    def _add_chat_clarification_control(self, layout, control: dict) -> None:
        control_type = str(control.get("type") or "text")
        slot = str(control.get("slot") or "")
        label = str(control.get("label") or slot or "value")
        choices = list(control.get("choices") or [])
        provider_id = str(control.get("choice_provider_id") or "")
        state = str(control.get("state") or "")
        inferred_value = control.get("inferred_value")
        default_value = control.get("default_value")
        multi_control = bool(getattr(self, "_chat_clarification_multi_control", False))
        widgets = getattr(self, "_chat_clarification_widgets", None)
        if not isinstance(widgets, dict):
            widgets = {}
            self._chat_clarification_widgets = widgets
        if control_type == "button":
            value = control.get("value", label)
            btn = QPushButton(label)
            btn.setToolTip(str(control.get("tooltip") or label))
            btn.clicked.connect(_current_control(self, lambda v=value, lbl=label: self._submit_chat_clarification_value(v, display_value=lbl)))
            layout.addWidget(btn)
            return
        if provider_id:
            refresh_btn = QPushButton("Refresh")
            refresh_btn.setToolTip(f"Refresh {label} choices")
            refresh_btn.clicked.connect(_current_control(self, lambda c=dict(control): self._refresh_chat_clarification_choices(c)))
            layout.addWidget(refresh_btn)
        if slot:
            slot_label = QLabel(label)
            slot_label.setStyleSheet("color:#b9dcff; border:0px; background:transparent;")
            layout.addWidget(slot_label)
        if state in {"loading", "refreshing"}:
            loading = QLabel("Loading choices...")
            loading.setStyleSheet("color:#b9dcff; border:0px; background:transparent;")
            layout.addWidget(loading)
            return
        if provider_id and not choices and state in {"", "idle", "manual"}:
            inferred = inferred_value if inferred_value not in (None, "", []) else default_value
            if inferred not in (None, "", []):
                widgets[slot] = ("value", inferred)
                detecting = QLabel(f"Using {self._chat_clarification_choice_label(inferred)}")
                detecting.setToolTip("Inferred from the chat prompt. Use Ask Anything to correct it, or wait for refreshed choices.")
            else:
                detecting = QLabel("Detecting from prompt...")
            detecting.setStyleSheet("color:#b9dcff; border:0px; background:transparent;")
            layout.addWidget(detecting)
            return
        if state in {"failed", "disconnected", "empty", "stale"} and not choices:
            status = QLabel(str(control.get("error") or f"{label} choices are {state}."))
            status.setStyleSheet("color:#f1d38a; border:0px; background:transparent;")
            layout.addWidget(status)
            for option in list(control.get("recovery_options") or [])[:3]:
                recovery_btn = QPushButton(str(option.get("label") or option.get("action_id") or option.get("action") or "Recover"))
                recovery_btn.setToolTip(str(option.get("description") or "Run this recovery action"))
                recovery_btn.clicked.connect(_current_control(self, lambda opt=dict(option), c=dict(control): self._execute_chat_recovery_option(opt, c)))
                layout.addWidget(recovery_btn)
            return
        if control_type in {"choice", "dropdown", "searchable_select"} and choices and len(choices) <= 5 and not multi_control:
            for choice in choices:
                display = self._chat_clarification_choice_label(choice)
                btn = QPushButton(display)
                btn.setToolTip(f"Use {display} for {label}")
                btn.setProperty("clarification_slot", slot)
                btn.setProperty("clarification_value", choice)
                btn.clicked.connect(_current_control(self, lambda value=choice: self._submit_chat_clarification_value(value)))
                layout.addWidget(btn)
            return
        if control_type in {"choice", "dropdown", "searchable_select", "asset_picker", "file_picker"} and choices:
            combo = QComboBox()
            combo.setToolTip(label)
            for choice in choices:
                combo.addItem(self._chat_clarification_choice_label(choice), choice)
            if control_type in {"searchable_select", "asset_picker", "file_picker"} or control.get("editable"):
                combo.setEditable(True)
                combo.setInsertPolicy(QComboBox.NoInsert)
                combo.setMaxVisibleItems(12)
                completer = combo.completer()
                if completer is not None:
                    completer.setCaseSensitivity(Qt.CaseInsensitive)
                    completer.setFilterMode(Qt.MatchContains)
                    completer.setCompletionMode(completer.PopupCompletion)
            recommended = control.get("recommended_choice") or control.get("default_value") or control.get("inferred_value")
            if recommended:
                idx = combo.findData(recommended)
                if idx >= 0:
                    combo.setCurrentIndex(idx)
                else:
                    idx = combo.findText(self._chat_clarification_choice_label(recommended))
                    if idx >= 0:
                        combo.setCurrentIndex(idx)
                    elif combo.isEditable():
                        combo.setEditText(str(recommended))
            evidence = str(control.get("why_default") or "")
            expected_type = str(control.get("expected_type") or "")
            confidence = float(control.get("confidence") or 0.0)
            if evidence or expected_type:
                details = QLabel(
                    " | ".join(
                        part
                        for part in (
                            expected_type,
                            f"{round(confidence * 100)}% confidence" if confidence else "",
                            evidence,
                        )
                        if part
                    )
                )
                details.setStyleSheet("color:#8fa6ba; border:0px; background:transparent;")
                details.setWordWrap(True)
                layout.addWidget(details)
            layout.addWidget(combo, 1)
            if slot:
                widgets[slot] = ("combo", combo)
            if multi_control:
                return
            use_btn = QPushButton("Use")
            use_btn.clicked.connect(_current_control(self, lambda: self._submit_chat_clarification_value(
                self._chat_clarification_combo_value(combo)
            )))
            layout.addWidget(use_btn)
            return
        if control_type == "toggle":
            toggle = QCheckBox(label)
            layout.addWidget(toggle)
            if slot:
                widgets[slot] = ("toggle", toggle)
            if multi_control:
                return
            use_btn = QPushButton("Apply")
            use_btn.clicked.connect(_current_control(self, lambda t=toggle: self._submit_chat_clarification_value("true" if t.isChecked() else "false")))
            layout.addWidget(use_btn)
            return
        field = QLineEdit()
        field.setPlaceholderText(label)
        val = control.get("inferred_value") or control.get("default_value") or ""
        if val:
            field.setText(str(val))
        if multi_control:
            field.returnPressed.connect(_current_control(self, self._submit_chat_clarification_form))
        else:
            field.returnPressed.connect(_current_control(self, lambda f=field: self._submit_chat_clarification_value(f.text())))
        layout.addWidget(field, 1)
        if slot:
            widgets[slot] = ("text", field)
        if multi_control:
            return
        apply_btn = QPushButton("Apply")
        apply_btn.clicked.connect(_current_control(self, lambda f=field: self._submit_chat_clarification_value(f.text())))
        layout.addWidget(apply_btn)

    def _chat_clarification_choice_label(self, value) -> str:
        if isinstance(value, dict) and value.get("label"):
            return str(value.get("label"))
        try:
            from tech_connector.services.reasoning.clarification_service import choice_label

            return choice_label(value)
        except Exception:
            return str(value)

    @staticmethod
    def _chat_clarification_combo_value(combo):
        text = combo.currentText().strip()
        index = combo.currentIndex()
        if index >= 0 and combo.itemText(index) == text:
            value = combo.itemData(index)
            if isinstance(value, dict) and "value" in value:
                return value.get("value")
            if value is not None:
                return value
        return text

    def _submit_chat_clarification_value(self, value, display_value: str = "") -> None:
        self._handle_pending_chat_continuation(
            str(value),
            from_control=True,
            display_value=display_value or self._chat_clarification_choice_label(value),
        )

    def _submit_chat_clarification_form(self) -> None:
        widgets = dict(getattr(self, "_chat_clarification_widgets", {}) or {})
        if not widgets:
            self._handle_pending_chat_continuation("approve", from_control=True, display_value="Approve")
            return
        values: dict[str, object] = {}
        missing: list[str] = []
        for slot, item in widgets.items():
            kind, widget = item
            if kind == "combo":
                value = self._chat_clarification_combo_value(widget)
            elif kind == "toggle":
                value = "true" if widget.isChecked() else "false"
            elif kind == "value":
                value = widget
            else:
                value = widget.text().strip()
            if value in (None, ""):
                missing.append(slot)
            else:
                values[slot] = value
        if missing:
            self.append(f"\nASSISTANT [Clarification]:\nChoose values for: {', '.join(missing)}.\n")
            self.set_live_process("Waiting for clarification values")
            return
        payload = json.dumps({"slots": values}, default=str)
        display = ", ".join(f"{slot}: {self._chat_clarification_choice_label(value)}" for slot, value in values.items())
        self._handle_pending_chat_continuation(payload, from_control=True, display_value=display or "Approve")

    def _execute_chat_recovery_option(self, option: dict, control: dict) -> None:
        try:
            from tech_connector.services.recovery_action_service import execute_recovery_option

            pending = getattr(self, "_pending_chat_continuation", None) or {}
            operation_id = str(control.get("operation_id") or pending.get("operation_id") or "")
            lifecycle = getattr(self, "_interaction_lifecycle", None)
            action_id = str(option.get("action_id") or option.get("action") or "recover")
            if lifecycle is not None and operation_id:
                claimed = lifecycle.claim_action(
                    operation_id=operation_id,
                    action_id=action_id,
                    idempotency_key=f"recovery:{action_id}:{control.get('slot') or ''}",
                )
                if not claimed:
                    self.set_live_process("Recovery action already running")
                    return
            result = execute_recovery_option(option, {"window": self, "control": control, "operation_id": operation_id})
            self.append(f"\n[Recovery]\n{result.message}\n")
            self.set_live_process(result.message)
            if result.refresh_required and control.get("choice_provider_id"):
                self._refresh_chat_clarification_choices(control)
        except Exception as exc:
            self.append(f"\n[Recovery Error] {exc}\n")

    def _refresh_chat_clarification_choices(self, control: dict) -> None:
        pending = getattr(self, "_pending_chat_continuation", None)
        provider_id = str(control.get("choice_provider_id") or "")
        slot = str(control.get("slot") or "")
        if not pending or not provider_id or not slot:
            return
        try:
            from tech_connector.engine import snapshot_from_window
            from tech_connector.services.choice_provider_service import CHOICE_PROVIDER_JOBS, ChoiceProviderRequest
            from tech_connector.services.interaction_lifecycle_service import InteractionLifecycleManager

            base_context = snapshot_from_window(self, "")
            lifecycle = getattr(self, "_interaction_lifecycle", None)
            if lifecycle is None:
                lifecycle = InteractionLifecycleManager()
                self._interaction_lifecycle = lifecycle
            operation_id = str(pending.get("operation_id") or "")
            if not operation_id:
                operation = lifecycle.start_operation(continuation_id=str(pending.get("continuation_id") or ""))
                operation_id = operation.operation_id
                pending["operation_id"] = operation_id
                self._pending_chat_continuation = pending
            provider_generation = lifecycle.start_provider_request(
                operation_id=operation_id,
                continuation_id=str(pending.get("continuation_id") or ""),
                slot_name=slot,
            )
            context_snapshot = {
                "project_roots": list(base_context.project_roots or []),
                "active_file": base_context.current_file_path,
                "index_state": base_context.index_state,
                "operation_memory": getattr(self, "_active_operation_memory", None),
                "window": self,
            }
            request = ChoiceProviderRequest(
                provider_id=provider_id,
                slot_name=slot,
                query=str(control.get("query") or ""),
                filters=dict(control.get("provider_filters") or {}),
                context_snapshot=context_snapshot,
                continuation_id=str(pending.get("continuation_id") or ""),
            )
            updated_control = dict(control)
            updated_control["state"] = "loading"
            updated_control["operation_id"] = operation_id
            updated_control["continuation_id"] = str(pending.get("continuation_id") or "")
            updated_control["provider_request_id"] = provider_generation.request_id
            updated_control["provider_generation"] = provider_generation.generation
            self._replace_pending_chat_clarification_control(slot, updated_control)
            self._render_chat_clarification_controls({"controls": (getattr(self, "_pending_chat_continuation", None) or {}).get("ui_controls") or []})
            job = CHOICE_PROVIDER_JOBS.start(request)
            self._poll_chat_clarification_choice_job(job.job_id, slot, updated_control)
            self.set_live_process(f"Loading {slot} choices")
        except Exception as exc:
            self.append(f"\n[Choice Refresh Error] {exc}\n")

    def _poll_chat_clarification_choice_job(self, job_id: str, slot: str, control: dict) -> None:
        try:
            from tech_connector.services.choice_provider_service import CHOICE_PROVIDER_JOBS

            snapshot = CHOICE_PROVIDER_JOBS.status(job_id)
            if snapshot.status in {"queued", "running"}:
                QTimer.singleShot(120, lambda jid=job_id, s=slot, c=dict(control): self._poll_chat_clarification_choice_job(jid, s, c))
                return
            result = snapshot.result
            updated_control = dict(control)
            pending = getattr(self, "_pending_chat_continuation", None) or {}
            lifecycle = getattr(self, "_interaction_lifecycle", None)
            operation_id = str(control.get("operation_id") or "")
            continuation_id = str(control.get("continuation_id") or "")
            request_id = str(control.get("provider_request_id") or "")
            generation = int(control.get("provider_generation") or 0)
            if lifecycle is not None and not lifecycle.can_apply_provider_result(
                operation_id=operation_id,
                continuation_id=continuation_id,
                request_id=request_id,
                slot_name=slot,
                generation=generation,
            ):
                if request_id:
                    lifecycle.finish_provider_request(request_id, status="stale_ignored")
                self.set_live_process(f"Ignored stale {slot} choices")
                return
            if str(pending.get("continuation_id") or "") != continuation_id:
                self.set_live_process(f"Ignored stale {slot} choices")
                return
            if result is None:
                updated_control.update({"state": snapshot.status, "error": snapshot.error or "Choice lookup did not return a result."})
            else:
                choices = [choice.to_dict() for choice in result.choices]
                updated_control.update(
                    {
                        "choices": choices,
                        "state": result.status,
                        "error": result.error or "",
                        "recovery_options": [option.to_dict() for option in result.recovery_options],
                        "next_page_token": result.next_page_token or "",
                        "is_stale": result.is_stale,
                        "refresh_policy": result.refresh_policy,
                    }
                )
                self._update_pending_chat_clarification_schema(slot, choices, updated_control)
            if lifecycle is not None and request_id:
                lifecycle.finish_provider_request(request_id, status=str(updated_control.get("state") or snapshot.status or "completed"))
            self._replace_pending_chat_clarification_control(slot, updated_control)
            self._render_chat_clarification_controls({"controls": (getattr(self, "_pending_chat_continuation", None) or {}).get("ui_controls") or []})
            self.set_live_process(f"{slot} choices {updated_control.get('state') or snapshot.status}")
        except Exception as exc:
            self.append(f"\n[Choice Refresh Error] {exc}\n")

    def _replace_pending_chat_clarification_control(self, slot: str, updated_control: dict) -> None:
        pending = getattr(self, "_pending_chat_continuation", None)
        if not pending:
            return
        controls = []
        replaced = False
        for item in list(pending.get("ui_controls") or []):
            if item.get("slot") == slot:
                controls.append(updated_control)
                replaced = True
            else:
                controls.append(item)
        if not replaced:
            controls.append(updated_control)
        pending["ui_controls"] = controls
        self._pending_chat_continuation = pending

    def _update_pending_chat_clarification_schema(self, slot: str, choices: list, updated_control: dict) -> None:
        pending = getattr(self, "_pending_chat_continuation", None)
        if not pending:
            return
        pending_state = dict(pending.get("pending_clarification") or {})
        schemas = dict(pending_state.get("accepted_value_schemas") or {})
        schema = dict(schemas.get(slot) or {})
        schema["choices"] = choices
        schema["free_text_allowed"] = bool(updated_control.get("free_text_allowed", True))
        schemas[slot] = schema
        pending_state["accepted_value_schemas"] = schemas
        unresolved = []
        for unresolved_slot in list(pending_state.get("unresolved_slots") or []):
            if unresolved_slot.get("name") == slot:
                item = dict(unresolved_slot)
                item["choices"] = choices
                unresolved.append(item)
            else:
                unresolved.append(unresolved_slot)
        pending_state["unresolved_slots"] = unresolved
        pending["pending_clarification"] = pending_state
        self._pending_chat_continuation = pending

    def _handle_pending_chat_continuation(self, text: str, *, from_control: bool = False, display_value: str = "") -> bool:
        pending = getattr(self, "_pending_chat_continuation", None)
        if not pending:
            return False
        try:
            from dataclasses import replace
            from tech_connector.engine import snapshot_from_window
            from tech_connector.services.chat_continuation_service import (
                apply_continuation_modifier,
                classify_continuation_reply,
                continuation_resume_prompt,
                validate_continuation_context,
            )
            from tech_connector.services.reasoning.clarification_service import bind_clarification_response
            from tech_connector.services.prompt.prompt_dispatch_service import PromptDispatchService

            reply = str(display_value or text or "").strip()
            binding_text = str(text or "").strip() if from_control else reply
            pending_state = dict(pending.get("pending_clarification") or {})
            if (
                pending_state.get("kind") == "confirmation"
                and not from_control
                and not bool(pending_state.get("allow_text_approval"))
                and classify_continuation_reply(reply).get("kind") != "cancel"
            ):
                confirmation = dict(pending_state.get("confirmation") or {})
                prompt_text = str(confirmation.get("prompt_text") or "").strip()
                if prompt_text:
                    message = (
                        "Approval is still pending; typing here cannot authorize a mutation. "
                        "Review the exact operation below, then use Approve or Deny.\n\n"
                        f"{prompt_text}"
                    )
                else:
                    message = (
                        "Approval is still pending. Use Approve to run the prepared operation once, "
                        "or Deny to cancel it without making a change."
                    )
                self.append(f"\nASSISTANT [Approval]:\n{message}\n")
                self.set_live_process("Waiting for approval button")
                return True
            kind = classify_continuation_reply(reply)
            if (
                pending_state.get("kind") != "confirmation"
                and kind.get("kind") == "replace"
                and pending_state.get("unresolved_slots")
                and not from_control
            ):
                kind = {"kind": "answer"}
            if kind.get("kind") == "replace":
                self._clear_pending_chat_continuation("Clarification replaced")
                return False
            if kind.get("kind") == "modify":
                pending_state = apply_continuation_modifier(dict(pending.get("pending_clarification") or {}), kind)
            else:
                pending_state = dict(pending.get("pending_clarification") or {})

            binding = bind_clarification_response(pending_state, binding_text)
            if not binding.get("accepted"):
                if binding.get("reroute"):
                    self._clear_pending_chat_continuation("Clarification expired")
                    return False
                self.append(f"\nASSISTANT [Clarification]:\n{binding.get('message') or 'That value does not match the pending clarification.'}\n")
                self.set_live_process("Clarification value rejected")
                return True

            def claim_reply(action_id):
                operation_id = str(pending.get("operation_id") or "")
                lifecycle = getattr(self, "_interaction_lifecycle", None)
                if lifecycle is not None and operation_id and not lifecycle.claim_action(
                    operation_id=operation_id,
                    action_id=action_id,
                    idempotency_key=f"clarification:{pending.get('continuation_id') or ''}:{action_id}",
                ):
                    self.set_live_process("Clarification action already handled")
                    return False
                self.input.clear()
                return True

            if binding.get("action") == "cancel":
                if not claim_reply("cancel"):
                    return True
                self.append(f"\nYOU [Clarification]:\n{reply or 'Cancel'}\n")
                self.append("\nASSISTANT [Clarification]:\nCancelled the pending operation.\n")
                self._clear_pending_chat_continuation("Clarification cancelled")
                try:
                    from tech_connector.services.operation_memory_service import clear_operation_memory

                    self._active_operation_memory = clear_operation_memory(getattr(self, "_active_operation_memory", None), reason="user_cancelled")
                except Exception:
                    pass
                return True

            route_decision = dict(binding.get("route_decision") or pending_state.get("route_decision") or pending.get("route_decision") or {})
            if binding.get("action") == "confirm":
                route_decision["approved"] = True
                route_decision["requires_confirmation"] = False

            pending_execution = dict(pending_state.get("execution_request") or {})
            resolved_target = str(
                pending_execution.get("resolved_target_file")
                or pending_execution.get("target_file")
                or pending_execution.get("target_path")
                or pending_execution.get("file")
                or route_decision.get("resolved_target_file")
                or route_decision.get("target_file")
                or ""
            ).strip()

            original_prompt = str(pending.get("continuation_prompt") or pending_execution.get("original_prompt") or "")
            clarified_prompt = continuation_resume_prompt(
                original_prompt,
                reply,
                pending_kind=str(pending_state.get("kind") or ""),
                binding_action=str(binding.get("action") or ""),
            )
            # Accepted fields already travel in keyword_args and clarification_binding.
            # Keep the request identity intact for the bound dispatcher's comparison.
            if original_prompt and binding.get("values") and route_decision.get("execution_context"):
                clarified_prompt = original_prompt
            base_context = snapshot_from_window(self, clarified_prompt)
            stale = validate_continuation_context(SimpleNamespace(**pending), base_context)
            if stale.get("status") != "safe_to_continue":
                self.append(f"\nASSISTANT [Clarification]:\n{stale.get('reason') or 'Refresh the pending request.'}\n")
                if stale.get("status") == "must_cancel_and_reroute":
                    self._clear_pending_chat_continuation("Clarification stale")
                return True
            if not claim_reply("submit"):
                return True
            self._pending_editor_prompt_context = None
            if resolved_target and str(pending_execution.get("operation_mode") or "").strip().lower() == "plan":
                if not str(base_context.current_file_path or "").strip() or (
                    str(base_context.current_file_path).strip() != resolved_target
                ):
                    base_context = replace(base_context, current_file_path=resolved_target)
                open_files = list(base_context.open_file_paths or [])
                norm_open = [str(path).replace("\\", "/").lower() for path in open_files if path]
                normalized_target = resolved_target.replace("\\", "/").lower()
                if normalized_target and normalized_target not in norm_open:
                    open_files = [resolved_target] + open_files
                    base_context = replace(base_context, open_file_paths=tuple(open_files[:12]))
            if resolved_target:
                route_decision.setdefault("resolved_target_file", resolved_target)
                route_decision.setdefault("target_file", resolved_target)
                index_filters = dict(route_decision.get("index_filters") or {})
                index_filters["target_file"] = resolved_target
                if str(route_decision.get("operation_mode") or "").strip().lower() == "plan":
                    index_filters["scope"] = "active"
                route_decision["index_filters"] = index_filters
            response_label = (
                "Plan Approval"
                if pending_state.get("kind") == "confirmation"
                and binding.get("action") == "confirm"
                else "Clarification"
            )
            self.append(f"\nYOU [{response_label}]:\n{reply}\n")
            self._clear_pending_chat_continuation("Resuming clarified request")
            extras = dict(base_context.extras or {})
            extras["prompt_route_decision"] = route_decision
            extras["clarification_binding"] = binding
            if pending_execution.get("plan_only") is True:
                extras["plan_only"] = True
            if getattr(self, "_active_operation_memory", None):
                extras["operation_memory"] = self._active_operation_memory
            context = replace(base_context, extras=extras)
            self.set_live_process("Resuming clarified request in background")
            from tech_connector.engine import RequestPreparationWorker

            self.request_preparation_worker = RequestPreparationWorker(context, self)
            self.request_preparation_worker.progress.connect(self.set_live_process)
            if hasattr(self.request_preparation_worker, "activity"):
                self.request_preparation_worker.activity.connect(self.handle_engine_activity)
            self.request_preparation_worker.finished_result.connect(self.on_intelligence_engine_result)
            self.request_preparation_worker.start()
            return True
        except Exception as exc:
            self.append(f"\n[Clarification Resume Error] {exc}\n")
            return True
