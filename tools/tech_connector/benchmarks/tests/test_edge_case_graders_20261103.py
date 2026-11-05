"""Calibrate every new evaluator before any model sees its prompt."""
import json,subprocess,sys,tempfile,unittest
from pathlib import Path
from tech_connector.benchmarks.code_agent.edge_cases import edge_cases

class EdgeCaseGraderTests(unittest.TestCase):
    def evaluate(self,case,source):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            for name,text in case.seed_files.items():
                target=root/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_text(text,encoding='utf-8')
            (root/'edge_tasks/task.py').write_text(source,encoding='utf-8')
            grader=root/'hidden_grader.py';grader.write_text(case.evaluator_source,encoding='utf-8')
            result=subprocess.run([sys.executable,str(grader),str(root)],capture_output=True,text=True,encoding='utf-8',timeout=10)
            return result,json.loads(result.stdout.strip().splitlines()[-1]) if result.stdout.strip() else {}
    def test_all_reference_fixtures_pass_exact_declared_counts(self):
        references=json.loads((Path(__file__).with_name('fixtures')/'edge_references_20261103.json').read_text(encoding='utf-8'))
        for case in edge_cases():
            with self.subTest(case=case.case_id):
                result,grade=self.evaluate(case,references[case.case_id])
                self.assertEqual(0,result.returncode,result.stdout+result.stderr)
                self.assertEqual(case.assertion_count,grade['total'])
                self.assertEqual(grade['total'],grade['passed'])
    def test_broken_seeds_do_not_pass(self):
        for case in edge_cases():
            with self.subTest(case=case.case_id):
                result,grade=self.evaluate(case,case.seed_files['edge_tasks/task.py'])
                self.assertNotEqual(0,result.returncode)
                self.assertTrue(not grade or grade['passed']<case.assertion_count)

    def test_specific_behavioral_mutants_are_rejected(self):
        references=json.loads((Path(__file__).with_name('fixtures')/'edge_references_20261103.json').read_text(encoding='utf-8'))
        mutations={
            'edge_frame_rate_conversion':('result=(2*numerator+source_fps)//(2*source_fps)','result=round(numerator/source_fps)'),
            'edge_asset_slot_remap':('type(index) is not int','not isinstance(index,int)'),
            'edge_inventory_transaction':('result=dict(stock)','result=stock'),
            'edge_windows_export_stem':("text.split('.',1)[0].upper() in reserved","text.split('.',1)[0].casefold() in reserved"),
            'edge_callback_execution':('except Exception as error:','except BaseException as error:'),
            'edge_timeline_events':('key=lambda row:(row[0],row[1])','key=lambda row:(row[0],repr(row[2]))'),
        }
        for case in edge_cases():
            with self.subTest(case=case.case_id):
                old,new=mutations[case.case_id];source=references[case.case_id]
                self.assertIn(old,source)
                result,grade=self.evaluate(case,source.replace(old,new))
                self.assertNotEqual(0,result.returncode,result.stdout+result.stderr)
                self.assertLess(grade.get('passed',0),case.assertion_count)

    def test_unexpected_subject_exception_does_not_crash_the_checker(self):
        for case in edge_cases():
            with self.subTest(case=case.case_id):
                source=case.seed_files['edge_tasks/task.py'].replace('return None','raise RuntimeError("broken implementation")')
                result,grade=self.evaluate(case,source)
                self.assertNotEqual(0,result.returncode)
                self.assertEqual(case.assertion_count,grade.get('total'),result.stdout+result.stderr)
                self.assertLess(grade['passed'],grade['total'])
