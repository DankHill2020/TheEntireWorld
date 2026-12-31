"""Resolve chunk ownership and dependencies deterministically."""
from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any, Mapping

from tech_connector.services.file_scope_requirement_service import is_file_scope_requirement
from tech_connector.services.project_edit.planning.chunks import _chunk_manifest_declarations
from tech_connector.services.project_edit.planning.manifest import (
    _is_test_path,
    _reconcile_existing_explicit_symbols,
)
from tech_connector.services.project_edit.planning.requirements import (
    _infer_unnamed_requested_function_name,
    _infer_unnamed_requested_function_signature,
)


def _public_symbol_name(value: Any) -> str:
    if isinstance(value, Mapping):
        return str(value.get("name") or value.get("owner") or "")
    return str(value).split("(", 1)[0].strip()


def _has_declaration_evidence(value: Any, requirement_texts: list[str]) -> bool:
    if (
        isinstance(value, Mapping)
        and bool(
            value.get("inferred_from_request")
            or value.get("existing_declaration")
        )
    ):
        return True
    symbol_name = _public_symbol_name(value).rsplit(".", 1)[-1]
    if not symbol_name or not symbol_name[:1].isupper():
        return True
    declaration_nouns = (
        r"class|dataclass|dialog|window|widget|service|manager|"
        r"adapter|record|model|exception|enum|protocol"
    )
    return any(
        re.search(
            rf"\b{re.escape(symbol_name)}\b\s+(?:{declaration_nouns})\b"
            rf"|\b(?:{declaration_nouns})\s+(?:named\s+|called\s+)?"
            rf"\b{re.escape(symbol_name)}\b"
            rf"|\b(?:add|build|create|define|defining|implement|"
            rf"introduce|provide|write)\s+(?:an?\s+|the\s+|new\s+)*"
            rf"\b{re.escape(symbol_name)}\b",
            text,
            flags=re.IGNORECASE,
        )
        for text in requirement_texts
    )


def build_deterministic_project_edit_chunk_plan(
    manifest: list[dict[str, Any]],
    requirement_ledger: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Resolve only requirements whose implementation owner is structurally proven."""

    combined_requirement_text = " ".join(
        str(row.get("text") or row.get("requirement") or "")
        for row in requirement_ledger
    )
    unnamed_function_name = _infer_unnamed_requested_function_name(
        combined_requirement_text
    )
    production_items = [item for item in manifest if not bool(item.get("is_test"))]
    inferred_function_target = production_items[0] if len(production_items) == 1 else None
    for item in manifest:
        public_symbols = _reconcile_existing_explicit_symbols(
            item,
            combined_requirement_text,
        )
        if (
            unnamed_function_name
            and item is inferred_function_target
            and not any(
                (
                    str(value.get("name") or value.get("owner") or "")
                    if isinstance(value, Mapping)
                    else str(value).split("(", 1)[0]
                ).rsplit(".", 1)[-1] == unnamed_function_name
                for value in public_symbols
            )
        ):
            inferred_signature = _infer_unnamed_requested_function_signature(
                unnamed_function_name,
                combined_requirement_text,
            )
            public_symbols.append({
                "name": unnamed_function_name,
                "qualified_name": unnamed_function_name,
                "kind": "function",
                "inferred_from_request": True,
                "inferred_callable_signatures": [inferred_signature],
                "requirement_ids": [
                    str(row.get("id") or row.get("requirement_id") or "")
                    for row in requirement_ledger
                    if str(row.get("id") or row.get("requirement_id") or "")
                ],
            })
        item["public_symbols"] = public_symbols

        requirement_texts = [
            str(row.get("text") or row.get("requirement") or "")
            for row in requirement_ledger
        ]
        ui_surface_requested = bool(
            re.search(
                r"\b(?:qt|pyside[26]?|pyqt[56]?)\b",
                combined_requirement_text,
                flags=re.IGNORECASE,
            )
            and re.search(
                r"\b(?:ui|dialog|window|widget|panel)\b",
                combined_requirement_text,
                flags=re.IGNORECASE,
            )
        )
        explicitly_named_class = bool(re.search(
            r"\b[A-Z][A-Za-z0-9_]*(?:Dialog|Window|Widget|Panel|UI)\b",
            combined_requirement_text,
        ))
        has_class_symbol = any(
            (
                isinstance(value, Mapping)
                and str(value.get("kind") or "").casefold() == "class"
            )
            or _public_symbol_name(value).rsplit(".", 1)[-1].endswith(
                ("Dialog", "Window", "Widget", "Panel", "Dock")
            )
            for value in public_symbols
        )
        if (
            ui_surface_requested
            and not explicitly_named_class
            and not has_class_symbol
        ):
            from tech_connector.services.capability_resolution_service import (
                extract_capability_intents,
            )

            intents = extract_capability_intents(combined_requirement_text)
            primary_intent = next(
                (
                    intent
                    for intent in intents
                    if intent.action not in {"create", "build"}
                ),
                intents[0] if intents else None,
            )
            name_parts: list[str] = []
            if primary_intent is not None:
                contextual_terms = {
                    str(host).casefold() for host in primary_intent.hosts
                }
                contextual_terms.update({
                    "api",
                    "build",
                    "capability",
                    "code",
                    "control",
                    "controls",
                    "create",
                    "expose",
                    "exposes",
                    "file",
                    "function",
                    "internal",
                    "method",
                    "panel",
                    "pyside",
                    "pyside2",
                    "pyside6",
                    "pyqt",
                    "pyqt5",
                    "pyqt6",
                    "qt",
                    "tool",
                    "ui",
                    "use",
                    "uses",
                    "widget",
                    "window",
                    "write",
                    "writing",
                })
                name_parts.extend(
                    term
                    for term in primary_intent.object_terms
                    if term.casefold() not in contextual_terms
                )
                name_parts = list(dict.fromkeys(name_parts))[:3]
                if (
                    primary_intent.action.casefold() not in contextual_terms
                    and primary_intent.action.casefold()
                    not in {part.casefold() for part in name_parts}
                ):
                    name_parts.append(primary_intent.action)
            if not name_parts:
                name_parts.extend(
                    part
                    for part in Path(
                        str(item.get("absolute_path") or item.get("path") or "tool")
                    ).stem.split("_")
                    if part
                )
            inferred_class_name = "".join(
                part[:1].upper() + part[1:]
                for part in name_parts
                if part
            ) + "Dialog"
            public_symbols = [{
                "name": inferred_class_name,
                "qualified_name": inferred_class_name,
                "kind": "class",
                "inferred_from_request": True,
            }]

        public_symbols = [
            value for value in public_symbols
            if _has_declaration_evidence(value, requirement_texts)
        ]

        verification_function_symbols = list(dict.fromkeys(
            match.group(1)
            for row in requirement_ledger
            for text in [
                str(row.get("text") or row.get("requirement") or "")
            ]
            for match in [
                re.search(
                    r"\b(?:add|define|implement|include|provide|expose)\s+"
                    r"(?:an?\s+|the\s+)?"
                    r"([a-z_][A-Za-z0-9_]*)\s*\([^)]*\)"
                    r"[^.!?\n]{0,180}\b(?:asserts?|prov(?:e[sd]?|ing)|verif(?:y|ies)|"
                    r"validates?|self[- ]test|fake\s+"
                    r"(?:clock|client|host|service))\b",
                    text,
                    flags=re.IGNORECASE,
                )
            ]
            if match
        ))
        for verification_symbol in verification_function_symbols:
            if verification_symbol not in {
                _public_symbol_name(value).rsplit(".", 1)[-1]
                for value in public_symbols
            }:
                public_symbols.append(verification_symbol)
        item["public_symbols"] = public_symbols

        class_symbols = [
            _public_symbol_name(value)
            for value in public_symbols
            if _public_symbol_name(value).rsplit(".", 1)[-1][:1].isupper()
        ]
        if len(class_symbols) != 1:
            continue
        class_name = class_symbols[0].rsplit(".", 1)[-1]
        class_requirement_index = next(
            (
                index
                for index, row in enumerate(requirement_ledger)
                if re.search(
                    rf"\b{re.escape(class_name)}\b",
                    str(row.get("text") or row.get("requirement") or ""),
                )
                and re.search(
                    r"\b(?:class|dataclass|dialog|window|widget|service|manager|"
                    r"adapter|record|model)\b",
                    str(row.get("text") or row.get("requirement") or ""),
                    flags=re.IGNORECASE,
                )
            ),
            None,
        )
        if class_requirement_index is None:
            continue
        retained_symbols: list[Any] = []
        for value in public_symbols:
            symbol_name = _public_symbol_name(value).rsplit(".", 1)[-1]
            if not symbol_name or not symbol_name[:1].islower():
                retained_symbols.append(value)
                continue
            continuation_rows = [
                str(row.get("text") or row.get("requirement") or "")
                for index, row in enumerate(requirement_ledger)
                if index > class_requirement_index
                and re.search(
                    rf"(?<![.\w]){re.escape(symbol_name)}\s*\(",
                    str(row.get("text") or row.get("requirement") or ""),
                )
            ]
            explicitly_module_owned = any(
                re.search(
                    rf"\b(?:top[- ]level|module[- ]level|standalone)\b"
                    rf"[^.!?\n]{{0,60}}\b{re.escape(symbol_name)}\b"
                    rf"|\b(?:function|callable)\s+{re.escape(symbol_name)}\b"
                    rf"|\b{re.escape(symbol_name)}\s+(?:function|callable)\b",
                    text,
                    flags=re.IGNORECASE,
                )
                for text in continuation_rows
            )
            verification_helper = any(
                re.search(
                    r"\b(?:asserts?|prov(?:e[sd]?|ing)|verif(?:y|ies)|validates?|"
                    r"self[- ]test|fake\s+(?:clock|client|host|service))\b",
                    text,
                    flags=re.IGNORECASE,
                )
                and re.search(
                    rf"\b(?:add|define|implement|include|provide|expose)\b"
                    rf"[^.!?\n]{{0,80}}\b{re.escape(symbol_name)}\s*\(",
                    text,
                    flags=re.IGNORECASE,
                )
                for text in continuation_rows
            )
            class_continuation = any(
                re.search(
                    rf"\b(?:add|define|implement|include|provide|expose)\b"
                    rf"[^.!?\n]{{0,80}}\b{re.escape(symbol_name)}\s*\(",
                    text,
                    flags=re.IGNORECASE,
                )
                for text in continuation_rows
            )
            if (
                class_continuation
                and not explicitly_module_owned
                and not verification_helper
            ):
                continue
            retained_symbols.append(value)
        item["public_symbols"] = retained_symbols

    from tech_connector.services.explicit_edit_scope_service import retire_requested_private_declarations
    retire_requested_private_declarations(combined_requirement_text,manifest)
    declarations = _chunk_manifest_declarations(manifest)
    declaration_by_id = {
        item["declaration_id"]: item for item in declarations
    }
    file_items = {
        str(item.get("absolute_path") or item.get("path") or ""): item
        for item in manifest
    }
    files_by_requirement: dict[str, list[str]] = {}
    for path, item in file_items.items():
        for requirement_id in item.get("requirement_ids") or []:
            files_by_requirement.setdefault(str(requirement_id), []).append(path)
    passive_owner_names = {
        owner
        for raw_requirement in requirement_ledger
        for text in [
            str(
                raw_requirement.get("text")
                or raw_requirement.get("requirement")
                or raw_requirement.get("description")
                or ""
            )
        ]
        for owner in [
            *re.findall(
                r"\b([A-Z][A-Za-z0-9_]*(?:Error|Exception))\b",
                text,
            ),
            *re.findall(
                r"\b(?:immutable\s+)?([A-Z][A-Za-z0-9_]*)\s+"
                r"(?:dataclass|record|enum|protocol)\b"
                r"|\b(?:dataclass|record|enum|protocol)\s+"
                r"([A-Z][A-Za-z0-9_]*)\b",
                text,
                flags=re.IGNORECASE,
            ),
        ]
        for owner in (
            [owner]
            if isinstance(owner, str)
            else [value for value in owner if value]
        )
        if owner
    }
    explicit_state_owner_names = {
        owner
        for raw_requirement in requirement_ledger
        for text in [
            str(
                raw_requirement.get("text")
                or raw_requirement.get("requirement")
                or raw_requirement.get("description")
                or ""
            )
        ]
        for owner in [
            *[
                match[0]
                for match in re.findall(
                    r"\b([A-Z][A-Za-z0-9_]*)\."
                    r"([a-z_][A-Za-z0-9_]*)\s*\(",
                    text,
                )
            ],
            *[
                match[0]
                for match in re.findall(
                    r"\b([A-Z][A-Za-z0-9_]*)\s+with\s+"
                    r"([a-z_][A-Za-z0-9_]*)\s*\(",
                    text,
                    flags=re.IGNORECASE,
                )
            ],
        ]
    }

    assignments: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    active_declarations_by_path: dict[str, list[str]] = {}
    active_explicit_function_id = ""
    declaration_actions = (
        r"\b(?:add|create|implement|define|write|build|introduce|provide)\b"
    )
    module_roles = {
        "module",
        "module_behavior",
        "entry_point",
        "file_contract",
        "package_contract",
        "imports",
    }
    for raw_requirement in requirement_ledger:
        requirement_id = str(
            raw_requirement.get("id")
            or raw_requirement.get("requirement_id")
            or ""
        ).strip()
        text = str(
            raw_requirement.get("text")
            or raw_requirement.get("requirement")
            or raw_requirement.get("description")
            or ""
        ).strip()
        semantic_role = str(
            raw_requirement.get("semantic_role")
            or raw_requirement.get("role")
            or ""
        ).strip()
        explicit_path = str(
            raw_requirement.get("path")
            or raw_requirement.get("file")
            or ""
        ).strip()
        requirement_paths = (
            [explicit_path]
            if explicit_path
            else list(files_by_requirement.get(requirement_id) or [])
        )
        normalized_requirement_text = text.replace("\\", "/").casefold()
        explicitly_mentioned_paths = [
            path
            for path in file_items
            if Path(path).name.casefold() in normalized_requirement_text
        ]
        named_owner_mentioned = any(
            item["owner"] != "<module>"
            and re.search(
                rf"\b{re.escape(item['owner'].rsplit('.', 1)[-1])}\b",
                text,
            )
            for item in declarations
        )
        unscoped_input_immutability = bool(
            re.search(
                r"^\s*(?:do not|don't|never)\s+mutate\s+"
                r"(?:the\s+)?(?:inputs?|input\s+(?:mappings?|records?|data)|"
                r"arguments?)\b",
                text,
                flags=re.IGNORECASE,
            )
            and not explicit_path
            and not explicitly_mentioned_paths
            and not named_owner_mentioned
        )
        unscoped_file_scope = bool(
            re.match(
                r"^\s*(?:modify|edit|change|touch)\s+only\s+"
                r"(?:(?:those|these|the\s+(?:named|listed|specified|requested))\s+)?"
                r"(?:files|modules|paths)\b",
                text,
                flags=re.IGNORECASE,
            )
            and not explicit_path
            and not explicitly_mentioned_paths
            and not named_owner_mentioned
        )
        explicit_file_scope = bool(
            re.fullmatch(
                r"\s*(?:modify|edit|change|touch)\s+only\s+"
                r"(?:[A-Za-z_][A-Za-z0-9_./\\-]*\.py\s*"
                r"(?:(?:,|and|&)\s*)?)+",
                text,
                flags=re.IGNORECASE,
            )
            and explicitly_mentioned_paths
            and not named_owner_mentioned
        )
        pure_file_scope = is_file_scope_requirement(text)
        active_file_scope = bool(
            re.fullmatch(
                r"\s*(?:in|inside|within)\s+(?:the\s+)?"
                r"(?:current|active|open|selected|highlighted)\s+"
                r"(?:file|module|editor(?:\s+tab)?|tab)\s*",
                text,
                flags=re.IGNORECASE,
            )
        )
        unscoped_host_independence = bool(
            re.search(
                r"\b(?:work|run|import|execute)\s+without\b"
                r"[^.;]{0,80}\b(?:installed|running|available)\b",
                text,
                flags=re.IGNORECASE,
            )
            and not explicit_path
            and not explicitly_mentioned_paths
            and not named_owner_mentioned
        )
        if (
            unscoped_input_immutability
            or unscoped_file_scope
            or unscoped_host_independence
        ):
            # Unscoped package constraints belong to every relevant approved
            # declaration, not just the first file that captured the clause.
            requirement_paths = []
        if len(explicitly_mentioned_paths) > 1:
            requirement_paths = list(
                dict.fromkeys(
                    [*requirement_paths, *explicitly_mentioned_paths]
                )
            )
        file_declarations = [
            item
            for item in declarations
            if not requirement_paths or item["path"] in requirement_paths
        ]
        module_declarations = [
            item for item in file_declarations if item["owner"] == "<module>"
        ]
        named_declaration_ids = [
            item["declaration_id"]
            for item in file_declarations
            if item["owner"] != "<module>"
            and re.search(
                rf"\b{re.escape(item['owner'].rsplit('.', 1)[-1])}\b",
                text,
            )
        ]
        explicit_owner = str(
            raw_requirement.get("owner")
            or raw_requirement.get("resolved_owner")
            or ""
        ).strip()
        if explicit_owner == "<module>":
            # A local model will sometimes echo the manifest's module sentinel
            # even when the requested behavior can only live on the one class
            # already declared by that file.  Preserve explicit module ownership
            # for entry points and package wiring, but do not let that weak guess
            # discard a structurally proven UI/runtime owner.
            existing_class_owners = [
                item["owner"]
                for item in file_declarations
                if item["kind"] == "class"
                or (
                    item["kind"] in {"", "symbol"}
                    and item["owner"].rsplit(".", 1)[-1][:1].isupper()
                )
            ]
            class_behavior_requested = bool(
                re.search(
                    r"\b(?:class|constructor|method|event\s+handling|cleanup|"
                    r"dialogs?|windows?|widgets?|buttons?|inputs?|labels?|"
                    r"signals?|clicked|progress|mouse|keyboard|escape|threads?|"
                    r"workers?|background|prompts?|main[- ]thread|event\s+loop|"
                    r"freezes?)\b",
                    text,
                    flags=re.IGNORECASE,
                )
            )
            module_behavior_requested = bool(
                re.search(
                    r"\b(?:module entry point|run as (?:a )?script|"
                    r"runs?\s+standalone|standalone\s+entry\s+point|"
                    r"executed as (?:a )?script|if\s+__name__|__main__)\b",
                    text,
                    flags=re.IGNORECASE,
                )
            )
            inferred_function_owners = [
                item["owner"]
                for item in file_declarations
                if item["kind"] in {"function", "async_function"}
                and bool(item.get("inferred_from_request"))
            ]
            if (
                len(inferred_function_owners) == 1
                and _infer_unnamed_requested_function_name(text)
                and not module_behavior_requested
            ):
                explicit_owner = inferred_function_owners[0]
            if (
                len(existing_class_owners) == 1
                and class_behavior_requested
                and not module_behavior_requested
            ):
                explicit_owner = existing_class_owners[0]
        owners: list[str] = []
        multi_owner_proven = False
        inferred_requested_function_ids = [
            item["declaration_id"]
            for item in file_declarations
            if item["kind"] in {"function", "async_function"}
            and bool(item.get("inferred_from_request"))
        ]
        if (
            not explicit_owner
            and len(inferred_requested_function_ids) == 1
            and _infer_unnamed_requested_function_name(text)
        ):
            owners = inferred_requested_function_ids
            active_explicit_function_id = owners[0]
        explicitly_introduced_callable_ids = [
            item["declaration_id"]
            for item in file_declarations
            if item["kind"] == "function"
            and re.search(
                declaration_actions
                + rf"[^.!?\n]{{0,80}}\b"
                + re.escape(item["owner"].rsplit(".", 1)[-1])
                + r"\s*\(",
                text,
                flags=re.IGNORECASE,
            )
        ]
        if (
            not explicit_owner
            and len(explicitly_introduced_callable_ids) == 1
        ):
            owners = explicitly_introduced_callable_ids
            active_explicit_function_id = owners[0]
        if not explicit_owner and not owners:
            governing_callable = re.match(
                r"^\s*([a-z_][A-Za-z0-9_]*)\s*\(",
                text,
            )
            if governing_callable:
                governing_ids = [
                    item["declaration_id"]
                    for item in file_declarations
                    if item["kind"] in {"function", "async_function"}
                    and item["owner"].rsplit(".", 1)[-1]
                    == governing_callable.group(1)
                ]
                if len(governing_ids) == 1:
                    owners = governing_ids
                    active_explicit_function_id = owners[0]
        if (
            not explicit_owner
            and not owners
            and active_explicit_function_id
            and not named_owner_mentioned
            and not unscoped_input_immutability
            and not unscoped_host_independence
            and re.search(
                r"^\s*(?:return\s+a\s+tuple\s+of\s+dicts?\s+with\s+exactly\b"
                r"|return\s+(?:a|an|the|its|new|empty|immutable)?\s*"
                r"(?:tuple|list|dict|mapping|value|result)\b"
                r"|each\s+output_path\b"
                r"|(?:do not|don't|dont|never)\s+"
                r"(?:pre[- ]?filter|filter|exclude|sort|skip|hide|mutate)\b)",
                text,
                flags=re.IGNORECASE,
            )
        ):
            # Exact output-row schemas and their immediately following path
            # rule belong to the most recently introduced public function.
            # A file-level manifest guess can otherwise place a consumer's
            # result contract on its upstream selector.
            owners = [active_explicit_function_id]
        non_error_classes = [
            item
            for item in file_declarations
            if (
                item["kind"] == "class"
                or (
                    item["kind"] in {"", "symbol"}
                    and item["owner"].rsplit(".", 1)[-1][:1].isupper()
                )
            )
            and not item["owner"].rsplit(".", 1)[-1].endswith(
                ("Error", "Exception")
            )
        ]
        error_classes = [
            item
            for item in file_declarations
            if item["owner"].rsplit(".", 1)[-1].endswith(
                ("Error", "Exception")
            )
        ]
        cross_cutting_constraint = bool(
            re.search(
                r"\b(?:use only|standard library|no external|without external"
                r"|all generated files|entire package|package-wide"
                r"|(?:both|each|all|every)\s+files?)\b",
                text,
                flags=re.IGNORECASE,
            )
        )
        callable_quality_constraint = bool(
            re.search(
                r"\b(?:detailed|complete|descriptive)\b"
                r"[^.!?\n]{0,120}\bdocstrings?\b"
                r"|\b(?:clear|consistent|project[- ]style)\b"
                r"[^.!?\n]{0,120}\bdocstrings?\b"
                r"|\bdocstrings?\b[^.!?\n]{0,120}\b"
                r"(?:clear|consistent|project\s+(?:format|style))\b"
                r"|\bdocstrings?\b[^.!?\n]{0,80}\b"
                r"(?:where applicable|public callables?|parameters?|returns?)\b"
                r"|\b(?:complete|explicit|full)\b[^.!?\n]{0,80}\b"
                r"(?:type hints?|annotations?)\b"
                r"|\btype hints?\b[^.!?\n]{0,120}\bdocstrings?\b",
                text,
                flags=re.IGNORECASE,
            )
            or (
                re.search(r"\btype hints?\b", text, flags=re.IGNORECASE)
                and re.search(
                    r":param\b|:return\b|\bparameter documentation\b|"
                    r"\breturn documentation\b",
                    text,
                    flags=re.IGNORECASE,
                )
            )
        )
        public_surface_all = bool(
            re.match(r"^\s*(?:keep|preserve|retain)\b", text, re.IGNORECASE)
            and re.search(r"\b(?:both|all)\b", text, re.IGNORECASE)
            and re.search(r"\bpublic\s+names?\b", text, re.IGNORECASE)
        )
        if not explicit_owner and not owners and public_surface_all:
            owners = [
                item["declaration_id"]
                for item in file_declarations
                if item["owner"] != "<module>"
            ]
            multi_owner_proven = len(owners) > 1
        if not explicit_owner and callable_quality_constraint:
            owners = [
                item["declaration_id"]
                for item in file_declarations
                if item["owner"] != "<module>"
            ]
            if not owners:
                owners = [
                    item["declaration_id"] for item in module_declarations
                ]
            multi_owner_proven = len(owners) > 1
        if not explicit_owner and unscoped_input_immutability:
            owners = [
                item["declaration_id"]
                for item in file_declarations
                if item["owner"] != "<module>"
            ]
            multi_owner_proven = len(owners) > 1
        elif not explicit_owner and (
            unscoped_file_scope or explicit_file_scope or pure_file_scope
        ):
            owners = [
                item["declaration_id"]
                for item in file_declarations
                if item["owner"] == "<module>"
                and (not active_file_scope or not bool(item.get("is_test")))
            ]
            semantic_role = "structure"
            multi_owner_proven = len(owners) > 1
        elif not explicit_owner and unscoped_host_independence:
            owners = [
                item["declaration_id"]
                for item in file_declarations
                if item["owner"] != "<module>"
            ]
            semantic_role = "quality"
            multi_owner_proven = len(owners) > 1
        elif (
            not explicit_owner
            and not owners
            and len(named_declaration_ids) == 1
            and re.search(
                r"^\s*(?:do not|don't|never)\s+mutate\s+",
                text,
                flags=re.IGNORECASE,
            )
        ):
            owners = named_declaration_ids
        if (
            not explicit_owner
            and not owners
            and len(named_declaration_ids) > 1
            and re.search(
                r"\b(?:delegate|integrate|route|update|wire)\w*\b",
                text,
                flags=re.IGNORECASE,
            )
            and (
                semantic_role.casefold() == "integration"
                or re.search(
                    r"\bdelegat\w*\b[^.!?\n]{0,160}\bpreserv\w*\b",
                    text,
                    flags=re.IGNORECASE,
                )
            )
        ):
            owners = list(dict.fromkeys(named_declaration_ids))
            multi_owner_proven = True
        if not explicit_owner and cross_cutting_constraint:
            owners = [
                item["declaration_id"] for item in file_declarations
            ]
            multi_owner_proven = len(owners) > 1
        if explicit_owner:
            owners = [
                item["declaration_id"]
                for item in file_declarations
                if item["owner"] == explicit_owner
                or item["owner"].endswith(f".{explicit_owner}")
            ]

        inferred_ui_owners = [
            item["declaration_id"]
            for item in file_declarations
            if item["owner"] != "<module>"
            and bool(item.get("inferred_from_request"))
            and (
                item.get("kind") == "class"
                or item["owner"].rsplit(".", 1)[-1].endswith(
                    ("Dialog", "Window", "Widget", "Panel", "Dock")
                )
            )
        ]
        ui_behavior_requirement = bool(
            re.search(
                r"\b(?:qt|pyside[26]?|pyqt[56]?)\b",
                text,
                flags=re.IGNORECASE,
            )
            and re.search(
                r"\b(?:ui|dialog|window|widget|panel|control|input|"
                r"button|field|filter|selection)\b",
                text,
                flags=re.IGNORECASE,
            )
        )
        if (
            not explicit_owner
            and not owners
            and ui_behavior_requirement
            and len(inferred_ui_owners) == 1
        ):
            owners = inferred_ui_owners

        package_or_file_contract = bool(re.search(
            r"\b(?:create|add|build|generate|write|produce)\b"
            r"[^.!?\n]{0,140}\b(?:package|files?|modules?)\b"
            r"|\b(?:under|inside|within)\s+[A-Za-z_][A-Za-z0-9_./\\-]*"
            r"\s*:\s*[^.!?\n]*\.py\b"
            r"|\bdo\s+not\s+write\b[^.!?\n]{0,120}\b"
            r"(?:project\s+root|workspace|directory)\b",
            text,
            flags=re.IGNORECASE,
        ))
        if (
            not explicit_owner
            and not owners
            and package_or_file_contract
            and module_declarations
        ):
            owners = [
                item["declaration_id"] for item in module_declarations
            ]
            multi_owner_proven = len(owners) > 1

        import_requirement = bool(
            re.match(
                r"^\s*(?:in\s+\S+\s+)?imports?\b",
                text,
                flags=re.IGNORECASE,
            )
        )
        if (
            not explicit_owner
            and not owners
            and import_requirement
            and len(module_declarations) == 1
        ):
            owners = [module_declarations[0]["declaration_id"]]
            semantic_role = "import"

        test_file_requirement = bool(
            requirement_paths
            and all(
                _is_test_path(Path(requirement_path))
                for requirement_path in requirement_paths
            )
        )
        if (
            not explicit_owner
            and not owners
            and test_file_requirement
            and module_declarations
        ):
            owners = [
                item["declaration_id"] for item in module_declarations
            ]
            multi_owner_proven = len(owners) > 1

        proof_requirement = bool(
            re.match(r"^\s*Test proof\s*:", text, flags=re.IGNORECASE)
        )
        test_module_declarations = [
            item
            for item in declarations
            if item["owner"] == "<module>"
            and _is_test_path(Path(item["path"]))
        ]
        if (
            not explicit_owner
            and not owners
            and proof_requirement
            and len(test_module_declarations) == 1
        ):
            owners = [test_module_declarations[0]["declaration_id"]]

        if not explicit_owner and not owners:
            declared_error_ids = [
                item["declaration_id"]
                for item in error_classes
                if re.match(
                    rf"^\s*(?:and\s+)?"
                    rf"{re.escape(item['owner'].rsplit('.', 1)[-1])}\b"
                    r"(?:\s+(?:containing|with|that|which)\b[^.!?\n]*)?\s*$",
                    text,
                    flags=re.IGNORECASE,
                )
            ]
            if len(declared_error_ids) == 1:
                owners = declared_error_ids

        if not explicit_owner and not owners:
            qualified_owner_names = set(re.findall(
                r"\b([A-Z][A-Za-z0-9_]*)\.[a-z_][A-Za-z0-9_]*\s*\(",
                text,
            ))
            qualified_owners = [
                item["declaration_id"]
                for item in file_declarations
                if item["owner"].rsplit(".", 1)[-1]
                in qualified_owner_names
            ]
            if qualified_owners:
                owners = list(dict.fromkeys(qualified_owners))
                multi_owner_proven = len(owners) > 1

        if not explicit_owner and not owners:
            state_owner_candidates = [
                item["declaration_id"]
                for item in file_declarations
                if item["owner"].rsplit(".", 1)[-1]
                in explicit_state_owner_names
                and item["owner"].rsplit(".", 1)[-1]
                not in passive_owner_names
            ]
            operational_behavior = bool(re.search(
                r"\b(?:accept|allow|apply|call|cancel|check|connect|dequeue|"
                r"enqueue|execute|find|load|normalize|order|populate|progress|"
                r"raise|reject|report|return|run|save|schedule|set|snapshot|"
                r"update|validate)\w*\b",
                text,
                flags=re.IGNORECASE,
            ))
            declaration_only = bool(
                re.search(declaration_actions, text, flags=re.IGNORECASE)
                and named_declaration_ids
                and all(
                    declaration_by_id[declaration_id]["owner"].rsplit(
                        ".", 1
                    )[-1]
                    in passive_owner_names
                    for declaration_id in named_declaration_ids
                )
            )
            if (
                len(state_owner_candidates) == 1
                and operational_behavior
                and not declaration_only
            ):
                owners = state_owner_candidates

        if (
            not explicit_owner
            and not owners
        ):
            continuation_candidates = list(dict.fromkeys(
                declaration_id
                for path in requirement_paths
                for declaration_id in active_declarations_by_path.get(path, [])
            ))
            continuation_is_explicit = bool(re.match(
                r"^\s*(?:(?:fix|repair|update|change)\s+)?"
                r"(?:it|this|that|they|these|those)\b",
                text,
                flags=re.IGNORECASE,
            ))
            continuation_is_function_behavior = bool(
                len(continuation_candidates) == 1
                and declaration_by_id[
                    continuation_candidates[0]
                ]["kind"] == "function"
                and re.search(
                    r"\b(?:accept|add|allow|apply|build|call|check|close|connect|"
                    r"convert|create|delete|dequeue|destroy|dispose|emit|enqueue|"
                    r"export|find|get|generate|import|improve|load|make|normalize|parse|raise|"
                    r"read|reject|release|report|return|save|set|snapshot|spawn|"
                    r"update|use|validate|write)\w*\b",
                    text,
                    flags=re.IGNORECASE,
                )
                and not re.search(
                    r"\b(?:module entry point|run as (?:a )?script|"
                    r"standalone\s+entry\s+point|if\s+__name__|__main__)\b",
                    text,
                    flags=re.IGNORECASE,
                )
            )
            if (
                len(continuation_candidates) == 1
                and (
                    continuation_is_explicit
                    or continuation_is_function_behavior
                )
            ):
                owners = continuation_candidates

        if not explicit_owner and not owners:
            introduced_declarations = [
                item["declaration_id"]
                for item in file_declarations
                if item["owner"] != "<module>"
                and re.search(
                    rf"\b{re.escape(item['owner'].rsplit('.', 1)[-1])}\b",
                    text,
                )
            ]
            if (
                len(introduced_declarations) > 1
                and re.search(declaration_actions, text, flags=re.IGNORECASE)
                and not re.search(
                    r"\b(?:reject|raise|throw|fail)\b",
                    text,
                    flags=re.IGNORECASE,
                )
            ):
                owners = introduced_declarations
                multi_owner_proven = True

        if not explicit_owner and not owners:
            direct_owner_names = list(dict.fromkeys(re.findall(
                r"\b([A-Z][A-Za-z0-9_]*)\s+"
                r"(?:must|should|shall|will|provides?|implements?|exposes?)\b",
                text,
                flags=re.IGNORECASE,
            )))
            direct_owners = [
                item["declaration_id"]
                for item in file_declarations
                if item["owner"].rsplit(".", 1)[-1] in direct_owner_names
            ]
            if direct_owners:
                owners = direct_owners
                multi_owner_proven = len(owners) > 1

        if (
            not explicit_owner
            and not owners
            and len(non_error_classes) == 1
            and (
                re.search(
                    r"\b(?:thread-safe|deterministic|FIFO|immutable snapshot|"
                    r"insertion order|without mutating|state|cycle|self-depend|"
                    r"unique|non-blank|pending|identifier|IDs?|"
                    r"priority|must\s+be\s+an?\s+(?:int|integer|string)|"
                    r"not\s+bool|"
                    r"allow|dequeue|enqueue|reject|raise)\b",
                    text,
                    flags=re.IGNORECASE,
                )
                or (
                    error_classes
                    and any(
                        re.search(
                            rf"\b{re.escape(item['owner'].rsplit('.', 1)[-1])}\b",
                            text,
                        )
                        for item in error_classes
                    )
                )
            )
        ):
            owners = [non_error_classes[0]["declaration_id"]]

        workflow_artifact_constraint = bool(re.search(
            r"\b(?:do\s+not|don't|without|no)\s+"
            r"(?:(?:create|add|generate|write|include|produce|use)\s+)?"
            r"(?:any\s+|new\s+|project\s+)*"
            r"(?:test\s+files?|tests?)\b"
            r"|\bvalidation\s+artifacts?\s+(?:must\s+be\s+)?temporary\b",
            text,
            flags=re.IGNORECASE,
        ))
        if not owners and not named_declaration_ids and (
            semantic_role in module_roles
            or workflow_artifact_constraint
            or re.search(
                r"\b(?:module entry point|run as (?:a )?script|executed as (?:a )?script"
                r"|runs?\s+standalone|standalone\s+entry\s+point"
                r"|runnable\s+(?:main\s+)?example"
                r"|create(?: exactly)? (?:one|two|three|a|\w+)?\s*new "
                r"(?:files?|modules?)"
                r"|new Python file|if\s+__name__"
                r"|(?:do\s+not|don't|without|no)\s+"
                r"(?:create|add|generate|write|include|produce|use|new|project\s+)*"
                r"(?:test\s+files?|tests?)"
                r"|validation\s+artifacts?\s+(?:must\s+be\s+)?temporary)\b",
                text,
                flags=re.IGNORECASE,
            )
        ) and module_declarations:
            owners = [
                item["declaration_id"] for item in module_declarations
            ]
            multi_owner_proven = len(owners) > 1

        if not explicit_owner and not owners:
            declared_candidates: list[str] = []
            for item in file_declarations:
                if item["owner"] == "<module>":
                    continue
                symbol = item["owner"].split("(", 1)[0].rsplit(".", 1)[-1]
                if re.search(
                    declaration_actions
                    + rf"[^.!?\n]{{0,100}}\b{re.escape(symbol)}\b",
                    text,
                    flags=re.IGNORECASE,
                ) or re.search(
                    rf"\b{re.escape(symbol)}\b[^.!?\n]{{0,40}}"
                    r"\b(?:class|function|callable)\b",
                    text,
                    flags=re.IGNORECASE,
                ) or re.search(
                    rf"\b{re.escape(symbol)}\b\s+"
                    r"[A-Z][A-Za-z0-9_.]*\s+"
                    r"(?:containing|with|that|which|inheriting|subclassing|extending)\b",
                    text,
                    flags=re.IGNORECASE,
                ) or re.search(
                    rf"\b{re.escape(symbol)}\b\s+"
                    r"(?:inheriting\s+from|subclassing|extends)\s+"
                    r"[A-Z][A-Za-z0-9_.]*\b",
                    text,
                    flags=re.IGNORECASE,
                ) or re.search(
                    rf"^\s*{re.escape(symbol)}\b\s+"
                    r"(?:must|should|shall|will|exposes?|provides?|implements?|uses?)\b",
                    text,
                    flags=re.IGNORECASE,
                ) or (
                    len(requirement_paths) == 1
                    and re.search(rf"\b{re.escape(symbol)}\b", text)
                ):
                    declared_candidates.append(item["declaration_id"])
            if len(declared_candidates) == 1:
                owners.extend(declared_candidates)
                multi_owner_proven = len(owners) > 1
            elif len(declared_candidates) > 1 and (
                len(requirement_paths) == 1
                or re.search(
                    r"\b(?:both|each|all|every)\s+(?:of\s+the\s+)?files?\b",
                    text,
                    flags=re.IGNORECASE,
                )
            ):
                owners.extend(declared_candidates)
                multi_owner_proven = True
            owners = list(dict.fromkeys(owners))

        if not owners and re.search(
            r"\b(?:method|constructor|property|attribute|signal|slot)\b",
            text,
            flags=re.IGNORECASE,
        ):
            class_candidates = [
                item["declaration_id"]
                for item in file_declarations
                if item["kind"] == "class"
                or (
                    item["kind"] in {"", "symbol"}
                    and item["owner"].rsplit(".", 1)[-1][:1].isupper()
                )
            ]
            if len(class_candidates) == 1:
                owners = class_candidates

        if not explicit_owner and not owners and len(requirement_paths) == 1:
            existing_callable_candidates = [
                item["declaration_id"]
                for item in file_declarations
                if item["kind"] in {"function", "async_function"}
                and bool(item.get("existing_declaration"))
            ]
            if len(existing_callable_candidates) == 1:
                owners = existing_callable_candidates
            elif len(existing_callable_candidates) > 1:
                callable_rows = {
                    item["owner"].rsplit(".", 1)[-1]: item["declaration_id"]
                    for item in file_declarations
                    if item["declaration_id"] in existing_callable_candidates
                }
                source_path = Path(file_declarations[0]["path"]) if file_declarations else Path()
                try:
                    source_tree = ast.parse(source_path.read_text(encoding="utf-8"))
                except (OSError, SyntaxError, UnicodeDecodeError):
                    source_tree = ast.Module(body=[], type_ignores=[])
                request_terms = {
                    term
                    for term in re.findall(r"[a-z0-9]+", text.casefold())
                    if len(term) > 2
                    and term not in {"and", "find", "for", "make", "the", "with"}
                }
                ranked_callables: list[tuple[int, str]] = []
                for node in source_tree.body:
                    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        continue
                    declaration_id = callable_rows.get(node.name)
                    if not declaration_id:
                        continue
                    name_terms = set(node.name.casefold().split("_"))
                    source_terms = set(re.findall(r"[a-z0-9]+", ast.unparse(node).casefold()))
                    score = (len(request_terms & name_terms) * 10) + len(
                        request_terms & source_terms
                    )
                    if score:
                        ranked_callables.append((score, declaration_id))
                ranked_callables.sort(reverse=True)
                if ranked_callables and (
                    len(ranked_callables) == 1
                    or ranked_callables[0][0] > ranked_callables[1][0]
                ):
                    owners = [ranked_callables[0][1]]

        if not owners:
            class_candidates = [
                item["declaration_id"]
                for item in file_declarations
                if item["kind"] == "class"
                or (
                    item["kind"] in {"", "symbol"}
                    and item["owner"].rsplit(".", 1)[-1][:1].isupper()
                )
            ]
            class_owned_behavior = bool(
                re.search(
                    r"\b[A-Za-z_][A-Za-z0-9_]*\s*\([^)]*\)"
                    r"|\.(?:clicked|triggered|toggled|accepted|rejected)\b"
                    r"|\b(?:dialogs?|windows?|widgets?|buttons?|inputs?|labels?|"
                    r"spinboxes?|comboboxes?|event\s+filters?|mouse|keyboard|escape|"
                    r"threads?|workers?|background|prompts?|main[- ]thread|event\s+loop|"
                    r"freezes?|indexing|progress|ready|running)\b",
                    text,
                    flags=re.IGNORECASE,
                )
            )
            module_owned_behavior = bool(
                re.search(
                    r"\b(?:module entry point|run as (?:a )?script|"
                    r"runs?\s+standalone|standalone\s+entry\s+point|"
                    r"executed as (?:a )?script|if\s+__name__)\b",
                    text,
                    flags=re.IGNORECASE,
                )
            )
            callable_class_candidates = []
            for declaration in file_declarations:
                if declaration["declaration_id"] not in class_candidates:
                    continue
                manifest_item = file_items.get(declaration["path"], {})
                for raw_symbol in manifest_item.get("public_symbols") or []:
                    if not isinstance(raw_symbol, Mapping):
                        continue
                    symbol_owner = str(
                        raw_symbol.get("qualified_name")
                        or raw_symbol.get("name")
                        or raw_symbol.get("owner")
                        or ""
                    )
                    if (
                        symbol_owner == declaration["owner"]
                        and raw_symbol.get("inferred_callable_signatures")
                    ):
                        callable_class_candidates.append(declaration["declaration_id"])
                        break
            callable_class_candidates = list(dict.fromkeys(callable_class_candidates))
            if (
                len(callable_class_candidates) == 1
                and class_owned_behavior
                and not module_owned_behavior
            ):
                owners = callable_class_candidates
            elif (
                len(class_candidates) == 1
                and class_owned_behavior
                and not module_owned_behavior
                and not any(
                    item["kind"] == "function"
                    for item in file_declarations
                )
            ):
                owners = class_candidates

        module_owned_behavior = bool(
            re.search(
                r"\b(?:module entry point|run as (?:a )?script|"
                r"runs?\s+standalone|standalone\s+entry\s+point|"
                r"executed as (?:a )?script|if\s+__name__|"
                r"runnable\s+(?:main\s+)?example|"
                r"runnable\s+(?:[A-Za-z_][A-Za-z0-9_]*\s+)?__main__|"
                r"__main__)\b",
                text,
                flags=re.IGNORECASE,
            )
        )
        class_owned_behavior = bool(
            re.search(
                r"\b(?:class|constructor|method|event\s+handling|cleanup|"
                r"dialogs?|windows?|widgets?|buttons?|inputs?|labels?|"
                r"spinboxes?|comboboxes?|signals?|clicked|progress|mouse|"
                r"keyboard|escape|threads?|workers?|background|prompts?|"
                r"main[- ]thread|event\s+loop|freezes?)\b"
                r"|\bQ[A-Z][A-Za-z0-9_]*(?:Widget|Button|Bar|Label|Box)\b",
                text,
                flags=re.IGNORECASE,
            )
        )
        class_candidates = [
            item["declaration_id"]
            for item in file_declarations
            if item["kind"] == "class"
            or (
                item["kind"] in {"", "symbol"}
                and item["owner"].rsplit(".", 1)[-1][:1].isupper()
            )
        ]
        if module_owned_behavior and module_declarations:
            if class_owned_behavior and len(class_candidates) == 1:
                owners.append(class_candidates[0])
            owners.extend(
                item["declaration_id"] for item in module_declarations
            )
            owners = list(dict.fromkeys(owners))
            multi_owner_proven = len(owners) > 1

        if not explicit_owner:
            from tech_connector.services.proof_collaborator_service import imported_helper_consumer_owner
            consumer_owner = imported_helper_consumer_owner(text, declarations)
            if consumer_owner:
                owners = [consumer_owner]
                multi_owner_proven = False

        if owners and (len(owners) == 1 or multi_owner_proven):
            owner_id = owners[0]
            owner_declaration = declaration_by_id[owner_id]
            resolved_role = (
                "constraint"
                if cross_cutting_constraint
                else semantic_role or "behavior"
            )
            if re.search(
                r"(?:self[-_ ]?test|\btests?\b|\bproof\b|\bprov(?:e[sd]?|ing)\b"
                r"|\bverif(?:y|ies|ication)\b)",
                text,
                flags=re.IGNORECASE,
            ) and any(
                declaration_by_id[item]["kind"] == "function"
                for item in owners
            ):
                resolved_role = "verification"
            dependencies: list[str] = []
            dependencies.extend(
                item["declaration_id"]
                for item in error_classes
                if item["declaration_id"] not in owners
                and re.search(
                    rf"\b{re.escape(item['owner'].rsplit('.', 1)[-1])}\b",
                    text,
                )
            )
            if all(
                declaration_by_id[item]["owner"] == "<module>"
                for item in owners
            ):
                if len(owners) == 1:
                    module_path = declaration_by_id[owners[0]]["path"]
                    dependencies.extend([
                        item["declaration_id"]
                        for item in file_declarations
                        if item["owner"] != "<module>"
                        and item["path"] == module_path
                    ])
            elif resolved_role == "verification" and len(owners) == 1:
                dependencies.extend([
                    item["declaration_id"]
                    for item in file_declarations
                    if item["declaration_id"] != owner_id
                    and item["owner"] != "<module>"
                    and item["kind"] != "function"
                ])
            dependencies = list(dict.fromkeys(dependencies))
            assignments.append({
                "requirement_id": requirement_id,
                "semantic_role": resolved_role,
                "declaration_ids": owners,
                "depends_on": dependencies,
                "reason": "deterministic structural ownership",
            })
            if (
                len(owners) == 1
                and declaration_by_id[owners[0]]["owner"] != "<module>"
                and resolved_role in {"behavior", "integration", "interaction"}
            ):
                for path in requirement_paths:
                    active_declarations_by_path[path] = list(owners)
            if (
                len(owners) == 1
                and declaration_by_id[owners[0]]["kind"]
                in {"function", "async_function"}
            ):
                active_explicit_function_id = owners[0]
        else:
            unresolved.append({
                "id": requirement_id,
                "text": text,
                "semantic_role": semantic_role,
                "path": (
                    explicit_path
                    or (
                        requirement_paths[0]
                        if len(requirement_paths) == 1
                        else ""
                    )
                ),
            })
        if (
            len(named_declaration_ids) == 1
            and (
                re.search(declaration_actions, text, flags=re.IGNORECASE)
                or re.fullmatch(
                    r"\s*[a-z_][A-Za-z0-9_]*\s*\([^()\n]*\)\s*",
                    text,
                )
            )
        ):
            for path in requirement_paths:
                active_declarations_by_path[path] = list(
                    dict.fromkeys(named_declaration_ids)
                )
    return assignments, unresolved
