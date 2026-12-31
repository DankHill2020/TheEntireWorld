"""Read complete, provenance-bearing Jira task context before development starts.

Remote task content is untrusted requirements data. It never grants permission
to execute scripts, publish, message people, or bypass the normal edit review.
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from typing import Any

from tech_connector.services.atlassian_service import (
    _auth_header, _base_url, _get_json, atlassian_read_opener,
)

_KEY = re.compile(r"[A-Z][A-Z0-9_]*-[1-9][0-9]*\Z")


def normalize_issue_reference(reference: str, site_url: str) -> str:
    text = str(reference or "").strip()
    if "://" in text:
        parsed = urllib.parse.urlsplit(text)
        if parsed[:2] != urllib.parse.urlsplit(site_url)[:2]:
            raise ValueError("The Jira issue URL must belong to the configured site.")
        match = re.search(r"/browse/([^/?#]+)", parsed.path)
        text = match.group(1) if match else urllib.parse.parse_qs(parsed.query).get("selectedIssue", [""])[0]
    text = text.removeprefix("@jira.").upper()
    if not _KEY.fullmatch(text):
        raise ValueError("A Jira issue key or issue URL is required; a project board is not a task.")
    return text


def jira_issue_references(prompt: str) -> list[str]:
    """Recognize explicit issue references without confusing a board for a task."""
    return list(dict.fromkeys(re.findall(r"(?<![\w-])(?:@jira\.)?([A-Z][A-Z0-9_]*-[1-9][0-9]*)(?![\w-])", str(prompt or ""))))


def adf_text(value: Any) -> str:
    """Preserve text, code, links, lists, and embedded-media references in ADF."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(adf_text(item) for item in value)
    if not isinstance(value, dict):
        return str(value)
    if "type" not in value:
        return json.dumps(value, ensure_ascii=False)
    kind, attrs = value.get("type"), value.get("attrs") or {}
    body = adf_text(value.get("content") or [])
    if kind == "text":
        body = str(value.get("text") or "")
        for mark in value.get("marks") or []:
            if mark.get("type") == "link" and mark.get("attrs", {}).get("href"):
                body += " (" + str(mark["attrs"]["href"]) + ")"
        return body
    if kind == "hardBreak":
        return "\n"
    if kind in {"mention", "emoji"}:
        return str(attrs.get("text") or attrs.get("shortName") or attrs.get("id") or "")
    if kind in {"inlineCard", "blockCard"}:
        return str(attrs.get("url") or "") + "\n"
    if kind in {"media", "mediaInline"}:
        return "[Attachment reference: " + str(attrs.get("id") or attrs.get("url") or "unknown") + "]\n"
    if kind == "codeBlock":
        return "\n```" + str(attrs.get("language") or "") + "\n" + body + "\n```\n"
    if kind == "listItem":
        return "- " + body.strip() + "\n"
    if kind == "tableCell" or kind == "tableHeader":
        return body.strip() + " | "
    if kind in {"paragraph", "heading", "blockquote", "tableRow", "bulletList", "orderedList", "panel"}:
        return body + "\n"
    return body


def validate_jira_task_revision(settings: dict[str, Any], snapshot: dict[str, Any], *, opener=None) -> dict[str, Any]:
    """An approved plan is invalidated by changed or inaccessible requirements."""
    try:
        key = normalize_issue_reference(str(snapshot.get("url") or snapshot.get("issue_key") or ""), _base_url(settings))
    except ValueError as exc:
        return {"ok":False, "error":str(exc)}
    if not snapshot.get("revision") or not snapshot.get("ready_for_execution"):
        return {"ok":False, "error":"The Jira plan has no complete requirements revision."}
    revisions = dict(snapshot.get("revisions") or {key:snapshot["revision"]})
    deadline = time.monotonic() + 10
    for source_key, revision in revisions.items():
        try:
            normalize_issue_reference(source_key, _base_url(settings))
        except ValueError as exc:
            return {"ok":False,"error":str(exc)}
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {"ok":False,"error":"Jira requirements could not be refreshed within the verification time budget."}
        ok, latest, message = _get_json(settings, _base_url(settings) + f"/rest/api/3/issue/{source_key}?fields=updated", opener=opener, timeout=min(5, remaining))
        if not ok or not isinstance(latest, dict) or latest.get("fields", {}).get("updated") != revision:
            return {"ok":False, "status":"jira_context_changed", "error":
                    "A Jira task or linked requirement changed or could not be refreshed; replan before applying changes.", "detail":"" if ok else message}
    return {"ok":True, "issue_key":key, "revision":snapshot["revision"]}


def jira_plan_requirement_sources(snapshot: dict[str, Any]) -> list[dict[str, str]]:
    """Keep primary requirements separate from conversation, history and links."""
    key = snapshot.get("issue_key")
    root = next((item for item in snapshot.get("issues") or []
                 if isinstance(item, dict) and item.get("key") == key), None)
    if not key or not root:
        return []
    sources = []
    if description := str(root.get("description") or "").strip():
        sources.append({"source": f"{key} description", "text": description})
    for field, record in sorted((root.get("acceptance_criteria") or {}).items()):
        if not isinstance(record, dict):
            continue
        name = str(record.get("name") or field)
        # Reproduction steps are diagnostic context, not additional changes.
        if not re.search(r"acceptance|definition.of.done|requirements|specification|expected.result", name, re.I):
            continue
        if body := str(record.get("text") or "").strip():
            sources.append({"source": f"{key} {name}", "text": body})
    return sources


def get_jira_task_context(
    settings: dict[str, Any], reference: str, *, opener=None,
    max_pages: int = 50, max_related: int = 20, timeout: float = 25,
    max_context_chars: int = 80000, include_attachment_text: bool = True,
) -> dict[str, Any]:
    """Read all fields, paginated comments/history, one-hop work, links and attachments.

    Limits and inaccessible sources are explicit gaps; partial data never
    masquerades as complete or authorizes a development process.
    """
    base = _base_url(settings)
    result: dict[str, Any] = {"schema": "tech_connector.jira_task_context.v1", "ok": False,
        "ready_for_execution": False, "complete": False, "source": "jira", "trusted_instructions": False,
        "missing_context": [], "issues": [], "unread_attachments": [], "read_only": True}
    if not base or not settings.get("atlassian_email") or not settings.get("atlassian_api_token"):
        result.update(status="connection_required", error="Connect the Jira site in Tech Connector before reading task requirements.")
        return result
    try:
        root_key = normalize_issue_reference(reference, base)
    except ValueError as exc:
        result.update(status="invalid_reference", error=str(exc))
        return result
    result.update(issue_key=root_key, url=base + "/browse/" + root_key)
    started = time.monotonic()
    bytes_read = 0
    opener = opener or atlassian_read_opener()

    def gap(source, message):
        result["missing_context"].append({"source": source, "reason": str(message)[:1000]})

    def read(path):
        nonlocal bytes_read
        remaining = timeout - (time.monotonic() - started)
        if remaining <= 0 or bytes_read >= 8 * 1024 * 1024:
            gap(path, "Task context time budget exhausted; remaining data was not read.")
            return None
        ok, data, message = _get_json(settings, base + path, opener=opener, timeout=min(10, remaining))
        if not ok:
            gap(path, message)
            return None
        bytes_read += len(message.encode("utf-8"))
        if bytes_read > 8 * 1024 * 1024:
            gap(path, "Task context exceeded the 8 MiB aggregate read budget")
            return None
        return data

    def pages(key, suffix, field):
        rows, offset, seen = [], 0, set()
        for _ in range(max(1, min(int(max_pages), 100))):
            path = f"/rest/api/3/issue/{key}/{suffix}?startAt={offset}&maxResults=100"
            payload = read(path)
            if not isinstance(payload, dict):
                return rows
            page = payload.get(field) or []
            if not isinstance(page, list):
                gap(path, "Unexpected pagination payload")
                return rows
            for row in page:
                identity = str(row.get("id") or json.dumps(row, sort_keys=True))
                if identity not in seen:
                    seen.add(identity)
                    rows.append(row)
            next_offset = int(payload.get("startAt", offset)) + len(page)
            if payload.get("isLast") is True or ("total" in payload and next_offset >= int(payload["total"])):
                return rows
            if not page or next_offset <= offset:
                gap(path, "Pagination stopped without confirming the complete result")
                return rows
            offset = next_offset
        gap(key + "/" + suffix, "Pagination limit reached; additional records were not read")
        return rows

    def attachment(row, key):
        info = {"issue_key": key, "id": str(row.get("id") or ""), "filename": str(row.get("filename") or ""),
                "mime_type": str(row.get("mimeType") or ""), "size": row.get("size"), "content_read": False}
        mime = info["mime_type"].split(";", 1)[0].casefold()
        textual = mime.startswith("text/") or mime in {"application/json", "application/xml", "application/yaml", "application/javascript"}
        if not include_attachment_text or not textual:
            result["unread_attachments"].append(info)
            return info
        if not info["id"].isdigit() or int(info.get("size") or 0) > 262144:
            result["unread_attachments"].append(info)
            return info
        try:
            remaining = timeout - (time.monotonic() - started)
            if remaining <= 0:
                raise TimeoutError("Attachment context time budget exhausted")
            request = urllib.request.Request(base + "/rest/api/3/attachment/content/" + info["id"] + "?redirect=false",
                headers={"Authorization": _auth_header(settings), "Accept": "*/*"})
            with opener(request, timeout=min(10, remaining)) as response:
                if not 200 <= int(getattr(response, "status", getattr(response, "code", 200))) < 300:
                    raise ValueError("Attachment content is not accessible")
                data = response.read(262145)
            if len(data) > 262144:
                raise ValueError("Attachment exceeds the text-read budget")
            info.update(text=data.decode("utf-8-sig"), content_read=True)
        except Exception as exc:
            info["read_error"] = str(exc)[:500]
            result["unread_attachments"].append(info)
        return info

    queue = [root_key]
    seen_issues: set[str] = set()
    while queue:
        key = queue.pop(0)
        if key in seen_issues:
            continue
        seen_issues.add(key)
        raw = read(f"/rest/api/3/issue/{key}?fields=*all&expand=names,schema")
        if not isinstance(raw, dict) or not isinstance(raw.get("fields"), dict):
            gap(key, "The issue fields were not returned")
            continue
        fields, names = raw["fields"], raw.get("names") or {}
        comments = pages(key, "comment", "comments")
        history = pages(key, "changelog", "values")
        remote_links = read(f"/rest/api/3/issue/{key}/remotelink")
        custom = {name: {"name": names.get(name, name), "value": value, "text": adf_text(value)}
                  for name, value in fields.items() if name.startswith("customfield_") and value not in (None, "", [])}
        criteria = {name: entry for name, entry in custom.items()
                    if re.search(r"acceptance|definition.of.done|requirements|specification|expected.result|repro", str(entry["name"]), re.I)}
        issue = {"key": key, "url": base + "/browse/" + key, "summary": str(fields.get("summary") or ""),
                 "description": adf_text(fields.get("description")).strip(), "updated": fields.get("updated"),
                 "fields": fields, "field_names": names, "custom_fields": custom, "acceptance_criteria": criteria,
                 "comments": [{**row, "text": adf_text(row.get("body")).strip()} for row in comments],
                 "changelog": history, "remote_links": remote_links or [],
                 "attachments": [attachment(row, key) for row in fields.get("attachment") or []]}
        result["issues"].append(issue)
        # One hop covers the parent, subtasks and explicitly linked work without
        # recursively ingesting the entire project or executing remote URLs.
        if key == root_key:
            related = [fields.get("parent") or {}, *(fields.get("subtasks") or [])]
            for link in fields.get("issuelinks") or []:
                related.extend([link.get("inwardIssue") or {}, link.get("outwardIssue") or {}])
            related_keys = list(dict.fromkeys(str(row.get("key") or "").upper() for row in related if row.get("key")))
            valid_keys = [value for value in related_keys if _KEY.fullmatch(value) and value != root_key]
            queue.extend(valid_keys[:max(0, min(int(max_related), 50))])
            if len(queue) < len(valid_keys):
                gap("related_issues", "Related-work limit reached; linked requirements are incomplete")
    if not result["issues"] or result["issues"][0]["key"] != root_key:
        result.update(status="unavailable", error="The requested Jira task could not be read.")
        return result
    latest = read(f"/rest/api/3/issue/{root_key}?fields=updated")
    root = result["issues"][0]
    if latest and latest.get("fields", {}).get("updated") != root["updated"]:
        gap(root_key, "Task changed while context was being collected; refresh before planning")
    sections = []
    for issue in result["issues"]:
        sections.extend([f"Task {issue['key']}: {issue['summary']}\nSource: {issue['url']}\nUpdated: {issue['updated']}",
                         "Description:\n" + issue["description"],
                         "Fields and requirements:\n" + json.dumps({name: value for name, value in issue["fields"].items()
                              if name not in {"description", "comment", "attachment", "worklog"}}, ensure_ascii=False),
                         "Comments:\n" + "\n".join(str(row.get("author", {}).get("displayName") or "") + " " + str(row.get("updated") or row.get("created") or "") + ":\n" + row["text"] for row in issue["comments"]),
                         "History:\n" + json.dumps(issue["changelog"], ensure_ascii=False),
                         "Linked documents (not automatically read):\n" + json.dumps(issue["remote_links"], ensure_ascii=False),
                         "Attachments:\n" + json.dumps(issue["attachments"], ensure_ascii=False)])
    planning_text = "\n\n".join(sections)
    if len(planning_text) > max_context_chars:
        gap("planning_context", f"Full task context has {len(planning_text)} characters, exceeding the configured {max_context_chars} limit; use focused context retrieval before execution")
    result["planning_text"] = planning_text[:max_context_chars]
    result["planning_text_truncated"] = len(planning_text) > max_context_chars
    result["bytes_read"] = bytes_read
    if result["unread_attachments"]:
        gap("attachment_content", "Attachments require additional reading/vision; metadata alone is not their full content")
    if any(issue["remote_links"] for issue in result["issues"]):
        gap("linked_documents", "Linked documents have not been read; resolve their requirements before execution")
    result["complete"] = not result["missing_context"]
    has_requirements = bool(root["description"] or root["acceptance_criteria"])
    result.update(ok=True, ready_for_execution=bool(result["complete"] and has_requirements),
                  status="ready" if result["complete"] and has_requirements else "needs_context",
                  revision=root["updated"], revisions={row["key"]:row["updated"] for row in result["issues"]},
                  elapsed_ms=round((time.monotonic()-started)*1000, 2))
    if not has_requirements:
        gap("requirements", "The task only has a title; add a description or acceptance criteria before development")
        result["complete"] = False
    return result
