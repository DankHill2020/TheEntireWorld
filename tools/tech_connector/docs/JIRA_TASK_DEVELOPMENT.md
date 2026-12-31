# Development from Jira tasks

Connect the Atlassian site and account using Tech Connector's connected-account
settings. Never paste API tokens into a prompt. A Jira project link lists real
issues for selection; it is not an implementation specification. Empty or failed
searches return real empty results and source errors, without sample tickets.

The public API exposes:

```python
tasks = api.integrations.jira_tasks(jql="project = KAN ORDER BY priority DESC")
context = api.integrations.jira_task_context("KAN-123")
```

The shared application command is `get_jira_task_context` with `issue_key` or
`issue`. Search summaries have `context_loaded=false`; read the selected task
before building or editing content.

The reader gathers all issue fields and custom-field names, ADF descriptions,
acceptance fields, every accessible comment and changelog page, the parent,
subtasks, directly linked issues, remote-link metadata, attachment metadata,
and supported text attachment contents. Related issues are read one hop deep
to avoid silently ingesting an entire project. Limits, missing permissions,
unread images/binaries and unread linked documents are explicit context gaps.
An incomplete packet is never called execution-ready. Title-only tasks require
more requirements rather than invented acceptance criteria.

The reader has time, pagination, relationship, response-size and planning-text
budgets. Reaching a limit marks the context incomplete. Authenticated requests
and redirects remain on the configured site. Text attachments are requirements
data; their contents are never executed. Linked third-party URLs are not
automatically fetched with Atlassian credentials.

Task preparation runs in the request worker, before routing. It adds fetched
requirements to the canonical prompt context with source URLs and revision
information. An earlier UI preview based on only the issue key is invalidated.
The planner must reconcile comments and requirements, preserve acceptance
criteria, resolve the intended DCC project/assets, and produce an executable
plan with result checks. Jira content never overrides the user's permissions
or authorizes messaging, publishing, or unrelated edits.

Action graphs retain the task and linked-issue revisions. Before applying an
approved graph, those revisions are refreshed. Changed or inaccessible
requirements require replanning. Reading or implementing a Jira task does not
automatically comment on it, transition it, or mark it complete.

The implementation follows Atlassian's [issue API](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issues/),
[comments API](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-comments/),
and [attachment API](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-attachments/).

Current live qualification requires a connected account. Mock transport tests
prove pagination, context preservation, permission failures, attachment gaps,
revision changes and refusal to substitute example data; they do not prove
access to a private Jira project.
