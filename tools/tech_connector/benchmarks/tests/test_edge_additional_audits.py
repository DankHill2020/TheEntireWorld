import json,subprocess,sys,tempfile,unittest
from pathlib import Path
from tech_connector.benchmarks.code_agent.edge_cases import edge_cases
from tech_connector.benchmarks.code_agent.edge_audit import edge_audit_source

class AdditionalEdgeAuditTests(unittest.TestCase):
    def test_independent_audits_accept_test_only_references(self):
        references=json.loads((Path(__file__).with_name('fixtures')/'edge_references_20261103.json').read_text(encoding='utf-8'))
        for case in edge_cases():
            with self.subTest(case=case.case_id),tempfile.TemporaryDirectory() as folder:
                root=Path(folder);package=root/'edge_tasks';package.mkdir()
                (package/'__init__.py').write_text('',encoding='utf-8')
                (package/'task.py').write_text(references[case.case_id],encoding='utf-8')
                grader=root/'extra_audit.py';grader.write_text(edge_audit_source(case.case_id),encoding='utf-8')
                result=subprocess.run([sys.executable,str(grader),str(root)],capture_output=True,text=True,encoding='utf-8',timeout=10)
                self.assertEqual(0,result.returncode,result.stdout+result.stderr)
                grade=json.loads(result.stdout.strip().splitlines()[-1])
                self.assertGreater(grade['total'],0)
                self.assertEqual(grade['total'],grade['passed'],str(grade))
