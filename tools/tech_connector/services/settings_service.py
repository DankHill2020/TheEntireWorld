"""Settings persistence and component installation."""

import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

from tech_connector.services.credential_store import default_credential_store
from tech_connector.models.constants import (
    APP_DIR,
    APP_ROOT,
    DEFAULT_CONFIGS,
    DEFAULT_MODEL,
    KNOWLEDGE_DIR,
    SETTINGS_PATH,
)


_RELOCATABLE_SETTINGS = {"config", "model_cache_dir", "db_path", "index_cache_dir"}
_RESOURCE_PROFILE_VERSION = 2
_SECRET_SETTING_KEYS = frozenset(
    {
        "tech_connector_license_token",
        "github_token",
        "p4_passwd",
        "slack_webhook_url",
        "slack_bot_token",
        "discord_webhook_url",
        "discord_bot_token",
        "email_password",
        "atlassian_api_token",
        "mod_tech_labs_api_key",
        "openai_api_key",
        "anthropic_api_key",
        "gemini_api_key",
        "xai_api_key",
    }
)
_settings_io_lock = threading.RLock()
_last_settings_payload_text = ""
_secret_values_by_store: dict[tuple[str, str], dict[str, str]] = {}


def _credential_store_cache_key(store) -> tuple[str, str]:
    root = getattr(store, "root", None)
    identity = str(Path(root).expanduser()) if root is not None else str(id(store))
    return (f"{type(store).__module__}.{type(store).__qualname__}", identity)


def _relocate_legacy_app_path(value: object) -> object:
    """Map saved paths from the former package directory onto this checkout."""
    if not isinstance(value, str) or not value.strip():
        return value
    normalized = value.replace("\\", "/")
    lowered = normalized.lower()
    legacy_markers = (
        "/the_entire_world_ai_studio",
        "/tech connector core/_internal/tech_connector",
        "/tech connector + official tools bundle/_internal/tech_connector",
        "/tech connector/bin/tech_connector",
    )
    for marker in legacy_markers:
        if marker not in lowered:
            continue
        marker_index = lowered.index(marker)
        suffix = normalized[marker_index + len(marker) :].lstrip("/")
        return str(APP_ROOT / Path(suffix)) if suffix else str(APP_ROOT)
    return value


def _relocate_saved_settings(data: dict) -> dict:
    relocated = dict(data)
    for key in _RELOCATABLE_SETTINGS:
        if key in relocated:
            relocated[key] = _relocate_legacy_app_path(relocated[key])
    for list_key in ("extra_dirs", "tool_bundle_dirs"):
        values = relocated.get(list_key)
        if isinstance(values, list):
            relocated[list_key] = [
                _relocate_legacy_app_path(value) for value in values
            ]
    active_text = str(relocated.get("active_project") or "").strip()
    bundle_dirs = relocated.get("tool_bundle_dirs")
    if active_text and isinstance(bundle_dirs, list):
        try:
            active = Path(active_text).expanduser().resolve()
        except (OSError, RuntimeError):
            active = Path(active_text).expanduser()
        cleaned = []
        for value in bundle_dirs:
            try:
                candidate = Path(str(value)).expanduser().resolve()
            except (OSError, RuntimeError):
                candidate = Path(str(value)).expanduser()
            if candidate != active:
                cleaned.append(value)
        relocated["tool_bundle_dirs"] = cleaned
    return relocated


def _apply_resource_profile_migration(settings: dict, saved: dict) -> dict:
    """Move existing installs to lazy local-model startup once."""
    migrated = dict(settings)
    try:
        version = int(saved.get("resource_profile_version") or 0)
    except (TypeError, ValueError):
        version = 0
    if version < _RESOURCE_PROFILE_VERSION:
        migrated["ollama_lazy_start"] = True
        migrated["ollama_preload_on_startup"] = False
        migrated["ollama_unload_on_idle"] = True
        migrated["ollama_idle_unload_minutes"] = 10
        migrated["ollama_cleanup_model_processes_on_idle"] = True
        migrated["autostart_mcphost_on_startup"] = False
        migrated["ollama_preload_models"] = []
        migrated["resource_profile_version"] = _RESOURCE_PROFILE_VERSION
    return migrated


def best_config() -> str:
    for p in DEFAULT_CONFIGS:
        if Path(p).exists():
            return p
    return DEFAULT_CONFIGS[0]


def _write_settings_payload(data: dict) -> None:
    global _last_settings_payload_text
    payload = json.dumps(data, indent=2)
    with _settings_io_lock:
        if payload == _last_settings_payload_text and SETTINGS_PATH.exists():
            return
        APP_DIR.mkdir(parents=True, exist_ok=True)
        temporary = SETTINGS_PATH.with_suffix(".json.tmp")
        temporary.write_text(payload, encoding="utf-8")
        temporary.replace(SETTINGS_PATH)
        _last_settings_payload_text = payload


def _credential_store(store=None):
    return store if store is not None else default_credential_store(APP_DIR)


def load_settings(*, credential_store=None) -> dict:
    global _last_settings_payload_text
    defaults = {
        "extra_dirs": [],
        "multi_root_index_version": 0,
        "multi_root_index_pending": True,
        "tool_bundle_dirs": [],
        "first_run_complete": False,
        "model": DEFAULT_MODEL,
        "config": best_config(),
        "auto_index_on_first_run": True,
        "auto_approve_edit_plans": False,
        "dcc_native_transactions_enabled": True,
        "full_automation_mode": False,
        "maintenance_enabled": True,
        "maintenance_approval_mode": "ask_before_changes",
        "maintenance_web_research_enabled": True,
        "maintenance_web_research_requires_approval": True,
        "enable_live_sources": False,
        "dcc_scene_restore_policy": "ask",
        "dcc_transport_preferences": {},  # Missing host entries default to the Tech Connector bridge.
        "research_project_snapshot": True,
        "research_unreal_capabilities": True,
        "research_official_docs": True,
        "research_best_practices": False,
        # Authenticated one-time pairing makes LAN binding safe for the mobile client.
        "remote_mobile_host": "0.0.0.0",
        "remote_mobile_port": 8765,
        "remote_mobile_relay_enabled": True,
        "remote_mobile_relay_url": "https://theentireworld.net/v1/mobile-relay/index.php",
        "remote_mobile_apk_url": "https://theentireworld.net/downloads/TechConnector-Mobile.apk",
        "research_web_techniques": False,
        "research_github_examples": False,
        "research_compare_architectures": True,
        "research_generate_plan": True,
        "research_auto_implement": False,
        "allow_unreal_cpp_bridge": False,
        "ai_work_memory_enabled": True,
        "ai_work_memory_include_locked": True,
        "ai_work_memory_max_context_chars": 6000,
        "expert_memory_packet_enabled": True,
        "expert_memory_packet_max_chars": 3500,
        "expert_memory_max_experts": 4,
        "expert_memory_max_playbooks": 2,
        "expert_memory_max_work_items": 4,
        "active_project": "",
        "tools_project_dir": "",
        "custom_game_project_dir": False,
        "game_project_dir": "",
        "custom_art_source_dir": False,
        "art_source_dir": "",
        "unreal_uproject_path": "",
        "recent_projects": [],
        "model_source_mode": "auto_with_local_fallback",
        "code_prompt_mode": "auto",
        "code_prompt_scope": "auto",
        "code_prompt_depth": "balanced",
        "code_prompt_permission": "preview",
        "auto_select_openai_model_by_depth": True,
        "openai_reasoning_context": "all_turns",
        "openai_store_responses": True,
        "provider_model_catalog": {},
        "cloud_model_unavailable": False,
        "show_reasoning_summary": True,
        "show_activity_details": False,
        "multi_stage_reasoning_enabled": True,
        "multi_stage_reasoning_mode": "deterministic",
        "experts.default_mode": "observe",
        "experts.maya.node_editor.mode": "advise",
        "experts.maya.hypershade.mode": "observe",
        "experts.maya.rigging.mode": "advise",
        "experts.unreal.blueprint_graph.mode": "advise",
        "experts.unreal.control_rig.mode": "observe",
        "experts.pipeline.composition.mode": "advise",
        "experts.python.ui_integration.mode": "advise",
        "experts.python.testing_validation.mode": "advise",
        "experts.python.async_responsiveness.mode": "advise",
        "experts.python.index_search.mode": "advise",
        "experts.python.patch_application.mode": "advise",
        "simple_chat_responses": False,
        "prioritize_open_file_context": False,
        "pipeline_external_editor_path": "",
        "dcc_bridge_setup_seen": [],
        "auto_checkout_on_change": True,
        "external_tools_dir": "",
        "search_github_tools_when_composing": False,
        "tech_connector_require_login": True,
        "tech_connector_allow_offline_community": False,
        "tech_connector_account_email": "",
        "tech_connector_license_token": "",
        "tech_connector_commercial_use": True,
        "tos_accepted": False,
        "tos_version": "v2026.2",
        "telemetry_opt_in": False,
        "unreal_auto_snapshot_on_connect": False,
        "unreal_auto_reflect_on_connect": False,
        "github_username": "",
        "github_token": "",
        "p4_port": "",
        "p4_user": "",
        "p4_client": "",
        "p4_passwd": "",
        "notify_slack_enabled": False,
        "slack_webhook_url": "",
        "slack_bot_token": "",
        "slack_default_channel": "",
        "slack_channels": [],
        "slack_users": [],
        "notify_discord_enabled": False,
        "discord_webhook_url": "",
        "discord_username": "Tech Connector",
        "discord_bot_token": "",
        "discord_guild_id": "",
        "discord_default_channel": "",
        "discord_channels": [],
        "discord_users": [],
        "notify_email_enabled": False,
        "email_smtp_host": "smtp.gmail.com",
        "email_smtp_port": 587,
        "email_username": "",
        "email_password": "",
        "email_from": "",
        "email_to": "",
        "email_use_tls": True,
        "email_use_ssl": False,
        "atlassian_site_url": "",
        "atlassian_email": "",
        "atlassian_api_token": "",
        "jira_project_key": "",
        "jira_issue_type": "Task",
        "jira_projects": [],
        "confluence_space_id": "",
        "confluence_space_key": "",
        "confluence_parent_id": "",
        "confluence_spaces": [],
        "atlassian_users": [],
        "embedding_model": "nomic-embed-text:latest",
        "model_cache_dir": str(APP_ROOT / "data" / "model_cache"),
        "db_path": str(APP_ROOT / "data" / "ai_intel.db"),
        "daemon": {
            "auto_start": False,
            "poll_interval_seconds": 5
        },
        "ui": {
            "show_health_status": True,
            "enable_unreal_context_toggle": True
        },
        "editor_problems_visible": False,
        "mesh_painter_preferred_palette": [],
        "viewport_environment_texture": "",
        "viewport_environment_exposure": 1.0,
        "router_embed": "nomic-embed-text",
        "local_model_policy": "hardware_aware",
        "local_speed_target_tokens_per_second": 40.0,
        "local_quality_escalation_enabled": True,
        "project_edit_deep_local_enabled": True,
        "router_local_code": "qwen3.5:4b",
        "router_local_plan": "qwen3.5:4b",
        "project_edit_manager_model": "",
        "project_edit_contract_first_enabled": True,
        "router_local_deep": "qwen3.5:9b",
        "router_visual_media": "qwen3.5:4b",
        "router_fast_llm_model": "qwen3.5:4b",
        "ollama_keep_alive": "30m",
        "ollama_lazy_start": True,
        "ollama_preload_on_startup": False,
        "ollama_unload_on_idle": True,
        "ollama_idle_unload_minutes": 10,
        "ollama_cleanup_model_processes_on_idle": True,
        "autostart_mcphost_on_startup": False,
        "include_discovered_mcp_servers": True,
        "dcc_active_poll_interval_ms": 10000,
        "dcc_idle_poll_interval_ms": 30000,
        "continuous_project_context_enabled": True,
        "dcc_setup_cache_seconds": 300,
        "dcc_preferred_session_keys": {},
        "dcc_plan_first_enabled": True,
        "dcc_compact_planning_enabled": True,
        "dcc_literal_planning_enabled": True,
        "ollama_num_thread": max(1, min(8, (os.cpu_count() or 4) - 2)),
        "ollama_num_gpu": "",
        "ollama_adaptive_placement": True,
        "ollama_temperature": 0.2,
        "llm_queue_max_pending": 32,
        "llm_local_queue_max_pending": 32,
        "llm_cloud_queue_max_pending": 64,
        "llm_local_max_concurrent": 1,
        "llm_cloud_max_concurrent": 4,
        "llm_queue_aging_seconds": 15.0,
        "llm_planning_mode": "fast_first",
        "deep_route_scope": "engine_complex_only",
        "deep_code_complexity_threshold": 7,
        "allow_30b_deep_route": False,
        "semantic_intent_model": "qwen3.5:4b",
        "semantic_verifier_model": "qwen3.5:4b",
        "semantic_alignment_model": "qwen3.5:4b",
        "causal_repair_model": "qwen3.5:4b",
        "fast_general_model": "qwen3.5:4b",
        "visual_media_model": "qwen3.5:4b",
        "fast_code_model": "qwen3.5:4b",
        "fallback_general_model": "qwen3.5:4b",
        "fallback_semantic_intent_model": "qwen3.5:4b",
        "fallback_code_model": "qwen3.5:4b",
        "ollama_preload_models": [],
        "custom_model_mappings": {},
        "custom_provider_function_bindings": {},
        "github_ingest_provider_module": "default",
        "code_intel_provider_module": "default",
        "cognitive_routing_provider_module": "default",
        "planning_provider_module": "default",
        "vcs_provider_module": "default",
        "custom_dcc_packages": [],
        "custom_dcc_adapters": {},
        "custom_dcc_bridges": {},
        "github_ingest_provider_type": "default",
        "mod_tech_labs_api_key": "",
        "mod_tech_labs_workflow_id": "",
        "openai_api_key": "",
        "anthropic_api_key": "",
        "gemini_api_key": "",
        "xai_api_key": "",
        "provider_executables": {},
        "cloud_provider_model": "openai:gpt-6.1-sol",
        "asset_optimizer_provider_module": "default",
        "use_websocket_bridge": False,
        "chatbot_provider_module": "default",
        "skip_splash_video": False,
        "tutorial_guidance_sections": {
            "understood": True,
            "approach": True,
            "now": True,
            "steps": True,
            "links": True,
            "references": True,
            "tools": True,
            "risks": True,
        },
        "window_state": {},
    }
    if SETTINGS_PATH.exists():
        try:
            saved_payload = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            data = _relocate_saved_settings(saved_payload)
            store = _credential_store(credential_store)
            migrated = data != saved_payload
            for key in _SECRET_SETTING_KEYS:
                plaintext_value = str(data.pop(key, "") or "")
                if plaintext_value:
                    store.save(key, plaintext_value)
                    migrated = True
            if migrated:
                _write_settings_payload(data)
            cfg_path = data.get("config")
            if cfg_path and not Path(cfg_path).exists():
                data["config"] = best_config()
            merged = dict(defaults)
            merged.update(data)
            merged = _apply_resource_profile_migration(merged, data)
            try:
                indexed_scope_version = int(data.get("multi_root_index_version") or 0)
            except (TypeError, ValueError):
                indexed_scope_version = 0
            if indexed_scope_version < 1:
                merged["multi_root_index_pending"] = True
            loaded_secrets = {
                key: str(store.load(key) or "")
                for key in _SECRET_SETTING_KEYS
            }
            merged.update(loaded_secrets)
            with _settings_io_lock:
                _secret_values_by_store[
                    _credential_store_cache_key(store)
                ] = dict(loaded_secrets)
                _last_settings_payload_text = json.dumps(data, indent=2)
            legacy_model_defaults = {
                "router_local_plan": {"qwen3:4b-instruct": "qwen3.5:4b"},
                "router_local_deep": {"qwen3:4b-instruct": "qwen3.5:9b"},
                "router_visual_media": {"qwen3:4b-instruct": "qwen3.5:4b"},
                "router_fast_llm_model": {"qwen3:4b-instruct": "qwen3.5:4b"},
                "semantic_intent_model": {"qwen3:4b-instruct": "qwen3.5:4b"},
                "semantic_verifier_model": {"qwen3:4b-instruct": "qwen3.5:4b"},
                "semantic_alignment_model": {"qwen3:4b-instruct": "qwen3.5:4b"},
                "causal_repair_model": {"qwen3:4b-instruct": "qwen3.5:4b"},
                "fast_general_model": {"qwen3:4b-instruct": "qwen3.5:4b"},
                "visual_media_model": {"qwen3:4b-instruct": "qwen3.5:4b"},
                "fallback_general_model": {"qwen3:4b-instruct": "qwen3.5:4b"},
                "fallback_semantic_intent_model": {"qwen3:4b-instruct": "qwen3.5:4b"},
            }
            for key, replacements in legacy_model_defaults.items():
                current = str(merged.get(key, "") or "").strip()
                if current in replacements:
                    merged[key] = replacements[current]
            return merged
        except Exception:
            pass
    store = _credential_store(credential_store)
    loaded_secrets = {
        key: str(store.load(key) or "")
        for key in _SECRET_SETTING_KEYS
    }
    defaults.update(loaded_secrets)
    with _settings_io_lock:
        _secret_values_by_store[
            _credential_store_cache_key(store)
        ] = dict(loaded_secrets)
    return defaults


def save_settings(data: dict, *, credential_store=None) -> None:
    sanitized = dict(data)
    supplied_secrets: dict[str, str] = {}
    for key in _SECRET_SETTING_KEYS:
        if key not in sanitized:
            continue
        supplied_secrets[key] = str(sanitized.pop(key) or "")
    store = _credential_store(credential_store)
    store_key = _credential_store_cache_key(store)
    with _settings_io_lock:
        known_secrets = _secret_values_by_store.setdefault(store_key, {})
        changed_secrets = {
            key: value
            for key, value in supplied_secrets.items()
            if known_secrets.get(key) != value
        }
    if changed_secrets:
        with _settings_io_lock:
            for key, value in changed_secrets.items():
                if value:
                    store.save(key, value)
                else:
                    store.delete(key)
                known_secrets[key] = value
    _write_settings_payload(sanitized)


def install_components_to_tools() -> None:
    """Ensure the canonical in-package knowledge component directory exists."""
    KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)


def resolve_mcp_python_command() -> str:
    """Return a Python executable that can import the packaged FastMCP runtime."""
    override = str(os.environ.get("TECH_CONNECTOR_MCP_PYTHON", "") or "").strip()
    local_app_data = Path(os.environ.get("LOCALAPPDATA", "")) if os.environ.get("LOCALAPPDATA") else None
    candidates = [Path(override)] if override else []
    virtual_environment = str(os.environ.get("VIRTUAL_ENV", "") or "").strip()
    if virtual_environment:
        candidates.append(Path(virtual_environment) / "Scripts" / "python.exe")
    candidates.extend((
        APP_ROOT.parent / ".venv" / "Scripts" / "python.exe",
        APP_ROOT / ".venv" / "Scripts" / "python.exe",
    ))
    if local_app_data is not None:
        candidates.extend(
            local_app_data / "Programs" / "Python" / version / "python.exe"
            for version in ("Python314", "Python313", "Python312", "Python311", "Python310")
        )
    discovered = ""
    for command in ("python3.14", "python"):
        resolved = shutil.which(command)
        if resolved:
            candidates.append(Path(resolved))
            if not discovered:
                discovered = resolved

    seen: set[str] = set()
    for candidate in candidates:
        path = str(candidate.expanduser())
        normalized = os.path.normcase(os.path.abspath(path))
        if normalized in seen or not candidate.is_file():
            continue
        seen.add(normalized)
        try:
            probe = subprocess.run(
                [path, "-c", "from fastmcp import FastMCP; FastMCP('TechConnectorRuntimeProbe')"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5.0,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if probe.returncode == 0:
            return path
    return override or discovered or "python"


def managed_host_mcp_server_specs() -> dict[str, dict]:
    """Return repo-owned MCP sidecars generated from the shared host facade."""
    from tech_connector.services.host_mcp_facade_service import MCP_HOSTS

    server = APP_ROOT / "bridges" / "host_mcp_server.py"
    python_command = resolve_mcp_python_command()
    hosts = tuple(host for host in MCP_HOSTS if host != "unreal")
    return {
        host: {
            "type": "stdio",
            "command": python_command,
            "args": [str(server), "--host", host],
        }
        for host in hosts
        if server.exists()
    }


def update_mcp_config(config_path=None) -> str:
    """Restore managed MCP definitions in the selected config and preserve custom servers."""
    import stat

    cfg = (
        Path(config_path).expanduser()
        if config_path
        else APP_ROOT / "knowledge" / "mcp_unreal_maya_knowledge_config.json"
    )
    if cfg.exists():
        try:
            shutil.copy2(cfg, Path(str(cfg) + ".bak"))
        except Exception:
            pass

    if cfg.exists():
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
        except Exception:
            data = {"mcpServers": {}}
    else:
        data = {"mcpServers": {}}

    servers = data.setdefault("mcpServers", {})
    python_command = resolve_mcp_python_command()
    from tech_connector.services.vendor_mcp_service import (
        OFFICIAL_VENDOR_MCP_SERVER_NAMES,
        official_vendor_mcp_server_specs,
    )

    from tech_connector.services.host_mcp_facade_service import MCP_HOSTS

    for managed_name in (
        "knowledge", *MCP_HOSTS, "unrealgenai", "ludus-mcp",
        *sorted(OFFICIAL_VENDOR_MCP_SERVER_NAMES),
    ):
        servers.pop(managed_name, None)

    servers["knowledge"] = {
        "type": "stdio",
        "command": python_command,
        "args": [str(APP_ROOT / "knowledge" / "knowledge_mcp_server_v2.py")],
    }
    servers.update(managed_host_mcp_server_specs())
    servers.update(official_vendor_mcp_server_specs(python_command=python_command))
    unreal_server = APP_ROOT / "bridges" / "unreal" / "unreal_mcp_server.py"
    if unreal_server.exists():
        servers["unreal"] = {
            "type": "stdio",
            "command": python_command,
            "args": [str(unreal_server)],
        }
    if str(os.environ.get("TECH_CONNECTOR_ENABLE_LUDUS_MCP", "")).strip().casefold() in {"1", "true", "yes", "on"}:
        servers["ludus-mcp"] = {
            "type": "stdio",
            "command": "npx",
            "args": ["-y", "mcp-remote", "https://mcp.ludusengine.com/mcp"],
        }

    cfg.parent.mkdir(parents=True, exist_ok=True)
    if cfg.exists():
        try:
            os.chmod(cfg, stat.S_IWRITE)
        except Exception:
            pass
    cfg.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return str(cfg)
