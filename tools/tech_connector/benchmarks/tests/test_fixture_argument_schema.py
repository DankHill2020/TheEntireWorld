import ast,unittest
from tech_connector.services.fixture_argument_schema_service import fixture_argument_schema as schema
class FixtureArgumentSchemaTests(unittest.TestCase):
 def shape(self,text):return schema(ast.parse(text,mode='eval').body)
 def test_scalar_fixture_does_not_admit_alternative_value_arrays(self):
  self.assertEqual({'type':'number'},self.shape('float'));self.assertEqual({'type':'integer'},self.shape('int'))
 def test_nested_event_records_preserve_numeric_and_text_fields(self):
  shape=self.shape('Iterable[Tuple[float, str]]')['anyOf'][0]
  self.assertEqual({'type':'number'},shape['items']['items'][0]);self.assertEqual({'type':'string'},shape['items']['items'][1]);self.assertEqual(2,shape['items']['minItems'])
 def test_iterator_expression_protocol_remains_available(self):
  shape=self.shape('Iterator[int]')['anyOf'][1]
  self.assertEqual(['$expr'],shape['required']);self.assertFalse(shape['additionalProperties'])
 def test_unknown_or_forward_opaque_type_is_not_guessed(self):
  self.assertEqual({},self.shape('OpaquePayload'));self.assertEqual({},schema(None))
 def test_forward_numeric_and_variadic_tuple(self):
  self.assertEqual({'type':'number'},self.shape("'float'"));self.assertEqual({'type':'array','items':{'type':'integer'}},self.shape('tuple[int, ...]'))

 def test_explicit_request_domains_supply_missing_draft_types(self):
  from tech_connector.services.fixture_argument_schema_service import request_argument_schema as request_shape
  text='seconds are signed real numbers and fps is a positive integer. events is an ordered iterable of (seconds, name) pairs.'
  self.assertEqual({'type':'integer'},request_shape('fps',text));self.assertEqual({'type':'number'},request_shape('seconds',text))
  fields=request_shape('events',text)['anyOf'][0]['items']['items']
  self.assertEqual([{'type':'number'},{}],fields)
 def test_unconstrained_field_and_similar_name_are_not_assigned_numeric_types(self):
  from tech_connector.services.fixture_argument_schema_service import request_argument_schema as request_shape
  self.assertEqual({},request_shape('payload','count is a positive integer.'))
  self.assertEqual({},request_shape('rate','frame_rate is a positive integer.'))

 def test_shared_subject_declaration_types_both_parameters(self):
  from tech_connector.services.fixture_argument_schema_service import request_argument_schema as request_shape
  for text in ('start/end are signed integer frame bounds.', 'start and end are signed integers.'):
   self.assertEqual({'type':'integer'},request_shape('start',text));self.assertEqual({'type':'integer'},request_shape('end',text))

 def test_rejection_domain_comes_only_from_named_original_condition(self):
  from tech_connector.services.fixture_argument_schema_service import rejection_scalar_schema as rejection
  self.assertEqual({'maximum':0},rejection('rate',['reject nonpositive rate with ValueError']))
  self.assertEqual({'exclusiveMaximum':0},rejection('cost',['Reject negative cost with ValueError']))
  self.assertEqual({},rejection('payload',['Reject negative cost with ValueError']))
  self.assertEqual({},rejection('rate',['rate is a positive integer']))
