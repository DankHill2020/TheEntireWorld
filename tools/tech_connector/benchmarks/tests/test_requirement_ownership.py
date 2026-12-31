"""Check requirement boundaries, method ownership and the scope of file proofs."""

from pathlib import Path

import pytest

from tech_connector.services.implementation_plan_quality_service import enrich_implementation_plan
from tech_connector.services.project_edit.planning.requirements import (
    extract_project_edit_artifact_requirements,
)
from tech_connector.services.project_edit.proof.requirements import _expanded_ephemeral_behavior_rows


@pytest.mark.parametrize("clause", [
    "Analyzer must inspect and update the record",
    "Analyzer must inspect names, formats, and call audit(items)",
    "Create blend(frame, save)",
    "Provide 'ready, set'",
])
def test_only_independent_actions_are_split(clause):
    prompt = f"{clause} and write the output."
    rows = extract_project_edit_artifact_requirements(prompt)
    assert [row["text"] for row in rows] == [clause, "write the output"]


def test_sentence_ending_is_not_a_method_receiver():
    texts = ["fill() loads the rows", "flush() delegates to sink.persist()"]
    chunk = {
        "owner": "Buffer", "path": "cache.py", "kind": "class", "chunk_id": "B",
        "requirements": [
            {"id": f"R{i}", "text": text, "semantic_role": "behavior"}
            for i, text in enumerate(texts, 1)
        ],
    }
    plan = enrich_implementation_plan(
        {"chunks": [chunk]}, original_prompt="Implement Buffer. " + ". ".join(texts)
    )
    methods = plan["chunks"][0]["declaration_contract"]["required_methods"]
    assert {"fill", "flush"} <= set(methods)
    assert "persist" not in methods


_RESOLVER = """from pathlib import Path
def locate(folder, file):
    parent = Path(folder).absolute().resolve()
    item = Path(file)
    if not item.is_absolute():
        item = parent / item
    if not item.suffix:
        item = item.with_suffix('.fbx')
    item = item.resolve()
    try:
        item.relative_to(parent)
    except ValueError:
        raise
    return item
"""
_FORWARDER = """from .paths import locate
def export(folder, file):
    return locate(folder, file)
"""


def _pending_path_checks(resolver=_RESOLVER, caller=_FORWARDER, operation="resolve export paths"):
    files = [
        ("tools/paths.py", "", resolver),
        ("tools/a.py", "", caller),
        ("tools/b.py", "", _FORWARDER),
    ]
    plan = {"behavior_contracts": [{
        "behavior_id": "B1", "requirement_id": "R1", "polarity": "success",
        "operation": operation, "expected_observations": ["paths are contained"],
        "production_owners": [{
            "path": path, "symbol": Path(path).stem, "callable_name": Path(path).stem
        } for path, _, _ in files],
    }]}
    return _expanded_ephemeral_behavior_rows(plan, generated_files=files)


def test_shared_path_proof_requires_actual_delegation_and_rejection():
    assert not _pending_path_checks()
    assert _pending_path_checks(resolver=_RESOLVER.replace("raise", "pass"))
    assert _pending_path_checks(resolver=_RESOLVER.replace("item = item.resolve()", ""))
    assert _pending_path_checks(caller=_FORWARDER.replace(".paths", ".unrelated"))
    assert _pending_path_checks(caller=_FORWARDER.replace("locate(folder, file)", "locate(file, folder)"))
    assert _pending_path_checks(operation="delete files at the export paths")
