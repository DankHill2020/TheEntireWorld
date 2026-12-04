"""Built-in, bounded repair providers for recurring Tech Connector failures."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from tech_connector.services.maintenance_service import (
    MaintenanceIncident,
    MaintenanceService,
    RepairRecipe,
    RepairRisk,
)


def _ensure_recipe(service: MaintenanceService, **values: Any) -> None:
    recipe_id = str(values["recipe_id"])
    existing = next((item for item in service.recipes if item.recipe_id == recipe_id), None)
    canonical = RepairRecipe(**values)
    if existing is not None:
        canonical.success_count = existing.success_count
        canonical.failure_count = existing.failure_count
        canonical.confidence = existing.confidence
        canonical.last_validated_environment = dict(existing.last_validated_environment)
        canonical.created_at = existing.created_at
        comparable_existing = existing.to_dict()
        comparable_canonical = canonical.to_dict()
        for key in ("schema", "updated_at"):
            comparable_existing.pop(key, None)
            comparable_canonical.pop(key, None)
        if comparable_existing == comparable_canonical:
            return
    service.register_recipe(canonical)


def register_builtin_maintenance_providers(
    service: MaintenanceService, command_service: Any,
) -> dict[str, Any]:
    """Register real providers while preserving learned recipe outcomes."""

    app_service = getattr(command_service, "app_service", None)

    def index_checkpoint(_incident: MaintenanceIncident, _recipe: RepairRecipe) -> dict[str, Any]:
        return {"existing_jobs": [row["job_id"] for row in command_service.job_store.list_jobs(100)]}

    def index_apply(
        _incident: MaintenanceIncident, _recipe: RepairRecipe, _checkpoint: Any,
    ) -> dict[str, Any]:
        result = command_service.refresh_project_library_index(full=False)
        job = dict(result.get("job") or {})
        if isinstance(_checkpoint, dict):
            _checkpoint["repair_job_id"] = job.get("job_id") or ""
        return {
            "ok": bool(result.get("ok")),
            "pending": bool(result.get("ok")),
            "job_id": job.get("job_id") or "",
            "validation_token": job.get("job_id") or "",
            "error": result.get("error") or "",
        }

    def index_rollback(
        _incident: MaintenanceIncident, _recipe: RepairRecipe, checkpoint: Any,
    ) -> dict[str, Any]:
        job_id = str(dict(checkpoint or {}).get("repair_job_id") or "")
        cancelled = bool(job_id and command_service.job_store.cancel(job_id))
        return {"ok": True, "cancelled_job": job_id if cancelled else ""}

    service.register_executor(
        "builtin.project_index.refresh", index_apply,
        checkpoint=index_checkpoint, rollback=index_rollback,
    )
    _ensure_recipe(
        service,
        recipe_id="builtin.project_index.refresh.v1",
        title="Refresh the project index",
        subsystem="project*",
        error_type="*index*failed*",
        executor_id="builtin.project_index.refresh",
        summary="Queue a bounded refresh of approved project roots and validate the actual worker result.",
        risk=RepairRisk.SAFE_REVERSIBLE.value,
        reversible=True,
        checkpoint_required=True,
        validation_required=True,
    )
    _ensure_recipe(
        service,
        recipe_id="builtin.host_bridge.refresh_context.v1",
        title="Recheck the active application bridge",
        subsystem="*_bridge",
        error_type="*",
        executor_id="builtin.dcc.refresh_context",
        summary="Requery the identified host bridge without editing the open scene.",
        risk=RepairRisk.READ_ONLY.value,
        reversible=True,
        checkpoint_required=True,
        validation_required=True,
    )

    def ollama_apply(
        _incident: MaintenanceIncident, _recipe: RepairRecipe, _checkpoint: Any,
    ) -> dict[str, Any]:
        from tech_connector.services.ollama_service import ensure_ollama_server

        ok, message = ensure_ollama_server(wait_seconds=8)
        return {"ok": bool(ok), "message": str(message)}

    def ollama_validate(
        _incident: MaintenanceIncident, _recipe: RepairRecipe, _result: Mapping[str, Any],
    ) -> dict[str, Any]:
        from tech_connector.services.ollama_service import is_ollama_running

        ok = bool(is_ollama_running(timeout=1))
        return {"ok": ok, "error": "The local model server is still unavailable." if not ok else ""}

    service.register_executor(
        "builtin.local_model.ensure_server", ollama_apply, validate=ollama_validate,
    )
    for recipe_id, subsystem in (
        ("builtin.local_model.ensure_server.v1", "local_model*"),
        ("builtin.ollama.ensure_server.v1", "ollama*"),
    ):
        _ensure_recipe(
            service,
            recipe_id=recipe_id,
            title="Start the configured local model service",
            subsystem=subsystem,
            error_type="*",
            executor_id="builtin.local_model.ensure_server",
            summary="Start Ollama when configured and confirm its local API becomes reachable.",
            risk=RepairRisk.ELEVATED.value,
            reversible=False,
            checkpoint_required=False,
            validation_required=True,
        )

    def mcp_checkpoint(_incident: MaintenanceIncident, _recipe: RepairRecipe) -> dict[str, Any]:
        bridge = getattr(app_service, "bridge", None)
        running = bool(getattr(bridge, "running", False))
        settings = dict(getattr(app_service, "settings", {}) or {})
        window = getattr(command_service, "desktop_window", None)
        model = ""
        config = ""
        use_pty = bool(getattr(app_service, "mcphost_use_pty", False))
        try:
            if window is not None:
                model = str(window.selected_mcphost_model() or "")
                config = str(window.config_box.currentText().strip())
                use_pty = bool(window.use_pty_checkbox.isChecked())
        except Exception:
            model = ""
            config = ""
        return {
            "running": running,
            "model": model or str(settings.get("model") or ""),
            "config": config or str(settings.get("config") or ""),
            "use_pty": use_pty,
        }

    def mcp_apply(
        _incident: MaintenanceIncident, _recipe: RepairRecipe, checkpoint: Any,
    ) -> dict[str, Any]:
        if app_service is None:
            return {"ok": False, "error": "Application service is unavailable."}
        state = dict(checkpoint or {})
        app_service.stop_mcphost()
        ok, command, error = app_service.start_mcphost(
            state.get("model") or str(getattr(app_service, "settings", {}).get("model") or ""),
            state.get("config") or "",
            bool(state.get("use_pty", False)),
        )
        return {"ok": bool(ok), "command": command, "error": error}

    def mcp_validate(
        _incident: MaintenanceIncident, _recipe: RepairRecipe, result: Mapping[str, Any],
    ) -> dict[str, Any]:
        bridge = getattr(app_service, "bridge", None)
        ok = bool(result.get("ok")) and bool(getattr(bridge, "running", False))
        return {"ok": ok, "health": app_service.get_health_check() if app_service else "unavailable"}

    service.register_executor(
        "builtin.mcphost.restart", mcp_apply, checkpoint=mcp_checkpoint, validate=mcp_validate,
    )
    _ensure_recipe(
        service,
        recipe_id="builtin.mcphost.restart.v1",
        title="Restart the MCP host",
        subsystem="mcp*",
        error_type="*",
        executor_id="builtin.mcphost.restart",
        summary="Restart the configured MCP host and verify the bridge health response.",
        risk=RepairRisk.ELEVATED.value,
        reversible=False,
        checkpoint_required=True,
        validation_required=True,
    )

    def pie_checkpoint(_incident: MaintenanceIncident, _recipe: RepairRecipe) -> dict[str, Any]:
        window = getattr(command_service, "desktop_window", None)
        session = getattr(window, "_tc_pie_session", None) if window is not None else None
        running = bool(session is not None and session.process.poll() is None)
        return {
            "running": running,
            "scene": str(getattr(window, "settings", {}).get("last_tc_player_scene") or "")
            if window is not None else "",
        }

    def pie_apply(
        _incident: MaintenanceIncident, _recipe: RepairRecipe, _checkpoint: Any,
    ) -> dict[str, Any]:
        window = getattr(command_service, "desktop_window", None)
        if window is None:
            return {"ok": False, "error": "Desktop engine workspace is unavailable."}
        session = getattr(window, "_tc_pie_session", None)
        if session is None or session.process.poll() is not None:
            return {"ok": True, "already_stopped": True}
        return {"ok": bool(window.stop_tc_play_in_editor())}

    def pie_validate(
        _incident: MaintenanceIncident, _recipe: RepairRecipe, _result: Mapping[str, Any],
    ) -> dict[str, Any]:
        window = getattr(command_service, "desktop_window", None)
        session = getattr(window, "_tc_pie_session", None) if window is not None else None
        stopped = session is None or session.process.poll() is not None
        return {"ok": stopped, "error": "Play In Editor is still running." if not stopped else ""}

    def pie_rollback(
        _incident: MaintenanceIncident, _recipe: RepairRecipe, checkpoint: Any,
    ) -> dict[str, Any]:
        state = dict(checkpoint or {})
        window = getattr(command_service, "desktop_window", None)
        scene = str(state.get("scene") or "")
        if not state.get("running"):
            return {"ok": True, "restart_needed": False}
        if window is None or not scene or not Path(scene).is_file():
            return {"ok": False, "error": "The previous PIE scene cannot be restored."}
        return {"ok": bool(window.restart_tc_play_in_editor(scene)), "scene": scene}

    service.register_executor(
        "builtin.pie.stop_hung_session", pie_apply,
        checkpoint=pie_checkpoint, validate=pie_validate, rollback=pie_rollback,
    )
    _ensure_recipe(
        service,
        recipe_id="builtin.pie.stop_hung_session.v1",
        title="Stop a hung Play In Editor session",
        subsystem="pie*",
        error_type="*",
        executor_id="builtin.pie.stop_hung_session",
        summary="Stop only the active native player process and preserve the saved scene for rollback.",
        risk=RepairRisk.SAFE_REVERSIBLE.value,
        reversible=True,
        checkpoint_required=True,
        validation_required=True,
    )

    def editor_checkpoint(_incident: MaintenanceIncident, _recipe: RepairRecipe) -> dict[str, Any]:
        window = getattr(command_service, "desktop_window", None)
        return {"path": str(getattr(window, "current_file_path", "") or "")}

    def editor_apply(
        _incident: MaintenanceIncident, _recipe: RepairRecipe, _checkpoint: Any,
    ) -> dict[str, Any]:
        window = getattr(command_service, "desktop_window", None)
        if window is None or not hasattr(window, "schedule_editor_structure_refresh"):
            return {"ok": False, "error": "Desktop editor is unavailable."}
        window.schedule_editor_structure_refresh()
        return {"ok": True, "scheduled": True}

    service.register_executor(
        "builtin.editor.refresh_state", editor_apply,
        checkpoint=editor_checkpoint,
        validate=lambda _incident, _recipe, result: {"ok": bool(result.get("scheduled"))},
        rollback=lambda _incident, _recipe, _checkpoint: {"ok": True},
    )
    _ensure_recipe(
        service,
        recipe_id="builtin.editor.refresh_state.v1",
        title="Refresh the current editor outline",
        subsystem="editor*",
        error_type="*stale*",
        executor_id="builtin.editor.refresh_state",
        summary="Coalesce a non-blocking refresh of the active file outline without changing file contents.",
        risk=RepairRisk.READ_ONLY.value,
        reversible=True,
        checkpoint_required=True,
        validation_required=True,
    )

    def dcc_checkpoint(_incident: MaintenanceIncident, _recipe: RepairRecipe) -> dict[str, Any]:
        router = getattr(app_service, "command_router", None)
        return {"cached_context": str(getattr(router, "_active_dcc_context_cache", "") or "")}

    def dcc_apply(
        incident: MaintenanceIncident, _recipe: RepairRecipe, _checkpoint: Any,
    ) -> dict[str, Any]:
        router = getattr(app_service, "command_router", None)
        if router is None:
            return {"ok": False, "error": "DCC command router is unavailable."}
        event_payload = dict(dict(incident.context.get("event") or {}).get("payload") or {})
        host = str(
            incident.context.get("host")
            or event_payload.get("host")
            or incident.subsystem.removesuffix("_bridge")
            or incident.environment.get("application")
            or ""
        ).casefold()
        host = {"3ds max": "3dsmax", "unreal engine": "unreal"}.get(host, host)
        if not host:
            return {"ok": False, "error": "The failing DCC host was not identified."}
        snapshot = str(router.dcc_context_snapshot(host) or "")
        connected = bool(snapshot) and "not connected" not in snapshot.casefold() and "failed" not in snapshot.casefold()
        return {"ok": connected, "host": host, "snapshot": snapshot}

    service.register_executor(
        "builtin.dcc.refresh_context", dcc_apply,
        checkpoint=dcc_checkpoint,
        validate=lambda _incident, _recipe, result: {
            "ok": bool(result.get("ok")), "host": result.get("host") or "",
        },
        rollback=lambda _incident, _recipe, _checkpoint: {"ok": True},
    )
    _ensure_recipe(
        service,
        recipe_id="builtin.dcc.refresh_context.v1",
        title="Recheck the active DCC bridge",
        subsystem="dcc*",
        error_type="*",
        executor_id="builtin.dcc.refresh_context",
        summary="Requery the identified host bridge without editing the open scene.",
        risk=RepairRisk.READ_ONLY.value,
        reversible=True,
        checkpoint_required=True,
        validation_required=True,
    )

    def packaging_apply(
        incident: MaintenanceIncident, _recipe: RepairRecipe, _checkpoint: Any,
    ) -> dict[str, Any]:
        from tech_connector.packaging.stage_package import validate_staged_package

        package_path = str(
            incident.context.get("package_path")
            or incident.context.get("staged_path")
            or incident.context.get("output_path")
            or ""
        )
        if not package_path:
            return {"ok": False, "error": "The packaging failure did not identify a staged package path."}
        root = Path(package_path).expanduser().resolve()
        if not root.is_dir():
            return {"ok": False, "error": f"The staged package no longer exists: {root}"}
        validate_staged_package(root)
        return {"ok": True, "package_path": str(root), "validated": True}

    service.register_executor(
        "builtin.packaging.revalidate", packaging_apply,
        checkpoint=lambda _incident, _recipe: {},
        validate=lambda _incident, _recipe, result: {"ok": bool(result.get("validated"))},
        rollback=lambda _incident, _recipe, _checkpoint: {"ok": True},
    )
    _ensure_recipe(
        service,
        recipe_id="builtin.packaging.revalidate.v1",
        title="Revalidate the staged package",
        subsystem="packag*",
        error_type="*",
        executor_id="builtin.packaging.revalidate",
        summary="Rerun the fail-closed package integrity, secret, legal, and required-file checks.",
        risk=RepairRisk.READ_ONLY.value,
        reversible=True,
        checkpoint_required=True,
        validation_required=True,
    )

    def release_apply(
        _incident: MaintenanceIncident, _recipe: RepairRecipe, _checkpoint: Any,
    ) -> dict[str, Any]:
        from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
        from tech_connector.game_engine.integration.launch_readiness_service import (
            audit_launch_readiness,
        )

        source_root = Path(__file__).resolve().parents[2]
        editor_api = TCEditorAPI(source_root)
        report = audit_launch_readiness(source_root, editor_api=editor_api, production=False)
        return {
            "ok": report.get("status") == "launch_ready",
            "status": report.get("status") or "blocked",
            "blocking_gates": list(report.get("blocking_gates") or ()),
            "report": report,
            "error": (
                "Release blockers remain: " + ", ".join(report.get("blocking_gates") or ())
                if report.get("status") != "launch_ready" else ""
            ),
        }

    service.register_executor(
        "builtin.release.reaudit", release_apply,
        checkpoint=lambda _incident, _recipe: {},
        validate=lambda _incident, _recipe, result: {
            "ok": result.get("status") == "launch_ready",
            "blocking_gates": list(result.get("blocking_gates") or ()),
        },
        rollback=lambda _incident, _recipe, _checkpoint: {"ok": True},
    )
    _ensure_recipe(
        service,
        recipe_id="builtin.release.reaudit.v1",
        title="Re-audit release blockers",
        subsystem="release*",
        error_type="*",
        executor_id="builtin.release.reaudit",
        summary="Rerun every code-solvable launch gate and keep the incident open until all gates pass.",
        risk=RepairRisk.READ_ONLY.value,
        reversible=True,
        checkpoint_required=True,
        validation_required=True,
    )

    return {
        "ok": True,
        "executor_count": 8,
        "recipe_count": len(service.recipes),
    }


__all__ = ["register_builtin_maintenance_providers"]
