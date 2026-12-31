import unittest
from tech_connector.benchmarks.code_agent.cases import benchmark_cases


class PromptWordingPairsTests(unittest.TestCase):
    def test_wording_changes_neither_workspace_nor_hidden_evaluator(self):
        cases={case.case_id:case for case in benchmark_cases()}
        for base in ('debug_pipeline_falsey_step_result','game_multifile_damage'):
            original=cases[base]
            for style in ('professional','intermediate','rough'):
                variant=cases[base+'_'+style]
                for attribute in ('seed_files','allowed_paths','evaluator_source','assertion_count'):
                    self.assertEqual(getattr(original,attribute),getattr(variant,attribute))
            self.assertEqual(original.prompt,cases[base+'_professional'].prompt)
            self.assertNotEqual(original.prompt,cases[base+'_intermediate'].prompt)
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
        from tech_connector.services.prompt.prompt_route_service import classify_prompt_route
        for prompt in ('Fix game/task.py; dont mutate inputs.', 'Repair game/task.py but do not change DEFAULT_HEALTH.', 'Fix game/task.py; dont change its public signature.'):
            self.assertFalse(_has_no_execute_guard(prompt.lower()),prompt)
            route=classify_prompt_route(prompt,project_roots=["C:/depot/tools"],active_path="")
            self.assertEqual("target_discovery",route.route,prompt)
            self.assertTrue(route.requires_generation,prompt)
        for prompt in ('Fix game/task.py but do not edit files.', 'Explain game/task.py; dont change it.', 'Fix game/task.py but dont run it.', 'Please do not mutate anything.'):
            self.assertTrue(_has_no_execute_guard(prompt.lower()),prompt)

    def test_do_not_save_is_a_persistence_boundary_not_a_global_execution_block(self):
        from tech_connector.services.prompt.prompt_route_rules import _has_no_execute_guard
        from tech_connector.services.prompt.prompt_route_service import classify_prompt_route

        prompt = "In Maya, create a polygon cube named DemoCube and do not save the scene."
        self.assertFalse(_has_no_execute_guard(prompt.lower()))
        route = classify_prompt_route(prompt, project_roots=["C:/depot/tools"], active_path="")
        self.assertNotEqual(route.mutation_scope, "read_only")
        self.assertNotIn("Prompt explicitly blocked execution or mutation.", route.disqualifiers)

    def test_first_person_how_question_is_guidance_not_execution(self):
        from tech_connector.services.prompt.prompt_route_rules import _has_no_execute_guard
        from tech_connector.services.prompt.prompt_route_service import classify_prompt_route

        prompt = "How would I retarget animation FBX to a Maya control rig?"
        self.assertTrue(_has_no_execute_guard(prompt.lower()))
        route = classify_prompt_route(prompt)
        self.assertEqual(route.route, "chat")
        self.assertEqual(route.mutation_scope, "read_only")

    def test_dependency_language_does_not_override_explicit_repair(self):
        from tech_connector.services.prompt.prompt_route_service import classify_prompt_route
        prompts=(
            "Repair assets/dependencies.py; do not mutate graph or roots.",
            "Fix scheduler.py so dependency_order detects reachable cycles.",
            "Patch state.py; preserve the public names and do not change DEFAULT_STATE.",
        )
        for prompt in prompts:
            route=classify_prompt_route(prompt,project_roots=["C:/depot/tools"],active_path="")
            self.assertEqual("target_discovery",route.route,prompt)
            self.assertEqual("edit",route.operation_mode,prompt)

    def test_no_run_guard_does_not_cancel_requested_code_edit(self):
        from tech_connector.services.prompt.prompt_route_service import classify_prompt_route
        route=classify_prompt_route(
            "Fix game/task.py but do not run it.",
            project_roots=["C:/depot/tools"],active_path="",
        )
        self.assertEqual("target_discovery",route.route)
        self.assertEqual("edit",route.operation_mode)
        self.assertEqual("file_modification",route.mutation_scope)
        self.assertTrue(route.requires_generation)
        self.assertFalse(route.requires_execution)

    def test_route_comprehension_across_user_skill_levels(self):
        from tech_connector.services.prompt.prompt_route_service import classify_prompt_route
        cases=(
            ("task.py broke can u repir it pls", "target_discovery", "edit", "file_modification", True),
            ("Please repair task.py while preserving its public API and without mutating inputs.", "target_discovery", "edit", "file_modification", True),
            ("Explain how task.py works; do not edit any files.", "project_search", "query", "read_only", False),
            ("where is dependency_order at", "project_search", "query", "read_only", False),
            ("Plan a refactor of task.py, but do not edit files.", "target_discovery", "plan", "read_only", True),
            ("Can you find task.py and then repair the retry logic?", "target_discovery", "edit", "file_modification", True),
            ("make a cube in blender", "dcc_execute", "execute", "dcc_scene_mutation", False),
            ("show selected actor in unreal", "dcc_query", "query", "read_only", False),
            ("are we connected to maya?", "connection_status", "status", "read_only", False),
        )
        for prompt, expected_route, expected_mode, expected_scope, expected_generation in cases:
            with self.subTest(prompt=prompt):
                route=classify_prompt_route(prompt,project_roots=["C:/depot/tools"],active_path="")
                self.assertEqual(expected_route,route.route)
                self.assertEqual(expected_mode,route.operation_mode)
                self.assertEqual(expected_scope,route.mutation_scope)
                self.assertEqual(expected_generation,route.requires_generation)

    def test_unreal_editor_state_query_uses_lightweight_deterministic_route(self):
        from tech_connector.services.prompt.prompt_route_service import classify_prompt_route

        route = classify_prompt_route(
            "Report the current Unreal level, selected actors, and selected assets. Do not change anything.",
            project_roots=["C:/depot/tools"],
            active_path="",
        )

        self.assertEqual("dcc_query", route.route)
        self.assertEqual("editor_state", route.target_identifier)
        self.assertEqual("none_deterministic", route.model_tier)
        self.assertEqual("read_only", route.mutation_scope)
        self.assertFalse(route.requires_generation)

    def test_general_explanation_is_not_misread_as_project_search(self):
        from tech_connector.services.prompt.prompt_route_service import classify_prompt_route

        general = classify_prompt_route(
            "Explain what a normal map is in two sentences.",
            project_roots=["C:/depot/tools"],
            active_path="",
        )
        project = classify_prompt_route(
            "Explain how task.py works; do not edit any files.",
            project_roots=["C:/depot/tools"],
            active_path="",
        )

        self.assertEqual("chat", general.route)
        self.assertEqual("llm.chat", general.execution_route)
        self.assertEqual("project_search", project.route)
