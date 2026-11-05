import unittest
from tech_connector.benchmarks.code_agent.tech_worker import _benchmark_resource_overrides

class BenchmarkResourceOverrideTests(unittest.TestCase):
    def test_explicit_process_only_layer_budget(self):
        self.assertEqual({},_benchmark_resource_overrides({}))
        self.assertEqual({'ollama_num_gpu':24},_benchmark_resource_overrides({'TECH_CONNECTOR_BENCH_OLLAMA_NUM_GPU':'24'}))
    def test_invalid_override_is_not_silently_clamped(self):
        for value in ['-1','1000','bad']:
            with self.assertRaises(ValueError):_benchmark_resource_overrides({'TECH_CONNECTOR_BENCH_OLLAMA_NUM_GPU':value})
