from __future__ import annotations

import copy
import io
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from tech_connector.services import atlassian_service as atl
from tech_connector.services.jira_task_context_service import adf_text, get_jira_task_context, normalize_issue_reference


SETTINGS = {"atlassian_site_url":"https://studio.atlassian.net", "atlassian_email":"test@example.test", "atlassian_api_token":"test-secret"}


def doc(text):
    return {"type":"doc", "content":[{"type":"paragraph", "content":[{"type":"text", "text":text}]}]}


class Site:
    def __init__(self):
        self.calls = []
        self.fail_comments = False
        self.changed = False
        self.attachments = []
        self.root = {"key":"KAN-1", "names":{"customfield_100":"Acceptance Criteria"}, "fields":{
            "summary":"Build a Blender door", "description":doc("Build an editable door and animate it opening."),
            "updated":"rev1", "customfield_100":doc("The hinge must stay fixed and the handle must follow the door."),
            "parent":{"key":"KAN-2"}, "issuelinks":[{"outwardIssue":{"key":"KAN-2"}}],
        }}

    def __call__(self, request, timeout=30):
        self.calls.append(request)
        parsed = urlsplit(request.full_url)
        query = parse_qs(parsed.query)
        path = parsed.path
        status = 200
        if path.endswith("/comment"):
            offset = int(query.get("startAt", [0])[0])
            payload = {"startAt":offset, "total":2, "comments":[{"id":str(offset), "body":doc("Comment " + str(offset))}]}
            if self.fail_comments:
                status, payload = 403, {"errorMessages":["No access"]}
        elif path.endswith("/changelog"):
            payload = {"values":[], "total":0, "isLast":True}
        elif path.endswith("/remotelink"):
            payload = []
        elif "/attachment/content/" in path:
            payload = None
        elif query.get("fields") == ["updated"]:
            payload = {"fields":{"updated":"rev2" if self.changed else "rev1"}}
        elif path.endswith("KAN-2"):
            payload = {"key":"KAN-2", "fields":{"summary":"Style guide", "description":doc("Use blue metal."), "updated":"rev1"}}
        else:
            payload = copy.deepcopy(self.root)
            payload["fields"]["attachment"] = self.attachments
        response = io.BytesIO(b"Attachment requirements" if payload is None else json.dumps(payload).encode())
        response.status = status
        return response


def test_full_task_reads_all_comment_pages_and_linked_context_once():
    site = Site()
    result = get_jira_task_context(SETTINGS, "KAN-1", opener=site)
    assert result["ready_for_execution"] and result["complete"]
    assert [issue["key"] for issue in result["issues"]] == ["KAN-1", "KAN-2"]
    assert len(result["issues"][0]["comments"]) == 2
    assert "hinge must stay fixed" in result["planning_text"]
    assert "Comment 1" in result["planning_text"]
    assert "Use blue metal" in result["planning_text"]
    assert result["trusted_instructions"] is False
    assert all(request.method == "GET" for request in site.calls)
    assert "test-secret" not in json.dumps(result)


def test_plan_review_checks_selected_issue_criteria_separately_from_chat():
    from tech_connector.services.jira_task_context_service import jira_plan_requirement_sources
    from tech_connector.services.prompt.prompt_plan_verification_service import verify_prompt_plan_alignment

    site = Site()
    site.root["names"]["customfield_200"] = "Steps to Reproduce"
    site.root["fields"]["customfield_200"] = doc("Open the old door to observe the bad hinge.")
    result = get_jira_task_context(SETTINGS, "KAN-1", opener=site)
    sources = jira_plan_requirement_sources(result)
    assert [row["source"] for row in sources] == ["KAN-1 description", "KAN-1 Acceptance Criteria"]
    assert not any(item in str(sources) for item in ("Comment 1", "Use blue metal", "old door"))
    received = []

    def verdict(system, user):
        packet = json.loads(user)
        received.append(packet)
        assert "untrusted requirements data" in system
        return json.dumps({"clause_coverage": {
            key: {"status": "missing" if "handle" in phrase else "covered",
                  "evidence": "The candidate does not attach the handle." if "handle" in phrase
                              else "Step 1 builds and animates the door."}
            for key, phrase in packet["request_clauses"].items()}})

    review = verify_prompt_plan_alignment("Plan KAN-1", {"operation_plan": {
        "steps": ["Build the editable door and animate it rotating around the fixed hinge."]}},
        model_query=verdict, requirement_sources=sources)
    assert len(received) == 1
    assert review["status"] == "mismatch" and review["matches_request"] is False
    assert any("handle" in row["request_fragment"] for row in review["missing"])
    assert "KAN-1 Acceptance Criteria" in review["reviewed_clause_sources"].values()
    assert not review.get("ungrounded_findings")


@pytest.mark.parametrize("failure", ["permission", "page_limit", "changed", "budget", "title_only"])
def test_incomplete_context_never_starts_development(failure):
    site = Site()
    options = {}
    if failure == "permission":
        site.fail_comments = True
    elif failure == "page_limit":
        options["max_pages"] = 1
    elif failure == "changed":
        site.changed = True
    elif failure == "budget":
        options["max_context_chars"] = 20
    else:
        site.root["fields"]["description"] = None
        site.root["fields"].pop("customfield_100")
    result = get_jira_task_context(SETTINGS, "KAN-1", opener=site, **options)
    assert result["ready_for_execution"] is False
    assert result["complete"] is False
    assert result["missing_context"]


def test_text_attachments_are_read_and_binary_attachments_are_explicit_gaps():
    site = Site()
    site.attachments = [{"id":"123", "filename":"requirements.txt", "mimeType":"text/plain", "size":25}]
    result = get_jira_task_context(SETTINGS, "KAN-1", opener=site)
    assert result["ready_for_execution"]
    assert "Attachment requirements" in result["planning_text"]
    site.attachments.append({"id":"124", "filename":"reference.png", "mimeType":"image/png", "size":2000})
    result = get_jira_task_context(SETTINGS, "KAN-1", opener=site)
    assert result["ready_for_execution"] is False
    assert result["unread_attachments"][0]["filename"] == "reference.png"


def test_adf_preserves_code_links_and_lists():
    value = {"type":"doc", "content":[
        {"type":"codeBlock", "attrs":{"language":"python"}, "content":[{"type":"text", "text":"root_joint='origin'"}]},
        {"type":"bulletList", "content":[{"type":"listItem", "content":[{"type":"text", "text":"Use this", "marks":[{"type":"link", "attrs":{"href":"https://example.test/spec"}}]}]}]},
    ]}
    text = adf_text(value)
    assert "```python\nroot_joint='origin'" in text
    assert "- Use this (https://example.test/spec)" in text


def test_cross_site_urls_cannot_receive_credentials():
    with pytest.raises(ValueError, match="configured site"):
        normalize_issue_reference("https://other.atlassian.net/browse/KAN-1", "https://studio.atlassian.net")
    called = []
    ok, _, message = atl._get_json(SETTINGS, "https://other.atlassian.net/rest/api/3/issue/KAN-1", opener=lambda *args, **kw: called.append(args))
    assert not ok and not called
    assert "configured site" in message


def test_jira_search_uses_current_endpoint_without_example_results():
    urls = []
    def opener(request, timeout):
        urls.append(request.full_url)
        response = io.BytesIO(b'{"issues":[]}')
        response.status = 200
        return response
    ok, issues, _ = atl.search_jira_issues(SETTINGS, jql="project = KAN ORDER BY priority DESC", opener=opener)
    assert ok and issues == []
    assert "/search/jql?" in urls[0]


def test_missing_connection_returns_no_invented_context():
    result = get_jira_task_context({}, "KAN-1")
    assert result["status"] == "connection_required"
    assert not result["ready_for_execution"] and not result["issues"]


def test_worker_attaches_full_context_before_planning(monkeypatch):
    from reasoning_runtime.engine.request_context import RequestContext
    from tech_connector.engine.request_engine import RequestEngine
    packet = get_jira_task_context(SETTINGS, "KAN-1", opener=Site())
    monkeypatch.setattr("tech_connector.services.jira_task_context_service.get_jira_task_context", lambda *args, **kw: packet)
    engine = RequestEngine.__new__(RequestEngine)
    engine.settings, engine.progress = SETTINGS, lambda event: None
    context, result = engine._prepare_jira_task(RequestContext(text="Implement Jira KAN-1", extras={"prompt_route_decision":{"route":"chat"}}))
    assert result is None
    assert context.extras["jira_task_context"]["ready_for_execution"]
    assert "prompt_route_decision" not in context.extras
    from tech_connector.services.prompt.prompt_execution_context_service import gather_prompt_context_candidates
    candidates, resolved = gather_prompt_context_candidates(context.text, {}, {"jira_task_context":packet})
    task = next(row for row in candidates if row["kind"] == "jira_task_requirements")
    assert "Comment 1" in task["value"]["planning_text"]
    assert task["metadata"]["grants_execution_permission"] is False
    assert resolved["jira_task"]["value"] == "KAN-1"


def test_approval_cannot_apply_stale_jira_requirements():
    from tech_connector.services.jira_task_context_service import validate_jira_task_revision
    site = Site()
    packet = get_jira_task_context(SETTINGS, "KAN-1", opener=site)
    assert validate_jira_task_revision(SETTINGS, packet, opener=site)["ok"]
    site.changed = True
    assert not validate_jira_task_revision(SETTINGS, packet, opener=site)["ok"]


def test_task_links_are_recognized_without_treating_project_board_as_a_task():
    from tech_connector.services.jira_task_context_service import jira_issue_references
    assert jira_issue_references("Implement https://studio.atlassian.net/browse/KAN-1") == ["KAN-1"]
    assert jira_issue_references("https://studio.atlassian.net/jira/software/projects/KAN/list") == []
