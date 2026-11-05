"""A local runner reset must not discard an entire coding workflow."""
import io
import unittest
from unittest.mock import patch
from tech_connector.services import llm_router_service as router


class LocalTransportRecoveryTests(unittest.TestCase):
    def execute(self, responses):
        with patch('tech_connector.services.ollama_service.ensure_ollama_server',return_value=(True,'ready')), \
             patch('tech_connector.services.ollama_service.resolve_ollama_model_name',return_value='example'), \
             patch('urllib.request.build_opener') as opener:
            opener.return_value.open.side_effect=responses
            result=router._query_ollama('example','test',timeout=10)
            return result,opener.return_value.open.call_count

    def test_reset_discards_partial_text_and_retries_once(self):
        broken=io.BytesIO(b'{"response":"partial bad code"}\n{"error":"connection was forcibly closed by the remote host"}\n')
        good=io.BytesIO(b'{"response":"complete code","done":true,"eval_count":2}\n')
        value,calls=self.execute([broken,good])
        self.assertEqual(value,'complete code')
        self.assertEqual(calls,2)
        self.assertEqual(router.pop_last_inference_metrics()['transport_retry_count'],1)

    def test_other_model_errors_are_not_retried(self):
        with self.assertRaisesRegex(RuntimeError,'invalid format'):
            self.execute([io.BytesIO(b'{"error":"invalid format"}\n')])

    def test_second_reset_still_fails(self):
        broken=lambda:io.BytesIO(b'{"error":"connection reset by peer"}\n')
        with self.assertRaisesRegex(RuntimeError,'connection reset'):
            self.execute([broken(),broken()])


if __name__=='__main__': unittest.main()
