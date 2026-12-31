"""Describe the goals and dependencies of DCC, game development and review tasks."""
from __future__ import annotations

from typing import Any


def _goal(
    task_id: str,
    title: str,
    action: str,
    goal_type: str,
    objective: str,
    *,
    depends_on: list[str] | None = None,
    read_only: bool = True,
    required_inputs: list[str] | None = None,
    produces: list[str] | None = None,
    success_condition: str = "",
) -> dict[str, Any]:
    return {
        "task_id": task_id,
        "goal_id": task_id,
        "title": title,
        "action": action,
        "goal_type": goal_type,
        "objective": objective,
        "depends_on": list(depends_on or []),
        "read_only": read_only,
        "required_inputs": list(required_inputs or []),
        "produces": list(produces or []),
        "success_condition": success_condition,
    }


def _goal_graph(primary_goal: str, goal_type: str, goals: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "valid": True,
        "primary_goal": primary_goal,
        "goal_type": goal_type,
        "goals": goals,
        "ordered_goals": goals,
        "estimated_steps": len(goals),
        "mutation_goal_ids": [
            str(goal.get("task_id") or "")
            for goal in goals
            if not bool(goal.get("read_only", True))
        ],
        "approval_goal_ids": [
            str(goal.get("task_id") or "")
            for goal in goals
            if not bool(goal.get("read_only", True))
        ],
    }


def _dcc_operation_task_graph(
    prompt: str,
    *,
    host: str,
    operation_key: str,
    callable_name: str = "",
    read_only: bool = False,
) -> dict[str, Any]:
    primary = f"Execute {host} operation {operation_key}."
    if host == "maya" and operation_key == "rigging.create_rig":
        goals = [
            _goal(
                "inspect_maya_rig_scene",
                "Inspect rig scene",
                "inspect",
                "locate",
                "Inspect the open Maya scene for skeleton roots, RFL joints, meshes, existing controls, and whether a rig already exists.",
                produces=["maya_rig_scene_inventory"],
                success_condition="Skeleton, existing controls, and required rigging inputs are known before mutation.",
            ),
            _goal(
                "resolve_hik_body_face_mapping",
                "Resolve HIK joint maps",
                "inspect",
                "locate",
                "Build HumanIK body and face joint maps from the current skeleton using setup_hik.create_rig_mapping.",
                depends_on=["inspect_maya_rig_scene"],
                required_inputs=["maya_rig_scene_inventory"],
                produces=["body_joint_map", "face_joint_map"],
                success_condition="Body and face maps contain required root, pelvis, spine, limb, head, and face entries.",
            ),
            _goal(
                "create_core_body_modules",
                "Create body rig modules",
                "execute",
                "execute",
                "Create root, pelvis, spine, neck, head, clavicle, arm, leg, IK/FK, and RFL modules using create_rig.create_rig_from_mapping.",
                depends_on=["resolve_hik_body_face_mapping"],
                read_only=read_only,
                required_inputs=["body_joint_map"],
                produces=["body_rig_controls"],
                success_condition="Core biped controls, IK/FK switches, RFL controls, constraints, and pads are created.",
            ),
            _goal(
                "create_face_modules",
                "Create face rig modules",
                "execute",
                "execute",
                "Create brow, eye, eyelid, mouth, tongue, teeth, and other face controls using create_rig.create_rig_from_mapping.",
                depends_on=["resolve_hik_body_face_mapping", "create_core_body_modules"],
                read_only=read_only,
                required_inputs=["face_joint_map", "body_rig_controls"],
                produces=["face_rig_controls"],
                success_condition="Mapped face joints receive controls, pads, constraints, and secondary face setup.",
            ),
            _goal(
                "validate_created_rig",
                "Validate created rig",
                "validate",
                "validate",
                "Read back created controls, constraints, mapped joints, and key expected controls such as origin, pelvis, hand IK, ankle IK, and RFL controls.",
                depends_on=["create_core_body_modules", "create_face_modules"],
                required_inputs=["body_rig_controls", "face_rig_controls"],
                produces=["validation_result"],
                success_condition="Expected body/face controls and constraints exist, or failures are reported with missing modules.",
            ),
        ]
        graph = _goal_graph(primary, "execute", goals)
        graph["required_capabilities"] = [
            "maya_scene_inventory",
            "maya_tools.Rigging.mocap.setup_hik.create_rig_mapping",
            "maya_tools.Rigging.create_rig.create_rig_from_mapping",
            "dcc_validation",
        ]
        graph["operation_dependencies"] = [
            {
                "operation": "setup_hik.create_rig_mapping",
                "produces": ["body_joint_map", "face_joint_map"],
                "used_by": ["create_rig.create_rig_from_mapping"],
            },
            {
                "operation": "create_rig.create_rig_from_mapping",
                "requires": ["body_joint_map", "face_joint_map"],
                "produces": ["body_rig_controls", "face_rig_controls", "constraints"],
            },
        ]
        return graph

    if host == "unreal" and operation_key == "niagara.attach_editable_character_fx":
        goals = [
            _goal(
                "resolve_character_blueprint",
                "Resolve character Blueprint",
                "inspect",
                "locate",
                "Resolve the target character Blueprint and inspect current components, variables, and compile state.",
                produces=["character_blueprint_context"],
                success_condition="Target Blueprint is loaded and existing FX/component state is known.",
            ),
            _goal(
                "resolve_or_create_niagara_system",
                "Resolve or create Niagara System",
                "execute",
                "execute",
                "Duplicate/reuse the source Niagara System into the AIStudio prototype path.",
                depends_on=["resolve_character_blueprint"],
                read_only=read_only,
                required_inputs=["character_blueprint_context"],
                produces=["niagara_system_asset"],
                success_condition="A Niagara System asset exists at the target path and can be loaded.",
            ),
            _goal(
                "attach_niagara_component",
                "Attach Niagara component",
                "execute",
                "execute",
                "Add a NiagaraComponent to the character Blueprint, assign the system asset, and set the requested socket/bone when reflected properties allow it.",
                depends_on=["resolve_or_create_niagara_system"],
                read_only=read_only,
                required_inputs=["character_blueprint_context", "niagara_system_asset"],
                produces=["character_fx_component"],
                success_condition="The character Blueprint contains the requested Niagara component with the system assigned.",
            ),
            _goal(
                "expose_fx_tunables",
                "Expose editable FX tunables",
                "execute",
                "execute",
                "Create editable Blueprint variables for FX color, intensity, spawn rate, radius, lifetime, pulse speed, auto activate, attach socket, and attach offset.",
                depends_on=["attach_niagara_component"],
                read_only=read_only,
                required_inputs=["character_fx_component"],
                produces=["fx_tunable_variables"],
                success_condition="The requested FX variables exist on the Blueprint for designer editing.",
            ),
            _goal(
                "compile_save_and_readback_fx",
                "Compile, save, and read back FX",
                "validate",
                "validate",
                "Compile/save the Blueprint and read back variables, components, and referenced Niagara System evidence.",
                depends_on=["expose_fx_tunables"],
                required_inputs=["fx_tunable_variables"],
                produces=["validation_result"],
                success_condition="Blueprint scan confirms component and tunable variables, or reports exact missing pieces.",
            ),
        ]
        graph = _goal_graph(primary, "execute", goals)
        graph["required_capabilities"] = [
            "blueprint.scan",
            "unreal.EditorAssetLibrary.duplicate_asset",
            "blueprint.add_component",
            "blueprint.create_variable",
            "blueprint.compile",
        ]
        graph["operation_dependencies"] = [
            {
                "operation": "unreal.EditorAssetLibrary.duplicate_asset",
                "requires": ["source_system_path", "system_path"],
                "produces": ["niagara_system_asset"],
            },
            {
                "operation": "blueprint.add_component",
                "requires": ["blueprint_path", "niagara_system_asset", "component_name", "socket_name"],
                "produces": ["character_fx_component"],
            },
            {
                "operation": "blueprint.create_variable",
                "requires": ["blueprint_path", "fx_tunable_specs"],
                "produces": ["fx_tunable_variables"],
            },
        ]
        return graph

    goals = [
        _goal(
            "resolve_dcc_operation",
            "Resolve the DCC operation",
            "inspect",
            "locate",
            "Resolve the registered DCC operation, callable, arguments, and missing inputs.",
            produces=["dcc_execution_request"],
            success_condition="A callable, host, arguments, and missing inputs are known.",
        ),
        _goal(
            "preflight_dcc_operation",
            "Preflight operation dependencies",
            "inspect",
            "validate",
            "Check host connection, required arguments, target availability, mutation scope, and confirmation requirements before execution.",
            depends_on=["resolve_dcc_operation"],
            required_inputs=["dcc_execution_request"],
            produces=["dcc_preflight_result"],
            success_condition="Required inputs and host availability are verified or blockers are explicit.",
        ),
        _goal(
            "execute_dcc_operation",
            "Execute the DCC operation",
            "execute",
            "execute",
            f"Execute {operation_key} through {callable_name or 'the registered DCC callable'}.",
            depends_on=["preflight_dcc_operation"],
            read_only=read_only,
            required_inputs=["dcc_preflight_result"],
            produces=["dcc_result"],
            success_condition="The host reports a completed operation or a structured failure.",
        ),
        _goal(
            "validate_dcc_result",
            "Validate the host result",
            "validate",
            "validate",
            "Read back host state and validate the operation result.",
            depends_on=["execute_dcc_operation"],
            required_inputs=["dcc_result"],
            produces=["validation_result"],
            success_condition="Requested host state is confirmed or discrepancy is reported.",
        ),
    ]
    graph = _goal_graph(primary, "execute", goals)
    graph["required_capabilities"] = ["dcc_registry", "dcc_connection", callable_name or operation_key, "dcc_validation"]
    return graph


def _gameplay_feature_task_graph(prompt: str, *, read_only: bool = False) -> dict[str, Any]:
    goals = [
        _goal(
            "inspect_gameplay_architecture",
            "Inspect existing gameplay architecture",
            "search",
            "locate",
            "Find owning Character, Controller, Ability, Animation, UI, save/load, and networking patterns before planning changes.",
            produces=["candidate_targets", "existing_patterns"],
            success_condition="Likely owning files/assets and reusable functions are identified.",
        ),
        _goal(
            "resolve_feature_dependencies",
            "Resolve feature dependencies",
            "inspect",
            "plan",
            "Map required inputs, assets, replicated state, animation hooks, UI notifications, and validation surfaces.",
            depends_on=["inspect_gameplay_architecture"],
            required_inputs=["candidate_targets", "existing_patterns"],
            produces=["dependency_map"],
            success_condition="The plan names dependencies and missing evidence explicitly.",
        ),
        _goal(
            "design_feature_plan",
            "Design staged gameplay feature plan",
            "design",
            "plan",
            "Produce a dependency-ordered implementation plan with rollback and validation gates.",
            depends_on=["resolve_feature_dependencies"],
            required_inputs=["dependency_map"],
            produces=["implementation_plan"],
            success_condition="The user can review functions/assets to touch before mutation.",
        ),
    ]
    if not read_only:
        goals.extend([
            _goal(
                "implement_feature_changes",
                "Implement gameplay feature changes",
                "modify_code",
                "modify",
                "Apply approved code/Blueprint-support edits in the resolved owning modules.",
                depends_on=["design_feature_plan"],
                read_only=False,
                required_inputs=["implementation_plan"],
                produces=["changed_files"],
                success_condition="Feature logic is implemented without unrelated edits.",
            ),
            _goal(
                "validate_gameplay_feature",
                "Validate gameplay feature",
                "validate",
                "validate",
                "Run focused syntax/tests and define host compile/playtest checks for touched assets.",
                depends_on=["implement_feature_changes"],
                required_inputs=["changed_files"],
                produces=["validation_report"],
                success_condition="Validation evidence or explicit blockers are reported.",
            ),
        ])
    return _goal_graph(prompt, "plan" if read_only else "modify", goals)


def _dcc_tool_task_graph(prompt: str, *, read_only: bool = False) -> dict[str, Any]:
    goals = [
        _goal(
            "discover_maya_rigging_functions",
            "Discover Maya rigging functions",
            "search",
            "locate",
            "Find existing bind skin, influence, joint selection, and validation helpers.",
            produces=["rigging_function_candidates"],
        ),
        _goal(
            "inspect_ui_patterns",
            "Inspect project UI patterns",
            "search",
            "locate",
            "Find existing PySide/PyQt tool, dialog, validation, and test patterns.",
            produces=["ui_patterns"],
        ),
        _goal(
            "design_maya_tool",
            "Design Maya rigging tool",
            "design",
            "plan",
            "Map UI controls to existing rigging functions, validation states, and focused tests.",
            depends_on=["discover_maya_rigging_functions", "inspect_ui_patterns"],
            required_inputs=["rigging_function_candidates", "ui_patterns"],
            produces=["tool_plan"],
        ),
    ]
    if not read_only:
        goals.extend([
            _goal(
                "implement_maya_tool",
                "Implement Maya rigging tool",
                "modify_code",
                "modify",
                "Create or update the PySide tool and connect it to discovered rigging functions.",
                depends_on=["design_maya_tool"],
                read_only=False,
                required_inputs=["tool_plan"],
                produces=["changed_files"],
            ),
            _goal(
                "validate_maya_tool",
                "Validate Maya rigging tool",
                "validate",
                "validate",
                "Run py_compile and focused tests for selection validation and influence actions.",
                depends_on=["implement_maya_tool"],
                required_inputs=["changed_files"],
                produces=["validation_report"],
            ),
        ])
    return _goal_graph(prompt, "plan" if read_only else "modify", goals)


def _read_only_review_task_graph(prompt: str) -> dict[str, Any]:
    return _goal_graph(
        prompt,
        "locate",
        [
            _goal(
                "locate_review_targets",
                "Locate review targets",
                "search",
                "locate",
                "Find the files, functions, and symbols that own the requested behavior.",
                produces=["review_targets"],
            ),
            _goal(
                "trace_dependencies",
                "Trace dependencies and risks",
                "inspect",
                "learn",
                "Inspect call paths, dependencies, performance risks, and validation hooks.",
                depends_on=["locate_review_targets"],
                required_inputs=["review_targets"],
                produces=["risk_notes"],
            ),
            _goal(
                "report_evidence",
                "Report evidence-backed findings",
                "report",
                "explain",
                "Return findings with file/line references and no project mutation.",
                depends_on=["trace_dependencies"],
                required_inputs=["risk_notes"],
                produces=["review_report"],
            ),
        ],
    )
