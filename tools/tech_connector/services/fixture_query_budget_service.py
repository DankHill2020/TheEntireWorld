"""Request-wide limits for experimental structured fixture authoring."""
from __future__ import annotations
from dataclasses import dataclass

@dataclass
class FixtureQueryBudget:
    limit: int
    used: int=0
    reported: bool=False
    def consume(self) -> bool:
        if self.used>=self.limit:return False
        self.used+=1
        return True


def consume_fixture_query(workflow, stage) -> bool:
    """Bound retries without changing any required check or success criterion."""
    if not (getattr(stage,'metadata',{}) or {}).get('fixture_probe_proofs'):return True
    budget=getattr(workflow,'_fixture_probe_query_budget',None)
    if budget is None:
        owners={(str(owner.get('path') or ''),str(owner.get('callable_name') or owner.get('symbol') or ''))
            for row in getattr(workflow,'runtime_behavior_rows',[]) for owner in row.get('production_owners',[])}
        default=min(12,2+2*max(1,len(owners)))
        remaining=getattr(workflow,'pending_harness_batches',None)
        planned_first_pass=(len(remaining)+1) if isinstance(remaining,list) else 0
        # A default retry cap must not make the required first pass impossible.
        # Preserve an explicit user limit and the overall finite ceiling.
        if planned_first_pass:
            default=min(24,max(default,planned_first_pass+2))
        try:limit=max(2,min(24,int((getattr(workflow,'settings',{}) or {}).get('fixture_probe_call_budget',default))))
        except (ValueError,TypeError):limit=default
        budget=FixtureQueryBudget(limit);workflow._fixture_probe_query_budget=budget
        if planned_first_pass:
            workflow.timings.append({'stage':'fixture_query_plan','model':'deterministic',
                'required_first_pass_batches':planned_first_pass,'call_limit':limit,
                'explicit_limit': 'fixture_probe_call_budget' in (getattr(workflow,'settings',{}) or {}),
                'coverage_possible_with_budget':limit>=planned_first_pass})
    if budget.consume():return True
    if not budget.reported:
        budget.reported=True
        workflow.timings.append({'stage':'fixture_query_budget','model':'deterministic','model_call_skipped':True,
            'calls_used':budget.used,'call_limit':budget.limit,'reason':'Remaining required checks are unverified; no further fixture model requests.'})
        callback=getattr(workflow,'status_callback',None)
        if callback:callback('Validation blocked: test-generation request budget reached after '+str(budget.used)+' model requests; remaining checks stay unverified.')
    return False
