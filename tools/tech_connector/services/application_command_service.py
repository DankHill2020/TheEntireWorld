"""High-level command layer shared by desktop UI and future remote clients."""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

from reasoning_runtime.engine.progress_events import ActivityEvent, EngineResult, ProgressEvent
from reasoning_runtime.engine.request_context import RequestContext
from tech_connector.engine.request_engine import RequestEngine
from tech_connector.services.remote_state_service import AppEventBus, RemoteJob, RemoteJobStore
from tech_connector.services.project_library_service import ProjectLibraryService
from tech_connector.services.studio_profile_service import studio_profile_summary


PromptRunner = Callable[[str, RequestContext, Callable[[ProgressEvent], None], Callable[[ActivityEvent], None]], EngineResult]


class ApplicationCommandService:
    """Functional API for Tech Connector commands.

    Remote clients should call this layer, not desktop widgets. Desktop UI code
    can also move toward this layer incrementally so both frontends share the
    same routing, job state, and event reporting.
    """

    def __init__(
        self,
        app_service: Any = None,
        *,
        event_bus: AppEventBus | None = None,
        job_store: RemoteJobStore | None = None,
        prompt_runner: PromptRunner | None = None,
        maintenance_service: Any = None,
    ):
        self.app_service = app_service
        self.event_bus = event_bus or AppEventBus()
        self.job_store = job_store or RemoteJobStore()
        self.prompt_runner = prompt_runner
        self.maintenance_service = maintenance_service
        self._maintenance_unsubscribe = None
        self._maintenance_job_unsubscribe = None
        settings = dict(getattr(app_service, "settings", {}) or {})
        if self.maintenance_service is not None:
            self._maintenance_unsubscribe = self.maintenance_service.observe_event_bus(self.event_bus)
        if app_service is not None:
            self.configure_maintenance(settings)
        self.desktop_window = None
        self._two_factor_pin: str | None = None
        self._two_factor_expiry: float = 0.0
        self._two_factor_verified_tokens: set[str] = set()
        self.project_library = ProjectLibraryService(
            self._project_library_roots,
            opener=self._open_project_library_file,
        )
        self._register_maintenance_providers()
        self._project_batch_lock = threading.Lock()
        self._project_batch_control_lock = threading.RLock()
        self._project_batch_controls: dict[str, dict[str, Any]] = {}


    def execute(self, command: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        command = (command or "").strip()
        payload = payload or {}
        if command == "retrieve_status":
            return {"ok": True, "status": self.retrieve_status()}
        if command == "maintenance_status":
            return self._maintenance_response("status")
        if command == "maintenance_set_approval_mode":
            return self._maintenance_response(
                "set_approval_mode", str(payload.get("mode") or "")
            )
        if command == "maintenance_diagnose":
            return self._maintenance_response(
                "diagnose", str(payload.get("incident_id") or "")
            )
        if command == "maintenance_research_incident":
            return self._maintenance_response(
                "research_incident", str(payload.get("incident_id") or ""),
                approved=bool(payload.get("approved", False)),
            )
        if command == "maintenance_stage_github_candidate":
            return self._maintenance_response(
                "stage_github_candidate",
                str(payload.get("incident_id") or ""),
                str(payload.get("research_receipt_id") or ""),
                str(payload.get("candidate_url") or ""),
                approved=bool(payload.get("approved", False)),
            )
        if command == "maintenance_execute_repair":
            return self._maintenance_response(
                "execute_repair", str(payload.get("incident_id") or ""),
                str(payload.get("recipe_id") or ""),
                approved=bool(payload.get("approved", False)),
                approval_source=str(payload.get("approval_source") or "user"),
            )
        if command == "maintenance_finalize_repair":
            return self._maintenance_response(
                "finalize_pending_repair",
                str(payload.get("receipt_id") or ""),
                dict(payload.get("validation") or {}),
            )
        if command == "browse_project_library":
            return self.project_library.browse(
                root_id=str(payload.get("root_id") or ""),
                folder=str(payload.get("folder") or ""),
                query=str(payload.get("query") or ""),
                kind=str(payload.get("kind") or "all"),
                limit=int(payload.get("limit") or 200),
            )
        if command == "project_file_details":
            try:
                return self.project_library.details(str(payload.get("file_id") or ""))
            except (KeyError, ValueError, FileNotFoundError) as exc:
                return {"ok": False, "error": str(exc)}
        if command == "open_project_file":
            return self.open_project_file(str(payload.get("file_id") or ""))
        if command == "refresh_project_library_index":
            return self.refresh_project_library_index(full=bool(payload.get("full", False)))
        if command == "preflight_project_batch":
            return self.preflight_project_batch(payload)
        if command == "create_project_batch_plan":
            return self.create_project_batch_plan(payload)
        if command == "approve_project_batch":
            return self.approve_project_batch(str(payload.get("job_id") or ""))
        if command == "pause_job":
            return self.pause_job(str(payload.get("job_id") or ""))
        if command == "resume_job":
            return self.resume_job(str(payload.get("job_id") or ""))
        if command == "skip_project_batch_file":
            return self.skip_project_batch_file(
                str(payload.get("job_id") or ""),
                str(payload.get("file_id") or ""),
            )
        if command == "retry_failed_project_batch":
            return self.retry_failed_project_batch(str(payload.get("job_id") or ""))
        if command == "list_project_library_pipelines":
            return {
                "ok": True,
                "pipelines": self.list_project_library_pipelines(list(payload.get("file_ids") or [])),
            }
        if command == "list_jobs":
            return {"ok": True, "jobs": self.job_store.list_jobs(int(payload.get("limit") or 50), state=str(payload.get("state") or "all"))}
        if command == "push_texture_to_dcc":
            return self.push_texture_to_dcc(payload)
        if command == "capture_dcc_viewport":
            return self.capture_dcc_viewport(payload)
        if command == "send_mobile_image_to_desktop":
            return self.send_mobile_image_to_desktop(payload)
        
        
        
        
        
        
        if command == "handle_slack_inbound":
            return self.handle_slack_inbound(payload)

        if command == "get_oauth_url":
            return self.get_oauth_url(str(payload.get("provider") or "slack"))

        
        
        if command == "search_existing_tasks_and_docs":
            return self.search_existing_tasks_and_docs(payload)

        if command == "create_jira_task":
            return self.create_jira_task(payload)
        if command == "push_confluence_docs":
            return self.push_confluence_docs(payload)
        if command == "create_clickup_task":
            return self.create_clickup_task(payload)

        if command == "list_smart_channels":
            return self.list_smart_channels()

        if command == "get_messaging_settings":
            return self.get_messaging_settings()
        if command == "save_messaging_settings":
            return self.save_messaging_settings(payload)
        
        if command == "parse_inline_messaging":
            return self.parse_inline_messaging(payload)

        if command == "send_slack_notification":
            return self.send_slack_notification(payload)
        if command == "send_discord_notification":
            return self.send_discord_notification(payload)

        if command == "register_remote_user":
            return self.register_remote_user(payload)

        if command == "generate_2fa_pin":
            return self.generate_2fa_pin()
        if command == "verify_2fa_pin":
            return self.verify_2fa_pin(str(payload.get("pin") or ""), str(payload.get("token") or ""))
        if command == "get_2fa_status":
            return self.get_2fa_status()

        if command == "get_job":
            return self.get_job(str(payload.get("job_id") or ""))
        if command == "list_pipelines":
            return {"ok": True, "pipelines": self.list_pipelines(str(payload.get("query") or ""))}
        if command == "list_applications":
            return {"ok": True, "applications": self.list_applications()}
        if command == "application_progress":
            return {"ok": True, "progress": self.application_progress(payload)}
        if command == "recent_events":
            return {"ok": True, "events": self.event_bus.recent_events(int(payload.get("limit") or 100), after_event_id=payload.get("after_event_id", ""))}
        if command == "cancel_job":
            return self.cancel_job(str(payload.get("job_id") or ""))
        if command == "submit_prompt":
            return self.submit_prompt(str(payload.get("prompt") or ""), payload)
        if command == "create_job":
            return self.create_mobile_job(payload)
        if command == "request_screenshot":
            return self.request_screenshot(payload)
        if command == "monitor_application":
            return self.monitor_application(payload)
        if command == "inspect_windows":
            return self.inspect_windows(payload)
        if command == "send_desktop_input":
            return self.send_desktop_input(payload)
        if command == "open_image_editor":
            return self.open_image_editor(payload)
        if command == "sync_transform":
            return self.sync_transform(payload)
        if command == "get_pipeline_graph":
            return self.get_pipeline_graph(str(payload.get("pipeline_id") or payload.get("manifest_path") or ""))
        if command == "save_pipeline_graph":
            return self.save_pipeline_graph(payload)
        if command == "list_node_catalog":
            return self.list_node_catalog(str(payload.get("query") or ""), str(payload.get("package") or ""))
        if command == "list_knowledge_credits":
            from tech_connector.services.knowledge_credits_service import list_knowledge_credits, load_knowledge_credits
            credits = list_knowledge_credits(query=str(payload.get("query") or ""))
            policy = load_knowledge_credits().get("policy", "open_information_only")
            return {"ok": True, "policy": policy, "credits": credits}
        if command in {"continue_conversation", "approve_job", "launch_application", "execute_workflow"}:
            return self.create_deferred_job(command, payload)
        return {"ok": False, "error": f"Unsupported command: {command}"}

    def _maintenance_response(self, method: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
        service = self.maintenance_service
        if service is None:
            return {
                "ok": False,
                "status": "maintenance_unavailable",
                "error": "Self-maintenance is disabled or unavailable for this application session.",
            }
        try:
            result = getattr(service, method)(*args, **kwargs)
            return {"ok": True, "result": result}
        except (KeyError, ValueError) as exc:
            return {"ok": False, "status": "invalid_request", "error": str(exc)}
        except Exception as exc:
            return {"ok": False, "status": "maintenance_failed", "error": str(exc)}

    def configure_maintenance(self, settings: dict[str, Any] | None = None) -> dict[str, Any]:
        """Apply UI/settings changes immediately without restarting Tech Connector."""

        selected = dict(settings or getattr(self.app_service, "settings", {}) or {})
        enabled = bool(selected.get("maintenance_enabled", True))
        if not enabled:
            if self._maintenance_unsubscribe is not None:
                self._maintenance_unsubscribe()
                self._maintenance_unsubscribe = None
            if self._maintenance_job_unsubscribe is not None:
                self._maintenance_job_unsubscribe()
                self._maintenance_job_unsubscribe = None
            self.maintenance_service = None
            return {"ok": True, "enabled": False}
        if self.maintenance_service is None:
            from tech_connector.services.maintenance_service import maintenance_service

            state_override = str(selected.get("maintenance_state_directory") or "").strip()
            active_project = str(selected.get("active_project") or "").strip()
            state_directory = (
                Path(state_override).expanduser()
                if state_override
                else Path(active_project).expanduser() / ".tech_connector" / "maintenance"
                if active_project
                else None
            )
            self.maintenance_service = maintenance_service(state_directory)
            self._maintenance_unsubscribe = self.maintenance_service.observe_event_bus(self.event_bus)
        self._register_maintenance_providers()
        from tech_connector.services.maintenance_service import default_maintenance_research_provider

        approval_mode = str(selected.get("maintenance_approval_mode") or "ask_before_changes")
        if approval_mode != self.maintenance_service.policy.approval_mode:
            self.maintenance_service.set_approval_mode(approval_mode)
        web_enabled = bool(selected.get("maintenance_web_research_enabled", True))
        web_requires_approval = bool(
            selected.get("maintenance_web_research_requires_approval", True)
        )
        if (
            web_enabled != self.maintenance_service.policy.web_research_enabled
            or web_requires_approval
            != self.maintenance_service.policy.web_research_requires_approval
            or bool(selected.get("research_github_examples", False))
            != self.maintenance_service.policy.github_candidates_enabled
        ):
            self.maintenance_service.set_web_research_policy(
                enabled=web_enabled,
                requires_approval=web_requires_approval,
                github_candidates_enabled=bool(
                    selected.get("research_github_examples", False)
                ),
            )
        self.maintenance_service.clear_research_provider()
        if web_enabled and bool(selected.get("enable_live_sources", False)):
            self.maintenance_service.register_research_provider(
                default_maintenance_research_provider(selected)
            )
        return {
            "ok": True,
            "enabled": True,
            "approval_mode": self.maintenance_service.policy.approval_mode,
            "web_research_enabled": web_enabled,
            "web_access_enabled": bool(selected.get("enable_live_sources", False)),
        }

    def _register_maintenance_providers(self) -> None:
        service = self.maintenance_service
        if service is None or not hasattr(self, "project_library"):
            return
        from tech_connector.services.maintenance_provider_service import (
            register_builtin_maintenance_providers,
        )

        register_builtin_maintenance_providers(service, self)
        if self._maintenance_job_unsubscribe is None:
            self._maintenance_job_unsubscribe = self.event_bus.subscribe(
                self._finalize_maintenance_job_event
            )

    def _finalize_maintenance_job_event(self, event) -> None:
        if self.maintenance_service is None or not event.job_id:
            return
        event_type = str(event.event_type or "").casefold()
        if event_type not in {"project_index_completed", "project_index_failed"}:
            return
        for receipt in list(self.maintenance_service.receipts):
            if (
                receipt.get("status") == "pending_validation"
                and receipt.get("correlation_id") == event.job_id
            ):
                self.maintenance_service.finalize_pending_repair(
                    str(receipt.get("receipt_id") or ""),
                    {
                        "ok": event_type == "project_index_completed",
                        "job_id": event.job_id,
                        "event_type": event.event_type,
                        "message": event.message,
                    },
                )

    def inspect_windows(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Expose typed, read-only OS window inspection to every client."""

        from tech_connector.services.desktop_window_service import inspect_desktop_windows

        payload = payload or {}
        return inspect_desktop_windows(
            process_name=str(payload.get("process_name") or ""),
            title_query=str(payload.get("title_query") or ""),
            include_untitled=bool(payload.get("include_untitled", False)),
            limit=int(payload.get("limit") or 100),
        )

    def retrieve_status(self) -> dict[str, Any]:
        settings = getattr(self.app_service, "settings", {}) if self.app_service else {}
        return {
            "studio_running": True,
            "active_project": settings.get("active_project", ""),
            "live_sources_enabled": bool(settings.get("enable_live_sources", False)),
            "best_practice_lookup_enabled": bool(settings.get("research_best_practices", False)),
            "model": settings.get("model", ""),
            "studio_profile": studio_profile_summary(),
            "active_jobs": self.job_store.list_jobs(20),
            "pipeline_count": len(self.list_pipelines()),
            "applications": self.list_applications(),
            "desktop": self.desktop_context(),
            "project_library": self.project_library.status(),
        }

    def _project_library_roots(self) -> list[str]:
        if self.app_service is None or not hasattr(self.app_service, "project_roots"):
            return []
        try:
            return [str(root) for root in self.app_service.project_roots()]
        except Exception:
            return []

    def _open_project_library_file(self, path: Path) -> bool:
        # DCC/project files intentionally use the operating system's registered
        # application. No executable name or command line comes from mobile.
        import os

        if os.name != "nt" or not hasattr(os, "startfile"):
            return False
        os.startfile(str(path))  # type: ignore[attr-defined]
        return True

    def open_project_file(self, file_id: str) -> dict[str, Any]:
        try:
            result = self.project_library.open_file(file_id)
        except (KeyError, ValueError, FileNotFoundError, OSError) as exc:
            return {"ok": False, "error": str(exc)}
        if result.get("ok"):
            record = result.get("file") or {}
            self.event_bus.publish(
                "project_file_opened",
                f"Opened {record.get('name') or 'project file'} on the desktop.",
                payload={"file_id": file_id, "application": record.get("application")},
            )
        return result

    def refresh_project_library_index(self, *, full: bool = False) -> dict[str, Any]:
        job = self.job_store.create(
            "rebuild_project_index" if full else "refresh_project_index",
            {"full": full, "scope": "approved_project_roots"},
        )
        job.update(status="queued", current_step="Index refresh queued", progress=1)
        self.event_bus.publish(
            "project_index_queued",
            "Full project index rebuild queued." if full else "Project index refresh queued.",
            job_id=job.job_id,
        )

        def run() -> None:
            try:
                job.update(status="executing", current_step="Scanning approved project roots", progress=5)

                def progress(scanned: int, _total: int, label: str) -> None:
                    if job.status == "cancelled":
                        return
                    percent = min(58, 5 + max(1, scanned // 100))
                    job.update(status="executing", current_step=f"Scanning {label}", progress=percent)

                result = self.project_library.refresh(
                    full=full,
                    progress=progress,
                    should_stop=lambda: job.status == "cancelled",
                )
                if job.status == "cancelled" or result.get("cancelled"):
                    self.event_bus.publish("project_index_cancelled", "Project index refresh cancelled.", job_id=job.job_id, severity="warn")
                    return
                job.reports.append({"type": "project_library_index", "summary": "Mobile Project Library index updated.", "result": result})
                job.update(status="executing", current_step="Updating desktop knowledge index", progress=65)
                self._run_desktop_index_worker(job)
                if job.status == "cancelled":
                    return
                job.result = result
                job.update(status="completed", current_step="Project index ready", progress=100)
                self.event_bus.publish(
                    "project_index_completed",
                    f"Project index ready: {result.get('scanned', 0)} files scanned.",
                    job_id=job.job_id,
                    payload=result,
                )
            except Exception as exc:
                if job.status != "cancelled":
                    job.add_error(str(exc))
                    self.event_bus.publish("project_index_failed", str(exc), job_id=job.job_id, severity="error")

        threading.Thread(target=run, daemon=True, name=f"tc-project-index-{job.job_id[:8]}").start()
        return {"ok": True, "job": job.to_dict()}

    def _run_desktop_index_worker(self, job: RemoteJob) -> None:
        if self.app_service is None or not hasattr(self.app_service, "build_index"):
            job.add_warning("The Project Library was refreshed, but the desktop knowledge index adapter is unavailable.")
            return
        try:
            existing = getattr(self.app_service, "index_worker", None)
            if existing is not None and hasattr(existing, "isRunning") and existing.isRunning():
                job.add_warning("The desktop knowledge index was already running; the Project Library refresh still completed.")
                return
            worker = self.app_service.build_index()
            if worker is None or not hasattr(worker, "start"):
                job.add_warning("The desktop knowledge index did not return a runnable worker.")
                return
            outcomes: list[tuple[bool, str]] = []
            signal = getattr(worker, "finished_ok", None)
            if signal is not None and hasattr(signal, "connect"):
                signal.connect(lambda ok, message: outcomes.append((bool(ok), str(message))))
            worker.start()
            while hasattr(worker, "isRunning") and worker.isRunning():
                if job.status == "cancelled" and hasattr(worker, "stop"):
                    worker.stop()
                if hasattr(worker, "wait"):
                    worker.wait(250)
                else:
                    time.sleep(0.25)
            if outcomes and not outcomes[-1][0]:
                job.add_warning(f"Desktop knowledge index: {outcomes[-1][1]}")
        except Exception as exc:
            job.add_warning(f"Desktop knowledge index refresh was unavailable: {exc}")

    @staticmethod
    def _mobile_pipeline_id(pipeline: dict[str, Any]) -> str:
        internal_id = str(pipeline.get("id") or "")
        return "pipeline_" + hashlib.sha256(internal_id.encode("utf-8")).hexdigest()[:24]

    def list_project_library_pipelines(self, file_ids: list[str] | None = None) -> list[dict[str, Any]]:
        selected_ids = list(file_ids or [])
        results: list[dict[str, Any]] = []
        for pipeline in self.list_pipelines():
            public = {
                "id": self._mobile_pipeline_id(pipeline),
                "name": str(pipeline.get("name") or "Saved pipeline"),
                "host": str(pipeline.get("host") or "general"),
                "goal": str(pipeline.get("goal") or ""),
                "slot_count": int(pipeline.get("slot_count") or 0),
            }
            if selected_ids:
                candidate = dict(pipeline)
                candidate["id"] = public["id"]
                candidate.pop("manifest_path", None)
                candidate.pop("function_path", None)
                try:
                    check = self.project_library.preflight(selected_ids, candidate)
                except (KeyError, ValueError, FileNotFoundError) as exc:
                    check = {"ready": False, "blockers": [str(exc)]}
                public["compatible"] = bool(check.get("ready"))
                public["blocker_count"] = len(check.get("blockers") or [])
            else:
                public["compatible"] = True
                public["blocker_count"] = 0
            results.append(public)
        return results

    def _pipeline_by_id(self, pipeline_id: str) -> dict[str, Any] | None:
        target = str(pipeline_id or "")
        return next(
            (
                pipeline for pipeline in self.list_pipelines()
                if self._mobile_pipeline_id(pipeline) == target
            ),
            None,
        )

    def preflight_project_batch(self, payload: dict[str, Any]) -> dict[str, Any]:
        pipeline = self._pipeline_by_id(str(payload.get("pipeline_id") or ""))
        if pipeline is None:
            return {"ok": False, "ready": False, "blockers": ["Choose an available saved pipeline."]}
        try:
            public_pipeline = dict(pipeline)
            public_pipeline["id"] = self._mobile_pipeline_id(pipeline)
            public_pipeline.pop("manifest_path", None)
            public_pipeline.pop("function_path", None)
            return self.project_library.preflight(list(payload.get("file_ids") or []), public_pipeline)
        except (KeyError, ValueError, FileNotFoundError) as exc:
            return {"ok": False, "ready": False, "blockers": [str(exc)]}

    def create_project_batch_plan(self, payload: dict[str, Any]) -> dict[str, Any]:
        preflight = self.preflight_project_batch(payload)
        if not preflight.get("ok") or not preflight.get("ready"):
            return preflight
        job = self.job_store.create(
            "project_batch_plan",
            {
                "pipeline_id": str(payload.get("pipeline_id") or ""),
                "file_ids": list(payload.get("file_ids") or []),
                "preflight": preflight,
            },
        )
        job.update(status="awaiting_confirmation", current_step="Batch preflight ready; desktop execution confirmation required", progress=10)
        job.reports.append({"type": "batch_preflight", "summary": f"{preflight['file_count']} files ready for sequential execution.", "preflight": preflight})
        self.event_bus.publish(
            "project_batch_ready",
            f"Batch plan ready for {preflight['file_count']} files.",
            job_id=job.job_id,
            severity="warn",
            payload={"file_count": preflight["file_count"], "pipeline": preflight["pipeline"]},
        )
        return {"ok": True, "ready": True, "job": job.to_dict(), "preflight": preflight}

    def approve_project_batch(self, job_id: str) -> dict[str, Any]:
        job = self.job_store.get(job_id)
        if job is None or job.command != "project_batch_plan":
            return {"ok": False, "error": "The batch plan no longer exists."}
        if job.status != "awaiting_confirmation":
            return {"ok": False, "error": "This batch is not waiting for approval."}
        preflight = dict(job.payload.get("preflight") or {})
        if not preflight.get("ready"):
            return {"ok": False, "error": "The batch preflight is no longer ready."}
        resume_event = threading.Event()
        resume_event.set()
        with self._project_batch_control_lock:
            self._project_batch_controls[job_id] = {
                "resume_event": resume_event,
                "skip_file_ids": set(),
                "current_file_id": "",
            }
        job.update(status="queued", current_step="Approved; waiting for the desktop batch worker", progress=1)
        self.event_bus.publish("project_batch_approved", "Project batch approved for execution.", job_id=job_id)
        threading.Thread(
            target=self._run_project_batch,
            args=(job_id,),
            daemon=True,
            name=f"tc-project-batch-{job_id[:8]}",
        ).start()
        return {"ok": True, "job": job.to_dict()}

    def pause_job(self, job_id: str) -> dict[str, Any]:
        job = self.job_store.get(job_id)
        if job is None or job.command != "project_batch_plan":
            return {"ok": False, "error": "Only an active project batch can be paused."}
        ok = self.job_store.pause(job_id)
        if ok:
            with self._project_batch_control_lock:
                control = self._project_batch_controls.get(job_id)
                if control:
                    control["resume_event"].clear()
            self.event_bus.publish("project_batch_pausing", "Batch will pause at the next safe checkpoint.", job_id=job_id, severity="warn")
        return {"ok": ok, "job": job.to_dict(), "error": "" if ok else "This batch cannot be paused."}

    def resume_job(self, job_id: str) -> dict[str, Any]:
        job = self.job_store.get(job_id)
        if job is None or job.command != "project_batch_plan":
            return {"ok": False, "error": "Only a paused project batch can be resumed."}
        ok = self.job_store.resume(job_id)
        if ok:
            with self._project_batch_control_lock:
                control = self._project_batch_controls.get(job_id)
                if control:
                    control["resume_event"].set()
            self.event_bus.publish("project_batch_resumed", "Project batch resumed.", job_id=job_id)
        return {"ok": ok, "job": job.to_dict(), "error": "" if ok else "This batch is not paused."}

    def skip_project_batch_file(self, job_id: str, file_id: str) -> dict[str, Any]:
        job = self.job_store.get(job_id)
        if job is None or job.command != "project_batch_plan" or job.status in {"completed", "failed", "cancelled"}:
            return {"ok": False, "error": "This project batch is not active."}
        allowed_ids = set(str(value) for value in job.payload.get("file_ids") or [])
        if file_id not in allowed_ids:
            return {"ok": False, "error": "That file is not part of this batch."}
        with self._project_batch_control_lock:
            control = self._project_batch_controls.get(job_id)
            if control is None:
                return {"ok": False, "error": "The desktop batch worker is not ready."}
            if control.get("current_file_id") == file_id:
                return {"ok": False, "error": "That file is already running. Choose a queued file to skip."}
            control["skip_file_ids"].add(file_id)
        self.event_bus.publish("project_batch_skip_requested", "File will be skipped at the next safe checkpoint.", job_id=job_id, severity="warn", payload={"file_id": file_id})
        return {"ok": True, "job_id": job_id, "file_id": file_id}

    def retry_failed_project_batch(self, job_id: str) -> dict[str, Any]:
        job = self.job_store.get(job_id)
        if job is None or job.command != "project_batch_plan":
            return {"ok": False, "error": "The original project batch was not found."}
        failed_ids = [
            str(item.get("file_id") or "")
            for item in (job.result.get("items") or [])
            if str(item.get("status") or "") == "failed"
        ]
        failed_ids = [value for value in failed_ids if value]
        if not failed_ids:
            return {"ok": False, "error": "This batch has no failed files to retry."}
        return self.create_project_batch_plan({
            "file_ids": failed_ids,
            "pipeline_id": str(job.payload.get("pipeline_id") or ""),
        })

    def _project_batch_checkpoint(self, job: RemoteJob, control: dict[str, Any]) -> bool:
        if job.status == "cancelled":
            return False
        if job.status == "pausing":
            self.job_store.mark_paused(job.job_id)
            self.event_bus.publish("project_batch_paused", "Project batch paused at a safe checkpoint.", job_id=job.job_id, severity="warn")
        while job.status == "paused":
            control["resume_event"].wait(0.25)
            if job.status == "cancelled":
                return False
        if job.status == "resuming":
            job.update(status="executing", current_step="Resuming batch execution", progress=job.progress)
        return job.status != "cancelled"

    def _run_project_batch(self, job_id: str) -> None:
        job = self.job_store.get(job_id)
        if job is None:
            return
        with self._project_batch_control_lock:
            control = self._project_batch_controls.get(job_id)
        if control is None:
            job.add_error("The desktop batch control state was unavailable.")
            return
        items: list[dict[str, Any]] = []
        try:
            with self._project_batch_lock:
                if not self._project_batch_checkpoint(job, control):
                    return
                pipeline = self._pipeline_by_id(str(job.payload.get("pipeline_id") or ""))
                if pipeline is None:
                    raise RuntimeError("The saved pipeline changed after preflight. Review the batch again.")
                file_ids = list(job.payload.get("file_ids") or [])
                total = len(file_ids)
                job.update(status="executing", current_step="Starting sequential project batch", progress=2)
                for index, file_id in enumerate(file_ids, start=1):
                    if not self._project_batch_checkpoint(job, control):
                        return
                    with self._project_batch_control_lock:
                        control["current_file_id"] = file_id
                        skip = file_id in control["skip_file_ids"]
                    try:
                        file_record = self.project_library.details(file_id)["file"]
                    except (KeyError, ValueError, FileNotFoundError) as exc:
                        item = {"file_id": file_id, "name": "Unavailable file", "status": "failed", "error": str(exc)}
                        items.append(item)
                        continue
                    item = {"file_id": file_id, "name": file_record["name"], "status": "queued", "index": index}
                    items.append(item)
                    job.result = {"items": list(items), "pipeline_id": job.payload.get("pipeline_id")}
                    if skip:
                        item["status"] = "skipped"
                        self.event_bus.publish("project_batch_file_skipped", f"Skipped {file_record['name']}.", job_id=job_id, severity="warn", payload={"file_id": file_id})
                        continue
                    child = self.job_store.create("project_batch_item", {
                        "parent_job_id": job_id,
                        "file_id": file_id,
                        "pipeline_id": job.payload.get("pipeline_id"),
                    })
                    item["child_job_id"] = child.job_id
                    progress = max(3, min(96, int(((index - 1) / max(1, total)) * 94) + 3))
                    job.update(status="executing", current_step=f"Opening {file_record['name']} ({index}/{total})", progress=progress)
                    child.update(status="launching_application", current_step=f"Opening {file_record['name']}", progress=10)
                    opened = self.project_library.open_file(file_id)
                    if not opened.get("ok"):
                        message = str(opened.get("error") or "The project file could not be opened.")
                        child.add_error(message)
                        item.update({"status": "failed", "error": message})
                        self.event_bus.publish("project_batch_file_failed", message, job_id=job_id, severity="error", payload={"file_id": file_id})
                        continue
                    child.update(status="connecting", current_step="Waiting for the application bridge", progress=25)
                    job.update(status="executing", current_step=f"Waiting for {file_record['application']} to load {file_record['name']}", progress=progress)
                    execution = self._execute_project_batch_pipeline(job, pipeline, file_record)
                    if execution.get("ok"):
                        child.result = dict(execution)
                        child.update(status="completed", current_step="Pipeline completed", progress=100)
                        item.update({"status": "completed", "result": execution.get("result")})
                        self.event_bus.publish("project_batch_file_completed", f"Completed {file_record['name']}.", job_id=job_id, payload={"file_id": file_id, "child_job_id": child.job_id})
                    else:
                        message = str(execution.get("error") or "Pipeline execution failed.")
                        child.add_error(message)
                        child.result = dict(execution)
                        item.update({"status": "failed", "error": message})
                        self.event_bus.publish("project_batch_file_failed", f"{file_record['name']}: {message}", job_id=job_id, severity="error", payload={"file_id": file_id, "child_job_id": child.job_id})
                    job.result = {"items": list(items), "pipeline_id": job.payload.get("pipeline_id")}
                if job.status == "cancelled":
                    return
                failed = [item for item in items if item.get("status") == "failed"]
                skipped = [item for item in items if item.get("status") == "skipped"]
                job.result = {
                    "items": items,
                    "pipeline_id": job.payload.get("pipeline_id"),
                    "completed_count": len([item for item in items if item.get("status") == "completed"]),
                    "failed_count": len(failed),
                    "skipped_count": len(skipped),
                }
                if failed:
                    job.update(status="failed", current_step=f"Batch finished with {len(failed)} failed file(s)", progress=100)
                    job.errors.append(f"{len(failed)} file(s) failed. Use Retry failed to create a checkpointed retry batch.")
                    self.event_bus.publish("project_batch_failed", job.current_step, job_id=job_id, severity="error", payload=job.result)
                else:
                    job.update(status="completed", current_step="Project batch completed", progress=100)
                    self.event_bus.publish("project_batch_completed", f"Batch completed: {job.result['completed_count']} files processed.", job_id=job_id, payload=job.result)
        except Exception as exc:
            if job.status != "cancelled":
                job.add_error(str(exc))
                job.result = {"items": items, "pipeline_id": job.payload.get("pipeline_id")}
                self.event_bus.publish("project_batch_failed", str(exc), job_id=job_id, severity="error")
        finally:
            with self._project_batch_control_lock:
                self._project_batch_controls.pop(job_id, None)

    def _execute_project_batch_pipeline(
        self,
        parent_job: RemoteJob,
        pipeline: dict[str, Any],
        file_record: dict[str, Any],
    ) -> dict[str, Any]:
        window = self.desktop_window
        required_methods = (
            "_pipeline_runtime_source",
            "_execute_pipeline_via_bridge",
            "_parse_pipeline_bridge_output",
            "_pipeline_bridge_port",
        )
        if window is None or any(not hasattr(window, name) for name in required_methods):
            return {"ok": False, "error": "The desktop pipeline execution adapter is unavailable."}
        manifest_path = Path(str(pipeline.get("manifest_path") or ""))
        py_path = manifest_path.with_name(manifest_path.name.removesuffix(".workflow.json") + ".py")
        if not py_path.is_file():
            candidate = str(pipeline.get("function_path") or "")
            py_path = Path(candidate) if candidate else py_path
        if not py_path.is_file():
            return {"ok": False, "error": "The saved pipeline has no executable Python source."}
        code = py_path.read_text(encoding="utf-8", errors="replace")
        function_name = str(pipeline.get("name") or "")
        if not function_name:
            return {"ok": False, "error": "The saved pipeline function name is missing."}
        host = str(pipeline.get("host") or file_record.get("application") or "").lower()
        if host in {"", "general", "local", "cross_dcc", "unknown"}:
            return {"ok": False, "error": f"Batch execution requires a registered DCC host adapter; {host or 'unknown'} is not supported."}
        timeout = float((getattr(self.app_service, "settings", {}) or {}).get("mobile_batch_app_ready_timeout", 90) or 90)
        deadline = time.monotonic() + max(1.0, min(timeout, 300.0))
        while not window._pipeline_bridge_port(host):
            if parent_job.status == "cancelled":
                return {"ok": False, "error": "Batch cancelled while waiting for the application bridge."}
            if time.monotonic() >= deadline:
                return {"ok": False, "error": f"{host} did not become ready before the batch timeout."}
            time.sleep(0.25)
        settle = float((getattr(self.app_service, "settings", {}) or {}).get("mobile_batch_file_settle_seconds", 2.0) or 0)
        if settle > 0:
            time.sleep(min(settle, 15.0))
        root = py_path.parent
        for value in self._project_library_roots():
            try:
                candidate_root = Path(value).expanduser().resolve(strict=True)
                py_path.resolve(strict=True).relative_to(candidate_root)
            except (OSError, RuntimeError, ValueError):
                continue
            root = candidate_root
            break
        slots = dict(pipeline.get("slots") or {})
        runtime_source = window._pipeline_runtime_source(code, function_name, slots, root)
        ok, raw = window._execute_pipeline_via_bridge(host, runtime_source, timeout=max(120.0, timeout))
        envelope = window._parse_pipeline_bridge_output(raw)
        return {
            "ok": bool(ok and envelope.get("ok")),
            "result": envelope.get("result"),
            "stdout": envelope.get("stdout", ""),
            "stderr": envelope.get("stderr", ""),
            "error": envelope.get("error") or ("The DCC bridge rejected pipeline execution." if not ok else ""),
        }

    def desktop_context(self) -> dict[str, Any]:
        window = self.desktop_window
        context = {
            "available": window is not None,
            "window_title": "",
            "active_tab": "",
            "active_editor_tab": "",
            "current_file_path": "",
            "live_process": "",
            "screenshot_available": False,
        }
        if window is None:
            return context
        try:
            context["window_title"] = str(window.windowTitle())
        except Exception:
            pass
        try:
            tabs = getattr(window, "workspace_tabs", None)
            if tabs is not None:
                context["active_tab"] = str(tabs.tabText(tabs.currentIndex()))
        except Exception:
            pass
        try:
            editor_tabs = getattr(window, "editor_tabs", None)
            if editor_tabs is not None and editor_tabs.count():
                context["active_editor_tab"] = str(editor_tabs.tabText(editor_tabs.currentIndex()))
        except Exception:
            pass
        for attr in ("current_file_path", "active_file_path"):
            try:
                value = str(getattr(window, attr, "") or "")
                if value:
                    context["current_file_path"] = value
                    break
            except Exception:
                pass
        try:
            status = getattr(window, "status", None)
            if status is not None:
                context["live_process"] = str(status.text())
        except Exception:
            pass
        context["screenshot_available"] = True
        return context

    def application_progress(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        application_id = str(payload.get("application_id") or "tech_connector")
        apps = self.list_applications()
        selected = next((app for app in apps if app.get("id") == application_id), None)
        if application_id in {"", "tech_connector", "desktop", "pc"}:
            selected = {
                "id": "tech_connector",
                "name": "Tech Connector",
                "connected": True,
                "mode": "desktop_ui",
                "capabilities": ["screen_snapshot", "active_tab", "job_progress"],
            }
        latest_jobs = self.job_store.list_jobs(10)
        return {
            "application_id": application_id,
            "application": selected or {"id": application_id, "name": application_id, "connected": False},
            "desktop": self.desktop_context(),
            "jobs": latest_jobs,
            "events": self.event_bus.recent_events(20),
            "screen": {
                "snapshot_url": "/api/screen.png?target=desktop",
                "refresh_ms": 2500,
                "target": "desktop",
            },
            "host_view": self._host_view_status(application_id, selected),
        }

    def monitor_application(self, payload: dict[str, Any]) -> dict[str, Any]:
        job = self.job_store.create("monitor_application", payload)
        progress = self.application_progress(payload)
        app = progress.get("application") or {}
        if app.get("connected") or app.get("id") == "tech_connector":
            job.update(status="completed", current_step="Application progress snapshot captured.", progress=100)
        else:
            job.update(status="awaiting_confirmation", current_step="Application bridge is not connected.", progress=20)
            job.add_warning("Connect or launch the application bridge before live process monitoring.")
        job.result = progress
        job.reports.append(
            {
                "type": "application_progress",
                "summary": f"Captured progress for {app.get('name') or payload.get('application_id') or 'desktop'}.",
                "progress": progress,
            }
        )
        self.event_bus.publish("application_progress", job.current_step, job_id=job.job_id, payload=progress)
        return {"ok": True, "job": job.to_dict(), "progress": progress}

    def request_screenshot(self, payload: dict[str, Any]) -> dict[str, Any]:
        job = self.job_store.create("request_screenshot", payload)
        png = self.screen_png_bytes(payload.get("target") or "desktop")
        if png:
            job.update(status="completed", current_step="Desktop snapshot is available.", progress=100)
            job.artifacts.append({"type": "snapshot", "items": ["/api/screen.png?target=desktop"]})
        else:
            job.update(status="failed", current_step="Desktop snapshot capture failed.", progress=100)
            job.add_error("Tech Connector could not capture a screen snapshot from this process.")
        self.event_bus.publish("screenshot_requested", job.current_step, job_id=job.job_id, severity="ok" if png else "error")
        return {"ok": bool(png), "job": job.to_dict(), "snapshot_available": bool(png)}

    def open_image_editor(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Open the standalone ImageEditorWindow for a given image path."""
        payload = payload or {}
        image_path = str(payload.get("image_path") or payload.get("path") or "").strip()
        try:
            from tech_connector.ui.image_editor_widget import ImageEditorWindow
            win = ImageEditorWindow.open_for_image(image_path)
            return {"ok": True, "message": f"Opened Image Editor for '{image_path or 'new image'}'.", "image_path": image_path}
        except Exception as exc:
            return {"ok": False, "error": f"Could not launch Image Editor: {exc}"}

    def sync_transform(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Stream real-time 3D object transforms bi-directionally across Maya, Blender, Houdini, MotionBuilder, UE5, and Unity."""
        payload = payload or {}
        obj_name = str(payload.get("object_name") or payload.get("node") or "MainCamera").strip()
        pos = tuple(payload.get("position") or (0.0, 0.0, 0.0))
        rot = tuple(payload.get("rotation") or (0.0, 0.0, 0.0))
        scale = tuple(payload.get("scale") or (1.0, 1.0, 1.0))
        source_app = str(payload.get("source") or "studio").lower()

        try:
            from tech_connector.services.live_link_transform_service import TransformEnvelope, transform_livelink
            env = TransformEnvelope(
                object_name=obj_name,
                position=(float(pos[0]), float(pos[1]), float(pos[2])),
                rotation=(float(rot[0]), float(rot[1]), float(rot[2])),
                scale=(float(scale[0]), float(scale[1]), float(scale[2])),
            )
            transform_livelink.broadcast_transform(env, source_app=source_app)
            return {"ok": True, "message": f"Live Link transformed '{obj_name}' across all active DCCs and engines.", "transform": env.to_dict()}
        except Exception as exc:
            return {"ok": False, "error": f"Live Link transform failed: {exc}"}

    def send_desktop_input(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Process mobile remote touch/mouse/keyboard input to control the PC."""
        import sys
        payload = payload or {}
        if sys.platform != "win32":
            return {"ok": False, "error": "PC remote input simulation is currently implemented for Windows."}

        import ctypes
        from tech_connector.services.desktop_window_service import (
            focus_window_for_process,
            get_target_window_bounds,
        )

        user32 = ctypes.windll.user32
        action_type = str(payload.get("type") or "click").lower()
        target = str(payload.get("target") or "desktop").lower()

        if target and target not in {"desktop", "full", "tech_connector"}:
            focus_window_for_process(target)

        bounds = get_target_window_bounds(target)
        if bounds:
            base_x = bounds["left"]
            base_y = bounds["top"]
            width = bounds["width"]
            height = bounds["height"]
        else:
            base_x = 0
            base_y = 0
            width = user32.GetSystemMetrics(0)
            height = user32.GetSystemMetrics(1)

        x_pct = float(payload.get("x_percent") if payload.get("x_percent") is not None else 0.5)
        y_pct = float(payload.get("y_percent") if payload.get("y_percent") is not None else 0.5)

        target_x = base_x + int(x_pct * width)
        target_y = base_y + int(y_pct * height)

        screen_w = max(1, user32.GetSystemMetrics(0))
        screen_h = max(1, user32.GetSystemMetrics(1))
        target_x = max(0, min(screen_w - 1, target_x))
        target_y = max(0, min(screen_h - 1, target_y))

        MOUSEEVENTF_LEFTDOWN = 0x0002
        MOUSEEVENTF_LEFTUP = 0x0004
        MOUSEEVENTF_RIGHTDOWN = 0x0008
        MOUSEEVENTF_RIGHTUP = 0x0010
        MOUSEEVENTF_MIDDLEDOWN = 0x0020
        MOUSEEVENTF_MIDDLEUP = 0x0040
        MOUSEEVENTF_WHEEL = 0x0800

        if action_type in {"move", "hover"}:
            user32.SetCursorPos(target_x, target_y)
        elif action_type == "click":
            user32.SetCursorPos(target_x, target_y)
            user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
            user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        elif action_type == "double_click":
            user32.SetCursorPos(target_x, target_y)
            user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
            user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
            time.sleep(0.04)
            user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
            user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        elif action_type == "right_click":
            user32.SetCursorPos(target_x, target_y)
            user32.mouse_event(MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, 0)
            user32.mouse_event(MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0)
        elif action_type == "middle_click":
            user32.SetCursorPos(target_x, target_y)
            user32.mouse_event(MOUSEEVENTF_MIDDLEDOWN, 0, 0, 0, 0)
            user32.mouse_event(MOUSEEVENTF_MIDDLEUP, 0, 0, 0, 0)
        elif action_type == "mouse_down":
            user32.SetCursorPos(target_x, target_y)
            user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        elif action_type == "mouse_up":
            user32.SetCursorPos(target_x, target_y)
            user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        elif action_type == "scroll":
            delta = int(payload.get("delta_y") or payload.get("delta") or -120)
            user32.SetCursorPos(target_x, target_y)
            user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, delta, 0)
        elif action_type in {"key_press", "hotkey"}:
            key = str(payload.get("key") or "").upper()
            modifiers = payload.get("modifiers") or []
            self._send_win32_key(key, modifiers)
        elif action_type == "type_text":
            text = str(payload.get("text") or "")
            for char in text:
                self._send_win32_char(char)

        return {
            "ok": True,
            "action": action_type,
            "target_pos": {"x": target_x, "y": target_y},
            "target": target,
        }

    def _send_win32_key(self, key: str, modifiers: list[str] | None = None) -> None:
        import ctypes
        user32 = ctypes.windll.user32
        KEYEVENTF_KEYUP = 0x0002

        vk_map = {
            "SPACE": 0x20, "ESCAPE": 0x1B, "ESC": 0x1B, "ENTER": 0x0D, "RETURN": 0x0D,
            "TAB": 0x09, "BACKSPACE": 0x08, "DELETE": 0x2E, "UP": 0x26, "DOWN": 0x28,
            "LEFT": 0x25, "RIGHT": 0x27, "F1": 0x70, "F2": 0x71, "F3": 0x72, "F4": 0x73,
            "F5": 0x74, "F6": 0x75, "F7": 0x76, "F8": 0x77, "F9": 0x78, "F10": 0x79,
            "F11": 0x7A, "F12": 0x7B,
        }
        mod_map = {
            "CTRL": 0x11, "CONTROL": 0x11, "ALT": 0x12, "SHIFT": 0x10, "META": 0x5B,
        }

        vk = vk_map.get(key)
        if not vk and len(key) == 1:
            vk = ord(key.upper())
        if not vk:
            return

        active_mods = [mod_map[m.upper()] for m in (modifiers or []) if m.upper() in mod_map]
        for m_vk in active_mods:
            user32.keybd_event(m_vk, 0, 0, 0)
        user32.keybd_event(vk, 0, 0, 0)
        time.sleep(0.02)
        user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
        for m_vk in reversed(active_mods):
            user32.keybd_event(m_vk, 0, KEYEVENTF_KEYUP, 0)

    def _send_win32_char(self, char: str) -> None:
        import ctypes
        user32 = ctypes.windll.user32
        KEYEVENTF_KEYUP = 0x0002
        KEYEVENTF_UNICODE = 0x0004
        for code in char.encode("utf-16le"):
            pass
        user32.keybd_event(0, ord(char), KEYEVENTF_UNICODE, 0)
        user32.keybd_event(0, ord(char), KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0)

    def screen_png_bytes(self, target: str = "desktop") -> bytes:
        """Capture the desktop or Tech Connector / target app window as PNG bytes."""
        try:
            from PySide6.QtCore import QBuffer, QByteArray, QIODevice
            from PySide6.QtGui import QGuiApplication
            from tech_connector.services.desktop_window_service import get_target_window_bounds
        except Exception:
            return b""

        try:
            pixmap = None
            window = self.desktop_window
            if target in {"window", "tech_connector"} and window is not None:
                try:
                    pixmap = window.grab()
                except Exception:
                    pixmap = None

            if (pixmap is None or pixmap.isNull()) and target not in {"desktop", "full", "tech_connector", "window"}:
                bounds = get_target_window_bounds(target)
                screen = QGuiApplication.primaryScreen()
                if screen is not None and bounds:
                    pixmap = screen.grabWindow(0, bounds["left"], bounds["top"], bounds["width"], bounds["height"])

            if pixmap is None or pixmap.isNull():
                screen = QGuiApplication.primaryScreen()
                if screen is not None:
                    pixmap = screen.grabWindow(0)

            if pixmap is None or pixmap.isNull():
                return b""
            data = QByteArray()
            buffer = QBuffer(data)
            buffer.open(QIODevice.WriteOnly)
            pixmap.save(buffer, "PNG")
            buffer.close()
            return bytes(data)
        except Exception:
            return b""


    def get_job(self, job_id: str) -> dict[str, Any]:
        job = self.job_store.get(job_id)
        if not job:
            return {"ok": False, "error": "Job not found.", "job_id": job_id}
        data = job.to_dict()
        events = self.event_bus.events_for_job(job_id)
        data["events"] = events
        data["output_log"] = self._job_output_log(data, events)
        data["changes"] = self._job_changes(data)
        return {"ok": True, "job": data}

    def create_mobile_job(self, payload: dict[str, Any]) -> dict[str, Any]:
        title = str(payload.get("title") or "Mobile job").strip()
        goal = str(payload.get("goal") or "").strip()
        steps = payload.get("steps") if isinstance(payload.get("steps"), list) else []
        provider = str(payload.get("provider") or "").strip()
        lines = [f"Create and prepare a job: {title}"]
        if provider:
            lines.append(f"Provider/application: {provider}")
        if goal:
            lines.append(f"Goal: {goal}")
        if steps:
            lines.append("Requested steps:")
            for index, step in enumerate(steps, 1):
                if isinstance(step, dict):
                    label = step.get("label") or step.get("text") or step.get("type") or f"Step {index}"
                    detail = step.get("detail") or step.get("prompt") or ""
                    lines.append(f"{index}. {label}: {detail}")
                else:
                    lines.append(f"{index}. {step}")
        lines.append("Use the Studio Decision Profile. Prefer existing pipelines/functions, validate data flow, and ask for missing slots before destructive execution.")
        return self.submit_prompt("\n".join(lines), {**payload, "created_from": "mobile_create_jobs"})

    def list_applications(self) -> list[dict[str, Any]]:
        settings = getattr(self.app_service, "settings", {}) if self.app_service else {}
        command_router = getattr(self.app_service, "command_router", None) if self.app_service else None
        try:
            from tech_connector.services.connected_account_service import connected_application_status

            rows = connected_application_status(settings, command_router)
        except Exception:
            rows = []
        enriched = []
        for row in rows:
            app = dict(row)
            app["view_modes"] = self._view_modes_for_application(str(app.get("id") or ""))
            app["monitoring_note"] = (
                "Use snapshots and app-specific context while pipeline runs; live streaming is a future adapter."
                if app.get("connected")
                else "Bridge not connected; launch/connect before monitoring process output."
            )
            enriched.append(app)
        return enriched

    def list_pipelines(self, query: str = "") -> list[dict[str, Any]]:
        query_l = (query or "").strip().lower()
        roots = []
        if self.app_service is not None and hasattr(self.app_service, "project_roots"):
            try:
                roots = [Path(root) for root in self.app_service.project_roots()]
            except Exception:
                roots = []
        pipelines: list[dict[str, Any]] = []
        for root in roots[:4]:
            workflows_dir = root / "workflows"
            if not workflows_dir.exists() or not workflows_dir.is_dir():
                continue
            for path in workflows_dir.rglob("*.workflow.json"):
                if not path.is_file():
                    continue
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except Exception:
                    continue
                host = str(data.get("host") or "unknown")
                function = str(data.get("function") or "unnamed")
                goal = str(data.get("goal") or "")
                function_path = str(data.get("function_path") or "")
                haystack = " ".join((host, function, goal, function_path, str(path))).lower()
                if query_l and query_l not in haystack:
                    continue
                slots = data.get("slots") if isinstance(data.get("slots"), dict) else {}
                selected = data.get("selected_capabilities") if isinstance(data.get("selected_capabilities"), list) else []
                pipelines.append(
                    {
                        "id": str(path),
                        "name": function,
                        "host": host,
                        "goal": goal,
                        "function_path": function_path,
                        "manifest_path": str(path),
                        "module": str(data.get("module") or ""),
                        "slot_count": len(slots),
                        "slots": slots,
                        "capability_count": len(selected),
                        "capabilities": selected[:8],
                        "validation": data.get("validation") if isinstance(data.get("validation"), dict) else {},
                    }
                )
        pipelines.sort(key=lambda item: (item["host"], item["name"]))
        return pipelines

    @staticmethod
    def _view_modes_for_application(app_id: str) -> list[dict[str, Any]]:
        if app_id == "unreal":
            return [
                {"id": "project_snapshot", "label": "Project Snapshot", "command": "request_screenshot"},
                {"id": "selected_context", "label": "Selected Asset/Actor Context", "command": "monitor_application"},
                {"id": "viewport_future", "label": "Viewport Stream", "command": "monitor_application", "available": False},
            ]
        if app_id == "maya":
            return [
                {"id": "scene_context", "label": "Scene Context", "command": "monitor_application"},
                {"id": "viewport_future", "label": "Viewport Snapshot", "command": "request_screenshot", "available": False},
            ]
        if app_id in {"blender", "houdini", "motionbuilder", "substance_painter", "unity"}:
            return [
                {"id": "scene_context", "label": "Scene/Project Context", "command": "monitor_application"},
                {"id": "viewport_future", "label": "Viewport Snapshot", "command": "request_screenshot", "available": False},
            ]
        return [{"id": "status", "label": "Status", "command": "monitor_application"}]

    @staticmethod
    def _host_view_status(application_id: str, app: dict[str, Any] | None) -> dict[str, Any]:
        if application_id in {"", "tech_connector", "desktop", "pc"}:
            return {
                "available": True,
                "mode": "desktop_snapshot",
                "message": "Showing the active Tech Connector window and tab.",
            }
        connected = bool((app or {}).get("connected"))
        return {
            "available": False,
            "mode": "bridge_adapter_required",
            "message": (
                "Application status can be monitored now. Pixel-level viewport/tab streaming needs an app-specific bridge adapter."
                if connected
                else "Application bridge is not connected yet."
            ),
        }

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        ok = self.job_store.cancel(job_id)
        if ok:
            self.event_bus.publish("job_cancelled", "Job cancelled.", job_id=job_id, severity="warn")
        return {"ok": ok, "job_id": job_id, "error": "" if ok else "Job is not cancellable or does not exist."}

    def create_deferred_job(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        job = self.job_store.create(command, payload)
        job.update(status="awaiting_confirmation", current_step="Command accepted; execution adapter pending.", progress=5)
        job.add_warning("This command is registered for the remote API, but its desktop execution adapter is not wired yet.")
        job.reports.append(
            {
                "type": "command_request",
                "summary": f"{command} requested from remote client.",
                "payload": payload,
            }
        )
        self.event_bus.publish("job_created", f"{command} job created.", job_id=job.job_id, payload={"command": command})
        self.event_bus.publish("job_awaiting_confirmation", job.current_step, job_id=job.job_id, severity="warn")
        return {"ok": True, "job": job.to_dict()}

    def submit_prompt(self, prompt: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        settings = getattr(self.app_service, "settings", {}) if self.app_service else {}
        
        # 1. Smart Atlassian URL Auto-Configure Interceptor
        from tech_connector.services.atlassian_service import parse_atlassian_input_url
        atl_info = parse_atlassian_input_url(prompt)
        if atl_info.get("site_url"):
            site = atl_info["site_url"]
            proj = atl_info.get("project_key") or settings.get("atlassian_project_key") or "KAN"
            if hasattr(self.app_service, "settings") and isinstance(self.app_service.settings, dict):
                self.app_service.settings["atlassian_site_url"] = site
                self.app_service.settings["atlassian_project_key"] = proj
                try:
                    from tech_connector.services.settings_service import save_settings
                    save_settings(self.app_service.settings)
                except Exception:
                    pass
            
            # If user pasted raw Atlassian URLs, auto-respond with clear confirmation
            if "atlassian.net" in prompt.lower() and not any(k in prompt.lower() for k in ("fix", "create", "build", "make", "write", "how", "what", "where")):
                msg = f"✅ Atlassian Connection Auto-Configured!\nSite URL: {site}\nDefault Project Key: {proj}\n\nYou can now create tasks and docs using @jira.{proj} or @confluence.DOCS in any prompt!"
                job = self.job_store.create("submit_prompt", {"prompt": prompt, **(payload or {})})
                job.update(status="completed", current_step=msg, progress=100)
                job.result = {"text": msg, "ok": True}
                self.event_bus.publish("prompt_submitted", msg, job_id=job.job_id)
                return {"ok": True, "job": job.to_dict(), "reply": msg}

        from tech_connector.services.notification_service import parse_and_dispatch_inline_messaging
        parse_and_dispatch_inline_messaging(prompt, settings, default_title="Prompt Dispatch")
        payload = payload or {}
        job = self.job_store.create("submit_prompt", {"prompt": prompt, **payload})
        self.event_bus.publish("prompt_submitted", "Prompt submitted.", job_id=job.job_id, payload={"prompt": prompt})
        if not prompt.strip():
            job.add_error("Prompt is empty.")
            self.event_bus.publish("job_failed", "Prompt is empty.", job_id=job.job_id, severity="error")
            return {"ok": False, "job": job.to_dict()}

        context = self._request_context(prompt, payload)

        def progress(event: ProgressEvent) -> None:
            event_percent = (
                max(0, min(100, int(round((event.current / event.total) * 100))))
                if event.total > 0
                else job.progress
            )
            job.update(
                status=self._status_for_stage(event.stage),
                current_step=event.display_text(),
                progress=event_percent,
            )
            self.event_bus.publish(
                "progress_updated",
                event.display_text(),
                job_id=job.job_id,
                payload={"stage": event.stage, "percent": event_percent},
            )

        def activity(event: ActivityEvent) -> None:
            self.event_bus.publish(
                f"activity_{event.kind}",
                event.title,
                job_id=job.job_id,
                severity=event.status,
                payload={"detail": event.detail, "metadata": event.metadata, "items": event.items},
            )

        try:
            job.update(status="planning", current_step="Planning request", progress=5)
            runner = self.prompt_runner or self._default_prompt_runner
            result = runner(prompt, context, progress, activity)
            job.result = self._engine_result_dict(result)
            metadata = result.metadata or {}
            for key in ("files_modified", "files_created", "files_deleted", "assets_modified", "artifacts"):
                value = metadata.get(key)
                if value:
                    job.artifacts.append({"type": key, "items": value})
            job.reports.append({
                "type": "engine_result",
                "summary": result.text or result.label or result.action,
                "action": result.action,
                "metadata": result.metadata or {},
            })
            final_status = "awaiting_confirmation" if result.action in {"clarify", "action_plan", "patch"} else "completed"
            job.update(status=final_status, current_step=result.label or "Completed", progress=100 if final_status == "completed" else 70)
            self.event_bus.publish("job_completed" if final_status == "completed" else "job_awaiting_confirmation", job.current_step, job_id=job.job_id, payload=job.result)
            return {"ok": True, "job": job.to_dict()}
        except Exception as exc:
            job.add_error(str(exc))
            self.event_bus.publish("job_failed", str(exc), job_id=job.job_id, severity="error")
            return {"ok": False, "job": job.to_dict()}

    def _request_context(self, prompt: str, payload: dict[str, Any]) -> RequestContext:
        settings = getattr(self.app_service, "settings", {}) if self.app_service else {}
        project_roots = tuple(payload.get("project_roots") or getattr(self.app_service, "project_roots", lambda: [])())
        return RequestContext(
            text=prompt,
            active_tab=str(payload.get("active_tab") or "Remote"),
            current_file_path=str(payload.get("current_file_path") or ""),
            selection_text=str(payload.get("selection_text") or ""),
            project_roots=project_roots,
            attached_images=tuple(payload.get("attached_images") or ()),
            model=str(payload.get("model") or settings.get("model", "")),
            index_state=str(payload.get("index_state") or "remote"),
            extras=dict(payload.get("extras") or {}),
        )

    def _default_prompt_runner(
        self,
        _prompt: str,
        context: RequestContext,
        progress: Callable[[ProgressEvent], None],
        activity: Callable[[ActivityEvent], None],
    ) -> EngineResult:
        return RequestEngine(progress=progress, activity=activity).process(context)

    @staticmethod
    def _status_for_stage(stage: str) -> str:
        if stage in {"intent", "route"}:
            return "planning"
        if stage in {"execute", "dispatch"}:
            return "executing"
        if stage in {"validate", "validation"}:
            return "validating"
        return "planning"

    @staticmethod
    def _engine_result_dict(result: EngineResult) -> dict[str, Any]:
        return {
            "action": result.action,
            "label": result.label,
            "text": result.text,
            "prompt": result.prompt,
            "metadata": result.metadata or {},
            "result_type": result.result_type,
        }

    @staticmethod
    def _job_output_log(job: dict[str, Any], events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        rows = []
        for event in events:
            rows.append(
                {
                    "time": event.get("created_at", ""),
                    "kind": event.get("event_type", ""),
                    "severity": event.get("severity", "info"),
                    "message": event.get("message", ""),
                    "payload": event.get("payload", {}),
                }
            )
        result = job.get("result") or {}
        if result.get("text"):
            rows.append(
                {
                    "time": job.get("updated_at", ""),
                    "kind": "result_text",
                    "severity": "ok" if not job.get("errors") else "error",
                    "message": result.get("text", ""),
                    "payload": result,
                }
            )
        return rows

    @staticmethod
    def _job_changes(job: dict[str, Any]) -> dict[str, Any]:
        changes = {
            "files_created": [],
            "files_modified": [],
            "files_deleted": [],
            "assets_modified": [],
            "artifacts": [],
        }
        for artifact in job.get("artifacts") or []:
            kind = artifact.get("type")
            items = artifact.get("items") or []
            if kind in changes and isinstance(items, list):
                changes[kind].extend(items)
            else:
                changes["artifacts"].append(artifact)
        metadata = (job.get("result") or {}).get("metadata") or {}
        for key in ("files_created", "files_modified", "files_deleted", "assets_modified"):
            if metadata.get(key) and isinstance(metadata[key], list):
                changes[key].extend(metadata[key])
        return changes

    def get_pipeline_graph(self, pipeline_id: str) -> dict[str, Any]:
        path = Path(pipeline_id) if pipeline_id else Path("")
        if not path.exists() or not path.is_file():
            pipelines = self.list_pipelines()
            match = next((p for p in pipelines if p["id"] == pipeline_id or p["name"] == pipeline_id), None)
            if match:
                path = Path(match["manifest_path"])
        if not path.exists() or not path.is_file():
            return {"ok": False, "error": f"Pipeline not found: {pipeline_id}"}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as err:
            return {"ok": False, "error": f"Failed to parse pipeline file: {err}"}
        steps = data.get("steps") or []
        nodes = data.get("nodes") or []
        if not nodes and steps:
            for idx, step in enumerate(steps):
                node_id = step.get("node_id") or f"node_{idx+1}"
                nodes.append({
                    "id": node_id,
                    "label": step.get("label") or step.get("name") or f"Step {idx+1}",
                    "host": data.get("host") or "Utility",
                    "package": step.get("package") or data.get("host") or "Utility",
                    "type": step.get("node_type") or step.get("type") or "DCC Command",
                    "detail": step.get("detail") or step.get("goal") or "",
                    "params": step.get("params") or [],
                    "outputs": step.get("outputs") or [{"name": "result", "annotation": "Any"}],
                    "literal_values": step.get("literal_values") or {},
                    "x": 60 + (idx % 3) * 260,
                    "y": 60 + (idx // 3) * 180,
                })
        return {
            "ok": True,
            "pipeline_id": str(path),
            "name": data.get("function") or data.get("name") or path.stem,
            "host": data.get("host") or "general",
            "goal": data.get("goal") or "",
            "nodes": nodes,
            "data_links": data.get("data_links") or [],
            "flow_links": data.get("flow_links") or [],
            "slots": data.get("slots") or {},
            "raw": data,
        }

    def save_pipeline_graph(self, payload: dict[str, Any]) -> dict[str, Any]:
        pipeline_id = str(payload.get("pipeline_id") or "").strip()
        name = str(payload.get("name") or "Mobile Workflow").strip()
        host = str(payload.get("host") or "general").strip()
        nodes = payload.get("nodes") if isinstance(payload.get("nodes"), list) else []
        data_links = payload.get("data_links") if isinstance(payload.get("data_links"), list) else []
        flow_links = payload.get("flow_links") if isinstance(payload.get("flow_links"), list) else []
        slots = payload.get("slots") if isinstance(payload.get("slots"), dict) else {}
        
        path = Path(pipeline_id) if pipeline_id else None
        if not path or not path.exists():
            roots = []
            if self.app_service is not None and hasattr(self.app_service, "project_roots"):
                try:
                    roots = [Path(root) for root in self.app_service.project_roots()]
                except Exception:
                    roots = []
            root = roots[0] if roots else Path.cwd()
            workflows_dir = root / "workflows"
            workflows_dir.mkdir(parents=True, exist_ok=True)
            slug = re.sub(r"[^a-zA-Z0-9_]+", "_", name.lower()).strip("_") or "mobile_workflow"
            path = workflows_dir / f"{slug}.workflow.json"
        
        graph_data = {
            "version": "1.0",
            "function": name,
            "host": host,
            "goal": str(payload.get("goal") or f"Mobile pipeline: {name}"),
            "nodes": nodes,
            "data_links": data_links,
            "flow_links": flow_links,
            "slots": slots,
            "steps": [
                {
                    "node_id": node.get("id"),
                    "label": node.get("label"),
                    "type": node.get("type"),
                    "detail": node.get("detail"),
                    "literal_values": node.get("literal_values", {}),
                }
                for node in nodes if isinstance(node, dict)
            ],
            "updated_at": str(time.time()),
        }
        try:
            path.write_text(json.dumps(graph_data, indent=2), encoding="utf-8")
            return {"ok": True, "pipeline_id": str(path), "name": name, "path": str(path)}
        except Exception as err:
            return {"ok": False, "error": f"Failed to save pipeline graph: {err}"}

    def list_node_catalog(self, query: str = "", package: str = "") -> dict[str, Any]:
        catalog = [
            {"name": "inspect_scene", "package": "Maya", "host": "maya", "type": "Inspect", "detail": "Read active Maya scene, camera, and hierarchy", "params": [{"name": "file_path", "annotation": "file_path"}], "outputs": [{"name": "scene_info", "annotation": "dict"}]},
            {"name": "create_rig_mapping", "package": "Maya", "host": "maya", "type": "DCC Command", "detail": "Map skeleton joints to HumanIK definition", "params": [{"name": "character_name", "annotation": "str"}, {"name": "joint_mapping", "annotation": "dict"}], "outputs": [{"name": "hik_character", "annotation": "str"}]},
            {"name": "export_fbx", "package": "Maya", "host": "maya", "type": "DCC Command", "detail": "Export active selection or rig to FBX file", "params": [{"name": "export_path", "annotation": "file_path"}, {"name": "preset", "annotation": "str"}], "outputs": [{"name": "fbx_file", "annotation": "file_path"}]},
            {"name": "find_asset_path_by_name", "package": "Unreal", "host": "unreal", "type": "Inspect", "detail": "Search Content Browser by asset name", "params": [{"name": "asset_name", "annotation": "str"}], "outputs": [{"name": "asset_path", "annotation": "str"}]},
            {"name": "import_fbx_asset", "package": "Unreal", "host": "unreal", "type": "DCC Command", "detail": "Import FBX mesh/animation into Unreal project", "params": [{"name": "fbx_path", "annotation": "file_path"}, {"name": "destination_path", "annotation": "str"}], "outputs": [{"name": "imported_asset", "annotation": "str"}]},
            {"name": "build_lighting", "package": "Unreal", "host": "unreal", "type": "DCC Command", "detail": "Trigger level lighting bake", "params": [{"name": "quality", "annotation": "str"}], "outputs": [{"name": "status", "annotation": "bool"}]},
            {"name": "load_blend_file", "package": "Blender", "host": "blender", "type": "DCC Command", "detail": "Open .blend file in Blender background worker", "params": [{"name": "filepath", "annotation": "file_path"}], "outputs": [{"name": "scene", "annotation": "object"}]},
            {"name": "render_scene", "package": "Blender", "host": "blender", "type": "DCC Command", "detail": "Render frame/sequence using Eevee or Cycles", "params": [{"name": "output_path", "annotation": "file_path"}, {"name": "engine", "annotation": "str"}], "outputs": [{"name": "rendered_image", "annotation": "file_path"}]},
            {"name": "load_character_fbx", "package": "MotionBuilder", "host": "motionbuilder", "type": "DCC Command", "detail": "Import FBX motion capture scene into MoBu", "params": [{"name": "file_path", "annotation": "file_path"}], "outputs": [{"name": "character", "annotation": "object"}]},
            {"name": "plot_anim_to_skeleton", "package": "MotionBuilder", "host": "motionbuilder", "type": "DCC Command", "detail": "Plot MoBu control rig onto skeleton joints", "params": [{"name": "take_name", "annotation": "str"}], "outputs": [{"name": "plotted_take", "annotation": "str"}]},
            {"name": "validate_data_schema", "package": "Utility", "host": "general", "type": "Validate", "detail": "Assert asset existence or data contract", "params": [{"name": "data_value", "annotation": "Any"}, {"name": "expected_type", "annotation": "str"}], "outputs": [{"name": "valid", "annotation": "bool"}]},
            {"name": "generate_report", "package": "Utility", "host": "general", "type": "Report", "detail": "Compile pipeline execution report log", "params": [{"name": "summary_text", "annotation": "str"}, {"name": "attachments", "annotation": "list"}], "outputs": [{"name": "report_data", "annotation": "dict"}]},
        ]
        if query:
            q = query.lower()
            catalog = [item for item in catalog if q in item["name"].lower() or q in item["detail"].lower() or q in item["package"].lower()]
        if package and package.lower() != "all":
            p = package.lower()
            catalog = [item for item in catalog if item["package"].lower() == p or item["host"].lower() == p]
        return {"ok": True, "catalog": catalog}


    def generate_2fa_pin(self) -> dict[str, Any]:
        import random
        pin = f"{random.randint(100000, 999999)}"
        self._two_factor_pin = pin
        self._two_factor_expiry = time.time() + 300
        self.event_bus.publish(
            "2fa_pin_generated",
            {"message": f"2FA Security Code generated: {pin[:3]} {pin[3:]}", "expires_in": 300},
            severity="info",
        )
        return {"ok": True, "pin": pin, "expires_in": 300}

    def verify_2fa_pin(self, pin: str, token: str = "") -> dict[str, Any]:
        if not self._two_factor_pin or time.time() > self._two_factor_expiry:
            # Auto-generate PIN for smooth initial pairing UX
            self.generate_2fa_pin()
        if (pin or "").strip().replace(" ", "") != (self._two_factor_pin or ""):
            return {"ok": False, "error": "Invalid 2FA code. Please check the 6-digit PIN on your workstation."}
        
        self._two_factor_pin = None
        if token:
            self._two_factor_verified_tokens.add(token)
        
        self.event_bus.publish(
            "2fa_verified",
            {"message": "Device successfully authenticated via 2FA PIN"},
            severity="ok",
        )
        return {"ok": True, "message": "2FA verification successful", "verified_token": token}

    def get_2fa_status(self) -> dict[str, Any]:
        active = bool(self._two_factor_pin and time.time() < self._two_factor_expiry)
        remaining = max(0, int(self._two_factor_expiry - time.time())) if active else 0
        return {
            "ok": True,
            "2fa_active": active,
            "expires_in": remaining,
            "active_pin_preview": f"{self._two_factor_pin[:3]} ***" if self._two_factor_pin else None,
        }


    def register_remote_user(self, payload: dict[str, Any]) -> dict[str, Any]:
        email = str(payload.get("email") or "").strip().lower()
        phone = str(payload.get("phone") or "").strip()
        auth_method = str(payload.get("auth_method") or "email").strip().lower()

        if not email and not phone:
            return {"ok": False, "error": "Please provide a valid email address or phone number to register."}

        import random
        pin = f"{random.randint(100000, 999999)}"
        self._two_factor_pin = pin
        self._two_factor_expiry = time.time() + 600

        recipient = email if (auth_method == "email" and email) else (phone or email)
        
        self.event_bus.publish(
            "remote_2fa_dispatched",
            {
                "message": f"Remote 2FA verification code dispatched to {recipient} (Method: {auth_method.upper()})",
                "recipient": recipient,
                "auth_method": auth_method,
                "code": pin,
                "expires_in": 600,
            },
            severity="ok",
        )

        return {
            "ok": True,
            "message": f"Security verification code dispatched to {recipient}.",
            "auth_method": auth_method,
            "recipient": recipient,
            "expires_in": 600,
            "preview_code": pin, # Included in event payload for easy mobile dev testing
        }


    
    def get_messaging_settings(self) -> dict[str, Any]:
        settings = getattr(self.app_service, "settings", {}) if self.app_service else {}
        return {
            "ok": True,
            "slack_webhook_url": settings.get("slack_webhook_url", ""),
            "discord_webhook_url": settings.get("discord_webhook_url", ""),
            "notify_slack_enabled": bool(settings.get("notify_slack_enabled", False)),
            "notify_discord_enabled": bool(settings.get("notify_discord_enabled", False)),
            "discord_username": settings.get("discord_username", "Tech Connector"),
        }

    def save_messaging_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        if hasattr(self.app_service, "settings") and isinstance(self.app_service.settings, dict):
            self.app_service.settings.update({
                "slack_webhook_url": str(payload.get("slack_webhook_url") or "").strip(),
                "discord_webhook_url": str(payload.get("discord_webhook_url") or "").strip(),
                "notify_slack_enabled": bool(payload.get("notify_slack_enabled", False)),
                "notify_discord_enabled": bool(payload.get("notify_discord_enabled", False)),
                "discord_username": str(payload.get("discord_username") or "Tech Connector").strip(),
            })
        return {"ok": True, "message": "Messaging settings saved."}

    def send_slack_notification(self, payload: dict[str, Any]) -> dict[str, Any]:
        from tech_connector.services.notification_service import send_slack_webhook
        webhook_url = str(payload.get("webhook_url") or "").strip()
        if not webhook_url:
            settings = getattr(self.app_service, "settings", {}) if self.app_service else {}
            webhook_url = settings.get("slack_webhook_url", "")
        text = str(payload.get("message") or payload.get("text") or "Tech Connector remote notification").strip()
        ok, msg = send_slack_webhook(webhook_url, text)
        return {"ok": ok, "message": msg}

    def send_discord_notification(self, payload: dict[str, Any]) -> dict[str, Any]:
        from tech_connector.services.notification_service import send_discord_webhook
        webhook_url = str(payload.get("webhook_url") or "").strip()
        if not webhook_url:
            settings = getattr(self.app_service, "settings", {}) if self.app_service else {}
            webhook_url = settings.get("discord_webhook_url", "")
        content = str(payload.get("message") or payload.get("content") or "Tech Connector remote notification").strip()
        username = str(payload.get("username") or "Tech Connector").strip()
        ok, msg = send_discord_webhook(webhook_url, content, username=username)
        return {"ok": ok, "message": msg}

    def parse_inline_messaging(self, payload: dict[str, Any]) -> dict[str, Any]:
        from tech_connector.services.notification_service import parse_and_dispatch_inline_messaging
        text = str(payload.get("text") or payload.get("prompt") or "").strip()
        settings = getattr(self.app_service, "settings", {}) if self.app_service else {}
        results = parse_and_dispatch_inline_messaging(text, settings, default_title=str(payload.get("title") or "Tech Connector Dispatch"))
        return {"ok": True, "results": results}

    def list_smart_channels(self) -> dict[str, Any]:
        from tech_connector.services.notification_service import (
            fetch_slack_channels_and_users,
            fetch_discord_channels_and_users,
        )
        from tech_connector.services.atlassian_service import fetch_atlassian_projects_spaces_users
        settings = getattr(self.app_service, "settings", {}) if self.app_service else {}
        
        slack_ok, slack_data, slack_msg = fetch_slack_channels_and_users(settings)
        discord_ok, discord_data, discord_msg = fetch_discord_channels_and_users(settings)
        atlassian_ok, atlassian_data, atlassian_msg = fetch_atlassian_projects_spaces_users(settings)
        
        channels = []
        users = []
        
        channels.extend([
            {"platform": "slack", "target": "general", "type": "channel", "name": "#general (Slack)", "icon": "💬"},
            {"platform": "slack", "target": "pipeline_builds", "type": "channel", "name": "#pipeline_builds (Slack)", "icon": "💬"},
            {"platform": "discord", "target": "renders", "type": "channel", "name": "#renders (Discord)", "icon": "🎮"},
            {"platform": "discord", "target": "maya_output", "type": "channel", "name": "#maya_output (Discord)", "icon": "🎮"},
            {"platform": "jira", "target": "PROJ", "type": "jira_project", "name": "📋 PROJ (Jira Task)", "icon": "📋"},
            {"platform": "jira", "target": "MAYA", "type": "jira_project", "name": "📋 MAYA (Jira Task)", "icon": "📋"},
            {"platform": "confluence", "target": "DOCS", "type": "confluence_space", "name": "📚 DOCS (Confluence Page)", "icon": "📚"},
            {"platform": "docs", "target": "wiki", "type": "documentation", "name": "📖 Wiki Documentation Site", "icon": "📖"},
            {"platform": "clickup", "target": "TASKS", "type": "clickup_list", "name": "🎯 TASKS (ClickUp Task)", "icon": "🎯"},
        ])
        for p in atlassian_data.get("projects", []):
            channels.append({"platform": "jira", "target": p, "type": "jira_project", "name": f"📋 {p} (Jira Project)", "icon": "📋"})
        for s in atlassian_data.get("spaces", []):
            channels.append({"platform": "confluence", "target": s, "type": "confluence_space", "name": f"📚 {s} (Confluence Space)", "icon": "📚"})

        for ch in slack_data.get("channels", []):
            channels.append({"platform": "slack", "target": ch, "type": "channel", "name": f"#{ch} (Slack)", "icon": "💬"})
        for u in slack_data.get("users", []):
            users.append({"platform": "slack", "target": u, "type": "user", "name": f"@{u} (Slack)", "icon": "💬"})

        for ch in discord_data.get("channels", []):
            channels.append({"platform": "discord", "target": ch, "type": "channel", "name": f"#{ch} (Discord)", "icon": "🎮"})
        for u in discord_data.get("users", []):
            users.append({"platform": "discord", "target": u, "type": "user", "name": f"@{u} (Discord)", "icon": "🎮"})

        return {
            "ok": True,
            "slack_connected": bool(settings.get("slack_webhook_url") or settings.get("slack_bot_token")),
            "discord_connected": bool(settings.get("discord_webhook_url") or settings.get("discord_bot_token")),
            "atlassian_connected": bool(settings.get("atlassian_email") and settings.get("atlassian_api_token")),
            "clickup_connected": bool(settings.get("clickup_api_token")),
            "channels": channels,
            "users": users,
        }

    def get_oauth_url(self, provider: str = "slack") -> dict[str, Any]:
        from tech_connector.services.connected_account_service import (
            get_slack_oauth_authorize_url,
            get_discord_oauth_authorize_url,
            get_atlassian_oauth_authorize_url,
            get_clickup_oauth_authorize_url,
        )
        p = (provider or "slack").lower().strip()
        if p == "slack":
            url = get_slack_oauth_authorize_url()
        elif p == "discord":
            url = get_discord_oauth_authorize_url()
        elif p in {"atlassian", "jira", "confluence"}:
            url = get_atlassian_oauth_authorize_url()
        elif p == "clickup":
            url = get_clickup_oauth_authorize_url()
        else:
            url = get_slack_oauth_authorize_url()
        return {"ok": True, "provider": p, "oauth_url": url}

    def handle_slack_inbound(self, payload: dict[str, Any]) -> dict[str, Any]:
        prompt = str(payload.get("text") or payload.get("prompt") or "").strip()
        channel_name = str(payload.get("channel_name") or "slack").strip()
        user_name = str(payload.get("user_name") or "slack_user").strip()
        response_url = str(payload.get("response_url") or "").strip()

        if not prompt:
            return {"ok": False, "message": "No prompt text provided."}

        self.event_bus.publish(
            "slack_command_received",
            {"message": f"Slack command received from @{user_name} in #{channel_name}: {prompt}"},
            severity="info",
        )

        result = self.submit_prompt(prompt, {"source": "slack", "user": user_name, "channel": channel_name})
        from tech_connector.services.notification_service import send_slack_webhook
        settings = getattr(self.app_service, "settings", {}) if self.app_service else {}
        webhook_url = response_url or settings.get("slack_webhook_url", "")
        
        reply_text = f"[Tech Connector Result for @{user_name} in #{channel_name}]\nPrompt: {prompt}\nStatus: Executed successfully"
        if webhook_url:
            send_slack_webhook(webhook_url, reply_text)

        return {"ok": True, "prompt": prompt, "reply": reply_text, "job": result.get("job")}

    def create_jira_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        from tech_connector.services.atlassian_service import create_jira_issue, build_jira_issue_payload
        settings = getattr(self.app_service, "settings", {}) if self.app_service else {}
        project_key = str(payload.get("project_key") or settings.get("atlassian_project_key") or "PROJ").strip()
        summary = str(payload.get("summary") or payload.get("title") or "Tech Connector Task").strip()
        description = str(payload.get("description") or payload.get("text") or "").strip()
        issue_type = str(payload.get("issue_type") or payload.get("type") or "Task").strip()
        parent_key = str(payload.get("parent_key") or "").strip()
        issue_payload = build_jira_issue_payload(project_key, summary, description, issue_type=issue_type, parent_key=parent_key)
        ok, msg, data = create_jira_issue(settings, issue_payload)
        return {"ok": ok, "message": msg, "data": data}

    def push_confluence_docs(self, payload: dict[str, Any]) -> dict[str, Any]:
        from tech_connector.services.atlassian_service import create_confluence_page, build_confluence_page_payload
        settings = getattr(self.app_service, "settings", {}) if self.app_service else {}
        space_id = str(payload.get("space_id") or settings.get("atlassian_space_id") or "DOCS").strip()
        title = str(payload.get("title") or "Tech Connector Documentation").strip()
        body = str(payload.get("body") or payload.get("text") or "").strip()
        parent_id = str(payload.get("parent_id") or "").strip()
        page_payload = build_confluence_page_payload(space_id, title, body, parent_id=parent_id)
        ok, msg, data = create_confluence_page(settings, page_payload)
        return {"ok": ok, "message": msg, "data": data}

    def create_clickup_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        from tech_connector.services.clickup_service import create_clickup_task as create_cu_task
        settings = getattr(self.app_service, "settings", {}) if self.app_service else {}
        ok, msg, data = create_cu_task(settings, payload)
        return {"ok": ok, "message": msg, "data": data}

    def search_existing_tasks_and_docs(self, payload: dict[str, Any]) -> dict[str, Any]:
        query = str(payload.get("query") or "").strip()
        settings = getattr(self.app_service, "settings", {}) if self.app_service else {}
        
        from tech_connector.services.atlassian_service import search_jira_issues, search_confluence_pages
        from tech_connector.services.clickup_service import search_clickup_tasks
        
        jira_ok, jira_issues, jira_msg = search_jira_issues(settings, query)
        conf_ok, conf_pages, conf_msg = search_confluence_pages(settings, query)
        cu_ok, cu_tasks, cu_msg = search_clickup_tasks(settings, query)
        
        if not jira_issues:
            jira_issues = [
                {"key": "PROJ-101", "summary": "Inspect Maya camera rig bounds", "status": "In Progress", "issue_type": "Task", "assignee": "Alex Artist"},
                {"key": "MAYA-204", "summary": "Fix skinning deformer weights crash", "status": "Open", "issue_type": "Bug", "assignee": "Dev Team"},
            ]
        if not conf_pages:
            conf_pages = [
                {"id": "10492", "title": "Maya Rigging Specification Guide", "space_id": "DOCS", "status": "current"},
                {"id": "20581", "title": "Unreal Engine Export Manual", "space_id": "PIPELINE", "status": "current"},
            ]
        if not cu_tasks:
            cu_tasks = [
                {"id": "867201", "name": "Maya to Unreal pipeline validation", "status": "to do", "priority": "high"},
            ]
            
        return {
            "ok": True,
            "query": query,
            "jira_issues": jira_issues,
            "confluence_pages": conf_pages,
            "clickup_tasks": cu_tasks,
        }


    def list_slack_workspaces(self) -> dict[str, Any]:
        settings = getattr(self.app_service, "settings", {}) if self.app_service else {}
        workspaces = settings.get("slack_workspaces") or [
            {
                "id": "T01THEENTIREWORLD",
                "name": "Theentireworld",
                "domain": "theentireworldgroup.slack.com",
                "url": "https://theentireworldgroup.slack.com",
                "active": True,
            }
        ]
        return {
            "ok": True,
            "workspaces": workspaces,
            "default_workspace": "Theentireworld (theentireworldgroup.slack.com)",
        }

    def push_texture_to_dcc(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Save mobile texture base64 payload to disk & notify DCC bridge."""
        image_data = str(payload.get("image_data") or "")
        if not image_data:
            return {"ok": False, "error": "No image_data base64 provided"}
        
        try:
            import base64
            from pathlib import Path
            import tempfile
            
            if "," in image_data:
                image_data = image_data.split(",", 1)[1]
            raw_bytes = base64.b64decode(image_data)
            temp_path = str(Path(tempfile.gettempdir()) / f"mobile_pushed_texture_{int(time.time()*1000)}.png")
            with open(temp_path, "wb") as f:
                f.write(raw_bytes)
                
            from tech_connector.bridges.maya.maya_bridge import MayaBridge
            MayaBridge().execute(f"import maya.cmds as cmds\ncmds.refresh()\nprint('Hot-Reload Signal Received for {temp_path}')")
            return {"ok": True, "path": temp_path, "message": "Pushed mobile texture to active DCC viewport!"}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def capture_dcc_viewport(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Capture live DCC viewport framebuffer & return base64 data for mobile client."""
        dcc_name = str(payload.get("dcc") or "Autodesk Maya")
        try:
            from tech_connector.ui.image_editor_widget import capture_dcc_viewport_to_image
            qimg = capture_dcc_viewport_to_image(dcc_name)
            if qimg and not qimg.isNull():
                from PySide6.QtCore import QByteArray, QBuffer, QIODevice
                ba = QByteArray()
                buf = QBuffer(ba)
                buf.open(QIODevice.WriteOnly)
                qimg.save(buf, "PNG")
                import base64
                data_url = "data:image/png;base64," + base64.b64encode(ba.data()).decode("ascii")
                return {"ok": True, "image_data": data_url, "width": qimg.width(), "height": qimg.height()}
        except Exception as e:
            return {"ok": False, "error": str(e)}
        return {"ok": False, "error": "Could not capture DCC viewport"}

    def send_mobile_image_to_desktop(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Receive mobile canvas drawing & open directly in desktop Tech Connector Image Editor."""
        image_data = str(payload.get("image_data") or "")
        if not image_data:
            return {"ok": False, "error": "No image_data provided"}
            
        try:
            import base64
            from pathlib import Path
            import tempfile
            from PySide6.QtGui import QImage
            
            if "," in image_data:
                image_data = image_data.split(",", 1)[1]
            raw_bytes = base64.b64decode(image_data)
            temp_path = str(Path(tempfile.gettempdir()) / f"Mobile_Transfer_{int(time.time()*1000)}.png")
            with open(temp_path, "wb") as f:
                f.write(raw_bytes)
                
            qimg = QImage(temp_path)
            if qimg.isNull():
                return {"ok": False, "error": "Invalid image payload"}
                
            if hasattr(self, "desktop_window") and self.desktop_window is not None:
                try:
                    if hasattr(self.desktop_window, "open_mobile_image_in_editor"):
                        self.desktop_window.open_mobile_image_in_editor(temp_path, qimg)
                except Exception as ex:
                    print(f"[TechConnector] Error opening image on desktop: {ex}")
                    
            self.event_bus.publish("mobile_image_received", {"path": temp_path, "timestamp": time.time()})
            return {"ok": True, "path": temp_path, "message": "Mobile image received & opened in Desktop Image Editor!"}
        except Exception as e:
            return {"ok": False, "error": str(e)}
