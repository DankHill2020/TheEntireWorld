import unittest
from tech_connector.benchmarks.code_agent.cases import benchmark_cases


class PromptWordingPairsTests(unittest.TestCase):
    def test_wording_changes_neither_workspace_nor_hidden_evaluator(self):
        cases={case.case_id:case for case in benchmark_cases()}
        for base in ('debug_pipeline_falsey_step_result','game_multifile_damage'):
            original=cases[base]
            for style in ('professional','rough'):
                variant=cases[base+'_'+style]
                for attribute in ('seed_files','allowed_paths','evaluator_source','assertion_count'):
                    self.assertEqual(getattr(original,attribute),getattr(variant,attribute))
            self.assertEqual(original.prompt,cases[base+'_professional'].prompt)
            self.assertNotEqual(original.prompt,cases[base+'_rough'].prompt)
        self.assertEqual(len(cases),len(benchmark_cases()))

    def test_informal_code_repairs_are_not_connection_status_requests(self):
        from tech_connector.services.prompt.prompt_route_rules import _is_connection_status_question
        for prompt in (
            "combat health is busted can u fix game/combat.py, messed up pairs need ValueError",
            "the health check is messed up repair connector/status.py please",
            "patch health status so the label is set up correctly",
        ):
            self.assertFalse(_is_connection_status_question(prompt))
        for prompt in ("is maya up?", "are we connected?", "connection status", "is blender running?"):
            self.assertTrue(_is_connection_status_question(prompt))

    def test_professional_and_rough_repairs_keep_edit_route(self):
        from tech_connector.services.prompt.prompt_route_service import classify_prompt_route
        for case in benchmark_cases():
            if case.category != "prompt_wording_robustness":
                continue
            with self.subTest(case=case.case_id):
                route=classify_prompt_route(case.prompt,project_roots=["C:/depot/tools"],active_path="")
                self.assertEqual("target_discovery",route.route)
                self.assertTrue(route.requires_generation)

    def test_read_only_repair_guidance_remains_read_only(self):
        from tech_connector.services.prompt.prompt_route_service import classify_prompt_route
        for prompt in (
            "Explain how to fix game/combat.py; do not edit any files.",
            "Show me how to repair game/combat.py without modifying files.",
        ):
            route=classify_prompt_route(prompt,project_roots=["C:/depot/tools"],active_path="")
            self.assertEqual("read_only",route.mutation_scope)
            self.assertEqual("query",route.operation_mode)

    def test_input_preservation_is_not_global_no_edit_permission(self):
        from tech_connector.services.prompt.prompt_route_rules import _has_no_execute_guard
        for prompt in ('Fix game/task.py; dont mutate inputs.', 'Repair game/task.py but do not change DEFAULT_HEALTH.', 'Fix game/task.py; dont change its public signature.'):
            self.assertFalse(_has_no_execute_guard(prompt.lower()),prompt)
        for prompt in ('Fix game/task.py but do not edit files.', 'Explain game/task.py; dont change it.', 'Fix game/task.py but dont run it.', 'Please do not mutate anything.'):
            self.assertTrue(_has_no_execute_guard(prompt.lower()),prompt)
