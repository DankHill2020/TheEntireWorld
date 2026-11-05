import tempfile,unittest
from pathlib import Path
from tech_connector.services.live_named_symbol_service import live_named_symbol_hits
from tech_connector.services.project_search_service import _requested_function_name
class FreshNamedLookupTests(unittest.TestCase):
 def test_host_before_named_function(self):self.assertEqual('export_fbx',_requested_function_name('Where is Blender export_fbx? Give path and signature.'))
 def test_new_source_is_found_and_comments_do_not_count(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);(root/'x.py').write_text('# def brand_new(): pass\n');self.assertFalse(live_named_symbol_hits('brand_new',[folder]));(root/'x.py').write_text('def brand_new(value):\n return value\n');hits=live_named_symbol_hits('brand_new',[folder]);self.assertEqual(1,len(hits));self.assertEqual(1,hits[0].start_line)
 def test_breadth_first_scan_does_not_get_lost_in_generated_results(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);(root/'results').mkdir();(root/'results/old.py').write_text('def target():pass');(root/'src').mkdir();(root/'src/new.py').write_text('def target():return 1');hits=live_named_symbol_hits('target',[folder]);self.assertEqual(1,len(hits));self.assertIn('new.py',hits[0].path)

 def test_explicit_module_disambiguates_same_named_helpers(self):
  from unittest.mock import patch
  from reasoning_runtime.engine.request_context import RequestContext
  from tech_connector.engine.request_engine import RequestEngine
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);(root/'skinning_utils.py').write_text('def import_weights(mesh):return mesh');(root/'other.py').write_text('def import_weights(mesh):return mesh')
   with patch('tech_connector.services.symbol_lookup_service.find_symbols',return_value=[]):
    result=RequestEngine()._fast_named_symbol_lookup(RequestContext(text='Find import_weights in skinning_utils. Give path and signature.',project_roots=(folder,)))
   self.assertEqual('answer',result.action);self.assertIn('skinning_utils.py',result.text)
