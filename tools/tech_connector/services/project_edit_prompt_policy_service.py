"""Compact shared model policy for the project-edit workflow."""

from __future__ import annotations

import re
from typing import Any


PROJECT_EDIT_INVARIANT_POLICY = """PROJECT EDIT INVARIANTS
- Use only evidenced project, generated-dependency, catalog, installed, or official APIs.
- Do not invent input rejection rules: an integer type alone permits signed values unless a supplied bound forbids them. Honor stated inclusive/exclusive boundaries when computing counts.
- Verify an external callable's exact owner, member, kind, and signature before use.
- Do not invent APIs, symbols, imports, patch targets, or placeholder behavior.
- Keep repairs scoped to the failing owner and preserve already verified behavior.
- A function-only replacement must be self-contained with respect to imports: import verified external helpers inside that function when module-level import changes are not part of the response. Never leave an evidenced helper name undefined. Read-only helper files remain unchanged.
- Preserve single-pass iterable semantics. Validation with all/any or a loop consumes an iterator; materialize once before multiple passes, or validate and transform in one pass. Do not add validation the original contract does not require.
- Return an explicit blocker when evidence or validation is incomplete.
- Generation creates a disposable review candidate; project writes require the request's approval policy.
"""

ARTIFACT_AUTHORING_STAGES = {'independent_reference_regeneration','independent_reference_counterexample','ephemeral_behavior_harness','ephemeral_behavior_harness_audit',
    'independent_executable_reference','callable_documentation','nested_helper_documentation','fixture_probe_preparation','independent_reference_contract_review','independent_reference_review_resolution','independent_reference_repair'}
ARTIFACT_AUTHORING_POLICY = """VALIDATION ARTIFACT POLICY
- Write the requested validation or documentation artifact from the supplied contracts and verified interfaces.
- Creating small Python fixture values and test assertions is authorized; it is not inventing a project API.
- For collection-valued arguments not restricted to a concrete list or tuple, include a positive one-shot iterator fixture using iter([...]) to check that validation and processing do not consume the input twice. Do not invent type rejection requirements.
- Use only the evidenced target signature and Python/unittest operations; never invent project or host APIs.
- Missing, empty and invalid in a requirement describe deliberate input states, not missing project evidence.
- Keep the artifact scoped to its exact clause; do not change project files or weaken assertions to make code pass.
- Do not invent input rejection rules: integer inputs remain signed unless the original contract restricts them. Honor stated inclusive/exclusive boundaries when computing counts.
"""


def _dedupe_lines(text: str) -> str:
    """Remove repeated non-structural instruction lines in stable order.

    :param text: Prompt text.
    :return: Prompt with duplicate instruction lines removed.
    """

    output: list[str] = []
    seen: set[str] = set()
    previous_blank = False
    inside_fence = False
    for raw_line in str(text or "").splitlines():
        stripped = raw_line.strip()
        if stripped.startswith("```"):
            output.append(raw_line)
            inside_fence = not inside_fence
            previous_blank = False
            continue
        if inside_fence:
            # Source and JSON evidence are data, not repeatable instructions.
            # Removing a repeated quote or bracket can corrupt the contract.
            output.append(raw_line)
            previous_blank = False
            continue
        if not stripped:
            if output and not previous_blank:
                output.append("")
            previous_blank = True
            continue
        previous_blank = False
        key = re.sub(r"\s+", " ", stripped).casefold()
        structural = stripped.endswith(":") or stripped.startswith(("{", "[", "<"))
        if key in seen and not structural:
            continue
        seen.add(key)
        output.append(raw_line.rstrip())
    while output and not output[-1].strip():
        output.pop()
    return "\n".join(output)


def compact_project_edit_system_prompt(system_prompt: str, *, stage_key: str = '') -> tuple[str, dict[str, int]]:
    """Combine stage-specific instructions with the single invariant policy.

    :param system_prompt: Stage-specific system instructions.
    :param stage_key: Optional stage discriminator for authorized artifact authoring.
    :return: Compacted prompt and size metrics.
    """

    before = str(system_prompt or "")
    compacted_stage = _dedupe_lines(before)
    policy = ARTIFACT_AUTHORING_POLICY if stage_key in ARTIFACT_AUTHORING_STAGES else PROJECT_EDIT_INVARIANT_POLICY
    combined = _dedupe_lines(policy + "\n" + compacted_stage)
    return combined, {
        "system_chars_before": len(before),
        "system_chars_after": len(combined),
    }


def _amateur_dependency_probes(stage_key: str, source: str, *, owner: str) -> list[str]:
    """Return final DFS probes only for informal loop-based dependency wording."""

    if stage_key != "function_repair":
        return []
    text = str(source or "").casefold()
    if not (
        re.search(r"\bdepth[- ]?first\b", text)
        and re.search(r"\b(?:loop|loops)\b", text)
    ):
        return []
    probes = [
        "- Shared dependency is not a loop: use separate active-path and completed sets; check active-path membership first.",
        "- In DFS, mark active before dependencies; only after every dependency succeeds, remove active, mark complete, and append that node to the output exactly once. Never append only roots outside DFS, and do not finalize nodes in a finally block.",
        "- Treat a missing adjacency key as an empty-dependency leaf and still append it. Traverse only supplied roots; do not scan unrelated graph keys.",
    ]
    if (
        re.search(r"\b(?:call|calls|use|uses)\b[^\n.]{0,100}\b(?:imported|helper)\b", text)
        and re.search(r"\b(?:filter|filters|exclude|excluded|remove|removes)\b", text)
        and re.search(r"\b(?:full|complete|after|then)\b", text)
    ):
        probes.extend([
            "- Call the evidenced helper binding directly; do not redefine it, duplicate it, or catch and replace its required exception.",
            "- Obtain the helper's complete result before filtering; excluded inputs still participate in traversal and loop detection.",
        ])
    probes.append(
        f"- Keep the replacement and every docstring about owner `{owner}` only; sibling clauses are context, not this owner's documentation. Document any generated nested helper when documentation is requested."
    )
    return probes


def build_project_edit_task_envelope(
    *,
    stage_key: str,
    stage_label: str,
    user_prompt: str,
    metadata: dict[str, Any] | None = None,
) -> tuple[str, dict[str, int]]:
    """Wrap one stage request in a small explicit task envelope.

    :param stage_key: Stable workflow stage identifier.
    :param stage_label: User-facing stage label.
    :param user_prompt: Stage-specific evidence and task content.
    :param metadata: Optional stage metadata.
    :return: Task envelope and size metrics.
    """

    source = str(user_prompt or "")
    details = dict(metadata or {})
    owner = str(
        details.get("symbol")
        or ", ".join(str(item) for item in details.get("symbols") or [])
        or details.get("path")
        or (details.get('single_body_proof') or {}).get('owner')
        or "request scope"
    )
    probes = _amateur_dependency_probes(stage_key, source, owner=owner)
    envelope = (
        "PROJECT EDIT TASK\n"
        f"Stage: {stage_key} - {stage_label}\n"
        f"Owner: {owner}\n"
        "Output: follow the stage response contract exactly.\n"
        + ("Scope: create the requested local fixture/artifact from the supplied contract and signature.\n\n"
           if stage_key in ARTIFACT_AUTHORING_STAGES else
           "Stop: return the named blocker if the evidence cannot support a valid result.\n\n")
        # User evidence can contain repeated code, JSON delimiters and literals.
        # Deduplicate instructions only; preserve the data payload byte for byte.
        + source
        + (
            "\n\nFINAL STRUCTURAL COUNTEREXAMPLE PROBES\n"
            + "\n".join(probes)
            if probes
            else ""
        )
    )
    return envelope, {
        "user_chars_before": len(source),
        "user_chars_after": len(envelope),
    }
