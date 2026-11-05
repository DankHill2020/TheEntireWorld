"""New gameplay prompts share graders and reject their deliberately broken seed."""
import json,subprocess,sys,tempfile,unittest
from pathlib import Path
from tech_connector.benchmarks.code_agent.cases import benchmark_cases

class CooldownBenchmarkCaseTests(unittest.TestCase):
    def test_wording_pairs_keep_identical_independent_checks(self):
        cases={case.case_id:case for case in benchmark_cases()}
        base=cases['game_multifile_cooldowns']
        for suffix in ['professional','rough']:
            variant=cases['game_multifile_cooldowns_'+suffix]
            self.assertEqual(base.evaluator_source,variant.evaluator_source)
            self.assertEqual(base.seed_files,variant.seed_files)
            self.assertEqual(base.allowed_paths,variant.allowed_paths)
        self.assertNotEqual(cases['game_multifile_cooldowns_professional'].prompt,cases['game_multifile_cooldowns_rough'].prompt)
        self.assertEqual(len(cases),len(benchmark_cases()))

    def test_hidden_checker_does_not_accept_broken_starting_project(self):
        case=next(case for case in benchmark_cases() if case.case_id=='game_multifile_cooldowns')
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            for name,body in case.seed_files.items():
                path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(body,encoding='utf-8')
            evaluator=root/'checks'/'evaluate.py';evaluator.parent.mkdir();evaluator.write_text(case.evaluator_source,encoding='utf-8')
            result=subprocess.run([sys.executable,str(evaluator),str(root)],capture_output=True,text=True,timeout=15)
            score=json.loads(result.stdout.strip().splitlines()[-1])
            self.assertEqual(case.assertion_count,score['total'])
            self.assertLess(score['passed'],score['total'])
