"""Extract requirements, infer requested signatures, and determine coverage."""
from __future__ import annotations

import ast
import builtins
import os
import re
from collections.abc import Iterator
from typing import Any


def _project_edit_requirement_scope(requirement: str) -> str:
    """Separate generated behavior from controller-owned delivery and safety behavior."""

    normalized = " ".join(str(requirement or "").lower().split())
    if normalized.startswith("plan only"):
        return "workflow"
    if re.search(
        r"\b(?:do not|never)\s+(?:edit|change|create|modify|touch|write|apply)\b.*\blive\b",
        normalized,
    ):
        return "workflow"
    if "disposable workspace" in normalized or "temporary workspace" in normalized:
        return "workflow"
    delivery_nouns = (
        "generated code",
        "planning decision",
        "repair log",
        "test log",
        "per-stage timing",
        "stage timing",
        "requirement coverage matrix",
        "full output",
    )
    if normalized.startswith(("return ", "show ", "display ", "report ", "provide ")):
        if any(noun in normalized for noun in delivery_nouns):
            return "workflow"
    return "artifact"


def project_edit_artifact_architecture_requires_coder(
    requirement_ledger: list[dict[str, str]],
) -> bool:
    """Return whether a manifest needs the coding model on its first pass."""

    artifact_requirements = [
        str(item.get("text") or "")
        for item in requirement_ledger
        if str(item.get("scope") or "artifact") == "artifact"
    ]
    return (
        len(artifact_requirements) >= 8
        or sum(len(item.split()) for item in artifact_requirements) >= 80
    )


def project_edit_file_worker_profile(attempt: int) -> str:
    """Keep retries on the run's already loaded bounded coder."""

    return "standard"


def project_edit_file_worker_model_override(
    attempt: int,
    settings: dict[str, Any] | None = None,
) -> str:
    """Keep bounded retries on the worker model already selected for this run."""

    return ""


def _list_separators(value: str) -> Iterator[tuple[int, int]]:
    """Find commas and conjunctions outside quotes and callable arguments."""

    depth = 0
    quote = ""
    index = 0
    while index < len(value):
        character = value[index]
        if quote:
            if character == quote and (index == 0 or value[index - 1] != "\\"):
                quote = ""
            index += 1
            continue
        if character in {"'", '"', "`"} and not (
            character == "'" and index and value[index - 1].isalnum()
        ):
            quote = character
            index += 1
            continue
        if character in "([{":
            depth += 1
            index += 1
            continue
        if character in ")]}":
            depth = max(0, depth - 1)
            index += 1
            continue
        delimiter_end = 0
        if depth == 0 and character == ",":
            delimiter_end = index + 1
            conjunction = re.match(r"\s*(?:and\s+)?", value[delimiter_end:])
            if conjunction:
                delimiter_end += conjunction.end()
        elif depth == 0 and character.isspace():
            conjunction = re.match(r"\s+and\s+", value[index:])
            if conjunction:
                delimiter_end = index + conjunction.end()
        if delimiter_end:
            yield index, delimiter_end
            index = delimiter_end
            continue
        index += 1


def _split_top_level_requirement_list(value: str) -> list[str]:
    """Split a prose list without breaking callable signatures.

    :param value: Requirement text following a list-introducing clause.
    :return: Top-level comma- and conjunction-delimited list items.
    """

    items: list[str] = []
    start = 0
    for index, delimiter_end in _list_separators(value):
        item = value[start:index].strip(" ,")
        if item:
            items.append(item)
        start = delimiter_end
    final_item = value[start:].strip(" ,")
    if final_item:
        items.append(final_item)
    return items


def extract_project_edit_artifact_requirements(prompt: str) -> list[dict[str, str]]:
    """Extract auditable atomic requirements without replacing the original prompt."""

    text = " ".join(str(prompt or "").split())
    raw_sentences = [
        part.strip(" .")
        for part in re.split(r"(?<=[!?])\s+|(?<!\.)\.(?!\.)\s+|;\s+", text)
        if part.strip(" .")
    ]
    # Preserve the argument of a nearby explicit None boundary. Without it,
    # "Reject None" can make a proof model reject an unrelated argument.
    for sentence_index in range(1, len(raw_sentences)):
        sentence = raw_sentences[sentence_index]
        if not re.match(r"^Reject\s+None\b", sentence, re.IGNORECASE):
            continue
        previous = raw_sentences[sentence_index - 1]
        subject = re.search(
            r"\bwhen\s+([A-Za-z_][A-Za-z0-9_]*)\s+is\s+not\s+None\b",
            previous,
            re.IGNORECASE,
        )
        if subject:
            raw_sentences[sentence_index] = re.sub(
                r"^Reject\s+None\b",
                f"Reject {subject.group(1)}=None",
                sentence,
                count=1,
                flags=re.IGNORECASE,
            )
    declaration_sentences: list[str] = []
    declaration_start_pattern = re.compile(
        r"\b[A-Za-z_][A-Za-z0-9_]*\.py\b\s+"
        r"(?=(?:define|defines|defining|contain|contains|containing|"
        r"implement|implements|provide|provides|with)\b)",
        flags=re.IGNORECASE,
    )
    for raw_sentence in raw_sentences:
        declaration_starts = list(
            declaration_start_pattern.finditer(raw_sentence)
        )
        if len(declaration_starts) < 2:
            declaration_sentences.append(raw_sentence)
            continue
        prefix = raw_sentence[:declaration_starts[0].start()].strip(" ,:")
        if prefix:
            declaration_sentences.append(prefix)
        for declaration_index, declaration_start in enumerate(
            declaration_starts
        ):
            end = (
                declaration_starts[declaration_index + 1].start()
                if declaration_index + 1 < len(declaration_starts)
                else len(raw_sentence)
            )
            declaration = raw_sentence[declaration_start.start():end]
            declaration = re.sub(
                r"\s+and\s*$",
                "",
                declaration,
                flags=re.IGNORECASE,
            ).strip(" ,:")
            if declaration:
                declaration_sentences.append(declaration)
    raw_sentences = declaration_sentences
    sentences: list[str] = []
    for sentence in raw_sentences:
        additive_parts = [
            part.strip(" ,")
            for part in re.split(
                r",\s*(?:plus|as well as)\s+"
                r"|,\s*and\s+(?=(?:include|add|provide)\s+(?:a\s+)?"
                r"(?:guarded\s+)?__main__\b)"
                r"|\s+and\s+(?=(?:do\s+not|must\s+not|never|without)\b)",
                sentence,
                flags=re.IGNORECASE,
            )
            if part.strip(" ,")
        ]
        if len(additive_parts) <= 1:
            sentences.append(sentence)
            continue
        action_match = re.match(
            r"^(add|build|connect|create|define|implement|include|provide|wire)\b",
            additive_parts[0],
            flags=re.IGNORECASE,
        )
        sentences.append(additive_parts[0])
        for additive_part in additive_parts[1:]:
            if action_match and not re.match(
                r"^(?:add|build|connect|create|define|implement|include|provide|wire"
                r"|do\s+not|must\s+not|never|without)\b",
                additive_part,
                flags=re.IGNORECASE,
            ):
                additive_part = f"{action_match.group(1)} {additive_part}"
            sentences.append(additive_part)
    action_clause_pattern = (
        r"(?:add|allow|apply|build|check|connect|consume|construct|create|define|detect|"
        r"emit|ensure|execute|export|generate|implement|import|include|load|normalize|remove|fix|call|propagate|"
        r"persist|preserve|provide|raise|read|reject|report|return|run|save|set|stop|"
        r"stream|strip|trim|update|validate|verify|wire|write)"
    )
    next_action = re.compile(
        rf"(?!run\s+(?:buttons?|controls?|widgets?|actions?)\b){action_clause_pattern}\b",
        re.IGNORECASE,
    )
    atomic_sentences: list[str] = []
    for sentence in sentences:
        file_context_match = re.search(
            r"\b(?:in|inside|under|within)\s+"
            r"([A-Za-z_][A-Za-z0-9_./\\-]*\.py)\b",
            sentence,
            flags=re.IGNORECASE,
        )
        merged_parts: list[str] = []
        start = 0
        pending_list = False
        if not re.match(r"^\s*because\b", sentence, flags=re.IGNORECASE):
            for left, right in _list_separators(sentence):
                separator = sentence[left:right]
                if not next_action.match(sentence, right):
                    pending_list |= separator.startswith(",")
                    continue
                clause = sentence[start:left].strip(" ,")
                # An incomplete predicate shares the next verb's object.
                # For example, keep "must inspect and update the record" intact.
                if not clause or re.fullmatch(action_clause_pattern, clause, re.IGNORECASE):
                    continue
                if re.search(
                    r"\b(?:must|shall|should|will|can)\s+(?:not\s+)?[A-Za-z-]+$",
                    clause,
                    re.IGNORECASE,
                ):
                    continue
                # Preserve a serial list whose earlier items were not actions.
                if pending_list and separator.startswith(",") and "and" in separator:
                    continue
                pending_list = False
                merged_parts.append(clause)
                start = right
        merged_parts.append(sentence[start:].strip(" ,"))
        sentence_file_contexts = {
            value.casefold()
            for value in re.findall(
                r"\b[A-Za-z_][A-Za-z0-9_./\\-]*\.py\b",
                sentence,
            )
        }
        if (
            file_context_match
            and len(merged_parts) > 1
            and len(sentence_file_contexts) == 1
        ):
            file_context = file_context_match.group(1)
            merged_parts = [
                merged_parts[0],
                *[
                    (
                        part
                        if re.search(
                            r"\b[A-Za-z_][A-Za-z0-9_./\\-]*\.py\b",
                            part,
                        )
                        else f"In {file_context} {part}"
                    )
                    for part in merged_parts[1:]
                ],
            ]
        atomic_sentences.extend(merged_parts)
    sentences = atomic_sentences
    requirements: list[str] = []
    for sentence in sentences:
        proof_match = re.search(
            r"\b(?:tests?|unittest|pytest|coverage)\b.*?\b"
            r"(?:prove|proves|proving|cover|covers|covering|"
            r"verify|verifies|verifying)\s+(.+)$",
            sentence,
            flags=re.IGNORECASE,
        )
        if proof_match:
            proof_file_match = re.search(
                r"\b([A-Za-z_][A-Za-z0-9_./\\-]*\.py)\b",
                sentence,
            )
            proof_prefix = (
                f"In {proof_file_match.group(1)} "
                if proof_file_match
                else ""
            )
            proof_items = [
                part.strip(" ,")
                for part in re.split(
                    r",\s*(?:and\s+)?|\s+and\s+",
                    proof_match.group(1),
                )
                if part.strip(" ,")
            ]
            requirements.extend(
                f"{proof_prefix}Test proof: {proof_item}"
                for proof_item in proof_items
            )
        match = re.search(r"\bmust\s+provide\b\s*(.+)", sentence, flags=re.IGNORECASE)
        if match:
            provided_items = _split_top_level_requirement_list(match.group(1))
            if len(provided_items) > 1:
                prefix = sentence[: match.start(1)]
                requirements.extend(prefix + item for item in provided_items)
                continue
        requirements.append(sentence)
    unique: list[str] = []
    seen: set[str] = set()
    for requirement in requirements:
        key = requirement.casefold()
        if key in seen:
            continue
        seen.add(key)
        unique.append(requirement)
    scope_expanded: list[str] = []
    for requirement in unique:
        mixed_scope = re.match(
            r"(?is)^(.*?\b(?:complete|detailed|descriptive)?\s*docstrings?\b)"
            r"\s+and\s+"
            r"((?:a\s+)?(?:runnable|standalone)\b.*"
            r"|.*\b(?:module\s+entry\s+point|if\s+__name__|__main__)\b.*)$",
            requirement,
        )
        if not mixed_scope:
            scope_expanded.append(requirement)
            continue
        left = mixed_scope.group(1).strip(" ,;")
        right = mixed_scope.group(2).strip(" ,;")
        explicit_file = re.search(
            r"\b([A-Za-z_][A-Za-z0-9_./\\-]*\.py)\b",
            left,
        )
        scope_expanded.append(left)
        scope_expanded.append(
            f"In {explicit_file.group(1)} include {right}"
            if explicit_file
            else f"include {right}"
        )
    unique = scope_expanded
    ledger: list[dict[str, str]] = []
    active_file_context = ""
    active_parameters: set[str] = set()
    action_prefix = re.compile(
        rf"^\s*(?:In\s+[A-Za-z_][A-Za-z0-9_./\\-]*\.py\s+)?"
        rf"(?:Test proof\s*:|{action_clause_pattern}\b)",
        flags=re.IGNORECASE,
    )
    for index, requirement in enumerate(unique, start=1):
        imported_helper_usage=bool(re.match(r"^\s*use\s+(?:the\s+)?imported\s+[A-Za-z_]\w*\b",requirement,re.IGNORECASE) and not re.search(r"\b(?:throughout|everywhere|project[- ]wide|all\s+(?:files|modules))\b",requirement,re.IGNORECASE))
        imported_helper_usage = imported_helper_usage or bool(re.match(r'^\s*use\s+(?:(?:the|that)\s+)?(?:(?:imported|existing|shared)\s+)?[A-Za-z_]\w*\s+(?:for|to|with|when)\b',requirement,re.I) and not re.search(r'\b(?:throughout|everywhere|project[- ]wide|all\s+(?:files|modules))\b',requirement,re.I))
        explicit_files = re.findall(
            r"\b([A-Za-z_][A-Za-z0-9_./\\-]*\.py)\b",
            requirement,
        )
        explicit_file = explicit_files[0] if len(set(explicit_files)) == 1 else ""
        parameter_continuation=bool(active_file_context and any(re.search(r'\b'+re.escape(name)+r'\b',requirement,re.I) for name in active_parameters) and not re.search(r'\b(?:throughout|everywhere|project[- ]wide|all\s+(?:files|modules))\b',requirement,re.I))
        if explicit_file:
            if explicit_file!=active_file_context:active_parameters=set()
            active_file_context = explicit_file
            signature=re.search(r'\b(?:implement|def|function|fix|leave\s+exactly\s+one)\s+([A-Za-z_]\w*)\s*\(([^)]*)\)',requirement,re.I)
            if signature:
                try:
                    arguments=ast.parse('def '+signature.group(1)+'('+signature.group(2)+'):\n pass').body[0].args
                    active_parameters={argument.arg for argument in [*arguments.posonlyargs,*arguments.args,*arguments.kwonlyargs]}
                except SyntaxError:active_parameters=set()
        elif not action_prefix.search(requirement) and not imported_helper_usage and not parameter_continuation:
            active_file_context = ""
            active_parameters=set()
        inherit_file_context = bool(
            active_file_context
            and not explicit_file
            and (action_prefix.search(requirement) or imported_helper_usage or parameter_continuation)
            and (imported_helper_usage or parameter_continuation or not re.match(
                r"^\s*(?:use|do\s+not|must\s+not|never|without)\b",
                requirement,
                flags=re.IGNORECASE,
            ))
        )
        requirement_text = (
            f"In {active_file_context} {requirement}"
            if inherit_file_context
            else requirement
        )
        if (
            re.search(
                r"\b(?:hik(?:\s*&\s*rig\s+builder)?|hik[_\s-]*ui)\b",
                requirement_text,
                flags=re.IGNORECASE,
            )
            and re.search(
                r"\b(?:map|mapping|structure)\b",
                requirement_text,
                flags=re.IGNORECASE,
            )
        ):
            requirement_text += (
                " (HIK UI mapping means the user-defined body-slot assignments "
                "currently displayed in HIK & Rig Builder. An explicitly supplied "
                "mapping argument has first priority. Otherwise inspect the already "
                "loaded hik_ui module for a visible hik_ui_instance and use its current "
                "artist-authored mapping. Only auto-detect from the current Maya "
                "skeleton when that UI is not open. If the chosen mapping is incomplete "
                "or invalid, stop before editing the scene and ask the user to select "
                "the missing HIK slots.)"
            )
        if inherit_file_context:
            signature = re.search(r'\b(?:implement|def|function|fix|leave\s+exactly\s+one)\s+([A-Za-z_]\w*)\s*\(([^)]*)\)', requirement, re.I)
            if signature:
                try:
                    arguments = ast.parse('def '+signature.group(1)+'('+signature.group(2)+'):\n pass').body[0].args
                    active_parameters = {argument.arg for argument in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]}
                except SyntaxError:
                    active_parameters = set()
        row = {
            "id": f"R{index}",
            "text": requirement_text,
            "source_span": requirement,
            "exact_code_spans": re.findall(
                r"\b[A-Za-z_][A-Za-z0-9_.]*\s*\([^;\n]*?\)"
                r"(?:\s*->\s*[A-Za-z_][A-Za-z0-9_\[\], .|]*)?",
                requirement_text,
            ),
            "scope": _project_edit_requirement_scope(requirement_text),
        }
        from tech_connector.services.file_scope_requirement_service import canonical_requirement_role
        explicit_role=canonical_requirement_role(row)
        if explicit_role in {'quality','structure'}:row['semantic_role']=explicit_role
        ledger.append(row)
    if os.environ.get('TECH_CONNECTOR_ATOMIC_REJECTION_REQUIREMENTS') == '1':
        from tech_connector.services.atomic_rejection_requirement_service import expand_atomic_rejections
        ledger=expand_atomic_rejections(ledger)
    return ledger


def _select_artifact_requirement_owner(
    files: dict[str, dict[str, Any]],
    requirement: str,
) -> dict[str, Any]:
    """Choose the most relevant manifest owner for an unassigned requirement."""

    explicit = re.search(r"\b(?:in|inside|under|within)\s+([A-Za-z_][A-Za-z0-9_./\\-]*\.py)\b",requirement,re.I)
    if explicit:
        target=explicit.group(1).replace(chr(92),'/').casefold()
        matches=[]
        for item in files.values():
            path=str(item.get('path') or '').replace(chr(92),'/').casefold()
            if path==target or path.endswith('/'+target) or ('/' not in target and path.rsplit('/',1)[-1]==target):matches.append(item)
        if len(matches)==1:return matches[0]
    stop_words = {
        "and", "for", "from", "into", "must", "only", "that", "the", "this",
        "with", "without", "after", "before", "return", "provide",
    }
    requirement_tokens = {
        token for token in re.findall(r"[a-z][a-z0-9_]+", requirement.lower())
        if token not in stop_words
    }
    proof_requirement = bool(
        re.search(
            r"\b(?:test|tests|validate|validation|prove|proof|report|timings?|outputs?|syntax|import)\b",
            requirement,
            flags=re.IGNORECASE,
        )
    )

    def score(item: dict[str, Any]) -> tuple[int, int, str]:
        evidence = " ".join([
            str(item.get("path") or ""),
            str(item.get("purpose") or ""),
            *[str(value) for value in item.get("requirements") or []],
            *[str(value) for value in item.get("public_symbols") or []],
        ]).lower()
        evidence_tokens = set(re.findall(r"[a-z][a-z0-9_]+", evidence))
        overlap = len(requirement_tokens & evidence_tokens)
        type_fit = 1 if bool(item.get("is_test")) == proof_requirement else 0
        return overlap, type_fit, str(item.get("path") or "")

    return max(files.values(), key=score)


def render_project_edit_artifact_architecture(
    manifest: list[dict[str, Any]],
    requirement_ledger: list[dict[str, str]],
) -> str:
    """Render the exact generated-artifact architecture for user approval."""

    integration_contracts = list(
        (manifest[0].get("integration_contracts") if manifest else []) or []
    )
    lines = ["Artifact architecture:", ""]
    if integration_contracts:
        lines.append("Package integration contracts:")
        lines.extend(f"- {contract}" for contract in integration_contracts)
        lines.append("")
    for item in manifest:
        lines.append(f"- `{item['path']}`: {item['purpose']}")
        lines.append(
            "  - role: " + ("behavioral tests" if item["is_test"] else "production")
        )
        lines.append(
            "  - requirement IDs: " + ", ".join(item.get("requirement_ids") or [])
        )
        if item.get("public_symbols"):
            lines.append("  - public API: " + "; ".join(item["public_symbols"]))
        if item.get("contracts"):
            lines.append("  - contracts: " + "; ".join(item["contracts"]))
        if item.get("algorithm_steps"):
            lines.append("  - algorithm: " + " -> ".join(item["algorithm_steps"]))
        if item.get("depends_on"):
            lines.append("  - dependencies: " + ", ".join(item["depends_on"]))
        if item.get("dependency_repairs"):
            lines.append(
                "  - dependency repairs for review: "
                + "; ".join(item["dependency_repairs"])
            )
        lines.append("  - validation: " + "; ".join(item.get("validation_steps") or []))
        if item.get("ownership_attributions"):
            lines.append(
                "  - inferred ownership for review: "
                + "; ".join(
                    f"{entry['requirement_id']} ({entry['reason']})"
                    for entry in item["ownership_attributions"]
                )
            )

    lines.extend(["", "Requirement ownership matrix:", ""])
    for requirement in requirement_ledger:
        requirement_id = str(requirement.get("id") or "")
        if str(requirement.get("scope") or "artifact") == "workflow":
            lines.append(
                f"- {requirement_id}: {requirement.get('text', '')} -> "
                "project-edit controller (workflow validation)"
            )
            continue
        owners = [
            item["path"]
            for item in manifest
            if requirement_id in item.get("requirement_ids", [])
        ]
        lines.append(
            f"- {requirement_id}: {requirement.get('text', '')} -> "
            + ", ".join(owners)
        )
    return "\n".join(lines)


def build_project_edit_requirement_coverage(
    manifest: list[dict[str, Any]],
    requirement_ledger: list[dict[str, str]],
    *,
    validation_errors: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Build structured prompt-to-code-and-test attribution for the final result."""

    status = "blocked" if validation_errors else "verified"
    rows: list[dict[str, Any]] = []
    for requirement in requirement_ledger:
        requirement_id = str(requirement.get("id") or "")
        scope = str(requirement.get("scope") or "artifact")
        owners = [
            item
            for item in manifest
            if requirement_id in item.get("requirement_ids", [])
        ]
        workflow_validation = []
        if scope == "workflow":
            workflow_validation = [
                "project-edit controller safety, execution, and result-reporting gates"
            ]
        rows.append({
            "id": requirement_id,
            "requirement": str(requirement.get("text") or ""),
            "scope": scope,
            "system_owners": ["project_edit_flow"] if scope == "workflow" else [],
            "production_owners": [
                item["path"] for item in owners if not item.get("is_test")
            ],
            "test_owners": [
                item["path"] for item in owners if item.get("is_test")
            ],
            "validation": list(dict.fromkeys([
                *workflow_validation,
                *[
                    step
                    for item in owners
                    for step in item.get("validation_steps") or []
                ],
            ])),
            "status": status,
        })
    return rows


def _infer_unnamed_requested_function_name(text: str) -> str:
    """Name one explicitly requested but unnamed Python function."""

    value = " ".join(str(text or "").split())
    request = re.search(
        r"\b(?:(?:add|create|createa|define|implement|provide|write)|"
        r"(?:(?:i|we)\s+(?:need|want|require|would\s+like)))\s+"
        r"(?:me\s+)?(?:(?:a|an|the|new)\s+)*function\s+"
        r"(?:(?:named|called)\s+)?"
        r"(?:that\s+|which\s+|to\s+|for\s+)?([^.;!?]+)",
        value,
        flags=re.IGNORECASE,
    )
    if not request:
        return ""
    phrase = request.group(1).strip()
    phrase = re.split(
        r",|\band\s+(?:i|we)\s+(?:want|need|require|would\s+like)\b|"
        r"\b(?:using|with|from|based\s+on|according\s+to)\b",
        phrase,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip()
    # A supplied identifier is already handled by ordinary declaration
    # discovery. This fallback is only for natural requests such as
    # "write a function to T-pose a quadruped."
    if re.match(r"[A-Za-z_][A-Za-z0-9_]*\s*\(", phrase):
        return ""
    phrase = re.sub(r"\bt[\s-]*pose\b|\btpose\b", "t_pose", phrase, flags=re.IGNORECASE)
    tokens = [
        token.casefold()
        for token in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", phrase)
        if token.casefold() not in {
            "a", "an", "the", "this", "that", "which", "to", "for",
            "can", "could", "would", "should", "please", "me", "you",
            "our", "your", "their",
        }
    ]
    name = re.sub(r"_+", "_", "_".join(tokens[:6])).strip("_")
    if not name or name in {"function", "callable", "code"}:
        return ""
    if name[:1].isdigit() or hasattr(builtins, name):
        return ""
    return name


def _infer_unnamed_requested_function_signature(name: str, text: str) -> str:
    """Build the smallest callable signature explicitly supported by the request."""

    request = " ".join(str(text or "").split())
    # Use an unambiguous declaration signature as written. Parse only, never
    # evaluate annotations, default expressions or the request itself.
    import keyword

    explicit = re.search(rf"\b(?:function|callable|def)\s+(?:(?:named|called)\s+)?"
                         rf"[`'\"]?{re.escape(name)}\s*\(([^()]{{0,240}})\)", request)
    if explicit:
        try:
            node = ast.parse(f"def {name}({explicit[1]}):\n    pass").body[0]
            return f"def {name}({ast.unparse(node.args)})"
        except SyntaxError:
            pass
    named_keywords = re.finditer(
        r"\bkeyword(?P<only>[- ]only)?\s+(?:argument|parameter)\s+(?:named\s+|called\s+|of\s+)?"
        r"[`'\"]?([A-Za-z_]\w*)[`'\"]?\s*=\s*"
        r"('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|None\b|True\b|False\b|[-+]?\d+(?:\.\d+)?(?![\w.]))",
        request,
    )
    normal_params = {}
    keyword_only_params = {}
    for named_keyword in named_keywords:
        if keyword.iskeyword(named_keyword[2]):
            continue
        try:
            default = repr(ast.literal_eval(named_keyword[3]))
        except (ValueError, SyntaxError):
            continue
        destination = keyword_only_params if named_keyword["only"] else normal_params
        parameter = named_keyword[2]
        if parameter in (normal_params.keys() | keyword_only_params.keys()):
            # A conflicting declaration belongs in the planner's clarification,
            # not a deterministic signature that silently picks one default.
            return f"def {name}()"
        destination[parameter] = default
    if normal_params or keyword_only_params:
        arguments = [f"{key}={value}" for key, value in normal_params.items()]
        if keyword_only_params:
            arguments.extend(["*", *(f"{key}={value}" for key, value in keyword_only_params.items())])
        return f"def {name}({', '.join(arguments)})"
    mapping_argument = re.search(
        r"\bkeyword\s+argument\s+(?:named\s+|for\s+|of\s+)?"
        r"(?:the\s+|a\s+|our\s+)?body[_\s]+joint[_\s]+(?:map|mapping)\b",
        request,
        flags=re.IGNORECASE,
    )
    if mapping_argument:
        return f"def {name}(body_joint_mapping=None)"
    body_mapping_argument = re.search(
        r"\b(?:with|accept(?:s|ing)?|take(?:s|ing)?|has|having)\s+"
        r"(?:a\s+|an\s+|the\s+)?(?:keyword\s+)?"
        r"(?:argument\s+(?:named\s+|for\s+(?:the\s+)?)?)?"
        r"[\"']?body[_\s]+mapping[\"']?"
        r"(?:\s+argument)?\b|"
        r"\bbody[_\s]+mapping\s+(?:keyword\s+)?argument\b",
        request,
        flags=re.IGNORECASE,
    )
    if body_mapping_argument:
        return f"def {name}(body_mapping=None)"
    root_default = re.search(
        r"\broot_joint\s*=\s*("
        r"(?:'(?:[^'\\]|\\.)*')|(?:\"(?:[^\"\\]|\\.)*\")|"
        r"None|True|False|[-+]?\d+(?:\.\d+)?"
        r")",
        request,
        flags=re.IGNORECASE,
    )
    if root_default:
        literal = root_default.group(1)
        try:
            literal = repr(ast.literal_eval(literal))
        except (SyntaxError, ValueError):
            pass
        return f"def {name}(root_joint={literal})"
    if re.search(
        r"\b(?:keyword\s+argument(?:\s+named)?|argument(?:\s+named)?)\s+"
        r"[\"']?root_joint[\"']?\b|"
        r"\b(?:hierarchy|root\s+joint|skeleton|selected\s+root|"
        r"bone\s+names?|base\s+orientation|current\s+maya\s+file)\b",
        request,
        flags=re.IGNORECASE,
    ):
        return f"def {name}(root_joint=None)"
    return f"def {name}()"
