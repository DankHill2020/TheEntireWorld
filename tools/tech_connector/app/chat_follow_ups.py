"""Add a follow-up to an active request and track the response."""

from __future__ import annotations

import time


class ChatFollowUps:
    """Add a follow-up to an active request and track the response."""

    def _active_response_roles(self) -> list[str]:
        """Return genuinely active responses, expiring abandoned response markers."""
        now = time.time()
        started = getattr(self, "_response_started_at_by_role", {}) or {}
        previews = getattr(self, "_stream_preview_content_by_role", {}) or {}
        buffers = getattr(self, "_stream_buffer_by_role", {}) or {}
        metadata = getattr(self, "_pending_response_metadata_by_role", {}) or {}
        try:
            stale_after = max(30.0, float(self.settings.get("active_response_stale_seconds", 180) or 180))
        except Exception:
            stale_after = 180.0

        roles = set(previews.keys())
        roles.update(role for role, text in buffers.items() if text)
        for role, started_at in list(started.items()):
            age = max(0.0, now - float(started_at or now))
            has_output = bool(previews.get(role) or buffers.get(role))
            has_request = role in metadata
            if age <= stale_after and (has_request or has_output):
                roles.add(role)
                continue
            started.pop(role, None)
            metadata.pop(role, None)
            self._stop_prompt_progress_observer(role)
            self._clear_active_response_addendum_state(role)
        return sorted(role for role in roles if role)

    def _role_for_active_response_addendum(self) -> str:
        roles = self._active_response_roles()
        if not roles:
            return ""
        try:
            metadata = getattr(self, "_pending_response_metadata_by_role", {}) or {}
            for role in roles:
                if role in metadata:
                    return role
        except Exception:
            pass
        return "main" if "main" in roles else roles[0]

    def _clear_active_response_addendum_state(self, role: str) -> None:
        role = role or "main"
        try:
            keys = getattr(self, "_active_response_addendum_keys", set())
            self._active_response_addendum_keys = {key for key in keys if not str(key).startswith(f"{role}:")}
            counts = getattr(self, "_active_response_addendum_counts", {})
            counts.pop(role, None)
        except Exception:
            pass

    def _format_active_response_addendum(self, text: str, role: str) -> str:
        count = int(getattr(self, "_active_response_addendum_counts", {}).get(role, 1))
        return (
            f"Additional context update #{count} for the answer currently in progress.\n"
            "Incorporate this into your current answer if possible. If you already committed to a direction, revise before finalizing.\n\n"
            f"{text}"
        )

    def _send_active_response_addendum(self, text: str) -> bool:
        role = self._role_for_active_response_addendum()
        if not role or not text.strip():
            return False
        key = f"{role}:{hash(text.strip())}"
        keys = getattr(self, "_active_response_addendum_keys", set())
        if key in keys:
            self.set_live_process("Already added that context")
            return True
        keys.add(key)
        self._active_response_addendum_keys = keys
        counts = getattr(self, "_active_response_addendum_counts", {})
        counts[role] = int(counts.get(role, 0)) + 1
        self._active_response_addendum_counts = counts
        payload = self._format_active_response_addendum(text.strip(), role)
        self.append(f"\nYOU [Addendum -> {role}]:\n{self._visible_prompt_text(text.strip())}\n")
        self.current_session.append(
            {
                "role": "user_addendum",
                "content": text.strip(),
                "session": role,
                "metadata": {"kind": "active_response_addendum", "role": role, "addendum_index": counts[role]},
            }
        )
        self.set_live_process(f"Sending context update to {role}")
        self._log_ui_diagnostic(
            "active_response_addendum_queued",
            role=role,
            prompt_chars=len(text.strip()),
            payload_chars=len(payload),
        )

        def send_addendum():
            started = time.perf_counter()
            try:
                if role == "main":
                    ok = bool(getattr(self.bridge, "running", False) and self.bridge.write(payload))
                    msg = "Added context to active main response." if ok else "Could not add context; main session is not accepting input."
                else:
                    ok, msg = self.mcphost_manager.send(role, payload)
                elapsed = time.perf_counter() - started
                self.live_process_update.emit(msg)
                self.thread_log_message.emit(f"[{msg} Context update send took {elapsed:.1f}s.]\n")
                self._log_ui_diagnostic(
                    "active_response_addendum_sent",
                    role=role,
                    ok=ok,
                    duration_ms=int(elapsed * 1000),
                    payload_chars=len(payload),
                )
            except Exception as exc:
                self.thread_log_message.emit(f"\n[Addendum Send Error] {exc}\n")
                self.live_process_update.emit("Context update failed")

        import threading

        threading.Thread(target=send_addendum, daemon=True).start()
        return True
