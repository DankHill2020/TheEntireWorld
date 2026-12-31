"""Display incoming text and finish streamed file edits."""

from __future__ import annotations

import time
from PySide6.QtCore import QTimer
from PySide6.QtGui import QTextCursor


class ChatStream:
    """Display incoming text and finish streamed file edits."""

    def _queue_stream_output(self, role: str, text: str):
        role = role or "main"
        if not text:
            return
        self._stream_buffer_by_role[role] = (
                self._stream_buffer_by_role.get(role, "") + text
        )
        if role not in self._stream_flush_pending:
            self._stream_flush_pending.add(role)
            QTimer.singleShot(120, lambda r=role: self._flush_stream_output(r))
        self._schedule_stream_finalize(role)

    def _flush_stream_output(self, role: str):
        role = role or "main"
        self._stream_flush_pending.discard(role)
        chunk = self._stream_buffer_by_role.get(role, "")
        if not chunk:
            return
        self._stream_buffer_by_role[role] = ""

        if role not in self._stream_header_written:
            elapsed_label = self._consume_response_elapsed_label(role)
            header = (
                f"ASSISTANT [{elapsed_label}]"
                if elapsed_label
                else ("ASSISTANT" if role == "main" else f"ASSISTANT [{role}]")
            )
            metadata = self.consume_request_metadata(role)
            route_summary = self.render_model_route_summary(metadata)
            self._stream_header_written.add(role)
            self._queue_stream_preview(role, header, route_summary + chunk)
            return

        header = "ASSISTANT" if role == "main" else f"ASSISTANT [{role}]"
        self._queue_stream_preview(role, header, chunk)

    def _finish_stream_output(self, role: str, cleaned: str = ""):
        role = role or "main"
        if cleaned:
            self._queue_stream_output(role, cleaned)
        self._flush_stream_output(role)
        preview_payload = self._stream_preview_content_by_role.get(role) or {}
        preview_header = preview_payload.get("header")
        preview_content = preview_payload.get("content") or ""
        if preview_content:
            header = preview_header or (
                "ASSISTANT" if role == "main" else f"ASSISTANT [{role}]"
            )
            final_text = f"\n{header}:\n{preview_content}\n"
            self.extract_code_blocks(final_text)
            self.chat_history_raw += final_text
            self._trim_visible_chat_history()

            project_edit_preview = None
            if ("<modify_file" in preview_content or "<create_file" in preview_content) and hasattr(self, "editor_diff_widget"):
                project_edit_preview = self._handle_chat_stream_file_edits(preview_content)

            # The Goal Graph now drives runtime continuation. A completed model
            # response is committed to the active goal, then the next dependency-
            # ready goal is sent without rebuilding the entire request prompt.
            self._commit_adaptive_goal_response(
                role,
                preview_content,
                project_edit_preview=project_edit_preview,
            )

        self._clear_stream_preview(role, render_base=False)
        self._stream_header_written.discard(role)
        self._stop_prompt_progress_observer(role)
        self._stream_buffer_by_role.pop(role, None)
        self._stream_flush_pending.discard(role)
        self._stream_finalize_pending.discard(role)
        self._clear_active_response_addendum_state(role)
        self.render_chat_history()

    def _handle_chat_stream_file_edits(self, content: str):
        try:
            from tech_connector.services.project_edit_agent_service import preview_project_edit_agent_response

            project_root = self.active_project_root_path()
            execution_context = dict(getattr(self, "_last_prompt_execution_context", {}) or {})
            request_prompt = str(
                execution_context.get("normalized_prompt")
                or execution_context.get("prompt")
                or getattr(self, "last_user_prompt", "")
                or ""
            )
            preview = preview_project_edit_agent_response(
                content,
                project_root=project_root,
                request_prompt=request_prompt,
            )

            if preview.changes:
                changes_list = []
                for change in preview.changes:
                    changes_list.append({
                        "path": change["path"],
                        "action": change["action"],
                        "original_content": change.get("before", ""),
                        "new_content": change.get("after", ""),
                    })

                if changes_list:
                    self.workspace_tabs.setCurrentIndex(1)
                    if hasattr(self, "normal_editor_widget"):
                        self.normal_editor_widget.setVisible(False)
                    from .review_chat_changes import show_reviewed_diff
                    show_reviewed_diff(self, changes_list, prompt=request_prompt, project_root=project_root)
                    self.editor_diff_widget.set_validation_evidence(
                        {
                            "summary": "Disposable project-edit preview",
                            "validation": list(
                                getattr(preview, "validation", []) or []
                            ),
                            "errors": list(preview.errors or []),
                        }
                    )
                    self.editor_diff_widget.setVisible(True)
                    self.append(
                        "\n[Project Edit Agent] Proposed code changes loaded into the Editor Diff comparison view. Review and approve to apply.\n"
                    )
            elif preview.errors:
                self.append(
                    "\n[Project Edit Agent] Could not prepare a safe diff preview:\n"
                    + "\n".join(f"- {error}" for error in preview.errors)
                    + "\n"
                )
            return preview
        except Exception as e:
            print(f"Error handling chat stream file edits: {e}")
            return None

    def render_chat_history(self):
        if not hasattr(self, "log"):
            return
        started = time.perf_counter()
        visible_transcript = self._visible_chat_transcript()
        if visible_transcript == getattr(self, "_last_rendered_visible_transcript", None):
            if self._chat_render_pending_bottom:
                self.log.moveCursor(QTextCursor.End)
            return
        html = self.raw_text_to_html(visible_transcript)
        self._stream_preview_base_html = html

        previous_scroll = int(getattr(self, "_chat_render_previous_scroll", 0) or 0)
        self.log.setHtml(html)
        self._last_rendered_visible_transcript = visible_transcript
        self._last_rendered_chat_html = html
        if self._chat_render_pending_bottom:
            self.log.moveCursor(QTextCursor.End)
        else:
            try:
                scroll = self.log.verticalScrollBar()
                scroll.setValue(min(previous_scroll, scroll.maximum()))
            except Exception:
                pass
        duration_ms = int((time.perf_counter() - started) * 1000)
        if duration_ms >= 250 or self._ui_diagnostic_enabled():
            self._log_ui_diagnostic(
                "chat_render",
                duration_ms=duration_ms,
                raw_chars=len(self.chat_history_raw or ""),
                omitted_chars=int(getattr(self, "_chat_history_omitted_chars", 0) or 0),
                html_chars=len(html or ""),
            )

    def _render_stream_preview(self, role: str):
        role = role or "main"
        self._stream_preview_render_pending.discard(role)
        if not hasattr(self, "log"):
            return
        if not self._stream_preview_content_by_role:
            return
        for preview_role, payload in self._stream_preview_content_by_role.items():
            content = payload.get("content") or ""
            rendered = int(payload.get("rendered", 0) or 0)
            delta = content[rendered:]
            if not delta:
                continue
            header = payload.get("header") or (
                "ASSISTANT" if preview_role == "main" else f"ASSISTANT [{preview_role}]"
            )
            self._append_stream_plain_text(preview_role, header, delta)
            payload["rendered"] = len(content)
            self._stream_preview_content_by_role[preview_role] = payload

    def _append_stream_plain_text(self, role: str, header: str, text: str):
        """Append streaming text without reparsing the full rich-text transcript."""
        if not hasattr(self, "log") or not text:
            return
        previous_scroll = 0
        try:
            scroll = self.log.verticalScrollBar()
            previous_scroll = scroll.value()
        except Exception:
            scroll = None
        try:
            try:
                cursor = QTextCursor(self.log.document())
            except Exception:
                cursor = self.log.textCursor()
            cursor.movePosition(QTextCursor.End)
            if role not in self._stream_plain_started_roles:
                if self.log.document().characterCount() > 1:
                    cursor.insertBlock()
                cursor.insertText(f"{header}:\n")
                self._stream_plain_started_roles.add(role)
            cursor.insertText(text)
            if self._chat_render_pending_bottom:
                self.log.setTextCursor(cursor)
                self.log.moveCursor(QTextCursor.End)
            elif scroll is not None:
                scroll.setValue(previous_scroll)
        except Exception:
            # If QTextBrowser insertion fails, the final rich render still happens.
            pass

    def _queue_stream_preview(self, role: str, header: str, text: str):
        role = role or "main"
        if not text:
            return
        payload = self._stream_preview_content_by_role.get(role) or {
            "header": header,
            "content": "",
        }
        payload["header"] = header
        payload["content"] = (payload.get("content") or "") + text
        payload.setdefault("rendered", 0)
        self._stream_preview_content_by_role[role] = payload
        if role in self._stream_preview_render_pending:
            return
        self._stream_preview_render_pending.add(role)
        QTimer.singleShot(75, lambda r=role: self._render_stream_preview(r))

    def _schedule_stream_finalize(self, role: str):
        role = role or "main"
        if role in self._stream_finalize_pending:
            return
        self._stream_finalize_pending.add(role)

        def _finalize_if_quiet(r=role):
            self._stream_finalize_pending.discard(r)
            if self._stream_buffer_by_role.get(r):
                self._schedule_stream_finalize(r)
                return
            if self._stream_preview_content_by_role.get(r):
                self._finish_stream_output(r)

        QTimer.singleShot(1500, _finalize_if_quiet)

    def _clear_stream_preview(self, role: str, *, render_base: bool = True):
        role = role or "main"
        self._stream_preview_content_by_role.pop(role, None)
        self._stream_preview_render_pending.discard(role)
        self._stream_plain_started_roles.discard(role)
        if render_base and hasattr(self, "log"):
            self.log.setHtml(
                self._stream_preview_base_html
                or self.raw_text_to_html(self._visible_chat_transcript())
            )
            if self._chat_render_pending_bottom:
                self.log.moveCursor(QTextCursor.End)
