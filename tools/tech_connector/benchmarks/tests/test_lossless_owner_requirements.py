"""Authoritative request clauses must survive the actual model-bound envelope."""
import unittest
from tech_connector.services.project_edit_agent_service import build_project_edit_function_repair_stage
from tech_connector.services.repair_prompt_enforcement_service import (
    _bound_atomic_requirement_rows, prepare_repair_stage,
)


class LosslessOwnerRequirementsTests(unittest.TestCase):
    def test_long_authoritative_clause_keeps_tail_under_small_soft_budget(self):
        clause='Check inputs. '+('Keep original unit and precision. '*20)+'Reject bool at the boundary.'
        rows=_bound_atomic_requirement_rows([{'id':'R1','owner':'convert','failure':clause}],max_chars=100,protected_failures=[clause])
        self.assertEqual(clause,rows[0]['failure'])
    def test_literal_case_and_whitespace_do_not_merge_distinct_clauses(self):
        values=["Return 'A  B'.", "Return 'A B'.", "Return 'a b'."]
        rows=_bound_atomic_requirement_rows([{'id':str(i),'owner':'convert','failure':v} for i,v in enumerate(values)],max_chars=5000,protected_failures=values)
        self.assertEqual(values,[row['failure'] for row in rows])
    def test_enforced_worker_keeps_full_objective_and_actual_guidance(self):
        objective='Please update convert. '+('Keep each field as specified. '*25)+'FINAL REQUIREMENT: preserve caller state.'
        clause='Output constraints: '+('Keep original units. '*25)+'TAIL: reject boolean values.'
        contract={'objective':objective,'full_objective':objective,'symbol':'convert','signature':'def convert(rows):',
                  'source':'def convert(rows):\n    return rows\n',
                  'atomic_owner_capsule':True,'atomic_owner_capsule_payload':{'requirements':[{'id':'R1','text':clause}]},
                  'all_validation_errors':['convert: implementation is unchanged', 'Repeated diagnostic: '+('trace detail '*1000)]}
        prepared,report=prepare_repair_stage(build_project_edit_function_repair_stage(contract))
        self.assertIn(objective,prepared.user_prompt)
        self.assertIn(clause,prepared.user_prompt)
        self.assertIn('Interpret informal wording',prepared.system_prompt)
        self.assertIn('never assign into',prepared.system_prompt)
        self.assertGreaterEqual(prepared.num_ctx,8192)

    def test_dependency_layer_guidance_survives_compaction(self):
        objective = (
            "Implement layers where every batch contains all currently runnable "
            "tasks. The graph maps tasks to dependencies and cycles must raise."
        )
        contract = {
            "objective": objective,
            "full_objective": objective,
            "symbol": "layers",
            "signature": "def layers(graph):",
            "source": "def layers(graph):\n    return ()\n",
            "atomic_owner_capsule": True,
            "atomic_owner_capsule_payload": {
                "requirements": [{"id": "R1", "text": objective}]
            },
            "all_validation_errors": [
                "layers: implementation is unchanged",
                "Repeated diagnostic: " + ("trace detail " * 1000),
            ],
        }

        prepared, _report = prepare_repair_stage(
            build_project_edit_function_repair_stage(contract)
        )

        self.assertIn("Build the complete node set", prepared.user_prompt)
        self.assertIn(
            "remaining = {node: set(graph.get(node, ())) for node in nodes}",
            prepared.user_prompt,
        )
        self.assertIn("dependency-only nodes get an empty set", prepared.user_prompt)
        self.assertIn("initialize state only from source mapping items", prepared.user_prompt)
        self.assertIn("ready = sorted", prepared.user_prompt)
        self.assertIn("If no remaining node is runnable", prepared.user_prompt)
