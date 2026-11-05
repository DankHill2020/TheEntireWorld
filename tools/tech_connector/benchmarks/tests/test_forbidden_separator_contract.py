import ast
import unittest

from tech_connector.services.repair_prompt_enforcement_service import (
    _exact_forbidden_separator_errors,
)


CLAUSES = ["Reject names containing / or backslash with ValueError."]


class ForbiddenSeparatorContractTests(unittest.TestCase):
    def test_rejects_normalized_proxy_separator_check(self):
        node = ast.parse(
            r'''
def validate(name):
    stripped = name.strip()
    if "/" in stripped or "\\" in stripped.replace("\\", "/"):
        raise ValueError("unsafe")
    return stripped
'''
        ).body[0]

        errors = _exact_forbidden_separator_errors(node, CLAUSES)

        self.assertEqual(1, len(errors))
        self.assertIn("normalized proxy", errors[0])

    def test_accepts_direct_checks_of_both_separators(self):
        node = ast.parse(
            r'''
def validate(name):
    stripped = name.strip()
    if "/" in stripped or "\\" in stripped:
        raise ValueError("unsafe")
    return stripped
'''
        ).body[0]

        self.assertEqual([], _exact_forbidden_separator_errors(node, CLAUSES))


if __name__ == "__main__":
    unittest.main()
