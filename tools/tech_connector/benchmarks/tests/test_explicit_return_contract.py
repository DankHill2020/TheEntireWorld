import unittest

from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.repair_prompt_enforcement_service import (
    validate_repair_response,
)


def _stage(requirement: str) -> ProjectEditPromptStage:
    return ProjectEditPromptStage(
        key="function_repair",
        label="Repair",
        system_prompt="",
        user_prompt="",
        metadata={
            "symbol": "resolve",
            "canonical_repair_contract": {
                "callable_name": "resolve",
                "atomic_owner_capsule_payload": {
                    "symbol": "resolve",
                    "requirements": [{"id": "R1", "text": requirement}],
                },
            },
        },
    )


class ExplicitReturnContractTests(unittest.TestCase):
    def test_explicit_value_contract_rejects_implicit_none_path(self):
        source = """def resolve(items):
    if not items:
        return ()
    for item in items:
        if item:
            return (item,)
"""
        rejection = validate_repair_response(
            _stage("Return a tuple containing the resolved items."), source
        )
        self.assertIn("fall through to implicit None", rejection)

    def test_all_branch_returns_are_accepted(self):
        source = """def resolve(items):
    if items:
        return tuple(items)
    else:
        return ()
"""
        self.assertEqual(
            "",
            validate_repair_response(
                _stage("Return a tuple containing the resolved items."), source
            ),
        )

    def test_procedure_contract_does_not_invent_return_requirement(self):
        source = """def resolve(items):
    for item in items:
        print(item)
"""
        self.assertEqual(
            "",
            validate_repair_response(_stage("Log every item exactly once."), source),
        )


if __name__ == "__main__":
    unittest.main()
