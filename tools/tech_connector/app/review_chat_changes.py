"""Apply or cancel changes that have been previewed in chat."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from PySide6.QtCore import QTimer


def show_reviewed_diff(window, changes, *, prompt="", project_root="", host_checks=()):
    """Pin the preview to the request that produced it, even if chat moves on."""
    root = project_root or getattr(window, "active_project_root_path", lambda: "")()
    widget = window.editor_diff_widget
    widget.set_changes(changes)
    widget.review_request = {
        "prompt": str(prompt or ""),
        "project_root": str(Path(root).resolve()) if root else "",
        "targets": {Path(item["path"]).resolve() for item in changes},
        "host_checks": deepcopy(list(host_checks or ())),
    }


def handle_review_link(window, href: str) -> bool:
    """An earlier chat message must never approve or cancel a later proposal."""
    from urllib.parse import parse_qs, urlparse

    commands = {
        "action_graph_apply": ("_pending_submission_id", "_apply_pending_action_graph"),
        "action_graph_cancel": ("_pending_submission_id", "_cancel_pending_action_graph"),
        "capability_apply": ("_pending_capability_id", "_apply_pending_capability_preview"),
        "capability_cancel": ("_pending_capability_id", "_cancel_pending_capability_preview"),
        "development_next_part": ("_pending_part_id", "_plan_next_development_part"),
    }
    if not href.startswith("action://"):
        return False
    url = urlparse(href)
    if url.netloc not in commands:
        return False
    key, method = commands[url.netloc]
    pending = getattr(window, key, None)
    if not pending or parse_qs(url.query).get("review") != [pending]:
        window.append("\n[Review] This link expired. Use the latest preview for this request.\n")
        return True
    getattr(window, method)()
    return True


class ReviewChatChanges:
    """Apply or cancel changes that have been previewed in chat."""

    def _apply_pending_action_graph(self, *, approved: bool = True, defer_until_finished: bool = False) -> None:
        """Run the exact reviewed plan off the UI thread; approval covers its repairs."""
        plan = deepcopy(getattr(self, "_pending_action_graph", None) or {})
        if not plan:
            return
        worker = getattr(self, "request_preparation_worker", None)
        if worker is not None and worker.isRunning():
            if defer_until_finished:
                pending = self._pending_action_graph
                resumed = False
                def resume():
                    nonlocal resumed
                    if resumed:
                        return
                    resumed = True
                    try:
                        worker.finished.disconnect(resume)
                    except RuntimeError:
                        pass
                    if getattr(self, "request_preparation_worker", None) is worker:
                        self.request_preparation_worker = None
                    worker.deleteLater()
                    if getattr(self, "_pending_action_graph", None) is pending:
                        self._apply_pending_action_graph(approved=approved)
                worker.finished.connect(resume)
                if not worker.isRunning():
                    QTimer.singleShot(0,resume)
                return
            self.append("\n[Development] Another request is still running. Stop it before starting this plan.\n")
            return
        if worker is not None:
            worker.deleteLater()
        from dataclasses import replace
        from tech_connector.engine import snapshot_from_window, RequestPreparationWorker
        from tech_connector.services.action_execution_engine import CancellationToken

        base = snapshot_from_window(self, str(getattr(self, "_pending_graph_prompt", "") or plan.get("goal") or "Build reviewed plan"))
        reference = plan.get("development_part") or {}
        if reference.get("project_root"):
            root = Path(reference["project_root"]).resolve()
            selection_root = str((base.extras.get("application_selection") or {}).get("project_root") or "")
            native = any((row.get("args") or {}).get("host") == "tech_connector" for row in plan.get("actions") or [])
            allowed = [Path(value).resolve() for value in base.project_roots]
            if selection_root:
                allowed.append(Path(selection_root).resolve())
            if (native and selection_root and Path(selection_root).resolve() != root) or not any(root == value or value in root.parents for value in allowed):
                self.append("\n[Development] The active workspace changed. Return to the planned project before applying this part.\n")
                return
            if not getattr(self, "_pending_graph_signature", None):
                base = replace(base,project_roots=(str(root), *[value for value in base.project_roots if Path(value).resolve() != root]))
        extras = dict(base.extras or {})
        from tech_connector.services.execution_journal import fingerprint
        reviewed = getattr(self, "_pending_review_fingerprint", None)
        if reviewed and reviewed != fingerprint(plan):
            self.append("\n[Development] The proposed actions changed. Review the updated plan before applying.\n")
            return
        signature = getattr(self, "_pending_graph_signature", None)
        if signature:
            extras["review_signature"] = signature
        extras.update(reviewed_action_graph=plan, action_graph_approval_granted=approved,
                      submission_id=getattr(self, "_pending_submission_id", None),
                      action_cancellation_token=CancellationToken())
        self._pending_submission_id = None
        self._pending_action_graph = None
        self.set_live_process("Building and checking results")
        worker = RequestPreparationWorker(replace(base, extras=extras), self)
        self.request_preparation_worker = worker
        worker.progress.connect(self.set_live_process)
        worker.activity.connect(self.handle_engine_activity)
        worker.finished_result.connect(self.on_intelligence_engine_result)
        worker.finished.connect(lambda: self._release_action_graph_worker(worker))
        self._start_prompt_progress_observer("main", label="development build and verification")
        worker.start()

    def _release_action_graph_worker(self, worker) -> None:
        if getattr(self, "request_preparation_worker", None) is worker:
            self.request_preparation_worker = None
        worker.deleteLater()

    def _plan_next_development_part(self) -> None:
        project_id = getattr(self, "_pending_development_project_id", None)
        if not project_id:
            return
        worker = getattr(self, "request_preparation_worker", None)
        if worker is not None and worker.isRunning():
            self.append("\n[Development] The current request is still running.\n")
            return
        if worker is not None:
            worker.deleteLater()
        from dataclasses import replace
        from tech_connector.engine import snapshot_from_window, RequestPreparationWorker
        base = snapshot_from_window(self, "Continue the saved development plan")
        root = getattr(self,"_pending_development_project_root",None)
        if root:
            planned = Path(root).resolve()
            selected = (base.extras.get("application_selection") or {}).get("project_root")
            roots = [Path(p).resolve() for p in base.project_roots]
            if selected:
                roots.append(Path(selected).resolve())
            if not any(value == planned or value in planned.parents for value in roots):
                self.append("\n[Development] Return to the project that owns this plan before continuing.\n")
                return
            base = replace(base, project_roots=(root, *[value for value in base.project_roots if value != root]))
        self._pending_part_id = None
        extras = {**dict(base.extras or {}), "development_next_project_id":project_id}
        worker = RequestPreparationWorker(replace(base,extras=extras),self)
        self.request_preparation_worker = worker
        worker.progress.connect(self.set_live_process)
        worker.activity.connect(self.handle_engine_activity)
        worker.finished_result.connect(self.on_intelligence_engine_result)
        worker.finished.connect(lambda: self._release_action_graph_worker(worker))
        self._start_prompt_progress_observer("main", label="planning the next development part")
        worker.start()

    def _cancel_pending_action_graph(self) -> None:
        self._pending_submission_id = None
        self._pending_action_graph = None
        self.set_live_process("Development plan cancelled")
        self.append("\n[Development] Plan cancelled. Nothing was changed.\n")

    def _apply_pending_capability_preview(self) -> None:
        worker = getattr(self, "request_preparation_worker", None)
        if worker is not None and worker.isRunning():
            self.append("\n[Capability] Wait for the current request before applying this plan.\n")
            return
        pending = deepcopy(getattr(self, "_pending_capability_preview", None) or {})
        program = dict(pending.get("capability_program") or {})
        if not program:
            self.append("\n[Capability] There is no reviewed plan waiting to be applied.\n")
            return
        try:
            from dataclasses import replace
            from tech_connector.engine import snapshot_from_window, RequestPreparationWorker

            base_context = snapshot_from_window(self, pending["prompt"])
            extras = dict(base_context.extras or {})
            extras.update({
                "review_signature": pending.get("review_signature"),
                "capability_program": program,
                "capability_approval_granted": True,
                "capability_preview_only": False,
            })
            context = replace(base_context, extras=extras)
            self._pending_capability_id = None
            self._pending_capability_preview = None
            self.set_live_process("Applying reviewed capability plan")
            self.request_preparation_worker = RequestPreparationWorker(context, self)
            self.request_preparation_worker.progress.connect(self.set_live_process)
            if hasattr(self.request_preparation_worker, "activity"):
                self.request_preparation_worker.activity.connect(self.handle_engine_activity)
            self.request_preparation_worker.finished_result.connect(self.on_intelligence_engine_result)
            self.request_preparation_worker.finished.connect(
                lambda worker=self.request_preparation_worker: self._release_action_graph_worker(worker))
            self.request_preparation_worker.start()
        except Exception as exc:
            self._append_runtime_error("Could not apply the reviewed capability plan", exc)

    def _cancel_pending_capability_preview(self) -> None:
        self._pending_capability_id = None
        self._pending_capability_preview = None
        self.set_live_process("Capability plan cancelled")
        self.append("\n[Capability] Reviewed plan cancelled. Nothing was changed.\n")
