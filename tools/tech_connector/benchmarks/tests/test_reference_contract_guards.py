"""Reference quality guards flag source contradictions without rewriting code."""
import ast,unittest
from tech_connector.services.reference_contract_guard_service import reference_contract_guard_errors


class ReferenceContractGuardTests(unittest.TestCase):
    def errors(self,source,requirements):return reference_contract_guard_errors(ast.parse(source).body[0],requirements)

    def test_bool_exclusion_needs_executable_type_evidence(self):
        bad='def probe(value):\n    "Reject bool values."\n    if not isinstance(value, int): raise ValueError()\n    return value\n'
        clauses=['Inputs must be nonnegative integers excluding bool.']
        self.assertTrue(self.errors(bad,clauses))
        for condition in ('type(value) is not int','not isinstance(value,int) or isinstance(value,bool)'):
            self.assertEqual([],self.errors('def probe(value):\n    if '+condition+': raise ValueError()\n    return value\n',clauses))
        self.assertEqual([],self.errors(bad,['Allow bool and int values.']))

    def test_direct_input_writes_are_rejected_but_local_copies_are_allowed(self):
        bad='def probe(graph, roots):\n    def visit(node):\n        graph[node] = ()\n    for root in roots: visit(root)\n    return ()\n'
        self.assertTrue(self.errors(bad,['Do not mutate graph or roots.']))
        copied='def probe(graph, roots):\n    graph = dict(graph)\n    graph["new"] = ()\n    return tuple(roots)\n'
        self.assertEqual([],self.errors(copied,['Do not mutate graph or roots.']))
        self.assertEqual([],self.errors(bad,['Update graph in place.']))

    def test_seed_is_not_an_item_result_unless_explicitly_requested(self):
        source='def probe(initial, items):\n    result = [initial]\n    for item in items:\n        result.append(item)\n    return tuple(result)\n'
        self.assertTrue(self.errors(source,['Return one output after every item. Validate initial state.']))
        self.assertEqual([],self.errors(source,['Return the initial state and one output after every item.']))
        self.assertEqual([],self.errors(source.replace('result = [initial]','result = []'),['Return one output after every item.']))

    def test_no_source_is_changed_by_a_finding(self):
        source='def probe(values):\n    values.append(1)\n    return values\n'
        tree=ast.parse(source).body[0];before=ast.dump(tree)
        self.assertTrue(reference_contract_guard_errors(tree,['Keep inputs unchanged.']))
        self.assertEqual(before,ast.dump(tree))

    def test_nonnegative_type_only_reference_needs_sign_validation(self):
        requirements=['Both arguments must be nonnegative integers excluding bool, otherwise raise ValueError.']
        bad=ast.parse('def probe(a,b):\n    if type(a) is not int or type(b) is not int: raise ValueError()\n    return max(0,a-b)').body[0]
        self.assertTrue(any('nonnegative input validation' in issue for issue in reference_contract_guard_errors(bad,requirements)))
        good=ast.parse('def probe(a,b):\n    if type(a) is not int or type(b) is not int or a<0 or b<0: raise ValueError()\n    return max(0,a-b)').body[0]
        self.assertEqual([],reference_contract_guard_errors(good,requirements))
        delegated=ast.parse('def probe(a,b): return validated_helper(a,b)').body[0]
        self.assertEqual([],reference_contract_guard_errors(delegated,requirements,delegated_names={'validated_helper'}))

    def test_fixed_nonempty_final_state_is_not_per_item_history_on_empty_input(self):
        clauses=['Return a tuple of state after every item.','Validate initial state even for no items.']
        bad='def probe(initial,items):\n    state=initial\n    for item in items: state+=item\n    return (state,)'
        self.assertTrue(any('fixed-length nonempty sequence' in error for error in self.errors(bad,clauses)))
        self.assertEqual([],self.errors(bad,['Return a tuple containing final state.']))
        good='def probe(initial,items):\n    state=initial\n    result=[]\n    for item in items:\n        state+=item\n        result.append(state)\n    return tuple(result)'
        self.assertEqual([],self.errors(good,clauses))
