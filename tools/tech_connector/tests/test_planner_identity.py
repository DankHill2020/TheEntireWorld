"""Dependency identities must survive prompt decomposition and graph construction."""
import pytest

from tech_connector.services.prompt import prompt_intent_service as intent
from tech_connector.services.prompt import prompt_task_splitter_service as splitter


def graph(rows):
    return splitter.build_request_task_graph(
        "Prepare the work", understanding=intent.RequestUnderstanding("Prepare the work"),
        problem_formulation={"candidate_plan": rows},
    )


@pytest.mark.parametrize("host", ["maya", "unreal", "blender", "garden", ""])
def test_outputs_are_linked_from_producers(host):
    prompt = "Find the scene, then search for its materials, then modify the shader and validate it."
    tasks = intent.understand_prompt_request_deterministic(prompt, host=host).tasks
    assert len(tasks) == 4
    for producer, consumer in zip(tasks, tasks[1:]):
        assert consumer.depends_on == [producer.task_id]
        assert consumer.required_inputs == producer.produces


def test_read_only_route_keeps_references_and_quoted_names():
    prompt = 'Find "design and export", then find its dependencies and report the result.'
    request = intent.understand_prompt_request_deterministic(prompt)
    g = splitter.build_request_task_graph(prompt, understanding=request)
    search, related, report = g["ordered_goals"]
    assert request.read_only_requested
    assert [row["action"] for row in g["ordered_goals"]] == ["search", "search", "report"]
    assert related["required_inputs"] == search["produces"]
    assert report["required_inputs"] == search["produces"] + related["produces"]


def test_explicit_prerequisite_retains_its_source_span():
    prompt = "Export the rig; before that validate it."
    plan = splitter.split_prompt_clauses(prompt)
    assert [clause.action for clause in plan.clauses] == ["validate", "execute"]
    for clause in plan.clauses:
        assert prompt[slice(*clause.source_span)] == clause.text


def test_bind_forward_aliases_and_preserve_dependency_order():
    rows = [
        dict(task_id="deliver", dependencies=["assets", "caption"], action="execute"),
        dict(id="caption", produces="title"),
        dict(step_id="assets", goal_id="images", produces=["cover", "preview"], depends_on="scan"),
        dict(task_id="scan", produces="sources"),
        dict(task_id="archive", depends_on=["scan"], required_inputs=["external"]),
    ]
    g = graph(rows)
    assert g["valid"]
    assert [t["task_id"] for t in g["ordered_goals"]] == ["scan", "images", "caption", "deliver", "archive"]
    assert g["goals"][0]["required_inputs"] == ["cover", "preview", "title"]
    assert g["goals"][-1]["required_inputs"] == ["external"]
    assert g["terminal_goal_ids"] == ["deliver", "archive"]


@pytest.mark.parametrize("bad", ["unknown", "second", "first"])
def test_unresolved_or_cyclic_plans_do_not_schedule(bad):
    g = graph([dict(task_id="first", depends_on=bad), dict(task_id="second", depends_on="first"),
               dict(task_id="independent")])
    assert not g["valid"]
    assert g["ordered_goals"] == []
    assert not splitter.next_achievable_goals(g)


def test_forward_chain_has_no_recursion_limit():
    g = graph([dict(task_id=str(i), depends_on=str(i+1)) for i in range(1200)] + [dict(task_id="1200")])
    assert [task["task_id"] for task in g["ordered_goals"]] == [str(i) for i in range(1200, -1, -1)]
