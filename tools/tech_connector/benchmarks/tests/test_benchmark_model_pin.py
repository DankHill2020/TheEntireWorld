import json,os,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from tech_connector.benchmarks.code_agent.tech_worker import run_worker


class BenchmarkModelPinTests(unittest.TestCase):
    def test_named_cloud_model_pinned_and_unavailable_route_not_substituted(self):
        previous=Path.cwd()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);request=root/'request.json';result=root/'result.json'
            request.write_text(json.dumps({'workspace':str(root),'prompt':'Edit task.py','model':'openai:gpt-6.1-sol'}))
            seen={}
            def route(model,settings):
                seen.update(settings)
                return SimpleNamespace(provider='openai',model='gpt-6.1-sol',cloud_active=False,transport='account')
            try:
                with patch('tech_connector.services.settings_service.load_settings',return_value={'auto_select_openai_model_by_depth':True}),patch('tech_connector.services.llm_router_service.resolve_llm_provider_route',side_effect=route):
                    code=run_worker(request,result)
                self.assertEqual(3,code);self.assertFalse(seen['auto_select_openai_model_by_depth'])
                self.assertEqual('provider_unavailable',json.loads(result.read_text())['status'])
            finally:os.chdir(previous)
