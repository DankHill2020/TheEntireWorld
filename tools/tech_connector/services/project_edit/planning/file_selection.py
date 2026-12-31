"""Resolve the requested files and enrich their manifest with explicit declarations."""
from __future__ import annotations

import ast
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any


def _explicit_dotted_module_requests(prompt: str) -> list[str]:
    """Return dotted Python modules explicitly presented as artifact owners."""

    modules: list[str] = []
    for declaration in re.findall(
        r"\bmodules?\s*(?::|named)?\s*"
        r"([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+"
        r"(?:\s*(?:,|and)\s*"
        r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+)*)",
        prompt,
        flags=re.IGNORECASE,
    ):
        modules.extend(re.findall(
            r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+",
            declaration,
        ))
    modules.extend(re.findall(
        r"(?im)^\s*(?:\d+[.)]|[-*])\s+"
        r"([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+)\s*$",
        prompt,
    ))
    return list(dict.fromkeys(modules))


def _explicit_path_requested_file_manifest(
    prompt: str,
    *,
    project_root: str,
    requirement_ledger: list[dict[str, str]],
) -> list[dict[str, Any]]:
    """Build a path-preserving manifest for explicitly named Python files."""

    root = Path(project_root).resolve()
    raw_paths = list(dict.fromkeys(
        match.replace("\\", "/")
        for match in [
            *re.findall(
                r"""["']([^"']+\.py)["']""",
                prompt,
                flags=re.IGNORECASE,
            ),
            *re.findall(
                r"(?<![A-Za-z0-9_])"
                r"((?:[A-Za-z]:[\\/])?[A-Za-z0-9_.-]+"
                r"(?:[\\/][A-Za-z0-9_.-]+)*\.py)\b",
                prompt,
                flags=re.IGNORECASE,
            ),
        ]
        if not match.lower().startswith(("http:", "https:"))
    ))
    dotted_modules = _explicit_dotted_module_requests(prompt)
    raw_paths.extend(
        module_name.replace(".", "/") + ".py"
        for module_name in dotted_modules
    )
    explicit_parent_candidates = list(dict.fromkeys(
        str(Path(raw_path).parent).replace("\\", "/")
        for raw_path in raw_paths
        if str(Path(raw_path).parent) not in {"", "."}
    ))
    if len(explicit_parent_candidates) == 1:
        sibling_parent = explicit_parent_candidates[0]
        raw_paths = [
            (
                str(Path(sibling_parent) / raw_path).replace("\\", "/")
                if str(Path(raw_path).parent) in {"", "."}
                else raw_path
            )
            for raw_path in raw_paths
        ]
    package_prefix_match = re.search(
        r"\b(?:(?:package|directory|folder)\s+)?"
        r"(?:under|inside|within)\s+"
        r"([A-Za-z_][A-Za-z0-9_]*(?:[\\/][A-Za-z_][A-Za-z0-9_]*)*)"
        r"(?=\s*(?::|,|;|\.\s+)[^?\n]{0,240}"
        r"[A-Za-z_][A-Za-z0-9_.-]*\.py\b)",
        prompt,
        flags=re.IGNORECASE,
    )
    if package_prefix_match:
        package_prefix = package_prefix_match.group(1).replace("\\", "/")
        raw_paths = [
            (
                f"{package_prefix}/{raw_path}"
                if not Path(raw_path).is_absolute()
                and "/" not in raw_path.replace("\\", "/")
                else raw_path
            )
            for raw_path in raw_paths
        ]
    raw_paths = list(dict.fromkeys(raw_paths))
    raw_paths = [
        path
        for path in raw_paths
        if not any(
            other != path and other.lower().endswith("/" + path.lower())
            for other in raw_paths
        )
    ]
    if not raw_paths:
        return []

    requested_paths: list[Path] = []
    for raw_path in raw_paths:
        candidate = Path(raw_path)
        candidate = candidate if candidate.is_absolute() else root / candidate
        resolved = candidate.resolve()
        try:
            resolved.relative_to(root)
        except ValueError:
            continue
        if resolved not in requested_paths:
            requested_paths.append(resolved)
    if not requested_paths:
        return []

    source_declarations_by_path: dict[Path, tuple[str, ...]] = {}
    source_declaration_kinds_by_path: dict[Path, dict[str, str]] = {}
    source_callable_signatures_by_path: dict[Path, dict[str, list[str]]] = {}
    source_class_attributes_by_path: dict[Path, dict[str, list[str]]] = {}
    for path in requested_paths:
        declarations: list[str] = []
        declaration_kinds: dict[str, str] = {}
        callable_signatures: dict[str, list[str]] = {}
        class_attributes: dict[str, list[str]] = {}
        try:
            source_tree = ast.parse(
                path.read_text(encoding="utf-8"),
                filename=str(path),
            )
        except (OSError, SyntaxError, UnicodeDecodeError):
            source_tree = ast.Module(body=[], type_ignores=[])
        for node in source_tree.body:
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                if not node.name.startswith("_"):
                    declarations.append(node.name)
                    declaration_kinds[node.name] = (
                        "class" if isinstance(node, ast.ClassDef) else "function"
                    )
                    callable_nodes = (
                        [
                            child
                            for child in node.body
                            if isinstance(
                                child, (ast.FunctionDef, ast.AsyncFunctionDef)
                            )
                            and (
                                not child.name.startswith("_")
                                or child.name == "__init__"
                            )
                        ]
                        if isinstance(node, ast.ClassDef)
                        else [node]
                    )
                    callable_signatures[node.name] = [
                        (
                            ("async " if isinstance(child, ast.AsyncFunctionDef) else "")
                            + f"def {child.name}({ast.unparse(child.args)})"
                            + (
                                f" -> {ast.unparse(child.returns)}"
                                if child.returns is not None
                                else ""
                            )
                        )
                        for child in callable_nodes
                    ]
                    if isinstance(node, ast.ClassDef):
                        class_attributes[node.name] = list(dict.fromkeys(
                            child.attr
                            for method in node.body
                            if isinstance(
                                method, (ast.FunctionDef, ast.AsyncFunctionDef)
                            )
                            for child in ast.walk(method)
                            if isinstance(child, ast.Attribute)
                            and isinstance(child.value, ast.Name)
                            and child.value.id == "self"
                            and isinstance(child.ctx, ast.Store)
                            and not child.attr.startswith("_")
                        ))
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name) and not target.id.startswith("_"):
                        declarations.append(target.id)
                        declaration_kinds[target.id] = "constant"
        source_declarations_by_path[path] = tuple(dict.fromkeys(declarations))
        source_declaration_kinds_by_path[path] = declaration_kinds
        source_callable_signatures_by_path[path] = callable_signatures
        source_class_attributes_by_path[path] = class_attributes

    requirement_rows_by_path: dict[Path, list[dict[str, str]]] = {
        path: [] for path in requested_paths
    }
    path_aliases: dict[Path, tuple[str, ...]] = {}
    for path in requested_paths:
        relative = str(path.relative_to(root)).replace("\\", "/")
        without_suffix = relative[:-3] if relative.casefold().endswith(".py") else relative
        path_aliases[path] = tuple(dict.fromkeys([
            relative,
            without_suffix,
            without_suffix.replace("/", "."),
            path.name,
            path.stem,
            *source_declarations_by_path[path],
        ]))

    def mentions_path(text: str, path: Path) -> bool:
        return any(
            re.search(
                rf"(?<![A-Za-z0-9_]){re.escape(alias)}(?![A-Za-z0-9_])",
                text,
                flags=0 if alias == path.stem else re.IGNORECASE,
            )
            for alias in path_aliases[path]
            if alias
            and not (
                len(requested_paths) > 1
                and alias == path.stem
            )
        )

    ui_paths = [
        path
        for path in requested_paths
        if re.search(
            r"(?:^|[_.-])(?:ui|dialog|widget|window|panel|dock)(?:[_.-]|$)",
            path.stem,
            flags=re.IGNORECASE,
        )
    ]
    non_ui_paths = [path for path in requested_paths if path not in ui_paths]
    active_paths: list[Path] = []
    for requirement in requirement_ledger:
        text = str(requirement.get("text") or "")
        explicitly_described = [
            path
            for path in requested_paths
            if re.search(
                rf"(?<![A-Za-z0-9_])"
                rf"(?:{'|'.join(re.escape(alias) for alias in path_aliases[path])})"
                rf"(?![A-Za-z0-9_])\s*(?::\s*)?"
                r"(?:defines?|contains?|containing|with|provides?|implements?)\b",
                text,
                flags=re.IGNORECASE,
            )
        ]
        # A callable mentioned as a dependency must not make its source file
        # another owner when this clause explicitly names the destination file.
        # In particular, "implement export() in export.py using select()" owns
        # export.py, even when select() is an indexed declaration in select.py.
        explicit_file_mentions = [
            path
            for path in requested_paths
            if re.search(
                rf"(?<![A-Za-z0-9_]){re.escape(path.name)}(?![A-Za-z0-9_])",
                text,
                flags=re.IGNORECASE,
            )
        ]
        # An explicit function destination outranks a dependency's source file:
        # "implement export() in export.py using select() from select.py".
        destination_match = re.search(
            r"\b(?:implement|define|add|write|create|build)\s+"
            r"[a-z_][A-Za-z0-9_]*\s*\([^)]*\)\s+in\s+"
            r"([A-Za-z0-9_./\\-]+\.py)\b",
            text,
            flags=re.IGNORECASE,
        )
        destination_paths = [
            path for path in requested_paths
            if destination_match
            and path.name.casefold()
            == Path(destination_match.group(1).replace("\\", "/")).name.casefold()
        ]
        mentioned = destination_paths or explicitly_described or explicit_file_mentions or [
            path for path in requested_paths if mentions_path(text, path)
        ]
        section_paths: list[Path] = []
        if ui_paths and re.search(
            r"\b(?:qt|ui|dialog|widget|window)\s+"
            r"(?:production\s+)?(?:file|module)\s+must\b",
            text,
            flags=re.IGNORECASE,
        ):
            section_paths = list(ui_paths)
        elif non_ui_paths and re.search(
            r"\b(?:headless\s+)?(?:backend|service|engine)\s+must\b",
            text,
            flags=re.IGNORECASE,
        ):
            section_paths = list(non_ui_paths)
        all_files = bool(
            re.search(
                r"\b(?:both|each|all|every)\s+(?:of\s+the\s+)?files?\b"
                r"|\bexactly\s+\w+\s+(?:new\s+|production\s+)?files?\b"
                r"|\b(?:create|generate)\s+only\s+"
                r"(?:these\s+|the\s+)?\w+\s+(?:production\s+)?files?\b",
                text,
                flags=re.IGNORECASE,
            )
        )
        cross_cutting = bool(
            re.search(
                r"\b(?:use only|standard library|no external|without external"
                r"|all generated files|entire package|package-wide"
                r"|(?:detailed|complete|descriptive)\s+"
                r"(?:public\s+)?docstrings?"
                r"|placeholders?|whole-file repair|disposable validation"
            r"|report completion|production readiness|do not mutate inputs?)\b",
                text,
                flags=re.IGNORECASE,
            )
            or (
                not mentioned
                and re.search(
                    r"\b(?:type\s+(?:hints?|annotations?)|docstrings?)\b",
                    text,
                    flags=re.IGNORECASE,
                )
            )
        )
        if section_paths:
            owners = section_paths
            active_paths = section_paths
        elif all_files or cross_cutting:
            owners = list(requested_paths)
        elif mentioned:
            owners = mentioned
            active_paths = mentioned
        elif active_paths:
            owners = list(active_paths)
        elif len(requested_paths) == 1:
            owners = list(requested_paths)
        else:
            owners = []
        for path in owners:
            requirement_rows_by_path[path].append(requirement)

    records: list[dict[str, Any]] = []
    for path in requested_paths:
        import builtins

        owned_rows = requirement_rows_by_path[path]
        owned_text = "\n".join(
            str(item.get("text") or "") for item in owned_rows
        )
        bounded_declaration_symbols: list[str] = []
        if len(requested_paths) > 1:
            next_file_pattern = re.compile(
                r"\b[A-Za-z_][A-Za-z0-9_]*\.py\b",
                flags=re.IGNORECASE,
            )
            for path_match in re.finditer(
                rf"\b{re.escape(path.name)}\b",
                prompt,
                flags=re.IGNORECASE,
            ):
                tail_start = path_match.end()
                next_file = next_file_pattern.search(prompt, tail_start)
                tail_end = next_file.start() if next_file else len(prompt)
                tail = prompt[tail_start:tail_end]
                sentence_end = re.search(r"[.!?;\n]", tail)
                if sentence_end:
                    tail = tail[:sentence_end.start()]
                declaration_match = re.match(
                    r"\s*(?:(?:must|shall|should|will)\s+)?"
                    r"(?:with|containing|define|defines|defining|"
                    r"provides?|implements?|that\s+(?:contains|defines))\s+"
                    r"(?:(?:a|an|the|new)\s+)?([A-Z][A-Za-z0-9_]*)\b",
                    tail,
                    flags=re.IGNORECASE,
                )
                if (
                    declaration_match
                    and declaration_match.group(1)[:1].isupper()
                ):
                    bounded_declaration_symbols.append(
                        declaration_match.group(1)
                    )
            introduction_clauses = []
            path_contract_clauses = []
        else:
            introduction_clauses = re.findall(
                rf"\b(?:add|build|create|define|implement|introduce|write)\s+"
                rf"{re.escape(path.name)}\s+"
                r"(?:with|containing|defining|defines|that\s+(?:contains|defines))\s+"
                r"([^.!?\n]+)",
                owned_text,
                flags=re.IGNORECASE,
            )
            path_contract_clauses = re.findall(
                rf"\b{re.escape(path.name)}\s+"
                r"(?:with|containing|defining|defines|that\s+(?:contains|defines))\s+"
                r"([^.!?\n]+)",
                owned_text,
                flags=re.IGNORECASE,
            )
        introduction_symbols = [
            symbol
            for symbol in [
                *bounded_declaration_symbols,
                *[
                    value
                    for clause in [*introduction_clauses, *path_contract_clauses]
                    for value in re.findall(r"\b[A-Z][A-Za-z0-9_]*\b", clause)
                ],
            ]
            if not symbol.isupper()
            and not hasattr(builtins, symbol)
        ]
        dedicated_error_symbols = [
            *re.findall(
                r"\b(?:dedicated|custom|new)\s+"
                r"([A-Z][A-Za-z0-9_]*(?:Error|Exception))\b",
                owned_text,
            ),
        ]
        type_matches = re.findall(
            r"\b(?i:add|build|create|define|implement|introduce|provide|write)"
            r"\s+(?:(?i:a|an|the|new|public)\s+)*"
            r"([A-Z][A-Za-z0-9_]*)\s+"
            r"(?i:class|dataclass|record|enum|protocol)\b"
            r"|\b([A-Z][A-Za-z0-9_]*)\s+"
            r"(?i:class|dataclass|record|enum|protocol)\b"
            r"(?=\s*(?:$|[.;,\n]|(?i:with|that|which|containing|"
            r"defining|inheriting|extending|having|for|to)\b))"
            r"|\b(?i:class|dataclass|record|enum|protocol)\s+"
            r"([A-Z][A-Za-z0-9_]*)\b",
            owned_text,
        )
        referenced_api_type_symbols = set(re.findall(
            r"\b(?:existing|official|public|valid|verified)\s+"
            r"(?:[A-Z][A-Za-z0-9_.]*\s+){0,3}"
            r"([A-Z][A-Za-z0-9_]*)\s+class\b",
            owned_text,
            flags=re.IGNORECASE,
        ))
        type_matches = [
            pair
            for pair in type_matches
            if not any(
                value and value in referenced_api_type_symbols
                for value in pair
            )
        ]
        contextual_type_symbols = [
            *re.findall(
                r"\b([A-Z][A-Za-z0-9_]*)\s*\([^)]*\)\s*"
                r"(?=(?i:must|shall|should|will|provides?|implements?|exposes?)\b)",
                owned_text,
            ),
            *re.findall(
                r"\b([A-Z][A-Za-z0-9_]*(?:Dialog|Widget|Window|Panel|Dock))"
                r"\s+(?:QWidget|QDialog|widget|dialog|window)\b",
                owned_text,
            ),
            *re.findall(
                r"\b(?:generic\s+)?([A-Z][A-Za-z0-9_]*)\s*"
                r"\[[A-Za-z_][A-Za-z0-9_]*"
                r"(?:\s*,\s*[A-Za-z_][A-Za-z0-9_]*)*\]",
                owned_text,
                flags=re.IGNORECASE,
            ),
            *re.findall(
                r"\b(?:add|create|define|implement|include|introduce|provide|write)"
                r"\s+(?:(?:an?|the)\s+)?"
                r"(?:(?:modal|modeless|public|top-level)\s+)*"
                r"([A-Z][A-Za-z0-9_]*(?:Dialog|Widget|Window|Panel|Dock))\b",
                owned_text,
                flags=re.IGNORECASE,
            ),
            *re.findall(
                r"\b(?i:with|add|create|implement|define|write|build|introduce|provide)"
                r"\s+(?:(?i:an?)\s+)?"
                r"(?:(?:[A-Z][A-Za-z0-9_.]*)\s+)*"
                r"([A-Z][A-Za-z0-9_]*)\s+"
                r"(?=(?i:containing|with|that|which|inheriting|subclassing|extending))\b",
                owned_text,
            ),
            *re.findall(
                r"\b([A-Z][A-Za-z0-9_]*)\s+(?:class\s+)?"
                r"(?i:inheriting\s+from|subclassing|extends)\s+"
                r"[A-Z][A-Za-z0-9_.]*\b",
                owned_text,
            ),
            *re.findall(
                r"\b(?:and\s+)?([A-Z][A-Za-z0-9_]*)\s+"
                r"(?i:with)\s+[a-z_][A-Za-z0-9_]*\s*\(",
                owned_text,
            ),
        ]
        referenced_host_type_symbols = set(re.findall(
            r"\b(?:create|find|load|modify|return|save|update)\s+"
            r"(?:an?\s+)?([A-Z][A-Za-z0-9_]*)\b"
            r"[^.!?\n]{0,160}\b(?:unreal|bpy|maya\.cmds|cmds|pyfbsdk)\.",
            owned_text,
            flags=re.IGNORECASE,
        ))
        contextual_type_symbols = [
            symbol for symbol in contextual_type_symbols
            if symbol not in referenced_host_type_symbols
        ]
        introduction_symbols = [
            symbol for symbol in introduction_symbols
            if symbol not in referenced_host_type_symbols
        ]
        qualified_method_owner_symbols = [
            owner
            for owner, _method in re.findall(
                r"\b([A-Z][A-Za-z0-9_]*)\.([a-z_][A-Za-z0-9_]*)\s*\(",
                owned_text,
            )
            if owner not in referenced_host_type_symbols
        ]
        declared_type_symbols = {
            *[
                value
                for pair in type_matches
                for value in pair
                if value
            ],
            *contextual_type_symbols,
            *introduction_symbols,
        }
        method_owner_symbols = [
            value
            for value in re.findall(
                r"\b([A-Z][A-Za-z0-9_]*)\s+"
                r"(?i:must|should|shall|will|provides?|implements?|exposes?)\b"
                r"[^.!?\n]{0,160}",
                owned_text,
            )
            if not value.isupper() and value in declared_type_symbols
        ]
        function_symbols = [
            *re.findall(
                r"\b(?:function|def|keep|preserve|retain)\s+(?:named\s+)?"
                r"([a-z_][A-Za-z0-9_]*)\s*\(",
                owned_text,
                flags=re.IGNORECASE,
            ),
            *re.findall(
                r"\b(?:add|create|define|defining|implement|introduce|provide|write)"
                r"\s+(?:(?:an?|the)\s+)?"
                r"(?:(?:function|callable)\s+(?:named\s+)?)?"
                r"([a-z_][A-Za-z0-9_]*)\s*\(",
                owned_text,
                flags=re.IGNORECASE,
            ),
            *re.findall(
                r"\b(?:add|create|define|implement|include|introduce|provide|write)"
                r"\s+(?:(?:an?|the)\s+)?"
                r"(?:(?:working|public|top-level|module-level)\s+)*"
                r"([a-z_][A-Za-z0-9_]*)\s*\(",
                owned_text,
                flags=re.IGNORECASE,
            ),
            *re.findall(
                r"\b([a-z_][A-Za-z0-9_]*)\s*\(\s*\)\s+functions?\b",
                owned_text,
                flags=re.IGNORECASE,
            ),
            *re.findall(
                r"\bplus\s+([a-z_][A-Za-z0-9_]*)\s*\([^)]*\)",
                owned_text,
                flags=re.IGNORECASE,
            ),
            *re.findall(
                r"(?m)^\s*([a-z_][A-Za-z0-9_]*)\s*\([^()\n]*\)\s*$",
                owned_text,
            ),
        ]
        method_like_names = set(re.findall(
            r"\b(?:add|create|define|implement|include|introduce|provide|write)"
            r"\s+(?:(?:an?|the)\s+)?"
            r"([a-z_][A-Za-z0-9_]*)\s*\(\s*self\b",
            owned_text,
            flags=re.IGNORECASE,
        ))
        function_symbols = [
            symbol
            for symbol in function_symbols
            if symbol not in method_like_names
        ]
        public_symbols = list(dict.fromkeys([
            *contextual_type_symbols,
            *[
                value
                for pair in type_matches
                for value in pair
                if value
            ],
            *introduction_symbols,
            *dedicated_error_symbols,
            *qualified_method_owner_symbols,
            *method_owner_symbols,
            *function_symbols,
        ]))
        if len(requested_paths) > 1 and bounded_declaration_symbols:
            public_symbols = list(dict.fromkeys([
                *bounded_declaration_symbols,
                *dedicated_error_symbols,
                *function_symbols,
            ]))
        ownership_contract_symbols = re.findall(
            r"\bproduction\s+file\s+owns\s+`([A-Z][A-Za-z0-9_]*)`",
            owned_text,
            flags=re.IGNORECASE,
        )
        if ownership_contract_symbols:
            public_symbols = list(dict.fromkeys([
                *ownership_contract_symbols,
                *dedicated_error_symbols,
                *function_symbols,
            ]))
        public_symbols = [
            symbol
            for symbol in public_symbols
            if not hasattr(builtins, symbol.rsplit(".", 1)[-1])
        ]
        is_test = path.name.startswith("test_")
        if not public_symbols:
            existing_declarations = list(source_declarations_by_path.get(path) or ())
            if existing_declarations:
                # An active existing file is authoritative evidence. Preserve
                # its actual public declarations so the implementation planner
                # can inspect and select an owner instead of inventing a
                # filename-derived function and later rejecting its own plan.
                public_symbols = [
                    {
                        "name": declaration,
                        "kind": source_declaration_kinds_by_path[path].get(
                            declaration, "symbol"
                        ),
                        "existing_declaration": True,
                        "verified_callable_signatures": list(
                            source_callable_signatures_by_path[path].get(
                                declaration, []
                            )
                        ),
                        **(
                            {
                                "verified_attributes": list(
                                    source_class_attributes_by_path[path].get(
                                        declaration, []
                                    )
                                )
                            }
                            if source_class_attributes_by_path[path].get(
                                declaration, []
                            )
                            else {}
                        ),
                    }
                    for declaration in existing_declarations
                    if source_declaration_kinds_by_path[path].get(declaration)
                    in {"class", "function", "async_function"}
                ]
            elif not is_test:
                import keyword

                provisional_function = re.sub(
                    r"[^A-Za-z0-9_]+",
                    "_",
                    path.stem,
                ).strip("_").casefold()
                if (
                    not provisional_function
                    or not re.fullmatch(
                        r"[a-z_][a-z0-9_]*",
                        provisional_function,
                    )
                    or keyword.iskeyword(provisional_function)
                ):
                    provisional_function = "run_generated_tool"
                public_symbols = [provisional_function]
        records.append({
            "path": str(path.relative_to(root)).replace("\\", "/"),
            "absolute_path": str(path),
            "purpose": (
                "Behavioral proof for the explicitly requested generated package."
                if is_test
                else f"Implement the explicitly requested {path.name} behavior."
            ),
            "requirements": [
                str(item.get("text") or "") for item in owned_rows
            ],
            "requirement_ids": [
                str(item.get("id") or "")
                for item in owned_rows
                if str(item.get("id") or "")
            ],
            "public_symbols": public_symbols,
            "contracts": [
                "Preserve every explicit signature, state transition, rejection, "
                "callback, round trip, and immutability requirement owned by this file."
            ],
            "algorithm_steps": [
                "Implement every requirement assigned to this file completely.",
                "Use dependency-owned public APIs rather than duplicate definitions.",
            ],
            "validation_steps": [
                "Execute disposable behavioral tests for every owned requirement."
            ],
            "integration_contracts": [
                f"Original requirement: {item.get('text')}"
                for item in owned_rows
            ],
            "depends_on": [],
            "is_test": is_test,
        })

    if (
        records
        and not any(bool(item.get("is_test")) for item in records)
        and re.search(
            r"\b(?:companion\s+tests?|focused\s+tests?|pytest|unittest|"
            r"test\s+files?|unit\s+tests?)\b",
            prompt,
            flags=re.IGNORECASE,
        )
        and not re.search(
            r"\b(?:no|without)\s+(?:new\s+|extra\s+|additional\s+)?tests?\b"
            r"|\b(?:do\s+not|don't)\s+"
            r"(?:create|add|generate|write|include|produce)\s+"
            r"(?:any\s+|new\s+|project\s+)*"
            r"(?:test\s+files?|tests?)\b"
            r"|\b(?:exactly|only)\s+"
            r"(?:one|two|three|four|five|six|seven|eight|nine|ten|\d+)\s+"
            r"(?:new\s+)?(?:[A-Za-z0-9_+-]+\s+){0,3}files?\b"
            r"|\bno\s+(?:other|extra|additional)\s+files?\b"
            r"|\bdo\s+not\s+(?:add|create|generate|write)\s+(?:any\s+)?"
            r"(?:other|extra|additional)\s+files?\b"
            r"|\b(?:use|run|with)\s+disposable\s+(?:tests?|validation)\b"
            r".{0,120}\b(?:rather\s+than|instead\s+of|without)\b"
            r".{0,100}\b(?:adding|creating|writing|generating)?\s*"
            r"(?:permanent\s+|project\s+|production\s+)?test\s+files?\b",
            prompt,
            flags=re.IGNORECASE,
        )
    ):
        production_records = [
            item for item in records if not bool(item.get("is_test"))
        ]
        primary_stem = Path(production_records[0]["path"]).stem
        test_path = root / f"test_{primary_stem}.py"
        records.append({
            "path": str(test_path.relative_to(root)).replace("\\", "/"),
            "absolute_path": str(test_path),
            "purpose": (
                "Focused behavioral proof for the explicitly requested generated "
                "package."
            ),
            "requirements": [
                str(item.get("text") or "") for item in requirement_ledger
                if str(item.get("text") or "")
            ],
            "requirement_ids": [
                str(item.get("id") or "") for item in requirement_ledger
                if str(item.get("id") or "")
            ],
            "public_symbols": [],
            "contracts": [
                "Exercise every approved validation case through public interfaces; "
                "do not duplicate production implementations in tests."
            ],
            "algorithm_steps": [
                "Build deterministic fixtures for every requested success and failure.",
                "Assert state preservation after every rejected operation.",
                "Mock only unavailable host boundaries.",
            ],
            "validation_steps": [
                "Run the focused test module in the disposable workspace."
            ],
            "integration_contracts": [
                f"Original requirement: {item.get('text')}"
                for item in requirement_ledger
                if str(item.get("text") or "")
            ],
            "depends_on": [
                str(item.get("path") or "") for item in production_records
            ],
            "is_test": True,
        })

    unique_symbol_owner: dict[str, str] = {}
    duplicate_symbols: set[str] = set()
    for record in records:
        for raw_symbol in record["public_symbols"]:
            symbol = str(
                raw_symbol.get("qualified_name")
                or raw_symbol.get("name")
                or raw_symbol.get("owner")
                or ""
            ) if isinstance(raw_symbol, Mapping) else str(raw_symbol)
            if not symbol:
                continue
            if symbol in unique_symbol_owner:
                duplicate_symbols.add(symbol)
            else:
                unique_symbol_owner[symbol] = record["path"]
    for symbol in duplicate_symbols:
        unique_symbol_owner.pop(symbol, None)
    record_order = {
        str(record.get("path") or ""): index
        for index, record in enumerate(records)
    }
    architectural_terms = {
        "adapter",
        "client",
        "controller",
        "dialog",
        "manager",
        "model",
        "module",
        "panel",
        "repository",
        "service",
        "tool",
        "view",
        "widget",
        "window",
    }

    def declaration_terms(value: object) -> set[str]:
        if isinstance(value, Mapping):
            value = (
                value.get("qualified_name")
                or value.get("name")
                or value.get("owner")
                or ""
            )
        return {
            term.casefold()
            for term in re.findall(
                r"[A-Z]+(?=[A-Z][a-z]|\d|\b)|[A-Z]?[a-z]+|\d+",
                str(value),
            )
            if len(term) >= 3 and term.casefold() not in architectural_terms
        }

    for record in records:
        owned_text = "\n".join(record["requirements"])
        current_path = str(record.get("path") or "")
        current_index = record_order.get(current_path, len(records))
        current_declaration_terms = (
            set().union(*[
                declaration_terms(symbol)
                for symbol in record.get("public_symbols") or []
            ])
            if record.get("public_symbols")
            else set()
        )
        dependencies: list[str] = []
        for symbol, owner_path in unique_symbol_owner.items():
            if owner_path == record["path"]:
                continue
            owner_index = record_order.get(owner_path)
            if owner_index is not None and owner_index >= current_index:
                continue
            semantic_terms = declaration_terms(symbol)
            explicit_reference = bool(
                re.search(rf"\b{re.escape(symbol)}\b", owned_text)
            )
            semantic_reference = (
                len(semantic_terms & current_declaration_terms) >= 2
            )
            if explicit_reference or semantic_reference:
                dependencies.append(owner_path)
        record["depends_on"] = list(dict.fromkeys(dependencies))
    return records


def _fallback_requested_file_manifest(
    prompt: str,
    *,
    project_root: str,
    requirement_ledger: list[dict[str, str]],
    active_path: str = "",
) -> list[dict[str, Any]]:
    """Build a safe minimal work manifest from explicitly requested Python files."""

    import builtins

    manifest_prompt = str(prompt or "")
    if active_path:
        candidate = Path(active_path).expanduser().resolve()
        root = Path(project_root).expanduser().resolve()
        if (
            candidate.suffix.casefold() == ".py"
            and candidate.is_file()
            and (candidate == root or root in candidate.parents)
        ):
            manifest_prompt += f"\n- Production file: {candidate}"
    explicit_manifest = _explicit_path_requested_file_manifest(
        manifest_prompt,
        project_root=project_root,
        requirement_ledger=requirement_ledger,
    )
    if explicit_manifest:
        from tech_connector.services.explicit_edit_scope_service import narrow_explicit_edit_manifest
        records = narrow_explicit_edit_manifest(prompt, explicit_manifest)
        from tech_connector.services.file_scope_requirement_service import references_active_editor_file

        permanent_tests_requested = bool(re.search(
            r"\b(?:add|create|generate|write|include|produce)\b[^.!?\n]{0,80}"
            r"\b(?:companion\s+tests?|focused\s+tests?|test\s+files?|"
            r"unit\s+tests?|pytest|unittest)\b|"
            r"\b(?:companion\s+tests?|focused\s+tests?|test\s+files?|"
            r"unit\s+tests?)\b[^.!?\n]{0,80}\b(?:file|module|suite)\b",
            prompt,
            flags=re.IGNORECASE,
        ))
        if (
            active_path
            and references_active_editor_file(prompt)
            and not permanent_tests_requested
        ):
            # "Current editor file" is an explicit write boundary. Keep any
            # unrequested test proof disposable instead of proposing another
            # live project file beside the selected source.
            production_records = [
                record for record in records if not bool(record.get("is_test"))
            ]
            if production_records:
                return production_records
        return records

    filenames = list(dict.fromkeys(
        Path(match.group(0)).name
        for match in re.finditer(r"\b[A-Za-z_][A-Za-z0-9_]*\.py\b", prompt)
    ))
    explicit_owner_paths: dict[str, Path] = {}
    for owner_match in re.finditer(
        r"(?im)^\s*-\s*(?:production file|focused companion test file):\s*"
        r"(.+?\.py)\s*$",
        prompt,
    ):
        owner_path = Path(owner_match.group(1).strip()).resolve()
        explicit_owner_paths[owner_path.name] = owner_path
    generated_public_symbols: list[str] = []
    requirement_text = "\n".join(
        str(item.get("text") or "")
        for item in requirement_ledger
        if str(item.get("text") or "")
    )
    explicit_class_names = list(dict.fromkeys([
        *re.findall(
            r"\bclass\s+([A-Z][A-Za-z0-9_]*)",
            requirement_text,
        ),
        *re.findall(
            r"\b(?:add|build|create|define|implement|introduce|provide|write)"
            r"(?:\s+(?:a|an|the|new|complete|runnable|python|pyside6)){0,6}"
            r"\s+([A-Z][A-Za-z0-9_]*)\s+class\b",
            requirement_text,
            flags=re.IGNORECASE,
        ),
        *re.findall(
            r"\b([A-Z][A-Za-z0-9_]*(?:Dialog|Widget|Window|Panel|Dock))"
            r"\s+(?:QWidget|QDialog|widget|dialog|window)\b",
            requirement_text,
        ),
        *re.findall(
            r"\b(?:generic\s+)?([A-Z][A-Za-z0-9_]*)\s*"
            r"\[[A-Za-z_][A-Za-z0-9_]*(?:\s*,\s*[A-Za-z_][A-Za-z0-9_]*)*\]",
            requirement_text,
            flags=re.IGNORECASE,
        ),
    ]))
    explicit_functions = [
        *re.findall(
            r"\b(?:function|def)\s+(?:named\s+)?([a-z_][A-Za-z0-9_]*)\s*\(",
            requirement_text,
            flags=re.IGNORECASE,
        ),
        *re.findall(
            r"\b(?:add|create|define|defining|implement|introduce|provide|write)"
            r"\s+(?:(?:an?|the)\s+)?"
            r"(?:(?:function|callable)\s+(?:named\s+)?)?"
            r"([a-z_][A-Za-z0-9_]*)\s*\(",
            requirement_text,
            flags=re.IGNORECASE,
        ),
        *re.findall(
            r"\b([a-z_][A-Za-z0-9_]*)\s*\(\s*\)\s+function\b",
            requirement_text,
            flags=re.IGNORECASE,
        ),
        *re.findall(
            r"__main__[^\n.;]*?\b(?:runs?|calls?|invokes?)\s+"
            r"([a-z_][A-Za-z0-9_]*)\s*\(",
            requirement_text,
            flags=re.IGNORECASE,
        ),
    ]
    generated_public_symbols = list(dict.fromkeys(
        symbol
        for symbol in [*explicit_class_names, *explicit_functions]
        if not (
            symbol[:1].isupper()
            and hasattr(builtins, symbol)
        )
    ))
    explicit_single_file_scope = bool(
        re.search(
            r"\b(?:exactly|only)\s+(?:one|1)\s+"
            r"(?:new\s+)?(?:[A-Za-z0-9_+-]+\s+){0,3}files?\b"
            r"|\bno\s+(?:other|extra|additional)\s+files?\b"
            r"|\bdo\s+not\s+(?:add|create|generate|write)\s+(?:any\s+)?"
            r"(?:other|extra|additional)\s+files?\b",
            prompt,
            flags=re.IGNORECASE,
        )
    )
    if len(filenames) < 2 and not explicit_single_file_scope:
        stop_words = {
            "add",
            "build",
            "create",
            "from",
            "make",
            "implement",
            "the",
            "this",
            "that",
            "with",
            "write",
            "anywhere",
            "pyside",
            "pyside6",
            "python",
        }
        name_words = [
            word
            for word in re.findall(r"[a-z][a-z0-9]+", prompt.lower())
            if word not in stop_words
            and word not in {"a", "an", "me", "us", "to", "for", "on", "of", "qt", "ui"}
        ]
        name_words = list(dict.fromkeys(name_words))[:4] or ["generated", "tool"]
        if re.search(r"\b(?:pick|select|choose)\b", prompt, flags=re.IGNORECASE):
            name_words = [
                word for word in name_words if word not in {"pick", "select", "choose"}
            ]
            name_words.append("picker")
        stem = "_".join(name_words)
        filenames = [f"{stem}.py", f"test_{stem}.py"]
        generated_name_classes = re.findall(
            r"\b([A-Z][A-Za-z0-9_]*)\s+class\b|\bclass\s+([A-Z][A-Za-z0-9_]*)",
            prompt,
        )
        generated_public_symbols = list(dict.fromkeys([
            *generated_public_symbols,
            *[
            value
            for pair in generated_name_classes
            for value in pair
            if value
            ],
        ]))
        if not generated_public_symbols and re.search(
            r"\b(?:qt|pyside6?|pyqt[56]?)\b.*\b(?:ui|dialog|window|widget|picker)\b"
            r"|\b(?:ui|dialog|window|widget|picker)\b.*\b(?:qt|pyside6?|pyqt[56]?)\b",
            prompt,
            flags=re.IGNORECASE,
        ):
            generated_public_symbols = [
                "".join(word.title() for word in name_words) + "Dialog"
            ]
    if not generated_public_symbols:
        import keyword

        production_filename = next(
            (
                filename
                for filename in filenames
                if not filename.startswith("test_")
            ),
            "",
        )
        provisional_function = re.sub(
            r"[^a-z0-9_]+",
            "_",
            Path(production_filename).stem.casefold(),
        ).strip("_")
        if not provisional_function or not re.match(
            r"^[a-z_][a-z0-9_]*$",
            provisional_function,
        ):
            provisional_function = "run_generated_tool"
        if keyword.iskeyword(provisional_function):
            provisional_function = f"run_{provisional_function.casefold()}"
        generated_public_symbols = [provisional_function]
    module_match = re.search(
        r"\bunder\s+([A-Za-z_][A-Za-z0-9_.]*)",
        prompt,
        flags=re.IGNORECASE,
    )
    module_parts = (
        module_match.group(1).split(".")
        if module_match
        else ["tech_connector", "services", "generated"]
    )
    root = Path(project_root).resolve()
    requirements = [
        str(item.get("text") or "")
        for item in requirement_ledger
        if str(item.get("scope") or "artifact") == "artifact"
        and str(item.get("text") or "")
    ]
    production_filenames = [
        filename for filename in filenames if not filename.startswith("test_")
    ]

    def _owned_file_clause(filename: str) -> str:
        """Return only clauses that immediately describe the named file."""

        owned: list[str] = []
        file_pattern = re.compile(
            r"\b[A-Za-z_][A-Za-z0-9_]*\.py\b",
            flags=re.IGNORECASE,
        )
        for match in re.finditer(
            rf"\b{re.escape(filename)}\b",
            prompt,
            flags=re.IGNORECASE,
        ):
            tail_start = match.end()
            next_file = file_pattern.search(prompt, tail_start)
            tail_end = next_file.start() if next_file else len(prompt)
            tail = prompt[tail_start:tail_end]
            boundary = re.search(
                r"[;\n]|(?<=[.!?])\s+(?=[A-Z])",
                tail,
            )
            if boundary:
                tail = tail[:boundary.start()]
            tail = tail.lstrip(" \t,:-")
            if re.match(
                r"(?:define|defines|defining|containing|contains?|with|"
                r"provides?|implements?)\b",
                tail,
                flags=re.IGNORECASE,
            ):
                owned.append(tail)
        return " ".join(owned)

    production_paths = []
    for filename in filenames:
        if filename.startswith("test_"):
            continue
        production_path = explicit_owner_paths.get(
            filename,
            root.joinpath(*module_parts, filename),
        )
        try:
            production_paths.append(
                str(production_path.relative_to(root)).replace("\\", "/")
            )
        except ValueError:
            production_paths.append(str(production_path).replace("\\", "/"))
    records: list[dict[str, Any]] = []
    for filename in sorted(filenames, key=lambda value: value.startswith("test_")):
        is_test = filename.startswith("test_")
        path = explicit_owner_paths.get(filename)
        if path is None:
            path = (
                root / "examples" / "tech_connector" / "tests" / filename
                if is_test
                else root.joinpath(*module_parts, filename)
            )
        clause = _owned_file_clause(filename)
        constructor_symbols = set(
            re.findall(r"\b([A-Z][A-Za-z0-9_]*)\s*\(", clause)
        )
        type_symbols = [
            symbol
            for symbol in re.findall(r"\b[A-Z][A-Za-z0-9_]*\b", clause)
            if not symbol.isupper()
            and not hasattr(builtins, symbol)
            and (
                symbol in constructor_symbols
                or sum(character.isupper() for character in symbol) >= 2
                 or re.search(
                     rf"\b{re.escape(symbol)}\s+(?:class|dataclass)\b"
                     rf"|\b(?:define|defines|defining|provides?|implements?)\s+"
                     rf"(?:an?\s+)?(?:immutable\s+)?{re.escape(symbol)}\b",
                     clause,
                     flags=re.IGNORECASE,
                )
            )
        ]
        function_symbols = re.findall(
            r"\b(?:function|def)\s+([a-z_][A-Za-z0-9_]*)\s*\(",
            clause,
            flags=re.IGNORECASE,
        )
        public_symbols = list(dict.fromkeys([
            *(
                generated_public_symbols
                if len(production_filenames) == 1
                else []
            ),
            *type_symbols,
            *function_symbols,
        ]))
        records.append({
            "path": str(path.relative_to(root)).replace("\\", "/"),
            "absolute_path": str(path),
            "purpose": (
                "Behavioral proof for the explicitly requested generated package."
                if is_test
                else f"Implement the explicitly requested {filename} behavior."
            ),
            "requirements": requirements or [prompt],
            "requirement_ids": [
                str(item.get("id") or "")
                for item in requirement_ledger
                if str(item.get("id") or "")
            ],
            "public_symbols": [] if is_test else public_symbols,
            "contracts": [
                "Preserve every explicit signature, state transition, rejection, "
                "callback, round trip, and immutability requirement in the objective."
            ],
            "algorithm_steps": [
                "Implement every behavior owned by this file completely.",
                "Use dependency-owned public APIs rather than duplicate definitions.",
            ],
            "validation_steps": [
                "Execute disposable behavioral tests for every owned requirement."
            ],
            "integration_contracts": [
                f"Original requirement: {value}" for value in (requirements or [prompt])
            ],
            "depends_on": production_paths if is_test else [],
            "is_test": is_test,
        })
    return records


def _read_declaration_source(production_file: Mapping[str, Any]) -> ast.Module:
    """Read existing declarations when the requested file contains parseable Python."""
    source_path = Path(str(production_file.get("absolute_path") or production_file.get("path") or ""))
    try:
        return ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return ast.Module(body=[], type_ignores=[])


def _enrich_manifest_with_explicit_declarations(
    manifest: list[dict[str, Any]],
    requirement_ledger: list[dict[str, Any]],
) -> None:
    """Restore explicitly requested top-level owners before chunk planning."""
    from tech_connector.services.file_scope_requirement_service import requested_new_source_declarations

    production_files = [
        item for item in manifest if not bool(item.get("is_test"))
    ]
    if len(production_files) > 1:
        ledger_by_id = {
            str(
                item.get("id")
                or item.get("requirement_id")
                or ""
            ): item
            for item in requirement_ledger
        }
        for production_file in production_files:
            if production_file.get("public_symbols"):
                continue
            owned_ids = {
                str(value)
                for value in production_file.get("requirement_ids") or []
                if str(value)
            }
            owned_ledger = [
                ledger_by_id[requirement_id]
                for requirement_id in owned_ids
                if requirement_id in ledger_by_id
            ]
            _enrich_manifest_with_explicit_declarations(
                [production_file],
                owned_ledger,
            )
        return
    if len(production_files) != 1:
        return

    declaration_rows: dict[tuple[str, str], dict[str, Any]] = {}

    def record_declaration(kind: str, name: str, requirement_id: str) -> dict[str, Any]:
        row = declaration_rows.setdefault(
            (kind, name),
            {"name": name, "qualified_name": name, "kind": kind, "requirement_ids": []},
        )
        if requirement_id and requirement_id not in row["requirement_ids"]:
            row["requirement_ids"].append(requirement_id)
        return row

    requirement_texts: list[str] = []
    for requirement in requirement_ledger:
        requirement_id = str(
            requirement.get("id")
            or requirement.get("requirement_id")
            or ""
        ).strip()
        text = str(
            requirement.get("text")
            or requirement.get("requirement")
            or requirement.get("description")
            or ""
        )
        requirement_texts.append(text)
        for kind, name in requested_new_source_declarations(text):
            # A method needs a real class owner. Do not seed it as a top-level function.
            if kind == "method":
                continue
            row = record_declaration(kind, name, requirement_id)
            if kind == "function":
                from tech_connector.services.project_edit.planning.requirements import _infer_unnamed_requested_function_signature

                signature = _infer_unnamed_requested_function_signature(name, text)
                if signature != f"def {name}()":
                    row["inferred_callable_signatures"] = [signature]
        referenced_api_types = set(re.findall(
            r"\b(?:existing|official|public|valid|verified)\s+"
            r"(?:[A-Z][A-Za-z0-9_.]*\s+){0,3}"
            r"([A-Z][A-Za-z0-9_]*)\s+class\b",
            text,
            flags=re.IGNORECASE,
        ))
        class_names = list(dict.fromkeys([
            *re.findall(
                r"\bclass\s+([A-Z][A-Za-z0-9_]*)\b",
                text,
            ),
            *re.findall(
                r"\b([A-Z][A-Za-z0-9_]*(?:Dialog|Widget|Window|Panel|Dock))"
                r"\s+(?:QWidget|QDialog|widget|dialog|window)\b",
                text,
            ),
            *re.findall(
                r"\b(?i:add|create|define|defining|implement|include|introduce|provide|write)"
                r"\s+(?:(?i:an?|the)\s+)?"
                r"(?:(?i:modal|modeless|public|top-level)\s+)*"
                r"([A-Z][A-Za-z0-9_]*)\b"
                r"(?=\s+(?i:class|inheriting|extending)\b|[\s,.;:]|$)",
                text,
            ),
            *[
                value
                for pair in re.findall(
                    r"\b([A-Z][A-Za-z0-9_]*)"
                    r"(?:\s*\[[^\]\n]+\])?\s+class\b",
                    text,
                )
                for value in [pair]
                if value not in referenced_api_types
            ],
        ]))
        for name in class_names:
            if name:
                record_declaration("class", name, requirement_id)

        for name in re.findall(
            r"\b(?:function|def)\s+(?:named\s+)?"
            r"([a-z_][A-Za-z0-9_]*)\s*\(",
            text,
            flags=re.IGNORECASE,
        ):
            record_declaration("function", name, requirement_id)
        for name in re.findall(
            r"\b(?:add|create|define|defining|expose|implement|introduce|provide|write)"
            r"\s+(?:(?:an?|the)\s+)?"
            r"(?:(?:function|callable)\s+(?:named\s+)?)?"
            r"([a-z_][A-Za-z0-9_]*)\s*\(",
            text,
            flags=re.IGNORECASE,
        ):
            record_declaration("function", name, requirement_id)
        for name in re.findall(
            r"\b(?:add|create|define|implement|introduce|provide|write)\b"
            r"[^.!?\n]{0,160}\.py\b[^.!?\n]{0,80}"
            r"\b(?:with|containing|exposing)\s+"
            r"([a-z_][A-Za-z0-9_]*)\s*\(",
            text,
            flags=re.IGNORECASE,
        ):
            record_declaration("function", name, requirement_id)
        for name in re.findall(
            r"\b(?:add|create|define|implement|include|introduce|provide|write)"
            r"\s+(?:(?:an?|the)\s+)?"
            r"(?:(?:working|public|top-level|module-level)\s+)*"
            r"([a-z_][A-Za-z0-9_]*)\s*\(",
            text,
            flags=re.IGNORECASE,
        ):
            record_declaration("function", name, requirement_id)
        for name in re.findall(
            r"(?<![A-Za-z0-9_])"
            r"([a-z_][A-Za-z0-9_]*)\s*\([^)]*\)\s*"
            r"(?:->\s*[A-Za-z_][A-Za-z0-9_.]*"
            r"(?:\[[^\]]+\])?\s*)?"
            r"(?:method|function|callable)\b",
            text,
            flags=re.IGNORECASE,
        ):
            record_declaration("function", name, requirement_id)

    combined_requirements = "\n".join(requirement_texts)
    invalid_owner_words = {
        "A",
        "An",
        "Any",
        "Each",
        "Every",
        "It",
        "Its",
        "That",
        "The",
        "These",
        "They",
        "This",
        "Those",
    }
    declaration_rows = {
        key: row
        for key, row in declaration_rows.items()
        if key[1].rsplit(".", 1)[-1] not in invalid_owner_words
    }
    explicit_class_names = {
        name
        for kind, name in declaration_rows
        if kind == "class"
    }
    explicit_top_level_functions = bool(
        re.search(
            r"\b(?:top-level|module-level|free)\s+(?:Python\s+)?functions?\b"
            r"|\bfunctions?\s+named\b",
            combined_requirements,
            flags=re.IGNORECASE,
        )
    )
    if len(explicit_class_names) == 1 and not explicit_top_level_functions:
        declaration_rows = {
            key: row
            for key, row in declaration_rows.items()
            if key[0] != "function"
        }

    public_quality_requirement_ids = list(dict.fromkeys(
        str(item.get("id") or item.get("requirement_id") or "")
        for item in requirement_ledger
        if str(item.get("id") or item.get("requirement_id") or "")
        and re.search(
            r"\b(?:type\s+(?:hints?|annotations?)|docstrings?)\b",
            str(item.get("text") or ""),
            flags=re.IGNORECASE,
        )
    ))
    if not declaration_rows:
        source_tree = _read_declaration_source(production_files[0])
        public_declarations = [
            node
            for node in source_tree.body
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and not node.name.startswith("_")
        ]
        if len(public_declarations) == 1:
            node = public_declarations[0]
            kind = "class" if isinstance(node, ast.ClassDef) else "function"
            declaration_rows[(kind, node.name)] = {
                "name": node.name,
                "qualified_name": node.name,
                "kind": kind,
                "requirement_ids": list(dict.fromkeys(
                    str(item.get("id") or item.get("requirement_id") or "")
                    for item in requirement_ledger
                    if str(item.get("id") or item.get("requirement_id") or "")
                )),
            }
        elif not public_quality_requirement_ids:
            return
    if public_quality_requirement_ids:
        source_tree = _read_declaration_source(production_files[0])
        for node in source_tree.body:
            if not isinstance(
                node,
                (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
            ) or node.name.startswith("_"):
                continue
            kind = "class" if isinstance(node, ast.ClassDef) else "function"
            row = declaration_rows.setdefault(
                (kind, node.name),
                {
                    "name": node.name,
                    "qualified_name": node.name,
                    "kind": kind,
                    "requirement_ids": [],
                },
            )
            row["requirement_ids"] = list(dict.fromkeys([
                *row.get("requirement_ids", []),
                *public_quality_requirement_ids,
            ]))
    public_symbols = []
    for raw_symbol in production_files[0].get("public_symbols") or []:
        if isinstance(raw_symbol, dict):
            symbol_name = str(
                raw_symbol.get("qualified_name")
                or raw_symbol.get("name")
                or raw_symbol.get("owner")
                or ""
            ).strip()
            symbol_kind = str(raw_symbol.get("kind") or "symbol").strip()
        else:
            symbol_name = str(raw_symbol).split("(", 1)[0].strip()
            symbol_kind = (
                "class"
                if symbol_name.rsplit(".", 1)[-1][:1].isupper()
                else "function"
            )
        if symbol_name.rsplit(".", 1)[-1] in invalid_owner_words:
            continue
        if (
            len(explicit_class_names) == 1
            and not explicit_top_level_functions
            and symbol_kind == "function"
        ):
            continue
        public_symbols.append(raw_symbol)
    existing = {
        (
            str(item.get("kind") or "symbol"),
            str(
                item.get("qualified_name")
                or item.get("name")
                or item.get("owner")
                or ""
            ),
        )
        if isinstance(item, dict)
        else (
            "class"
            if str(item).rsplit(".", 1)[-1][:1].isupper()
            else "function",
            str(item).split("(", 1)[0].strip(),
        )
        for item in public_symbols
    }
    public_symbols.extend(
        row
        for key, row in declaration_rows.items()
        if key not in existing
    )
    production_files[0]["public_symbols"] = public_symbols
