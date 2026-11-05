import ast,unittest
from tech_connector.services.fixture_protocol_capability_service import needs_callable_fixture_body
from tech_connector.services.fixture_probe_proof_service import validate_fixture_expression

class FixtureProtocolCapabilityTests(unittest.TestCase):
    def function(self,signature):return ast.parse(signature+':\n    pass').body[0]
    def test_callable_annotations_require_existing_test_body_writer(self):
        for signature in ['def execute(callbacks: list[Callable[[object], object]], initial)', 'def execute(callback: typing.Callable, initial)', 'def execute(callback: "Callable[[int], int]", initial)']:
            self.assertTrue(needs_callable_fixture_body(self.function(signature),''))
    def test_original_callable_contract_is_retained_when_candidate_types_are_object(self):
        self.assertTrue(needs_callable_fixture_body(self.function('def execute(callbacks: object, initial: object)'), 'Callbacks is a non-string iterable of callables.'))
        self.assertFalse(needs_callable_fixture_body(self.function('def execute(events: list, duration: float)'), 'Events is an iterable of timestamp and payload pairs.'))
        self.assertFalse(validate_fixture_expression('lambda value: value+1'))
