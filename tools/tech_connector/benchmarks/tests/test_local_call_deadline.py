"""Explicit short local deadlines must not silently become thirty seconds."""
import threading
import time
import unittest
from unittest.mock import patch
from tech_connector.services.llm_router_service import _query_ollama


class StalledResponse:
    def __init__(self): self.stopped = threading.Event()
    def __enter__(self): return self
    def __exit__(self,*args): self.close()
    def close(self): self.stopped.set()
    def readline(self):
        self.stopped.wait(5)
        return b'{"response":"too late","done":true}\n'


class LocalCallDeadlineTests(unittest.TestCase):
    def test_requested_timeout_and_wall_ceiling_are_honored(self):
        for timeout,wall in [(1,None),(10,1)]:
            response = StalledResponse()
            with patch('tech_connector.services.ollama_service.ensure_ollama_server',return_value=(True,'ready')), \
                 patch('tech_connector.services.ollama_service.resolve_ollama_model_name',return_value='example'), \
                 patch('urllib.request.build_opener') as opener:
                opener.return_value.open.return_value = response
                started = time.monotonic()
                with self.assertRaises(TimeoutError):
                    _query_ollama('example','test',timeout=timeout,max_wall_seconds=wall)
                self.assertLess(time.monotonic()-started,2)
                self.assertTrue(response.stopped.is_set())


if __name__ == '__main__': unittest.main()
