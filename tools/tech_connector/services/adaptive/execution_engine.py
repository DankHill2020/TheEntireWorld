from __future__ import annotations

"""Goal-scoped adaptive execution orchestration.

This service schedules evidence, chooses a model budget, and assembles a prompt
for the next executable goal.  It does not collapse a multi-goal request back
into one monolithic model call.
"""

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from tech_connector.services.adaptive.model_budget import choose_adaptive_model_budget
from tech_connector.services.adaptive.prompt_assembler import AdaptivePromptAssembler, PromptAssemblyResult
from tech_connector.services.adaptive.reliability_control import record_attempt, trace_event
from tech_connector.services.adaptive.stage_scheduler import AdaptiveStageScheduler, SchedulerResult
from tech_connector.services.capability_function_loop_service import CapabilityFunctionLoop, FunctionCallSpec


@dataclass
class AdaptiveExecutionPreparation:
    scheduler_result: SchedulerResult
    prompt_assembly: PromptAssemblyResult
    model_budget: dict[str, Any]
    current_goal: dict[str, Any] | None = None
    is_complete: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "scheduler_result": self.scheduler_result.to_dict(),
            "prompt_assembly": self.prompt_assembly.to_dict(),
            "model_budget": dict(self.model_budget),
            "current_goal": dict(self.current_goal or {}),
            "is_complete": self.is_complete,
        }


class AdaptiveExecutionEngine:
    def __init__(
        self,
        *,
        scheduler: AdaptiveStageScheduler,
        prompt_assembler: AdaptivePromptAssembler,
        function_loop: CapabilityFunctionLoop | None = None,
    ) -> None:
        self.scheduler = scheduler
        self.prompt_assembler = prompt_assembler
        self.function_loop = function_loop

    def prepare(
        self,
        state: Any,
        *,
        stage_type: str = "planning",
        provider_keys: Iterable[str] | None = None,
        system_prefix: str = "",
        settings: dict[str, Any] | None = None,
        selected_model: str | None = None,
        goal: Mapping[str, Any] | Any | None = None,
    ) -> AdaptiveExecutionPreparation:
        """Prepare the next goal, falling back to legacy request assembly."""
        trace_event(
            state,
            stage_type,
            "started",
            model=str(selected_model or ""),
        )
        scheduler_result = self.scheduler.run(state, shadow_mode=False)
        current_goal = _as_goal_dict(goal) if goal is not None else self.next_executable_goal(state)
        is_complete = current_goal is None and self._progress(state).goal_execution_complete()

        model_budget = choose_adaptive_model_budget(
            state,
            stage_type=stage_type,
            settings=settings,
            selected_model=selected_model,
        ).to_dict()
        state.artifacts["model_budget"] = model_budget

        if current_goal is None:
            assembly = self.prompt_assembler.assemble(
                state,
                base_prompt=state.original_prompt,
                provider_keys=provider_keys,
                system_prefix=system_prefix,
            )
        else:
            state.artifacts["current_goal"] = dict(current_goal)
            assembly = self.prompt_assembler.assemble_goal(
                state,
                current_goal,
                provider_keys=provider_keys,
                system_prefix=system_prefix,
                previous_outputs=self.goal_outputs(state),
                evidence=getattr(state, "evidence", None),
            )

        trace_event(
            state,
            stage_type,
            "prepared",
            provider=str(
                (state.artifacts.get("model_route_recommendation") or {}).get("provider")
                or state.provider
            ),
            model=str(model_budget.get("model_name") or ""),
            details={
                "goal_id": str((current_goal or {}).get("goal_id") or ""),
                "input_tokens": assembly.input_tokens,
                "capsule_fingerprint": str(assembly.capsule.get("fingerprint") or ""),
            },
        )
        return AdaptiveExecutionPreparation(
            scheduler_result=scheduler_result,
            prompt_assembly=assembly,
            model_budget=model_budget,
            current_goal=current_goal,
            is_complete=is_complete,
        )

    @staticmethod
    def _progress(state):
        from .execution_state import AdaptiveExecutionState
        if isinstance(state, AdaptiveExecutionState):
            if not state.goal_graph and state.artifacts.get("goal_graph"):
                state.set_goal_graph(state.artifacts["goal_graph"])
            return state
        # Older callers persist only artifacts. Use the same scheduler and
        # commit policy instead of maintaining a second implementation.
        artifacts = state.artifacts
        graph = (artifacts.get("goal_graph") or artifacts.get("task_graph")
                 or (artifacts.get("prompt_execution_context") or {}).get("goal_graph")
                 or (artifacts.get("route_decision") or {}).get("goal_graph") or [])
        return AdaptiveExecutionState(
            artifacts=artifacts, goal_graph=graph,
            original_prompt=getattr(state, "original_prompt", ""),
            provider=getattr(state, "provider", ""),
            completed_goal_ids=list(artifacts.get("completed_goal_ids") or []),
            failed_goal_ids=list(artifacts.get("failed_goal_ids") or []),
            goal_outputs=dict(artifacts.get("goal_outputs") or {}),
            answer_validation_history=artifacts.setdefault("answer_validation_history", []))

    def goal_graph(self, state: Any) -> list[dict[str, Any]]:
        return self._progress(state).goal_graph

    def goal_outputs(self, state: Any) -> dict[str, Any]:
        return self._progress(state).goal_outputs

    def completed_goal_ids(self, state: Any) -> set[str]:
        return self._progress(state).completed_goal_set()

    def next_executable_goal(self, state: Any) -> dict[str, Any] | None:
        return self._progress(state).next_executable_goal()

    def commit_goal_result(
        self,
        state: Any,
        goal: Mapping[str, Any] | Any,
        result: Any,
        *,
        validated: bool | None = None,
        validation: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Persist a goal result only when it satisfies the answer contract."""
        goal_data = _as_goal_dict(goal)
        progress = self._progress(state)
        record = progress.commit_goal_result(result, goal=goal_data, validated=validated,
                                             validation=dict(validation or {}))
        goal_id = record["goal_id"]
        merged_validation = record["validation"]
        adequacy = merged_validation["answer_sufficiency"]
        final_valid = record["validated"]
        externally_valid = merged_validation["externally_valid"]
        validation_errors = [
            str(item)
            for item in (
                merged_validation.get("errors")
                or merged_validation.get("failures")
                or adequacy.get("failures")
                or []
            )
        ]
        route = dict(state.artifacts.get("model_route_recommendation") or {})
        attempt_decision = record_attempt(
            state,
            stage="goal_validation",
            provider=str(route.get("provider") or state.provider),
            model=str(route.get("model") or ""),
            strategy=str(merged_validation.get("strategy") or "goal_result"),
            candidate_fingerprint=str(
                merged_validation.get("candidate_fingerprint")
                or merged_validation.get("source_hash")
                or ""
            ),
            errors=() if final_valid else validation_errors,
            validation={
                "goal_id": goal_id,
                "sufficient": adequacy.get("sufficient"),
                "externally_valid": externally_valid,
            },
        )
        record["retry_decision"] = attempt_decision
        progress.goal_outputs[goal_id]["retry_decision"] = attempt_decision
        return record

    def execute_functions(
        self,
        state: Any,
        plan: Iterable[FunctionCallSpec],
        *,
        approval_granted: bool = False,
        sufficiency_check=None,
    ) -> dict[str, Any]:
        if self.function_loop is None:
            return {
                "status": "function_loop_unavailable",
                "reason": "No function loop was configured.",
                "results": [],
            }
        return self.function_loop.run(
            state,
            plan,
            approval_granted=approval_granted,
            sufficiency_check=sufficiency_check,
        )


def _as_goal_dict(value: Mapping[str, Any] | Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if hasattr(value, "to_dict"):
        return dict(value.to_dict())
    if hasattr(value, "__dict__"):
        return {key: item for key, item in vars(value).items() if not key.startswith("_")}
    raise TypeError("goal must be a mapping or expose to_dict()/__dict__")


def _goal_id(goal: Mapping[str, Any], index: int) -> str:
    return str(goal.get("goal_id") or goal.get("id") or goal.get("step_id") or f"goal_{index}")

