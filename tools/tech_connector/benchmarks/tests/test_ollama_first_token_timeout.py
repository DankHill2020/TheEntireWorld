"""The stream socket must respect first-token grace and caller deadlines."""
import io
import unittest
from unittest.mock import Mock,patch
from tech_connector.services.llm_router_service import _query_ollama


class OllamaFirstTokenTimeoutTests(unittest.TestCase):
    def test_socket_does_not_preempt_initial_silence_budget(self):
        for wall,progress,expected in ((90,30,90),(20,30,20),(300,60,120)):
            with self.subTest(wall=wall,progress=progress):
                opener=Mock()
                opener.open.return_value=io.BytesIO(b'{"response":"ok","done":true}\n')
                with patch('tech_connector.services.ollama_service.ensure_ollama_server',return_value=(True,'')),patch('tech_connector.services.ollama_service.resolve_ollama_model_name',side_effect=lambda value:value),patch('urllib.request.build_opener',return_value=opener):
                    result=_query_ollama('qwen3.5:9b','read-only model request',timeout=wall,no_progress_seconds=progress,max_wall_seconds=wall)
                self.assertEqual('ok',result)
                self.assertEqual(expected,opener.open.call_args.kwargs['timeout'])
                self.assertLessEqual(expected,wall)
    def test_timeout_cleanup_cannot_block_the_requesting_thread(self):
        import threading
        from tech_connector.services import llm_router_service as router
        waiting=threading.Event();release=threading.Event();closing=threading.Event()
        close_threads=[]
        class Stream:
            reads=0
            def __enter__(self):return self
            def __exit__(self,*args):self.close()
            def readline(self):
                self.reads+=1
                if self.reads==1:return b'{"response":"first","done":false}\n'
                waiting.set();release.wait(3)
                return b'{"done":true}\n'
            def close(self):
                close_threads.append(threading.get_ident());closing.set();release.wait(3)
        opener=Mock();opener.open.return_value=Stream()
        try:
            with patch('tech_connector.services.ollama_service.ensure_ollama_server',return_value=(True,'')),patch('tech_connector.services.ollama_service.resolve_ollama_model_name',side_effect=lambda value:value),patch('urllib.request.build_opener',return_value=opener),patch.object(router.time,'monotonic',side_effect=lambda:11.0 if waiting.is_set() else 0.0):
                with self.assertRaises(TimeoutError):
                    _query_ollama('qwen3.5:9b','read only',timeout=10,max_wall_seconds=10)
            self.assertTrue(closing.wait(1))
            self.assertNotIn(threading.get_ident(),close_threads)
            self.assertFalse(release.is_set())
        finally:release.set()
