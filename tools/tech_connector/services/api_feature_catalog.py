"""Register the features and adapters available to one connected API instance."""

from __future__ import annotations

import re
from typing import Any, Callable


def register_api_features(api: Any, add: Callable[..., None]) -> None:
    """Bind the public namespaces to the current API instance."""
    add(
        "api.discovery",
        "api",
        "Search features and inspect callable operation signatures before invocation.",
        {
            "search": api.features.search,
            "describe": api.features.describe,
            "manifest": api.features.manifest,
        },
        lifecycle_stage="discovery",
    )
    add(
        "api.surface",
        "api",
        "List every supported public namespace operation and its signature.",
        {"list": api.surface},
        lifecycle_stage="discovery",
    )
    add(
        "reasoning.runtime",
        "reasoning",
        "Shared request preparation, reasoning, routing, and response runtime.",
        {
            "snapshot": api.reasoning.snapshot,
            "prepare": api.reasoning.prepare,
            "run": api.reasoning.run,
            "run_chain": api.reasoning.run_chain,
        },
        dependencies=("runtime.context", "runtime.validation"),
        lifecycle_stage="orchestration",
    )
    add(
        "ai.generate",
        "models",
        "List models, preview routing, and generate through one provider-neutral API.",
        {
            "models": api.ai.models,
            "local_recommendation": api.ai.local_recommendation,
            "benchmark_local": api.ai.benchmark_local,
            "route": api.ai.route,
            "generate": api.ai.generate,
        },
        dependencies=("reasoning.runtime",),
        lifecycle_stage="generation",
    )
    add(
        "reasoning.tools",
        "reasoning",
        "Registered runtime tool discovery and approval-aware execution.",
        {
            "list": api.reasoning.tools,
            "execute": api.reasoning.execute_tool,
        },
        permissions=("explicit_approval_for_mutation",),
        lifecycle_stage="execution",
    )
    add(
        "llm.queue",
        "reasoning",
        "Provider-aware LLM scheduling telemetry and targeted cancellation.",
        {
            "status": api.llm_queue_status,
            "cancel": api.cancel_llm_request,
        },
        dependencies=("reasoning.runtime",),
        lifecycle_stage="orchestration",
    )
    add(
        "planning.action_graph",
        "planning",
        "Natural-language action graph planning and execution.",
        {
            "plan": api.plan_prompt,
            "plan_development": api.plan_development,
            "build_development": api.build_development,
            "plan_development_project": api.plan_development_project,
            "plan_development_part": api.plan_development_part,
            "plan_playable_game": api.plan_playable_game,
            "build_playable_game": api.build_playable_game,
            "execute": api.execute_action_graph,
        },
        lifecycle_stage="planning",
    )
    add(
        "planning.prompt_chain",
        "planning",
        "Sequential prompt-chain planning and execution.",
        {
            "plan": api.plan_prompt_chain,
            "execute": api.execute_prompt_chain,
        },
        lifecycle_stage="planning",
    )
    add(
        "code.pipeline_generation",
        "code",
        "Generate pipeline Python from a planned prompt.",
        {"generate": api.generate_pipeline_from_prompt},
        dependencies=("planning.action_graph",),
        lifecycle_stage="generation",
    )
    add(
        "execution.python",
        "execution",
        "Execute an approved normal-Python callable.",
        {"call": api._invoke_python_feature},
        permissions=("official_api_access",),
        lifecycle_stage="execution",
    )
    add(
        "execution.dcc",
        "execution",
        "Execute a DCC callable through its host bridge.",
        {"call": api._invoke_dcc_feature},
        permissions=("official_api_access", "connected_dcc_bridge"),
        lifecycle_stage="execution",
    )
    add(
        "execution.game_engine",
        "execution",
        "Drive game-engine authoring, runtime setup, and graph execution in Kingdom.",
        {
            "access_contract": api.kingdom.access_contract,
            "editor_capabilities": api.kingdom.editor_capabilities,
            "capability_report": api.kingdom.capability_report,
            "competitive_readiness_report": api.kingdom.competitive_readiness_report,
            "editor_describe": api.kingdom.editor_describe,
            "editor_call": api.kingdom.editor_call,
            "configure_runtime": api.kingdom.configure_runtime,
            "create_effect": api.kingdom.create_effect,
            "update_running_game": api.kingdom.update_running_game,
            "plan_playtest": api.kingdom.plan_playtest,
            "create_character": api.kingdom.create_character,
            "decide_character": api.kingdom.decide_character,
            "execute_world_intelligence": api.kingdom.execute_world_intelligence,
            "create_game_experience": api.kingdom.create_game_experience,
            "validate_game_experience": api.kingdom.validate_game_experience,
            "create_presentation": api.kingdom.create_presentation,
            "preview_presentation": api.kingdom.preview_presentation,
            "graph_to_code": api.kingdom.graph_to_code,
            "code_to_graph": api.kingdom.code_to_graph,
            "compile_graph": api.kingdom.compile_graph,
            "execute_graph": api.kingdom.execute_graph,
            "create_graph_runtime": api.kingdom.create_graph_runtime,
        },
        permissions=("official_api_access",),
        lifecycle_stage="execution",
        source="tech_connector.game_engine.runtime.tc_engine_api.engine",
    )
    add(
        "execution.scene_viewer",
        "execution",
        "Issue commands against the active scene viewer session and route adaptive scene graph operations.",
        {
            "commands": api.garden.commands,
            "route": api.garden.route,
            "execute": api.garden.execute_active,
            "target": api.garden.target,
            "target_from_proxy": api.garden.target_from_proxy,
            "active_viewer": api.garden.active_viewer,
            "register_active_viewer": api.garden.register_active_viewer,
            "unregister_active_viewer": api.garden.unregister_active_viewer,
        },
        permissions=("official_api_access", "connected_viewer_bridge"),
        lifecycle_stage="execution",
        source="tech_connector.viewer_cmds",
    )
    add(
        "interaction.image_editor",
        "interaction",
        "Capture DCC viewport buffers, open/save image documents, and launch Ophanim tabs.",
        {
            "capture_viewport": api.ophanim.capture_viewport,
            "open_image": api.ophanim.open_image,
            "capture_and_open": api.ophanim.capture_and_open,
        },
        permissions=("official_api_access",),
        lifecycle_stage="interaction",
        source="tech_connector.ui.image_editor_widget",
    )
    add(
        "interaction.ui",
        "interaction",
        "Execute desktop UI actions by name, stream the mirrored action catalog, and call discovered actions directly.",
        api.ui.feature_handlers(),
        permissions=("official_api_access",),
        lifecycle_stage="interaction",
        source="tech_connector.api",
    )
    add(
        "intelligence.dcc_catalog",
        "intelligence",
        "Discover current DCC API aliases and indexed functions.",
        {
            "catalog": api.dcc.catalog,
            "aliases": api.dcc.aliases,
        },
        lifecycle_stage="evidence",
    )
    add(
        "integrations.connected_services",
        "integrations",
        "Inspect connected applications, resolve smart references, discover live targets, and dispatch approved integration actions.",
        {
            "status": api.integrations.status,
            "jira_task_context": api.integrations.jira_task_context,
            "jira_tasks": api.integrations.jira_tasks,
            "applications": api.integrations.applications,
            "suggest": api.integrations.suggest,
            "resolve": api.integrations.resolve,
            "targets": api.integrations.targets,
            "oauth_url": api.integrations.oauth_url,
            "dispatch": api.integrations.dispatch,
        },
        permissions=("official_api_access", "explicit_approval_for_mutation"),
        lifecycle_stage="integration",
        source="tech_connector.api.IntegrationsAPINamespace",
    )
    add(
        "api.license",
        "api",
        "Inspect the current API entitlement.",
        {"status": api.verify_license},
        lifecycle_stage="access",
    )


def register_internal_features(add: Callable[..., None]) -> None:
    """List features managed by existing workflows and internal services."""
    owned_features = (
        (
            "prompt.stage_quality",
            "prompt",
            "Audit understanding, routing, and plan quality before generation.",
            "reasoning.runtime",
            "planning",
            "tech_connector.services.prompt.prompt_stage_quality_service.audit_prompt_stage_quality",
        ),
        (
            "planning.implementation_contract",
            "planning",
            "Enrich and verify per-symbol implementation plans and cross-file interfaces.",
            "code.project_edit_workflow",
            "planning",
            "tech_connector.services.implementation_plan_quality_service.enrich_implementation_plan",
        ),
        (
            "code.project_edit_workflow",
            "code",
            "Generate and converge one or many project files through scoped validation.",
            "reasoning.runtime",
            "generation",
            "tech_connector.services.project_edit_workflow_service.run_multi_file_project_edit_workflow",
        ),
        (
            "quality.project_edit_passes",
            "quality",
            "Run separate syntax, import, API, signal, dead-code, behavior, and final checks.",
            "code.project_edit_workflow",
            "validation",
            "tech_connector.services.project_edit_workflow_service",
        ),
        (
            "intelligence.project_index",
            "intelligence",
            "Maintain exact project-index updates and project-aware search evidence.",
            "reasoning.runtime",
            "evidence",
            "tech_connector.services.project_service.queue_project_index_updates",
        ),
        (
            "models.provider_routing",
            "models",
            "Resolve local or login-backed model providers and route inference.",
            "reasoning.runtime",
            "routing",
            "tech_connector.services.llm_router_service.resolve_llm_provider_route",
        ),
        (
            "models.inference_telemetry",
            "models",
            "Capture prompt, first-token, generation, token, and throughput metrics.",
            "reasoning.runtime",
            "telemetry",
            "tech_connector.services.llm_router_service.pop_last_inference_metrics",
        ),
        (
            "execution.adaptive_goals",
            "execution",
            "Track per-goal evidence, confidence, predictions, and observed outcomes.",
            "reasoning.runtime",
            "orchestration",
            "tech_connector.services.adaptive.execution_state.AdaptiveExecutionState",
        ),
        (
            "execution.supervised_actions",
            "execution",
            "Execute action graphs with cancellation, output references, and repair supervision.",
            "planning.action_graph",
            "execution",
            "tech_connector.services.action_execution_engine.ActionExecutionEngine",
        ),
        (
            "provenance.usage",
            "provenance",
            "Tag generated Python, projects, and sidecars with usage provenance.",
            "code.pipeline_generation",
            "completion",
            "tech_connector.services.usage_provenance_service",
        ),
    )
    for (
        feature_id,
        category,
        description,
        owner_feature_id,
        lifecycle_stage,
        source,
    ) in owned_features:
        add(
            feature_id,
            category,
            description,
            access="owned",
            owner_feature_id=owner_feature_id,
            lifecycle_stage=lifecycle_stage,
            source=source,
        )

    internal_features = (
        (
            "repair.symbol_chunks",
            "repair",
            "Enforce exact class/function repair boundaries and reject unchanged repairs.",
            "code.project_edit_workflow",
            "repair",
            "tech_connector.services.repair_prompt_enforcement_service",
        ),
        (
            "ui.pipeline_node_graph",
            "ui.pipeline",
            "Render and edit pipeline nodes, links, attributes, and smart tool menus.",
            "planning.action_graph",
            "interaction",
            "tech_connector.ui.pipeline_node_view",
        ),
        (
            "ui.pipeline_utility_nodes",
            "ui.pipeline",
            "Provide built-in dictionary, list, string, filesystem, and value nodes.",
            "planning.action_graph",
            "interaction",
            "tech_connector.ui.pipeline_utility_nodes",
        ),
    )
    for (
        feature_id,
        category,
        description,
        owner_feature_id,
        lifecycle_stage,
        source,
    ) in internal_features:
        add(
            feature_id,
            category,
            description,
            access="internal",
            owner_feature_id=owner_feature_id,
            lifecycle_stage=lifecycle_stage,
            stability="internal",
            source=source,
        )


def _adapter_name(adapter: Any) -> str:
    name = getattr(adapter, "name", adapter.__class__.__name__)
    return re.sub(r"[^a-z0-9_.-]+", "_", str(name).lower()).strip("_")


def _adapter_description(adapter: Any, adapter_name: str) -> str:
    lines = str(adapter.__class__.__doc__ or "").strip().splitlines()
    return lines[0] if lines else f"Runtime adapter: {adapter_name}."


def register_runtime_adapters(kernel: Any, add: Callable[..., None]) -> None:
    """Bind operations for active adapters and list the sources they use."""
    adapter_groups = [
        (
            "runtime.context",
            kernel.context_adapters,
            {
                "active_context": "get_active_context",
                "interaction_surface": "get_interaction_surface",
                "permission_context": "get_permission_context",
            },
        ),
        (
            "runtime.reasoning",
            kernel.reasoning_adapters,
            {
                "system_instructions": "get_system_instructions",
                "prompt_overlays": "get_prompt_overlays",
                "domain_vocabulary": "get_domain_vocabulary",
            },
        ),
        (
            "runtime.capability",
            kernel.capability_bridges,
            {"tools": "get_tools"},
        ),
        (
            "runtime.validation",
            kernel.validation_contracts,
            {
                "preconditions": "validate_preconditions",
                "plan": "validate_plan",
                "execution_result": "validate_execution_result",
                "side_effects": "validate_side_effects",
                "completion": "validate_completion",
            },
        ),
        (
            "runtime.code_policy",
            kernel.code_intelligence_adapters,
            {"generation_policy": "get_generation_policy"},
        ),
        (
            "runtime.rules",
            kernel.rule_providers,
            {"rule_sets": "get_rule_sets"},
        ),
    ]
    for category, adapters, operation_methods in adapter_groups:
        for adapter in adapters:
            adapter_name = _adapter_name(adapter)
            handlers = {
                operation: getattr(adapter, method_name)
                for operation, method_name in operation_methods.items()
                if callable(getattr(adapter, method_name, None))
            }
            add(
                f"{category}.{adapter_name}",
                category,
                _adapter_description(adapter, adapter_name),
                handlers,
                lifecycle_stage="orchestration",
                source=f"{adapter.__class__.__module__}.{adapter.__class__.__name__}",
                metadata={"adapter_name": adapter_name},
            )

    passive_groups = [
        ("runtime.code_understanding", kernel.code_understanding_providers),
        ("runtime.knowledge", kernel.knowledge_sources),
        ("runtime.index", kernel.index_providers),
        ("runtime.symbol_lookup", kernel.symbol_lookup_providers),
        ("runtime.escalation", kernel.escalation_policies),
    ]
    for category, adapters in passive_groups:
        for adapter in adapters:
            adapter_name = _adapter_name(adapter)
            add(
                f"{category}.{adapter_name}",
                category,
                _adapter_description(adapter, adapter_name),
                access="owned",
                owner_feature_id="reasoning.runtime",
                lifecycle_stage="evidence",
                source=f"{adapter.__class__.__module__}.{adapter.__class__.__name__}",
                metadata={"adapter_name": adapter_name},
            )
