"""Controller-owned evidence for project edits. No model text, imports, or test execution."""
from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

from .native_proof_command_service import MeasuredRun


@dataclass
class EditEvidence:
    errors: list[str] = field(default_factory=list)
    artifacts: list[str] = field(default_factory=list)
    declarations: list[dict] = field(default_factory=list)
    tests: dict[str, int] = field(default_factory=dict)
    requirement_tests: dict[str, list[str]] = field(default_factory=dict)


def _behavior_scope(plan):
    from .execution_journal import fingerprint
    return fingerprint({name: (plan or {}).get(name) for name in (
        "behavior_contracts", "requirements", "requirement_ledger", "requirement_coverage", "chunks")})


class _HarnessRun(MeasuredRun):
    """Retain only bindings from a validated disposable harness, never a JSON claim."""

    def __init__(self, run, bindings, plan):
        super().__init__(run, run.cases)
        self.bindings = tuple(bindings)
        self.scope = _behavior_scope(plan)


def _requirement_tests(plan, bindings):
    """Every approved behavior and owner for a requirement needs a measured test."""
    if not bindings:
        return {}
    from .project_edit.proof.requirements import _approved_behavior_contract_rows

    required = {}
    owners = set()
    for contract in _approved_behavior_contract_rows(plan):
        key = contract["requirement_id"]
        behavior = contract["behavior_id"]
        count = len(contract["production_owners"])
        targets = {behavior} if count == 1 else {
            f"{behavior}__owner_{i}" for i in range(1, count + 1)}
        if owners.intersection(targets):
            return {}  # Ambiguous behavior identity cannot credit multiple requirements.
        owners.update(targets)
        required.setdefault(key, set()).update(targets)
    return {key: sorted({case for target in targets for case in bindings[target]})
            for key, targets in required.items() if targets.issubset(bindings)}


def python_declarations(tree):
    """Return exact lexical names. A matching leaf in another scope is insufficient."""
    declarations = {}

    def scan(body, prefix="", in_class=False):
        def shadow(name):
            if name in declarations:
                for key in [k for k in declarations if k == name or k.startswith(name + ".")]:
                    del declarations[key]

        for node in body:
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                name = prefix + node.name
                shadow(name)
                declarations[name] = ("class" if isinstance(node, ast.ClassDef)
                                      else "method" if in_class else "function")
                scan(node.body, name + ".", isinstance(node, ast.ClassDef))
            elif isinstance(node, ast.Assign) or (isinstance(node, ast.AnnAssign) and node.value):
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(target, ast.Name):
                        shadow(prefix + target.id)
                        declarations[prefix + target.id] = "value"
            elif isinstance(node, ast.Delete):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        shadow(prefix + target.id)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    shadow(prefix + (alias.asname or alias.name.split(".", 1)[0]))

    scan(tree.body)
    return declarations


def _source(item, path, applied):
    after = item.get("after")
    if not isinstance(after, str) or item.get("new_content", after) != after:
        raise ValueError("Missing or inconsistent final source")
    action = item.get("action", "modify")
    if action not in ("create", "modify", "inspect"):
        raise ValueError("Unknown artifact action")
    if action == "create" and not applied:
        if path.exists() or path.is_symlink():
            raise ValueError("Create target already exists")
    else:
        if not path.is_file() or path.is_symlink():
            raise ValueError("Missing or linked source")
        expected = after if applied or action == "inspect" else item.get("before")
        if not isinstance(expected, str) or path.read_text(encoding="utf-8") != expected.replace(
                "\r\n", "\n").replace("\r", "\n"):
            raise ValueError("Source differs from the checked revision")
    if action == "modify" and item.get("before") == after:
        raise ValueError("No change to the source")
    if path.suffix.lower() == ".py":
        tree = ast.parse(after, filename=str(path))
        compile(tree, str(path), "exec", dont_inherit=True)
        return python_declarations(tree)
    return {}


def _declaration_claims(plan, chunks):
    yield from plan.get("expected_declarations") or []
    if plan.get("owner"):
        yield {"path": plan.get("target"), "owner": plan["owner"]}
    for chunk in chunks:
        yield chunk
        path = chunk.get("path") or chunk.get("file")
        contract = chunk.get("declaration_contract") or {}
        for declaration in [contract, *(contract.get("helper_declarations") or [])]:
            name = declaration.get("owner") or chunk.get("owner")
            kind = declaration.get("kind") or chunk.get("kind")
            if declaration is not contract:
                name, kind = declaration.get("owner"), "class"
                yield {"path": path, "owner": name, "kind": kind}
            if kind == "class":
                for method in declaration.get("required_methods") or []:
                    yield {"path": path, "owner": f"{name}.{method}", "kind": "method"}


def manifest_scope_errors(plan, paths, resolve):
    """Require the entire changed file set to match an explicit manifest."""
    if "files" not in plan:
        return []
    planned = set()
    errors = []
    for entry in plan["files"]:
        path = resolve(entry.get("absolute_path") or entry.get("path"))
        if entry.get("path") and path != resolve(entry["path"]):
            errors.append(f"Conflicting planned file paths: {path} and {entry['path']}")
        if path in planned:
            errors.append(f"Duplicate planned file: {path}")
        planned.add(path)
    checked = set(paths)
    errors.extend(f"Planned file missing from checked changes: {p}" for p in sorted(planned - checked))
    errors.extend(f"Unplanned file in checked changes: {p}" for p in sorted(checked - planned))
    return errors


def _check_claims(plan, declarations, resolve, evidence):
    # A proposed manifest is a list of claims, never a list of proven artifacts.
    owners = {}
    evidence.errors.extend(manifest_scope_errors(plan, declarations, resolve))
    chunks = list(plan.get("chunks") or [])
    seen = set()
    for chunk in _declaration_claims(plan, chunks):
        path = resolve(chunk.get("path") or chunk.get("file"))
        name = str(chunk.get("owner") or "").strip()
        kind = str(chunk.get("kind") or "")
        if path not in declarations:
            evidence.errors.append(f"Missing checked source for {path}:{name}")
            continue
        if path.suffix.lower() != ".py" or (name == "<module>" and kind not in
                ("class", "function", "method", "callable")):
            continue
        found = declarations[path].get(name)
        if (not found or (kind == "class" and found != "class")
                or (kind == "method" and found != "method")
                or (kind in ("function", "callable") and found not in ("method", "function"))):
            evidence.errors.append(f"Unverified Python declaration {path}:{name}")
            continue
        if (path, name) not in seen:
            seen.add((path, name))
            evidence.declarations.append({"path": str(path), "name": name, "kind": found})
    for chunk in chunks:
        key = chunk.get("chunk_id")
        if key:
            if key in owners:
                evidence.errors.append(f"Duplicate claim ID {key}")
            owners[key] = chunk
    for row in plan.get("requirement_coverage") or []:
        for key in row.get("owners") or []:
            if key not in owners:
                evidence.errors.append(f"Unknown owner {key} for {row.get('requirement_id')}")


def verify_edit(changes, validation, *, project_root="", plan=None, applied=False, existing=None):
    """Fail closed on missing artifacts, stale revisions, failed checks or unbound test runs."""
    evidence = EditEvidence()
    try:
        root = Path(project_root).resolve() if project_root else None
        # A patch can use absolute paths while declaration claims use relative
        # paths. Remember both spellings, only for this verification.
        resolved_paths: dict[str, Path] = {}

        def resolve(value):
            if not isinstance(value, (str, Path)) or not str(value).strip():
                raise ValueError("Missing file path")
            spelling = str(value)
            if spelling in resolved_paths:
                return resolved_paths[spelling]
            path = Path(value)
            if root is None and not path.is_absolute():
                raise ValueError("Relative path without a trusted project root")
            path = root / path if root else path
            key = str(path)
            if key in resolved_paths:
                resolved_paths[spelling] = resolved_paths[key]
                return resolved_paths[key]
            if path.is_symlink():
                raise ValueError(f"Linked edit target: {path}")
            path = path.resolve()
            if root and not path.is_relative_to(root):
                raise ValueError(f"Outside the project root: {path}")
            resolved_paths[spelling] = resolved_paths[key] = path
            return path

        declarations = {}
        for item in changes or ([existing] if existing else []):
            path = resolve(item.get("path"))
            if path in declarations:
                raise ValueError(f"Duplicate file in final patch: {path}")
            if item.get("action") == "inspect" and item is not existing:
                raise ValueError("An inspection cannot be reported as an edit")
            try:
                declarations[path] = _source(item, path, applied)
            except (ValueError, OSError, SyntaxError) as exc:
                raise ValueError(f"{path}: {exc}") from exc
            if item is not existing:
                evidence.artifacts.append(str(path))
        if not declarations:
            raise ValueError("No source snapshot to verify")
        _check_claims(plan or {}, declarations, resolve, evidence)
        runs = {}
        bindings = {}
        required = False
        for row in validation or []:
            check = row.get("check", "")
            required |= row.get("requires_test_run") is True
            if row.get("ok") is not True:
                evidence.errors.append(f"Unsuccessful validation check {check or 'unknown'}")
            command = str(row.get("command") or "").split()
            if ("test_run" in row or check in ("disposable_unittest", "applied_unittest")
                    or command[1:3] == ["-m", "unittest"]):
                receipt = row.get("test_run")
                if check == "applied_unittest" and not applied:
                    evidence.errors.append("An unsaved preview cannot claim tests on applied files")
                elif not isinstance(receipt, MeasuredRun) or not receipt.verifies(changes):
                    evidence.errors.append("Missing or stale test results for the current patch")
                else:
                    scope = "applied" if check == "applied_unittest" else "disposable"
                    runs.setdefault(scope, set()).update(receipt.cases)
                    if (isinstance(receipt, _HarnessRun) and scope == "disposable"
                            and receipt.scope == _behavior_scope(plan)):
                        for behavior, case in receipt.bindings:
                            if case in receipt.cases:
                                bindings.setdefault(behavior, set()).add(case)
        evidence.requirement_tests = _requirement_tests(plan or {}, bindings)
        evidence.tests = {scope: len(ids) for scope, ids in runs.items()}
        if required and not evidence.tests:
            evidence.errors.append("Required tests have no verified run for this change")
    except (ValueError, TypeError, AttributeError, KeyError, OSError, RuntimeError, OverflowError) as exc:
        evidence.errors.append(str(exc) or "Invalid completion evidence")
    return evidence


def checked_harness_runs(changes, harness, harness_path, required_names=()):
    """Carry test results out of a disposable harness only for the identical production code."""
    path = Path(harness_path).resolve()
    extra = [item for item in harness.changes if Path(item["path"]).resolve() == path]
    if harness.ok is not True or harness.errors or len(extra) != 1:
        raise ValueError("Missing verified disposable test file")
    rows = []
    tested = set()
    for row in harness.validation:
        if row.get("check") != "disposable_unittest":
            continue
        run = row.get("test_run")
        if (row.get("ok") is not True or not isinstance(run, MeasuredRun)
                or not run.verifies(harness.changes) or not run.verifies([*changes, *extra])):
            raise ValueError("Disposable test result and final candidate differ")
        names = [case.rsplit(".", 1)[-1] for case in run.cases
                 if case.split(".", 1)[0] == path.stem]
        if names:
            tested.update(names)
            rows.append({**row, "test_run": MeasuredRun(run, run.cases).bind(changes)})
    missing = sorted(set(required_names) - tested)
    if not rows or missing:
        detail = ", ".join(missing) or path.name
        raise ValueError(f"Disposable test execution missing for {detail}")
    return rows


def _checked_requirement_runs(changes, harness, harness_path, required_names, plan, behavior_rows):
    """Bind an approved test method, behavior ID and measured test on the exact same patch."""
    from .project_edit.proof.requirements import _ephemeral_behavior_bindings
    rows = checked_harness_runs(changes, harness, harness_path, required_names)
    path = Path(harness_path).resolve()
    test, = (item for item in harness.changes if Path(item["path"]).resolve() == path)
    bindings, errors = _ephemeral_behavior_bindings(test["after"])
    if errors:
        return rows  # Ordinary test counts remain useful without a requirement claim.
    approved = {(item["test_name"], item["behavior_id"]) for item in behavior_rows}
    for row in rows:
        run = row["test_run"]
        matched = []
        for case in run.cases:
            if case.split(".", 1)[0] != path.stem:
                continue
            name = case.rsplit(".", 1)[-1]
            matched.extend((behavior, case) for behavior in bindings.get(name, ())
                           if (name, behavior) in approved)
        row["test_run"] = _HarnessRun(run, matched, plan).bind(changes)
    return rows


def verify_result(result, *, project_root="", plan=None, applied=False):
    """The caller decides whether the job was a preview or an actual write."""
    if result is None or getattr(result, "ok", None) is not True or getattr(result, "errors", None):
        return EditEvidence(errors=["No successful project edit result to verify"])
    status = getattr(result, "status", "")
    if status not in ({"applied"} if applied else {"preview_ready", "no_changes_needed"}):
        return EditEvidence(errors=["Edit status does not match the requested verification scope"])
    changes = getattr(result, "changes", None)
    existing = getattr(result, "existing_source", None)
    if status == "no_changes_needed":
        if changes or not isinstance(existing, dict) or existing.get("action") != "inspect":
            return EditEvidence(errors=["Missing inspection of the unchanged source"])
    elif not changes or existing:
        return EditEvidence(errors=["Missing final changes"])
    return verify_edit(changes, getattr(result, "validation", []), project_root=project_root,
                       plan=plan, applied=applied, existing=existing)
