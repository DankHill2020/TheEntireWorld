"""Choose the tool list and fill in workflow names and descriptions."""

from __future__ import annotations

from PySide6.QtCore import QTimer


class WorkflowDetails:
    """Choose the tool list and fill in workflow names and descriptions."""

    def _ordered_pipeline_symbols(self) -> list[dict]:
        steps = list(getattr(self, "wf_builder_steps", []) or [])
        if not steps:
            return []
        by_step_id = {
            str(step.get("graph_step_id") or ""): step
            for step in steps
            if step.get("graph_step_id")
        }
        ordered_steps = []
        seen = set()
        view = getattr(self, "wf_node_view", None)
        if view is not None and hasattr(view, "execution_order"):
            try:
                for step_id in view.execution_order() or []:
                    step = by_step_id.get(str(step_id))
                    if step is not None and id(step) not in seen:
                        ordered_steps.append(step)
                        seen.add(id(step))
            except Exception:
                pass
        ordered_steps.extend(step for step in steps if id(step) not in seen)
        return [
            step.get("symbol") or {}
            for step in ordered_steps
            if isinstance(step.get("symbol") or {}, dict)
        ]

    def _automatic_pipeline_metadata(self) -> tuple[str, str]:
        import re

        symbols = self._ordered_pipeline_symbols()
        names = [
            str(
                symbol.get("function_display_name")
                or symbol.get("display_name")
                or symbol.get("name")
                or ""
            ).strip()
            for symbol in symbols
        ]
        names = [name for name in names if name]
        if not names:
            return "", ""

        slugs = [self._pipeline_safe_slug(name, "step") for name in names]
        if len(slugs) <= 3:
            generated_name = "_to_".join(slugs)
        else:
            generated_name = f"{slugs[0]}_through_{len(slugs) - 2}_steps_to_{slugs[-1]}"
        if not generated_name.endswith(("_pipeline", "_workflow")):
            generated_name = f"{generated_name}_pipeline"

        def humanize(value: str) -> str:
            text = re.sub(r"[_\-\s]+", " ", value).strip()
            return text[:1].upper() + text[1:] if text else "Run step"

        actions = [humanize(name) for name in names]
        if len(actions) == 1:
            generated_goal = f"Run {actions[0]}."
        else:
            generated_goal = f"Run {', then '.join(actions)} in pipeline order."
        return generated_name, generated_goal

    def _mark_pipeline_metadata_user_edited(self, field: str, text: str):
        field = str(field or "").strip().lower()
        if field not in {"name", "goal"}:
            return
        setattr(self, f"_pipeline_{field}_user_edited", bool(str(text or "").strip()))
        if not str(text or "").strip():
            self._refresh_pipeline_auto_metadata()

    def _refresh_pipeline_auto_metadata(self):
        name_widget = getattr(self, "wf_build_name", None)
        goal_widget = getattr(self, "wf_build_goal", None)
        if name_widget is None or goal_widget is None:
            return
        generated_name, generated_goal = self._automatic_pipeline_metadata()
        if not generated_name:
            name_widget.setPlaceholderText("e.g. character_exporter")
            goal_widget.setPlaceholderText("Describe the goal of this pipeline...")
            return

        name_widget.setPlaceholderText(generated_name)
        goal_widget.setPlaceholderText(generated_goal)
        for field, widget, generated in (
            ("name", name_widget, generated_name),
            ("goal", goal_widget, generated_goal),
        ):
            previous = str(getattr(self, f"_pipeline_auto_{field}", "") or "")
            current = widget.text().strip()
            user_edited = bool(getattr(self, f"_pipeline_{field}_user_edited", False))
            if user_edited or (current and current != previous):
                continue
            setattr(self, f"_pipeline_auto_{field}", generated)
            if current != generated:
                widget.setText(generated)

    def _pipeline_symbol_inventory(self) -> list[dict]:
        """Return one live inventory shared by the selector and graph menu."""

        current = getattr(self, "all_discovered_symbols", []) or []
        cached = getattr(self, "_cached_discovered_symbols", []) or []
        prior = getattr(self, "_pipeline_symbol_inventory_cache", None)
        if prior is not None:
            previous_current, previous_cached, merged, current_len, cached_len = prior
            if (
                cached is previous_cached
                and len(cached) == cached_len
                and (
                    (current is previous_current and len(current) == current_len)
                    or (current is merged and len(current) == len(merged))
                )
            ):
                return merged

        merged: list[dict] = []
        seen: set[tuple[str, ...]] = set()
        seen_objects: set[int] = set()
        for collection in (current, cached):
            for symbol in collection:
                if not isinstance(symbol, dict):
                    continue
                object_id = id(symbol)
                if object_id in seen_objects:
                    continue
                seen_objects.add(object_id)
                identity = tuple(
                    str(symbol.get(key) or "").replace("\\", "/").casefold()
                    for key in (
                        "provider_id",
                        "host",
                        "package",
                        "module",
                        "function_path",
                        "file_path",
                        "name",
                    )
                )
                if identity in seen:
                    continue
                seen.add(identity)
                merged.append(symbol)
        self._pipeline_symbol_inventory_cache = (
            current, cached, merged, len(current), len(cached)
        )
        return merged

    def _ensure_pipeline_symbols_available_nonblocking(self) -> bool:
        symbols = self._pipeline_symbol_inventory()
        if symbols:
            self.all_discovered_symbols = symbols
            self._refresh_pipeline_node_view_tool_symbols()
            return True
        self.all_discovered_symbols = []
        self._refresh_pipeline_node_view_tool_symbols()
        try:
            self.start_async_symbol_indexing()
            if not getattr(self, "_pipeline_symbol_poll_active", False):
                self._pipeline_symbol_poll_active = True
                self._report_workflow_builder_event("Function list is preparing in the background.")
                self._poll_pipeline_symbol_cache_for_graph()
        except Exception as exc:
            self._report_workflow_builder_event(f"Could not start function discovery: {exc}")
        return False

    def ensure_pipeline_graph_interaction_ready(self):
        """Make the node graph immediately usable when the user clicks into it.

        This path is intentionally lighter than the New Graph button: it must not
        wait on indexing or run a project-wide symbol scan from a mouse event.
        """
        if getattr(self, "_pipeline_graph_interaction_bootstrap_active", False):
            return
        self._pipeline_graph_interaction_bootstrap_active = True
        try:
            view = getattr(self, "wf_node_view", None)
            if view is None:
                return

            active_key = str(getattr(self, "wf_pipeline_current_key", "") or "")
            if not active_key:
                try:
                    if hasattr(self, "workflows_list"):
                        self.workflows_list.clearSelection()
                except Exception:
                    pass
                try:
                    self.set_pipeline_composer_enabled(True)
                except Exception:
                    pass
                self.wf_pipeline_current_key = "new"
                self._workflow_python_manually_edited = False
                if not isinstance(getattr(self, "wf_builder_steps", None), list):
                    self.wf_builder_steps = []
                try:
                    self._rebuild_pipeline_graph_from_steps()
                except Exception:
                    pass

            self._ensure_pipeline_symbols_available_nonblocking()
        finally:
            self._pipeline_graph_interaction_bootstrap_active = False

    def _poll_pipeline_symbol_cache_for_graph(self, attempts: int = 0):
        symbols = self._pipeline_symbol_inventory()
        if symbols:
            self._pipeline_symbol_poll_active = False
            self.all_discovered_symbols = symbols
            self._refresh_pipeline_node_view_tool_symbols()
            try:
                self._report_workflow_builder_event(f"Function list ready: {len(symbols)} symbols available.")
            except Exception:
                pass
            return
        thread = getattr(self, "_indexing_thread", None)
        if thread is not None and getattr(thread, "is_alive", lambda: False)() and attempts < 240:
            QTimer.singleShot(500, lambda: self._poll_pipeline_symbol_cache_for_graph(attempts + 1))
        else:
            self._pipeline_symbol_poll_active = False
