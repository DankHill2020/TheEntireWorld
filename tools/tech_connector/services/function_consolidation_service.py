"""Evidence-first analysis for consolidating duplicate Python callables."""

from __future__ import annotations

import ast
import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


_IGNORED_DIRS = {
    ".git", ".idea", ".pytest_cache", ".venv", "__pycache__", "build",
    "dist", "node_modules", "regression_20261110", "venv",
}


@dataclass(frozen=True)
class CallableRecord:
    """Static evidence collected for one Python function or method."""

    path: Path
    qualname: str
    name: str
    line: int
    arity: int
    fingerprint: str
    features: frozenset[str]
    has_docstring: bool
    annotation_count: int


def looks_like_function_consolidation_request(text: str) -> bool:
    """Return whether a prompt asks to find and consolidate callable overlap."""

    lower = str(text or "").casefold()
    callable_terms = re.search(r"\b(functions?|methods?|helpers?|callables?|implementations?)\b", lower)
    overlap_terms = re.search(
        r"\b(duplicate|duplicated|identical|equivalent|overlapping|redundant|similar|same)\b",
        lower,
    )
    action_terms = re.search(
        r"\b(find|search|locate|audit|review|clear(?:ing)?\s+out|remove|replace|"
        r"consolidate|deduplicate|merge|reuse|migrate|update)\b",
        lower,
    )
    usage_terms = re.search(r"\b(usages?|uses?|callers?|references?|imports?)\b", lower)
    return bool(callable_terms and overlap_terms and (action_terms or usage_terms))


def build_function_consolidation_context(
    project_roots: Iterable[str | Path],
    *,
    max_files: int = 800,
    max_callables: int = 12000,
) -> str:
    """Build bounded structural evidence for a safe callable consolidation."""

    roots = _existing_roots(project_roots)
    files = list(_iter_python_files(roots, max_files=max_files))
    records: list[CallableRecord] = []
    sources: dict[Path, str] = {}
    trees: dict[Path, ast.Module] = {}
    parse_errors: list[str] = []
    for path in files:
        try:
            source = path.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(source, filename=str(path))
        except (OSError, SyntaxError) as exc:
            parse_errors.append(f"{path}: {exc}")
            continue
        sources[path] = source
        trees[path] = tree
        records.extend(_callable_records(path, tree, max_count=max_callables - len(records)))
        if len(records) >= max_callables:
            break

    symbol_sites = _symbol_sites(trees, {record.name for record in records})
    name_counts: dict[str, int] = {}
    for record in records:
        name_counts[record.name] = name_counts.get(record.name, 0) + 1
    exact_groups = _exact_groups(records)
    similar_pairs = _similar_pairs(records, exact_groups)
    dynamic_risks = _dynamic_reference_risks(sources, {record.name for record in records})

    lines = [
        "Function consolidation evidence:",
        f"Scanned Python files: {len(trees)}",
        f"Indexed callables: {len(records)}",
        "",
        "Required safe sequence:",
        "1. Pick the canonical owner from structural evidence, public API intent, documentation, and caller coverage.",
        "2. Replace imports, direct calls, qualified calls, tests, registrations, and configuration references before removing a duplicate.",
        "3. Preserve signatures or add an explicit compatibility wrapper when callers depend on different names or defaults.",
        "4. Treat similar bodies as review candidates, not proof of behavioral equivalence; compare validation, side effects, exceptions, and return contracts.",
        "5. Re-scan for every retired symbol and run focused tests before deletion. Do not delete when dynamic or external references remain unverified.",
    ]

    if exact_groups:
        lines.extend(["", "Structurally identical callable groups:"])
        for group in exact_groups[:16]:
            ranked = sorted(group, key=lambda item: _canonical_rank(item, symbol_sites, name_counts))
            canonical = ranked[0]
            lines.append(f"- Suggested canonical owner: `{canonical.qualname}` at `{canonical.path}:{canonical.line}`")
            for record in ranked:
                sites = symbol_sites.get(record.name, {})
                unambiguous = name_counts.get(record.name) == 1
                call_sites = list(sites.get("calls") or ()) if unambiguous else []
                import_sites = list(sites.get("imports") or ()) if unambiguous else []
                reference_sites = list(sites.get("references") or ()) if unambiguous else []
                lines.append(
                    f"  - `{record.qualname}` at `{record.path}:{record.line}`; "
                    f"unambiguous calls/imports/references: {len(call_sites)}/{len(import_sites)}/{len(reference_sites)}; "
                    f"documented: {record.has_docstring}; "
                    f"annotations: {record.annotation_count}"
                )
                for site in call_sites[:2]:
                    lines.append(f"    caller: `{site}`")
                for site in import_sites[:2]:
                    lines.append(f"    import: `{site}`")
                for site in reference_sites[:2]:
                    lines.append(f"    reference: `{site}`")
    else:
        lines.extend(["", "Structurally identical callable groups: none found in the bounded scan."])

    if similar_pairs:
        lines.extend(["", "Similar callable review candidates:"])
        for similarity, left, right in similar_pairs[:16]:
            lines.append(
                f"- {similarity:.0%}: `{left.qualname}` at `{left.path}:{left.line}` and "
                f"`{right.qualname}` at `{right.path}:{right.line}`"
            )
    else:
        lines.extend(["", "Similar callable review candidates: none above the structural threshold."])

    if dynamic_risks:
        lines.extend(["", "Dynamic-reference risks requiring manual proof:"])
        lines.extend(f"- `{risk}`" for risk in dynamic_risks[:40])
    if parse_errors:
        lines.extend(["", f"Parse errors skipped: {len(parse_errors)}"])
        lines.extend(f"- `{error}`" for error in parse_errors[:10])
    return "\n".join(lines)


def _existing_roots(project_roots: Iterable[str | Path]) -> list[Path]:
    roots: list[Path] = []
    seen: set[Path] = set()
    for value in project_roots:
        try:
            path = Path(value).expanduser().resolve()
        except Exception:
            continue
        if path.is_file():
            path = path.parent
        if path.is_dir() and path not in seen:
            seen.add(path)
            roots.append(path)
    return roots


def _iter_python_files(roots: Iterable[Path], *, max_files: int) -> Iterable[Path]:
    emitted = 0
    for root in roots:
        for directory, child_dirs, filenames in os.walk(root):
            child_dirs[:] = sorted(
                name for name in child_dirs
                if name.casefold() not in _IGNORED_DIRS
                and not name.startswith(".")
                and not name.casefold().startswith(("pytest_", "test_tmp_"))
            )
            for filename in sorted(filenames, key=str.casefold):
                if not filename.endswith(".py"):
                    continue
                yield Path(directory) / filename
                emitted += 1
                if emitted >= max_files:
                    return


def _callable_records(path: Path, tree: ast.Module, *, max_count: int) -> list[CallableRecord]:
    records: list[CallableRecord] = []

    def visit(body: list[ast.stmt], prefix: tuple[str, ...] = ()) -> None:
        for node in body:
            if len(records) >= max_count:
                return
            if isinstance(node, ast.ClassDef):
                visit(node.body, (*prefix, node.name))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qualname = ".".join((*prefix, node.name))
                fingerprint, features = _function_shape(node)
                records.append(CallableRecord(
                    path=path,
                    qualname=qualname,
                    name=node.name,
                    line=int(node.lineno),
                    arity=_arity(node),
                    fingerprint=fingerprint,
                    features=frozenset(features),
                    has_docstring=bool(ast.get_docstring(node)),
                    annotation_count=_annotation_count(node),
                ))
                visit(node.body, (*prefix, node.name))

    visit(tree.body)
    return records


def _function_shape(node: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[str, set[str]]:
    body = list(node.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        body = body[1:]
    module = ast.Module(body=body, type_ignores=[])
    dumped = ast.dump(module, annotate_fields=True, include_attributes=False)
    local_names: dict[str, str] = {}
    arguments = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
    if node.args.vararg:
        arguments.append(node.args.vararg)
    if node.args.kwarg:
        arguments.append(node.args.kwarg)
    for index, argument in enumerate(arguments):
        local_names[argument.arg] = f"arg{index}"
    for child in ast.walk(module):
        if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store) and child.id not in local_names:
            local_names[child.id] = f"local{len(local_names)}"
    for original, normalized in sorted(local_names.items(), key=lambda item: -len(item[0])):
        dumped = dumped.replace(f"id={original!r}", f"id={normalized!r}")
        dumped = dumped.replace(f"arg={original!r}", f"arg={normalized!r}")
    signature_shape = (
        _arity(node), bool(node.args.vararg), bool(node.args.kwarg),
        len(node.args.kwonlyargs), isinstance(node, ast.AsyncFunctionDef),
    )
    fingerprint = hashlib.sha256((repr(signature_shape) + dumped).encode("utf-8")).hexdigest()
    features = {type(child).__name__ for child in ast.walk(module)}
    for child in ast.walk(module):
        if isinstance(child, ast.Call):
            call = _call_name(child.func)
            if call:
                features.add(f"call:{call}")
        elif isinstance(child, ast.Attribute):
            features.add(f"attr:{child.attr}")
    return fingerprint, features


def _arity(node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    positional = node.args.posonlyargs + node.args.args
    count = len(positional) + len(node.args.kwonlyargs)
    if positional and positional[0].arg in {"self", "cls"}:
        count -= 1
    return count


def _annotation_count(node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
    count = sum(arg.annotation is not None for arg in args)
    return count + int(node.returns is not None)


def _exact_groups(records: list[CallableRecord]) -> list[list[CallableRecord]]:
    grouped: dict[str, list[CallableRecord]] = {}
    for record in records:
        grouped.setdefault(record.fingerprint, []).append(record)
    groups = []
    for items in grouped.values():
        if len(items) <= 1:
            continue
        # Repeated protocol methods on unrelated classes are not safe
        # consolidation candidates merely because their small bodies match.
        if len({item.name for item in items}) == 1 and all("." in item.qualname for item in items):
            continue
        groups.append(items)
    return sorted(
        groups,
        key=lambda items: (
            -sum("." not in item.qualname for item in items),
            -len({item.name for item in items}),
            len(items),
            str(items[0].path),
            items[0].line,
        ),
    )


def _similar_pairs(
    records: list[CallableRecord], exact_groups: list[list[CallableRecord]], *, threshold: float = 0.72,
) -> list[tuple[float, CallableRecord, CallableRecord]]:
    exact_pairs = {
        frozenset((id(left), id(right)))
        for group in exact_groups for index, left in enumerate(group) for right in group[index + 1:]
    }
    buckets: dict[tuple[int, tuple[str, ...]], list[CallableRecord]] = {}
    for record in records:
        generic_shape = tuple(sorted(
            feature for feature in record.features
            if not feature.startswith(("call:", "attr:"))
        ))
        buckets.setdefault((record.arity, generic_shape), []).append(record)
    pairs: list[tuple[float, CallableRecord, CallableRecord]] = []
    for bucket in buckets.values():
        # Near-match evidence is advisory. Bound quadratic comparison work for
        # very large projects while exact fingerprint grouping remains complete.
        bucket = bucket[:150]
        for index, left in enumerate(bucket):
            for right in bucket[index + 1:]:
                if frozenset((id(left), id(right))) in exact_pairs:
                    continue
                union = left.features | right.features
                if not union or min(len(left.features), len(right.features)) < 3:
                    continue
                similarity = len(left.features & right.features) / len(union)
                if similarity >= threshold:
                    pairs.append((similarity, left, right))
    pairs.sort(key=lambda item: (-item[0], str(item[1].path), item[1].line, str(item[2].path), item[2].line))
    return pairs


def _symbol_sites(trees: dict[Path, ast.Module], names: set[str]) -> dict[str, dict[str, list[str]]]:
    sites = {
        name: {"calls": [], "imports": [], "references": []}
        for name in names
    }
    for path, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = _call_name(node.func).rsplit(".", 1)[-1]
                if name in sites:
                    sites[name]["calls"].append(f"{path}:{getattr(node, 'lineno', 0)}")
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name in sites:
                        sites[alias.name]["imports"].append(f"{path}:{getattr(node, 'lineno', 0)}")
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in sites:
                sites[node.id]["references"].append(f"{path}:{getattr(node, 'lineno', 0)}")
    for record in sites.values():
        for kind, values in record.items():
            record[kind] = sorted(set(values))
    return sites


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _call_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return ""


def _canonical_rank(
    record: CallableRecord,
    symbol_sites: dict[str, dict[str, list[str]]],
    name_counts: dict[str, int],
) -> tuple[int, int, int, int, str, int]:
    sites = symbol_sites.get(record.name, {}) if name_counts.get(record.name) == 1 else {}
    unambiguous_uses = sum(len(sites.get(kind) or ()) for kind in ("calls", "imports", "references"))
    return (
        -unambiguous_uses,
        -int(not record.name.startswith("_")),
        -int(record.has_docstring),
        -record.annotation_count,
        str(record.path),
        record.line,
    )


def _dynamic_reference_risks(sources: dict[Path, str], names: set[str]) -> list[str]:
    risks: list[str] = []
    if not names:
        return risks
    quoted_name = re.compile(r"['\"]([A-Za-z_]\w*)[\"']")
    for path, source in sources.items():
        if not re.search(r"\b(getattr|globals|locals|import_module|entry_points|register)\b", source):
            continue
        for line_number, line in enumerate(source.splitlines(), 1):
            quoted = {match.group(1) for match in quoted_name.finditer(line)}
            if names.intersection(quoted) and re.search(r"\b(getattr|globals|locals|import_module|entry_points|register)\b", line):
                risks.append(f"{path}:{line_number}: {line.strip()[:180]}")
    return risks
