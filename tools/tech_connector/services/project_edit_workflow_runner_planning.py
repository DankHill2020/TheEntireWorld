"""Project-edit workflow phase: _run_planning_phase."""

from __future__ import annotations
import ast
import os
import re
import sys
from typing import Any

from tech_connector.services import project_edit_workflow_runner_dependencies as _deps
from tech_connector.services.project_edit_requirement_semantics import (
    is_project_edit_quality_requirement as _is_project_edit_quality_requirement,
)
from tech_connector.services.project_edit_workflow_runner_control import _WorkflowReturn


def _declaration_surface_timeout(selected_model: str) -> int:
    """Allow an account-backed coding model a bounded cold-start margin."""

    explicit_cloud = str(selected_model or "").lower().startswith(
        ("anthropic:", "claude:", "openai:", "google:", "gemini:", "x:", "grok:")
    )
    return 90 if explicit_cloud else 60


def _is_unrequested_data_owner(source: str, owner: str, requirements: str) -> bool:
    """Recognize an existing passive dataclass untouched by explicit requirements."""
    if re.search(r'\b' + re.escape(owner) + r'\b', requirements):
        return False
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or node.name != owner:
            continue
        decorators = [item.func if isinstance(item, ast.Call) else item for item in node.decorator_list]
        if not any(isinstance(item, ast.Name) and item.id == 'dataclass' or
                   isinstance(item, ast.Attribute) and item.attr == 'dataclass' for item in decorators):
            return False
        return all(isinstance(item, (ast.AnnAssign, ast.Pass)) or
                   isinstance(item, ast.Expr) and isinstance(item.value, ast.Constant) and
                   isinstance(item.value.value, str) for item in node.body)
    return False


def _is_self_contained_offline_snapshot_request(prompt: str) -> bool:
    """Do not resolve host APIs for explicitly host-free snapshot helpers."""

    return bool(
        re.search(
            r"\b(?:offline|pure[- ]python|host[- ]free)\b"
            r"[^.!?\n]{0,100}\b(?:helper|module|function|snapshot|plan)s?\b",
            prompt,
            flags=re.IGNORECASE,
        )
        and re.search(r"\b[\w./\\-]+\.py\b", prompt)
        and not re.search(
            r"\b(?:bpy|pyfbsdk|maya\.cmds|unreal|substance_painter)\."
            r"|\b(?:use|using|call|invoke)\s+[A-Z][A-Za-z0-9_]*\."
            r"[A-Za-z_]\w*"
            r"|\b(?:use|using|call|invoke)\s+(?:\w+\s+){0,4}"
            r"(?:host\s+)?(?:API|SDK|plugin)\b",
            prompt,
            flags=re.IGNORECASE,
        )
    )


def _is_self_contained_traceback_fix(prompt: str) -> bool:
    """A local traceback fix needs its named file, not unrelated host catalog APIs."""
    return bool(
        re.search(r"^\s*(?:debug|fix|repair)\b", prompt, flags=re.IGNORECASE)
        and re.search(r"\b[\w./\\-]+\.py\b", prompt)
        and re.search(r"\b(?:Traceback|TypeError|ValueError|IndexError|KeyError|AttributeError|crash(?:es|ed)?)\b", prompt)
        and not re.search(
            r"\b(?:use|using|call|invoke|integrate|wire)\b[^.!?\n]{0,100}"
            r"\b(?:existing|installed|host|Maya|Blender|Unreal|MotionBuilder|API|SDK|plugin|adapter|bridge)\b"
            r"|\b(?:bpy|pyfbsdk|maya\.cmds|unreal|substance_painter)\.",
            prompt,
            flags=re.IGNORECASE,
        )
    )


def _is_local_registry_cleanup_request(prompt: str) -> bool:
    """A named registry cleanup does not require unrelated DCC API search."""

    return bool(
        re.search(r"^\s*(?:clean\s+up|tidy|refactor)\b", prompt, re.IGNORECASE)
        and re.search(r"\b[\w./\\-]*registry\.py\b", prompt, re.IGNORECASE)
        and not re.search(
            r"\b(?:use|call|invoke|integrate|wire)\b[^.!?\n]{0,100}"
            r"\b(?:existing|installed|host|Maya|Blender|Unreal|MotionBuilder|API|SDK|plugin|adapter|bridge)\b"
            r"|\b(?:bpy|pyfbsdk|maya\.cmds|unreal|substance_painter)\.",
            prompt,
            re.IGNORECASE,
        )
    )


def _is_local_code_cleanup_request(prompt: str) -> bool:
    """Avoid external API acquisition for a named file's local cleanup."""

    return bool(
        re.search(r"^\s*(?:clean\s+up|tidy|refactor)\s+[\w./\\-]+\.py\b", prompt, re.IGNORECASE)
        and re.search(
            r"\b(?:unused\s+imports?|dead\s+imports?|duplicate|shadowing|stale\s+code)\b",
            prompt,
            re.IGNORECASE,
        )
        and not re.search(
            r"\b(?:use|call|invoke|integrate|wire)\b[^.!?\n]{0,100}"
            r"\b(?:existing|installed|host|Maya|Blender|Unreal|MotionBuilder|API|SDK|plugin|adapter|bridge)\b"
            r"|\b(?:bpy|pyfbsdk|maya\.cmds|unreal|substance_painter)\.",
            prompt,
            re.IGNORECASE,
        )
    )


def _is_local_documentation_request(prompt: str) -> bool:
    """Documentation-only source edits need declarations, not host API acquisition."""

    return bool(
        re.search(
            r"\b(?:add|fix|update|complete|improve)\b[^.!?\n]{0,100}"
            r"\b(?:docstrings?|parameter docs?|param entries|comments?|type hints?)\b|"
            r"\bmissing\b[^.!?\n]{0,80}\b(?:docstrings?|params?|parameter docs?)\b",
            prompt or "",
            re.IGNORECASE,
        )
        and not re.search(
            r"\b(?:use|call|invoke|integrate|wire|wrap)\b[^.!?\n]{0,120}"
            r"\b(?:API|SDK|adapter|bridge|function|method|callable|service|tool)\b",
            prompt or "",
            re.IGNORECASE,
        )
    )


def _is_self_contained_standard_library_request(prompt: str) -> bool:
    """Recognize explicit local edits whose qualified calls are all stdlib APIs."""

    qualified_roots = {
        match.group(1)
        for match in re.finditer(
            r"\b([A-Za-z_]\w*)(?:\.[A-Za-z_]\w*){1,}\s*\(",
            prompt or "",
        )
    }
    if not qualified_roots:
        return False
    standard_library = set(getattr(sys, "stdlib_module_names", ())) or {
        "argparse", "ast", "asyncio", "collections", "concurrent",
        "contextlib", "copy", "csv", "dataclasses", "datetime", "enum",
        "functools", "hashlib", "heapq", "importlib", "inspect", "io",
        "itertools", "json", "logging", "math", "os", "pathlib", "queue",
        "random", "re", "shutil", "sqlite3", "statistics", "subprocess",
        "tempfile", "threading", "time", "traceback", "typing", "unittest",
        "uuid", "xml", "zipfile",
    }
    if not qualified_roots.issubset(standard_library):
        return False
    return bool(
        re.search(r"\b[\w./\\-]+\.py\b", prompt or "", re.IGNORECASE)
        and not re.search(
            r"\b(?:PySide|PyQt|Qt|maya|unreal|blender|motionbuilder|bpy|"
            r"pyfbsdk|third[- ]party|installed\s+(?:API|SDK|plugin))\b",
            prompt or "",
            re.IGNORECASE,
        )
    )


def _is_active_file_local_host_edit(prompt: str, active_path: str) -> bool:
    """Use selected source as sufficient grounding for a local host-context edit."""

    text = str(prompt or "")
    if not str(active_path or "").strip():
        return False
    from tech_connector.services.file_scope_requirement_service import (
        references_active_editor_file,
    )

    if not references_active_editor_file(text):
        return False
    if not re.search(
        r"\b(?:(?:add|create|createa|define|implement|provide|write)|"
        r"(?:(?:i|we)\s+(?:need|want|require|would\s+like)))\b"
        r"[^.!?\n]{0,80}\b(?:function|method|helper|class)\b",
        text,
        flags=re.IGNORECASE,
    ):
        return False
    if not re.search(
        r"\b(?:maya|blender|unreal|motionbuilder|houdini|scene|hierarchy|selection)\b",
        text,
        flags=re.IGNORECASE,
    ):
        return False
    return not bool(re.search(
        r"\b(?:official|installed|third[- ]party)\b[^.!?\n]{0,80}"
        r"\b(?:API|SDK|plugin|adapter|bridge)\b|"
        r"\b(?:API|SDK|plugin|adapter|bridge)\b[^.!?\n]{0,80}"
        r"\b(?:official|installed|third[- ]party)\b|"
        r"\b[A-Za-z_]\w*(?:\.[A-Za-z_]\w*){2,}\s*\(",
        text,
        flags=re.IGNORECASE,
    ))


def _is_file_scope_requirement(text: str) -> bool:
    """Identify exact file-only directives through the shared plan contract policy."""
    from tech_connector.services.file_scope_requirement_service import is_file_scope_requirement
    return is_file_scope_requirement(text)


def _is_module_constant_requirement(text: str) -> bool:
    """Recognize a contract for a named module-level constant or registry."""

    return bool(re.match(
        r"\s*[A-Z][A-Z0-9_]*(?:\[['\"][^'\"]+['\"]\])?\s+"
        r"(?:must|should)\b",
        text,
    ) or re.search(
        r"\b(?i:replace|update|set|change|remove|delete)\s+"
        r"[A-Z][A-Z0-9_]*(?:\[['\"][^'\"]+['\"]\])?\b",
        text,
    ) or re.search(
        r"\b(?:duplicate|stale|missing)\b[^\n]{0,120}"
        r"\b(?:registry\s+entr(?:y|ies)|mapping\s+entr(?:y|ies))\b",
        text,
        re.IGNORECASE,
    ))


def _explicit_preserved_owner_ids(text: str, declarations: list[dict[str, Any]]) -> list[str]:
    """Resolve an exact name-preservation list only when every owner is unique."""
    match=re.fullmatch(r"\s*(?:keep|preserve|retain)\s+(?:(?:both|the)\s+)?(?:(?:public|function|callable)\s+)?names?\s+([A-Za-z_]\w*(?:\s*(?:,|and|&|\+)\s*[A-Za-z_]\w*)*)\s*",text,re.I)
    if not match:return []
    names=re.split(r'\s*(?:,|\band\b|&|\+)\s*',match.group(1))
    result=[]
    for name in names:
        rows=[row for row in declarations if row.get('owner')==name and row.get('declaration_id')]
        if len(rows)!=1:return []
        result.append(str(rows[0]['declaration_id']))
    return list(dict.fromkeys(result))


def _is_public_surface_requirement(text: str) -> bool:
    """A declaration-preservation clause does not demand a new body."""

    return bool(re.match(r"\s*(?:keep|preserve|retain)\b", text, re.IGNORECASE)
                and re.search(r"\bpublic\b", text, re.IGNORECASE))


def _assign_module_constant_owner(assignment: dict[str, Any]) -> None:
    """Put module registry changes on the module chunk, never a callable."""

    declaration_ids = [str(value) for value in assignment.get("declaration_ids") or []]
    prefixes = {match.group(1) for value in declaration_ids
                if (match := re.match(r"^(D\d+)_", value))}
    if len(prefixes) == 1 and len(declaration_ids) == len(
        [value for value in declaration_ids if re.match(r"^D\d+_", value)]
    ):
        assignment["declaration_ids"] = [next(iter(prefixes)) + "_MODULE"]
        assignment["reason"] = "Named module registry constant belongs to module scope"


def _is_local_dcc_owner_clause(text: str, owner_names: set[str]) -> bool:
    """Treat a DCC location plus approved local signature as owner context."""

    match = re.fullmatch(
        r"\s*in\s+(?:Blender|Maya|Unreal|MotionBuilder|Substance\s+Painter)'s\s+"
        r"([A-Za-z_][A-Za-z0-9_]*)\s*\([^)]*\)\s*[.,;:]?\s*",
        text,
        flags=re.IGNORECASE,
    )
    return bool(match and match.group(1).casefold() in owner_names)


def _recover_unique_callable_owner_assignments(assignments, declarations, requirement_texts=None):
    """Resolve unique executable owners in both module-only and mixed plans."""
    by_id={str(row.get('declaration_id') or ''):row for row in declarations if isinstance(row,dict)}
    recovered=[]
    for assignment in assignments:
        if str(assignment.get('semantic_role') or '') not in {'behavior','integration','interaction'}:continue
        requirement_id=str(assignment.get('requirement_id') or '')
        text=(requirement_texts or {}).get(requirement_id,'')
        if re.search(r'\b(?:__main__|entry\s*point|module[- ]level|imports?|constants?|exports?|registration|initiali[sz]ation|configure\s+the\s+module)\b',text,re.I):continue
        resolved=[];changed=False
        for value in assignment.get('declaration_ids') or []:
            row=by_id.get(str(value))
            if row is None or str(row.get('owner') or '')!='<module>':resolved.append(value);continue
            candidates=[item for item in declarations if str(item.get('path') or '')==str(row.get('path') or '') and str(item.get('owner') or '') not in {'','<module>'}]
            if len({str(item.get('owner') or '') for item in candidates})==1:
                resolved.extend(str(item.get('declaration_id') or '') for item in candidates);changed=True
            else:resolved.append(value)
        if changed:
            assignment['declaration_ids']=list(dict.fromkeys(resolved))
            assignment['reason']='Recovered uniquely identified callable owners for module behavior assignments'
            recovered.append(requirement_id)
    return recovered


def _registry_lookup_owner(
    requirement_text: str,
    declarations: list[dict[str, Any]],
) -> str:
    """Resolve registry lookup behavior to its sole static registry reader."""

    if not re.search(r"\b(?:lookup|unknown\s+action|registered\s+callable)\b", requirement_text, re.IGNORECASE):
        return ""
    candidates: list[str] = []
    for row in declarations:
        owner = str(row.get("owner") or "")
        path = str(row.get("path") or "")
        if not owner or owner == "<module>" or not path.endswith(".py"):
            continue
        try:
            tree = ast.parse(_deps.Path(path).read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeError):
            continue
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name != owner:
                continue
            if any(
                isinstance(child, ast.Name) and child.id == "ACTIONS"
                for child in ast.walk(node)
            ):
                candidates.append(str(row.get("declaration_id") or ""))
    return candidates[0] if len(set(candidates)) == 1 else ""


def _try_cloud_chunk_plan_batch(
    *,
    cloud_active: bool,
    unresolved: list[dict[str, Any]],
    plan: Any,
    manifest: list[dict[str, Any]],
    grounding_packet: Any,
    selected_model: str,
    settings: dict[str, Any],
    timeout: int,
) -> tuple[list[dict[str, Any]], dict[str, Any], list[str]] | None:
    """Validate a bounded cloud ownership batch before accepting any row."""

    if not cloud_active or not 2 <= len(unresolved) <= 8:
        return None
    stage = _deps.build_project_edit_chunk_plan_stage(
        plan, manifest, unresolved, grounding_packet=grounding_packet
    )
    response, timing = _deps._query_stage(
        stage,
        selected_model=selected_model,
        settings=settings,
        timeout=timeout,
    )
    assignments, errors = _deps.parse_project_edit_chunk_plan(
        response, stage=stage
    )
    timing.update({
        "attempt": 1,
        "owner": "cloud_requirement_batch",
        "requirement_count": len(unresolved),
        "failure_fingerprint": _deps._checkpoint_hash(errors),
    })
    return assignments if not errors else [], timing, errors


def _cloud_requirement_groups(
    unresolved: list[dict[str, Any]],
) -> list[list[dict[str, Any]]]:
    """Keep cloud requests bounded while covering larger DCC edit plans."""

    return [unresolved[index:index + 8] for index in range(0, len(unresolved), 8)]


def _resolve_cloud_requirement_groups(
    *,
    cloud_active: bool,
    unresolved: list[dict[str, Any]],
    plan: Any,
    manifest: list[dict[str, Any]],
    grounding_packet: Any,
    selected_model: str,
    settings: dict[str, Any],
    timeout: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    """Accept complete cloud groups and leave failed groups for exact retries."""

    assignments: list[dict[str, Any]] = []
    timings: list[dict[str, Any]] = []
    failed_groups = 0
    for group in _cloud_requirement_groups(unresolved) if cloud_active else []:
        result = _try_cloud_chunk_plan_batch(
            cloud_active=True,
            unresolved=group,
            plan=plan,
            manifest=manifest,
            grounding_packet=grounding_packet,
            selected_model=selected_model,
            settings=settings,
            timeout=timeout,
        )
        if result is None:
            continue
        group_assignments, timing, errors = result
        timings.append(timing)
        if errors:
            failed_groups += 1
        else:
            assignments.extend(group_assignments)
    return assignments, timings, failed_groups


class _ProjectEditPlanningPhase:
    """Provide the planning workflow phase."""

    def _run_planning_phase(self) -> None:
        """Run the planning phase.

        :return: None.
        """
        "Run the shared one-or-many-file stages used by every project editor."
        self._prepare_project_edit_request()
        self._generate_and_review_integration_contract()
        self._resolve_manifest_and_file_scope()
        self._build_manifest_and_collect_symbols()
        self._resolve_declaration_owners()
        self._build_work_units_from_manifest()
        self._resolve_outstanding_requirement_assignments()
        self._normalize_plan_scope_and_rank_evidence()

    def _prepare_project_edit_request(self) -> None:
        self.settings = dict(self.settings or {})
        if self.status_callback:
            target_label = (
                _deps.Path(self.active_path).name
                if str(self.active_path or "").strip()
                else "the requested project files"
            )
            self.status_callback(
                f"Planning changes for {target_label}; resolving the configured model route."
            )
        self.resolved_route = _deps.resolve_llm_provider_route(
            self.selected_model, self.settings
        )
        if not self.resolved_route.cloud_active:
            self.selected_model = self.resolved_route.model
            # Keep the installed quality coder resident for a project edit.
            # Alternating fast and deep models across stages adds load stalls
            # and leaves complex local-only repairs to the 4B chat lane.
            from tech_connector.services.ollama_service import installed_local_quality_model

            self.selected_model = installed_local_quality_model(
                self.selected_model, self.settings
            )
        self.root = str(_deps.Path(self.project_root).resolve())
        self.user_prompt = str(self.original_prompt or self.prompt)
        self.workflow_prompt = self.prompt
        if self.dry_run and "preview only" not in self.prompt.lower():
            self.workflow_prompt = (
                self.prompt.rstrip()
                + "\n\nPreview only; do not apply changes. Return complete working code for every requested file."
            )
        if self.dry_run and "disposable workspace" not in self.workflow_prompt.lower():
            self.workflow_prompt += "\nGenerate and validate only inside a disposable workspace; never write to live project files."
        self.explicit_python_files = {
            _deps.Path(match.group(0)).name
            for match in _deps.re.finditer(
                "\\b[A-Za-z_][A-Za-z0-9_]*\\.py\\b", self.workflow_prompt
            )
        }
        self.explicit_dotted_modules = _deps._explicit_dotted_module_requests(
            self.workflow_prompt
        )
        self.explicit_requested_files = {
            *self.explicit_python_files,
            *[
                module_name.rsplit(".", 1)[-1] + ".py"
                for module_name in self.explicit_dotted_modules
            ],
        }
        self.deterministic_manifest_available = bool(
            self.explicit_requested_files or self.active_path
        )
        self.plan_started = _deps.time.perf_counter()
        self.plan = (
            _deps.ProjectEditPlan(
                prompt=self.workflow_prompt,
                active_path=self.active_path or "",
                discovery={
                    "status": "explicit_target",
                    "requested_files": sorted(self.explicit_requested_files),
                },
                discovery_context="Exact paths are owned by the deterministic manifest.",
                model_prompt=self.workflow_prompt,
            )
            if self.deterministic_manifest_available
            else _deps.build_project_edit_agent_request(
                self.workflow_prompt, active_path=self.active_path or None, limit=8
            )
        )
        self.timings: list[dict[str, _deps.Any]] = [
            {
                "stage": "project_edit_plan",
                "label": "Resolving project edit plan",
                "model": "deterministic",
                "elapsed_ms": (_deps.time.perf_counter() - self.plan_started) * 1000.0,
            }
        ]
        self.manifest_stage = _deps.build_project_edit_artifact_manifest_stage(
            self.plan
        )
        if self.manifest_stage is None and (not self.deterministic_manifest_available):
            raise _WorkflowReturn(
                _deps.ProjectEditWorkflowResult(
                    ok=False,
                    status="not_multi_file_artifact",
                    errors=[
                        "The shared artifact workflow could not identify an exact artifact owner."
                    ],
                    timings=self.timings,
                )
            )
        self.requirement_ledger = _deps.extract_project_edit_artifact_requirements(
            self.user_prompt
        )
        self.early_cached_approval = None
        if self.approved_plan_id:
            from tech_connector.services.implementation_plan_quality_service import (
                load_approved_plan_candidate as _load_approved_plan_candidate,
            )

            self._load_approved_plan_candidate = _load_approved_plan_candidate
            self.early_cached_approval = self._load_approved_plan_candidate(
                self.approved_plan_id, prompt=self.user_prompt, project_root=self.root
            )
            if self.early_cached_approval:
                self.requirement_ledger = [
                    dict(item)
                    for item in self.early_cached_approval.get("requirement_ledger", [])
                ]
                if self.status_callback:
                    self.status_callback(
                        "Reusing the unchanged approved implementation plan and its grounded evidence."
                    )
        self.semantic_review_required = (
            _deps._requirement_ledger_needs_semantic_review(self.requirement_ledger)
            and self.early_cached_approval is None
        )
        self.skip_contract_generation = bool(
            self.deterministic_manifest_available
            and self.requirement_ledger
            and (not self.semantic_review_required)
        )
        self.contract_stage = _deps.build_project_edit_integration_contract_stage(
            self.plan
        )
        self.contract_stage = _deps.replace(
            self.contract_stage,
            user_prompt=self.contract_stage.user_prompt
            + "\n\nGeneric completeness rules:\n- Treat slash-separated or paired actions such as save/load, encode/decode, start/stop, and import/export as distinct operations with distinct callable signatures unless the user explicitly requests one combined operation.\n- For every callback requirement, define the owning callable signature, when the callback fires, and the exact ordered argument types and meanings.\n- Preserve every explicitly named method, state transition, rejection case, round trip, and test proof as a separate contract fact.",
        )
        self.requests_qt_ui = bool(
            _deps.re.search(
                "\\b(?:qt|pyside6?|pyqt[56]?)\\b",
                self.prompt,
                flags=_deps.re.IGNORECASE,
            )
            and _deps.re.search(
                "\\b(?:ui|dialog|window|widget|panel|picker)\\b",
                self.prompt,
                flags=_deps.re.IGNORECASE,
            )
        )
        self.indexed_base_owner_context = (
            ""
            if self.skip_contract_generation
            else _deps._indexed_requested_base_owner_context(
                self.workflow_prompt, self.root
            )
        )
        if self.indexed_base_owner_context:
            self.contract_stage = _deps.replace(
                self.contract_stage,
                user_prompt=self.contract_stage.user_prompt
                + self.indexed_base_owner_context,
            )
        if not self.skip_contract_generation:
            self.contract_stage = _deps.replace(
                self.contract_stage,
                user_prompt=self.contract_stage.user_prompt
                + _deps._federated_symbol_evidence_context(
                    self.workflow_prompt, project_root=self.root
                ),
            )
        if self.requests_qt_ui:
            self.available_qt_binding = _deps._available_qt_binding()
            self.contract_stage = _deps.replace(
                self.contract_stage,
                user_prompt=self.contract_stage.user_prompt
                + f"\n\nMANDATORY QT UI CONTRACT:\n- The importable Qt binding resolved for this project is\n  {self.available_qt_binding or 'not currently importable'}; use it rather than inventing\n  or mixing bindings.\n- Own a public QWidget, QDialog, or existing project modeless-dialog subclass.\n- Specify concrete controls, layouts, signals, and fully implemented handlers.\n- Every requested control must participate in observable behavior.\n- When interaction is requested anywhere on the screen, the UI must provide a\n  full-screen or virtual-desktop overlay (or an equivalently verified global\n  interaction mechanism), use a crosshair cursor, receive clicks outside the\n  original tool window, map the global position to the correct QScreen, hide the\n  overlay before capture, and sample the clicked QImage pixel. A mouse handler on\n  a small ordinary window does not satisfy an anywhere-on-screen request.\n- Tests must mock or inject the QScreen/capture boundary. They must not depend on\n  the test machine's real desktop pixels, geometry, or display availability.\n- If the UI file is newly created, include a QApplication-safe __main__ launch\n  path that constructs, shows, and runs the window.\n- Include a focused test that constructs the UI and proves its primary interaction.\n",
            )
        self.contract_response = (
            _deps.json.dumps(
                {
                    "source": "deterministic_requirement_ledger",
                    "requirements": self.requirement_ledger,
                },
                ensure_ascii=True,
            )
            if self.skip_contract_generation
            else ""
        )
        self.contract_errors: list[str] = []
        self.contract_feedback = ""
        if self.skip_contract_generation and self.status_callback:
            self.status_callback(
                "Skipping package-contract inference; explicit targets and the deterministic requirement ledger are complete."
            )

    def _generate_and_review_integration_contract(self) -> None:
        for self.attempt in (
            () if self.skip_contract_generation else _deps.itertools.count(1)
        ):
            if self.status_callback:
                self.status_callback(
                    f"{self.contract_stage.label}, attempt {self.attempt}"
                )
            self.raw_contract, self.timing = _deps._query_stage(
                self.contract_stage,
                selected_model=_deps._focused_repair_model(
                    self.selected_model, self.attempt
                ),
                settings=self.settings,
                timeout=self.timeout,
                suffix=self.contract_feedback,
            )
            self.timing["attempt"] = self.attempt
            self.timings.append(self.timing)
            self.contract_response, self.contract_errors = (
                _deps.complete_project_edit_integration_contract_response(
                    self.raw_contract, self.requirement_ledger
                )
            )
            if not self.contract_errors:
                break
            self.contract_feedback = (
                "\n\nThe prior integration contract was rejected. Return a corrected complete contract that fixes only these failures:\n- "
                + "\n- ".join(self.contract_errors[:8])
            )
        if self.contract_errors:
            raise _WorkflowReturn(
                _deps.ProjectEditWorkflowResult(
                    ok=False,
                    status="integration_contract_failed",
                    errors=self.contract_errors,
                    timings=self.timings,
                )
            )
        self.contract_review_suffix = f"\n\nIndependent semantic contract quality pass.\nCandidate contract:\n```json\n{self.contract_response}\n```\n\nReturn a corrected complete contract using the original schema. Do not merely approve or summarize the candidate.\nProve all of the following in the corrected signatures, data layout, and invariants:\n- Every requested state that can be queried, traversed, resumed, cancelled, migrated, finalized, or reported can be\n  constructed through the public input/mutation API.\n- Every canonical record contains every identity, relationship, offset, digest, callable, or payload field consumed\n  by another operation; no consumer relies on a field absent from that record.\n- When the domain is a graph or ordered pipeline, each relationship stores both endpoints and any executable payload\n  needed downstream, and traversal has an explicit target or completion condition.\n- Reusable methods receive caller-selected values rather than hard-coding sentinel domain values.\n- Tests can arrange every requested success, rejection, failure, recovery, and immutability case using only those\n  public signatures.\nReplace any contradictory candidate fact instead of preserving it.\n"
        self.reviewed_contract = ""
        self.review_errors: list[str] = []
        if not self.semantic_review_required:
            self.reviewed_contract = self.contract_response
            if self.status_callback:
                self.status_callback(
                    "Skipping semantic contract review; the deterministic requirement ledger is complete and unambiguous."
                )
        for self.review_attempt in (
            _deps.itertools.count(1) if self.semantic_review_required else ()
        ):
            if self.status_callback:
                self.status_callback(
                    f"Reviewing shared contract semantics, attempt {self.review_attempt}"
                )
            self.reviewed_raw, self.review_timing = _deps._query_stage(
                self.contract_stage,
                selected_model=_deps._focused_repair_model(
                    self.selected_model, self.review_attempt
                ),
                settings=self.settings,
                timeout=self.timeout,
                suffix=self.contract_review_suffix,
            )
            self.review_timing.update(
                {
                    "attempt": self.review_attempt,
                    "stage": "artifact_integration_contract_review",
                    "label": "Reviewing shared contract semantics",
                }
            )
            self.timings.append(self.review_timing)
            self.reviewed_contract, self.review_errors = (
                _deps.complete_project_edit_integration_contract_response(
                    self.reviewed_raw, self.requirement_ledger
                )
            )
            if not self.review_errors:
                self.contract_response = self.reviewed_contract
                break
            self.contract_review_suffix += (
                "\n\nThe semantic review response was structurally rejected. Correct these failures while retaining the semantic proof:\n- "
                + "\n- ".join(self.review_errors[:8])
            )
        if self.review_errors:
            raise _WorkflowReturn(
                _deps.ProjectEditWorkflowResult(
                    ok=False,
                    status="integration_contract_review_failed",
                    errors=self.review_errors,
                    timings=self.timings,
                )
            )
        self.manifest_stage = (
            self.manifest_stage
            if self.skip_contract_generation
            else _deps.build_project_edit_artifact_manifest_stage(
                self.plan, approved_plan=self.contract_response
            )
        )

    def _resolve_manifest_and_file_scope(self) -> None:
        if self.manifest_stage is None and (not self.deterministic_manifest_available):
            raise _WorkflowReturn(
                _deps.ProjectEditWorkflowResult(
                    ok=False,
                    status="manifest_unavailable",
                    errors=[
                        "The validated integration contract did not produce a manifest stage."
                    ],
                    timings=self.timings,
                )
            )
        if self.requests_qt_ui and self.manifest_stage is not None:
            self.manifest_stage = _deps.replace(
                self.manifest_stage,
                user_prompt=self.manifest_stage.user_prompt
                + "\n\nQT UI OWNERSHIP REQUIREMENTS:\n- Assign one public Qt window/dialog/widget class to a production file.\n- Assign its interaction handlers to that same class.\n- For a newly created UI file, require a runnable __main__ launch path.\n- Assign focused construction-and-interaction checks to disposable validation\n  unless the request explicitly requires a permanent test artifact.\n- Do not replace the requested UI with only utility functions.\n",
            )
        self.requested_filenames = {
            _deps.Path(match.group(0)).name
            for match in _deps.re.finditer(
                "\\b[A-Za-z_][A-Za-z0-9_]*\\.py\\b", self.prompt
            )
        }
        self.requested_filenames.update(
            (
                module_name.rsplit(".", 1)[-1] + ".py"
                for module_name in _deps._explicit_dotted_module_requests(self.prompt)
            )
        )
        self.manifest: list[dict[str, _deps.Any]] = []
        self.manifest_errors: list[str] = []
        self.manifest_feedback = ""
        if self.requested_filenames or self.active_path:
            self.manifest = _deps._fallback_requested_file_manifest(
                self.workflow_prompt,
                project_root=self.root,
                requirement_ledger=self.requirement_ledger,
                active_path=self.active_path or "",
            )
            if self.status_callback:
                self.status_callback("Using deterministic requested-file manifest.")
        else:
            if self.manifest_stage is None:
                raise _WorkflowReturn(
                    _deps.ProjectEditWorkflowResult(
                        ok=False,
                        status="manifest_unavailable",
                        errors=[
                            "No deterministic or generated artifact manifest is available."
                        ],
                        timings=self.timings,
                    )
                )
            for self.attempt in _deps.itertools.count(1):
                if self.status_callback:
                    self.status_callback(
                        f"{self.manifest_stage.label}, attempt {self.attempt}"
                    )
                self.response, self.timing = _deps._query_stage(
                    self.manifest_stage,
                    selected_model=_deps._focused_repair_model(
                        self.selected_model, self.attempt
                    ),
                    settings=self.settings,
                    timeout=self.timeout,
                    suffix=self.manifest_feedback,
                )
                self.timing["attempt"] = self.attempt
                self.timings.append(self.timing)
                self.manifest, self.manifest_errors = (
                    _deps.parse_project_edit_artifact_manifest(
                        _deps._normalize_manifest_contract(
                            self.response, self.workflow_prompt
                        ),
                        project_root=self.root,
                        requirement_ledger=self.requirement_ledger,
                        strict_architecture=True,
                    )
                )
                if not self.manifest_errors and self.requested_filenames:
                    self.planned_filenames = {
                        _deps.Path(str(item.get("path") or "")).name
                        for item in self.manifest
                    }
                    self.missing_files = sorted(
                        self.requested_filenames - self.planned_filenames
                    )
                    if self.missing_files:
                        self.manifest_errors = [
                            "Artifact manifest omitted explicitly requested files: "
                            + ", ".join(self.missing_files)
                        ]
                if not self.manifest_errors:
                    break
                self.manifest_feedback = (
                    "\n\nThe prior manifest was rejected. Return a complete corrected manifest that fixes only these validation failures:\n- "
                    + "\n- ".join(self.manifest_errors[:8])
                )
        if self.manifest_errors:
            self.manifest = _deps._fallback_requested_file_manifest(
                self.workflow_prompt,
                project_root=self.root,
                requirement_ledger=self.requirement_ledger,
                active_path=self.active_path or "",
            )
            if self.status_callback and self.manifest:
                self.status_callback(
                    "Using deterministic requested-file manifest after architecture retries."
                )
            if not self.manifest:
                raise _WorkflowReturn(
                    _deps.ProjectEditWorkflowResult(
                        ok=False,
                        status="manifest_failed",
                        errors=self.manifest_errors,
                        timings=self.timings,
                    )
                )

    def _build_manifest_and_collect_symbols(self) -> None:
        self.single_file_scope = bool(
            _deps.re.search(
                "\\b(?:exactly|only)\\s+(?:one|1)\\s+(?:new\\s+)?(?:[A-Za-z0-9_+-]+\\s+){0,3}files?\\b|\\bno\\s+(?:other|extra|additional)\\s+files?\\b|\\bdo\\s+not\\s+(?:add|create|generate|write)\\s+(?:any\\s+)?(?:other|extra|additional)\\s+files?\\b",
                self.user_prompt,
                flags=_deps.re.IGNORECASE,
            )
        )
        if self.single_file_scope:
            self.production_manifest = [
                item for item in self.manifest if not bool(item.get("is_test"))
            ]
            if len(self.production_manifest) == 1:
                self.manifest = self.production_manifest
        if self.early_cached_approval:
            self.manifest = [
                dict(item) for item in self.early_cached_approval.get("manifest", [])
            ]
        from .local_edit_model_role_service import local_edit_model
        routed_local_model=local_edit_model(self.selected_model,self.settings,self.manifest)
        if routed_local_model!=self.selected_model:
            self.timings.append({'stage':'local_edit_model_role','model':routed_local_model,'previous_model':self.selected_model,'elapsed_ms':0,'model_call_skipped':True})
            self.selected_model=routed_local_model
            self.settings={**self.settings,'model':routed_local_model}
        from tech_connector.services.symbol_evidence_service import (
            build_symbol_evidence_packet,
            extract_symbol_evidence_queries,
        )

        self.build_symbol_evidence_packet = build_symbol_evidence_packet
        self.extract_symbol_evidence_queries = extract_symbol_evidence_queries
        self.preplan_grounding: dict[str, _deps.Any] = {}
        if not self.early_cached_approval:
            self.supplied_exact_grounding = [
                dict(item)
                for item in (getattr(self, "grounding_evidence", None) or [])
                if isinstance(item, _deps.Mapping)
                and bool(item.get("authoritative_signature"))
                and bool(item.get("selected_for_generation"))
                and str(item.get("qualified_name") or "")
                and str(item.get("signature") or "")
                and str(item.get("path") or "")
            ]
            self.requires_external_grounding = bool(
                _deps.re.search(
                    "\\b(?:API|adapter|bridge|transport|plugin|PySide|PyQt|Qt|maya|unreal|blender|motionbuilder|bpy|pyfbsdk|import|export|execute)\\b|\\b(?:existing|internal|official|installed|third[- ]party)\\b[^.!?\\n]{0,100}\\b(?:class|function|method|callable|module)\\b|\\b[A-Za-z_][A-Za-z0-9_]*(?:\\.[A-Za-z_][A-Za-z0-9_]*){2,}\\s*\\(",
                    self.user_prompt,
                    flags=_deps.re.IGNORECASE,
                )
            ) and not (
                _is_self_contained_offline_snapshot_request(self.user_prompt)
                or _is_self_contained_traceback_fix(self.user_prompt)
                or _is_local_registry_cleanup_request(self.user_prompt)
                or _is_local_code_cleanup_request(self.user_prompt)
                or _is_local_documentation_request(self.user_prompt)
                or _is_self_contained_standard_library_request(self.user_prompt)
                or _is_active_file_local_host_edit(
                    self.user_prompt, self.active_path or ""
                )
            )
            if self.requires_external_grounding and self.supplied_exact_grounding:
                self.preplan_grounding = {
                    "schema": "tech_connector.symbol_evidence.v2",
                    "project_root": self.root,
                    "snapshot_id": "target-discovery-current-source",
                    "queries": [],
                    "capability_intents": [],
                    "evidence": self.supplied_exact_grounding,
                    "provider_errors": [],
                    "unresolved_host_api_queries": [],
                    "unresolved_capability_intents": [],
                    "capability_acquisition_requests": [],
                    "local_capability_resolution_complete": True,
                    "online_capability_search_performed": False,
                    "cache_hit": True,
                    "lookup_decisions": [{
                        "decision": "target_discovery_exact_source",
                        "executed": True,
                        "reason": (
                            "an exact selected callable signature was already verified "
                            "from the current ranked project source"
                        ),
                    }],
                    "evidence_total_ms": 0.0,
                }
            elif self.requires_external_grounding:
                self.preplan_grounding = self.build_symbol_evidence_packet(
                    self.user_prompt,
                    project_root=self.root,
                    generated_overlay=[],
                    limit=32,
                    allow_official_research=True,
                    capability_search=True,
                )
            else:
                self.preplan_grounding = {
                    "schema": "tech_connector.symbol_evidence.v2",
                    "project_root": self.root,
                    "snapshot_id": "self-contained-standard-library",
                    "queries": [],
                    "capability_intents": [],
                    "evidence": [],
                    "provider_errors": [],
                    "unresolved_host_api_queries": [],
                    "unresolved_capability_intents": [],
                    "capability_acquisition_requests": [],
                    "local_capability_resolution_complete": True,
                    "online_capability_search_performed": False,
                    "cache_hit": True,
                    "lookup_decisions": [
                        {
                            "decision": "external_grounding",
                            "executed": False,
                            "reason": "request is self-contained and requires no external callable evidence",
                        }
                    ],
                    "evidence_total_ms": 0.0,
                }
            self.discovered_grounding = [
                dict(item)
                for item in (getattr(self, "grounding_evidence", None) or [])
                if isinstance(item, _deps.Mapping)
                and str(item.get("qualified_name") or "")
                and str(item.get("signature") or "")
                and str(item.get("path") or "")
            ]
            if self.discovered_grounding:
                self.existing_grounding = [
                    dict(item)
                    for item in self.preplan_grounding.get("evidence") or []
                    if isinstance(item, _deps.Mapping)
                ]
                self.grounding_by_name = {
                    str(item.get("qualified_name") or "").casefold(): item
                    for item in [
                        *self.existing_grounding,
                        *self.discovered_grounding,
                    ]
                    if str(item.get("qualified_name") or "")
                }
                self.preplan_grounding["evidence"] = list(
                    self.grounding_by_name.values()
                )
                self.preplan_grounding.setdefault("lookup_decisions", []).append({
                    "decision": "target_discovery_evidence_handoff",
                    "executed": True,
                    "reason": (
                        f"reused {len(self.discovered_grounding)} exact callable declarations "
                        "verified from current ranked source files"
                    ),
                })
            if self.status_callback:
                self.status_callback(
                    f"Pre-plan capability grounding: {len(self.preplan_grounding.get('capability_intents') or [])} intents, {len(self.preplan_grounding.get('evidence') or [])} evidence records, {self.preplan_grounding.get('evidence_total_ms', 0)}ms, cache={('hit' if self.preplan_grounding.get('cache_hit') else 'miss')}, online={('yes' if self.preplan_grounding.get('online_capability_search_performed') else 'no')}"
                )
                for self.decision in (
                    self.preplan_grounding.get("lookup_decisions") or []
                ):
                    self.status_callback(
                        f"Evidence decision: {self.decision.get('decision')}={('run' if self.decision.get('executed') else 'skip')} ({self.decision.get('reason')})"
                    )
            self.acquisition_requests = list(
                self.preplan_grounding.get("capability_acquisition_requests") or []
            )
            self.unresolved_capability_intents = list(
                self.preplan_grounding.get("unresolved_capability_intents") or []
            )
            if self.acquisition_requests or self.unresolved_capability_intents:
                self.local_complete = bool(
                    self.preplan_grounding.get(
                        "local_capability_resolution_complete", True
                    )
                )
                if self.status_callback:
                    self.status_callback(
                        "Planning paused: "
                        + (
                            "local capability resolution did not complete."
                            if not self.local_complete
                            else "reviewed capability acquisition is required."
                        )
                    )
                raise _WorkflowReturn(
                    _deps.ProjectEditWorkflowResult(
                        ok=False,
                        status=(
                            "capability_local_resolution_failed"
                            if not self.local_complete
                            else (
                                "capability_acquisition_required"
                                if self.acquisition_requests
                                else "plan_evidence_unresolved"
                            )
                        ),
                        errors=[
                            "Implementation planning is paused because one or more dependency-like capabilities have no authoritative callable signature. No API or target will be invented.",
                            *[
                                str(
                                    item.get("source_clause")
                                    or item.get("query")
                                    or item
                                )
                                for item in self.unresolved_capability_intents
                            ],
                        ],
                        timings=self.timings,
                        implementation_plan={
                            "schema": "tech_connector.capability_grounding_pause.v1",
                            "objective": self.user_prompt,
                            "manifest": self.manifest,
                            "requirement_ledger": self.requirement_ledger,
                            "capability_grounding": self.preplan_grounding,
                            "capability_acquisition_requests": self.acquisition_requests,
                            "resume_condition": "Re-run planning after local resolution succeeds or the approved source is credited, AST-verified, indexed, and resolves the original intent.",
                        },
                        approval_id="",
                    )
                )
        _deps._enrich_manifest_with_explicit_declarations(
            self.manifest, self.requirement_ledger
        )

    def _resolve_declaration_owners(self) -> None:
        from tech_connector.services.manifest_import_ownership_service import verified_local_manifest_symbols
        self.manifest, ownership_notes=verified_local_manifest_symbols(self.manifest,self.user_prompt)
        for ownership_note in ownership_notes:
            if self.status_callback:self.status_callback(ownership_note)
        self.ledger_by_id = {
            str(item.get("id") or item.get("requirement_id") or ""): item
            for item in self.requirement_ledger
            if isinstance(item, _deps.Mapping)
        }
        self.unnamed_behavior_owners: list[dict[str, _deps.Any]] = []
        for self.manifest_item in self.manifest:
            if not isinstance(self.manifest_item, dict) or self.manifest_item.get(
                "is_test"
            ):
                continue
            self.owned_requirements = [
                self.ledger_by_id[requirement_id]
                for requirement_id in {
                    str(value)
                    for value in self.manifest_item.get("requirement_ids") or []
                    if str(value)
                }
                if requirement_id in self.ledger_by_id
            ]
            self.public_symbols = list(self.manifest_item.get("public_symbols") or [])
            if os.environ.get('TECH_CONNECTOR_SINGLE_CLASS_PLAN_EVIDENCE', '1') == '1':
                from tech_connector.services.project_edit.planning.manifest import _reconcile_existing_explicit_symbols
                evidence_item = dict(self.manifest_item)
                evidence_path = _deps.Path(str(evidence_item.get('absolute_path') or evidence_item.get('path') or ''))
                if not evidence_path.is_absolute(): evidence_path = _deps.Path(self.root) / evidence_path
                evidence_item['absolute_path'] = str(evidence_path.absolute().resolve())
                self.public_symbols = _reconcile_existing_explicit_symbols(evidence_item, str(self.original_prompt or self.prompt))
                self.manifest_item['public_symbols'] = self.public_symbols
            for self.symbol_index, self.raw_symbol in enumerate(self.public_symbols):
                self.symbol = self.raw_symbol
                if not isinstance(self.symbol, dict):
                    self.symbol_name = str(self.symbol or "").split("(", 1)[0].strip()
                    if not self.symbol_name:
                        continue
                    self.symbol = {
                        "name": self.symbol_name,
                        "qualified_name": self.symbol_name,
                        "kind": (
                            "class"
                            if self.symbol_name.rsplit(".", 1)[-1][:1].isupper()
                            else "function"
                        ),
                        "requirement_ids": [
                            str(value)
                            for value in self.manifest_item.get("requirement_ids") or []
                            if str(value)
                        ],
                    }
                    self.public_symbols[self.symbol_index] = self.symbol
                self.owner = str(
                    self.symbol.get("qualified_name")
                    or self.symbol.get("name")
                    or self.symbol.get("owner")
                    or ""
                ).strip()
                if (
                    str(self.symbol.get("kind") or "") != "class"
                    or not self.owner
                    or self.symbol.get("inferred_callable_signatures")
                ):
                    continue
                self.owner_requirement_ids = {
                    str(value)
                    for value in self.symbol.get("requirement_ids") or []
                    if str(value)
                }
                self.owner_requirements = [
                    item
                    for item in self.owned_requirements
                    if str(item.get("id") or item.get("requirement_id") or "")
                    in self.owner_requirement_ids
                    and str(item.get("semantic_role") or "behavior")
                    not in {"quality", "structure"}
                ]
                if not self.owner_requirements:
                    continue
                self.owner_text = " ".join(
                    (str(item.get("text") or "") for item in self.owner_requirements)
                )
                owner_path = _deps.Path(str(self.manifest_item.get('absolute_path') or self.manifest_item.get('path') or ''))
                if not owner_path.is_absolute():
                    owner_path = _deps.Path(self.root) / owner_path
                try:
                    passive_owner = _is_unrequested_data_owner(owner_path.read_text(encoding='utf-8'), self.owner, self.owner_text)
                except (OSError, UnicodeError):
                    passive_owner = False
                if passive_owner:
                    continue
                self.has_explicit_method = bool(
                    _deps.re.search(
                        f"\\b{_deps.re.escape(self.owner)}\\.([a-z_][A-Za-z0-9_]*)\\s*\\(|\\b(?:define|implement|provide|expose|add)\\w*\\s+(?:a\\s+|an\\s+|the\\s+)?(?:public\\s+)?(?:method|function|callable\\s+)?([a-z_][A-Za-z0-9_]*)\\s*\\(",
                        self.owner_text,
                        flags=_deps.re.IGNORECASE,
                    )
                )
                if not self.has_explicit_method and os.environ.get('TECH_CONNECTOR_CLASS_SURFACE_EVIDENCE', '1') == '1':
                    from tech_connector.services.class_surface_evidence_service import has_explicit_class_callable
                    try:
                        original_class_source = owner_path.read_text(encoding='utf-8')
                    except (OSError, UnicodeError):
                        original_class_source = ''
                    self.has_explicit_method = has_explicit_class_callable(original_class_source, self.owner, self.owner_text)
                    if self.has_explicit_method:
                        self.timings.append({'stage':'declaration_surface_evidence','model':'deterministic',
                            'owner':self.owner,'model_call_skipped':True,
                            'reason':'Original Python declarations and literal requested APIs already identify callable surface.'})
                if self.has_explicit_method:
                    continue
                self.unnamed_behavior_owners.append(
                    {
                        "file": str(
                            self.manifest_item.get("path")
                            or self.manifest_item.get("absolute_path")
                            or ""
                        ),
                        "owner": self.owner,
                        "requirement_ids": sorted(
                            {
                                str(item.get("id") or item.get("requirement_id") or "")
                                for item in self.owner_requirements
                                if str(
                                    item.get("id") or item.get("requirement_id") or ""
                                )
                            }
                        ),
                        "requirements": [
                            {
                                "id": str(
                                    item.get("id") or item.get("requirement_id") or ""
                                ),
                                "text": str(item.get("text") or ""),
                            }
                            for item in self.owner_requirements
                        ],
                    }
                )
            self.manifest_item["public_symbols"] = self.public_symbols
        if self.unnamed_behavior_owners and (not self.early_cached_approval):
            if self.status_callback:
                self.status_callback(
                    f"Resolving callable ownership for {len(self.unnamed_behavior_owners)} behavior-owning class(es)"
                )
            self.declaration_stage = _deps.ProjectEditPromptStage(
                key="implementation_plan_declaration_surface",
                label="Defining unnamed callable surfaces",
                system_prompt="Return JSON only. Decide whether each supplied class requires one public callable to make its owned behavior executable and testable. When needed, provide one concise snake_case method name and a complete typed Python signature beginning with `def name(self`. Infer only parameters necessary for the supplied requirements, including an explicit callback parameter when the requirement defines its callback protocol. Do not add constructor parameters, files, dependencies, UI getters, wrappers, or unrelated convenience methods. For UI classes, list only the private handler signatures required to connect requested controls and receive required completion/error paths; private handler names must start with `_`. A UI class whose requested behavior is construction plus private event handling does not require a new public callable. Every decision remains a proposal visible in the implementation plan and may not be changed by downstream generation or repair.",
                user_prompt=_deps.json.dumps(
                    {"owners": self.unnamed_behavior_owners},
                    ensure_ascii=True,
                    separators=(",", ":"),
                ),
                model_tier="local_reasoning",
                num_ctx=4096,
                num_predict=900,
                timeout=_declaration_surface_timeout(self.selected_model),
                no_progress_seconds=20,
                prefer_coder=True,
                coder_preference="standard",
                response_format={
                    "type": "object",
                    "properties": {
                        "owners": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "owner": {"type": "string"},
                                    "needs_callable": {"type": "boolean"},
                                    "method_name": {"type": "string"},
                                    "signature": {"type": "string"},
                                    "private_callables": {
                                        "type": "array",
                                        "items": {
                                            "type": "object",
                                            "properties": {
                                                "method_name": {"type": "string"},
                                                "signature": {"type": "string"},
                                                "requirement_ids": {
                                                    "type": "array",
                                                    "items": {"type": "string"},
                                                },
                                                "rationale": {"type": "string"},
                                            },
                                            "required": [
                                                "method_name",
                                                "signature",
                                                "requirement_ids",
                                                "rationale",
                                            ],
                                            "additionalProperties": False,
                                        },
                                    },
                                    "requirement_ids": {
                                        "type": "array",
                                        "items": {"type": "string"},
                                    },
                                    "rationale": {"type": "string"},
                                },
                                "required": [
                                    "owner",
                                    "needs_callable",
                                    "method_name",
                                    "signature",
                                    "private_callables",
                                    "requirement_ids",
                                    "rationale",
                                ],
                                "additionalProperties": False,
                            },
                        }
                    },
                    "required": ["owners"],
                    "additionalProperties": False,
                },
                metadata={"disable_thinking": False},
            )
            self.declaration_response, self.declaration_timing = _deps._query_stage(
                self.declaration_stage,
                selected_model=self.selected_model,
                settings=self.settings,
                timeout=self.timeout,
            )
            self.timings.append(self.declaration_timing)
            try:
                self.declaration_payload = _deps.json.loads(self.declaration_response)
            except (TypeError, ValueError, _deps.json.JSONDecodeError):
                self.declaration_payload = {}
            self.allowed_rows = {
                row["owner"]: row for row in self.unnamed_behavior_owners
            }

            def normalize_declaration_payload(
                payload: _deps.Mapping[str, _deps.Any],
            ) -> dict[str, _deps.Any]:
                normalized = _deps.json.loads(_deps.json.dumps(payload, default=str))
                for proposal in normalized.get("owners") or []:
                    if not isinstance(proposal, dict):
                        continue
                    owner = str(proposal.get("owner") or "")
                    allowed = self.allowed_rows.get(owner)
                    if not allowed:
                        continue
                    requirement_text_by_id = {
                        str(item.get("id") or ""): str(item.get("text") or "")
                        for item in allowed["requirements"]
                    }
                    is_ui_owner = bool(
                        owner.endswith(("Dialog", "Window", "Widget", "Panel", "Dock"))
                        or any(
                            (
                                _deps.re.search(
                                    "\\b(?:Qt|UI|dialog|widget|window)\\b",
                                    text,
                                    flags=_deps.re.IGNORECASE,
                                )
                                for text in requirement_text_by_id.values()
                            )
                        )
                    )

                    def declaration_only(signature: str) -> str:
                        return _deps.re.sub(
                            "\\s*:\\s*(?:pass|\\.\\.\\.)\\s*$",
                            "",
                            str(signature or "").strip(),
                        )

                    proposal["signature"] = declaration_only(
                        proposal.get("signature") or ""
                    )
                    private_callables = [
                        dict(item)
                        for item in proposal.get("private_callables") or []
                        if isinstance(item, _deps.Mapping)
                    ]
                    allowed_requirement_ids = set(allowed["requirement_ids"])
                    retained_private_callables: list[dict[str, _deps.Any]] = []
                    for private in private_callables:
                        private["signature"] = declaration_only(
                            private.get("signature") or ""
                        )
                        private["requirement_ids"] = [
                            str(value)
                            for value in private.get("requirement_ids") or []
                            if str(value) in allowed_requirement_ids
                        ]
                        if private["requirement_ids"]:
                            retained_private_callables.append(private)
                    private_callables = retained_private_callables
                    if not is_ui_owner:
                        private_callables = []
                    method_name = str(proposal.get("method_name") or "").strip()
                    if is_ui_owner:
                        if proposal.get("needs_callable") and method_name.startswith(
                            "_"
                        ):
                            private_callables.append(
                                {
                                    "method_name": method_name,
                                    "signature": proposal["signature"],
                                    "requirement_ids": list(
                                        proposal.get("requirement_ids") or []
                                    ),
                                    "rationale": str(proposal.get("rationale") or ""),
                                }
                            )
                            proposal["needs_callable"] = False
                            proposal["method_name"] = ""
                            proposal["signature"] = ""
                            proposal["requirement_ids"] = []
                        for (
                            requirement_id,
                            requirement_text,
                        ) in requirement_text_by_id.items():
                            is_declaration_requirement = bool(
                                _deps.re.search(
                                    "\\b(?:define|contain|contains|containing|with)\\b",
                                    requirement_text,
                                    flags=_deps.re.IGNORECASE,
                                )
                                and _deps.re.search(
                                    "\\b(?:class|dialog|widget|window|panel)\\b",
                                    requirement_text,
                                    flags=_deps.re.IGNORECASE,
                                )
                                and (
                                    not _deps.re.search(
                                        "\\b(?:connect|clicked|triggered|execute|deliver|emit|return|reject|validate)\\b",
                                        requirement_text,
                                        flags=_deps.re.IGNORECASE,
                                    )
                                )
                            )
                            if is_declaration_requirement:
                                for private in private_callables:
                                    private["requirement_ids"] = [
                                        value
                                        for value in private.get("requirement_ids", [])
                                        if value != requirement_id
                                    ]
                            is_connection_requirement = bool(
                                _deps.re.search(
                                    "\\bconnect\\b|\\bclicked\\b|\\btriggered\\b",
                                    requirement_text,
                                    flags=_deps.re.IGNORECASE,
                                )
                            )
                            if is_connection_requirement:
                                control_match = _deps.re.search(
                                    "\\b([a-z_][A-Za-z0-9_]*(?:_btn|_button))\\b",
                                    requirement_text,
                                )
                                control_name = (
                                    control_match.group(1)
                                    if control_match
                                    else "action"
                                )
                                control_stem = _deps.re.sub(
                                    "_(?:btn|button)$", "", control_name
                                )
                                exact_handler = next(
                                    (
                                        private
                                        for private in private_callables
                                        if control_stem
                                        and control_stem.casefold()
                                        in str(
                                            private.get("method_name") or ""
                                        ).casefold()
                                        or _deps.re.search(
                                            "(?:click|trigger)",
                                            str(private.get("method_name") or ""),
                                            flags=_deps.re.IGNORECASE,
                                        )
                                    ),
                                    None,
                                )
                                for private in private_callables:
                                    if private is exact_handler:
                                        continue
                                    private["requirement_ids"] = [
                                        value
                                        for value in private.get("requirement_ids", [])
                                        if value != requirement_id
                                    ]
                                if exact_handler is not None:
                                    exact_handler["requirement_ids"] = list(
                                        dict.fromkeys(
                                            [
                                                *list(
                                                    exact_handler.get(
                                                        "requirement_ids", []
                                                    )
                                                ),
                                                requirement_id,
                                            ]
                                        )
                                    )
                                else:
                                    handler_name = f"_on_{control_name}_clicked"
                                    private_callables.append(
                                        {
                                            "method_name": handler_name,
                                            "signature": f"def {handler_name}(self) -> None",
                                            "requirement_ids": [requirement_id],
                                            "rationale": "Own the explicitly requested control connection inside the UI class.",
                                        }
                                    )
                            needs_result_and_error = bool(
                                _deps.re.search(
                                    "\\b(?:result|completion|success)\\b",
                                    requirement_text,
                                    flags=_deps.re.IGNORECASE,
                                )
                                and _deps.re.search(
                                    "\\b(?:error|failure)\\b",
                                    requirement_text,
                                    flags=_deps.re.IGNORECASE,
                                )
                            )
                            is_worker_requirement = bool(
                                _deps.re.search(
                                    "\\b(?:worker|background|thread)\\b",
                                    requirement_text,
                                    flags=_deps.re.IGNORECASE,
                                )
                            )
                            if is_worker_requirement:
                                for private in private_callables:
                                    private_name = str(private.get("method_name") or "")
                                    if _deps.re.search(
                                        "(?:start|run|execute|dispatch|background|worker|result|success|finish|complete|error|fail)",
                                        private_name,
                                        flags=_deps.re.IGNORECASE,
                                    ):
                                        continue
                                    private["requirement_ids"] = [
                                        value
                                        for value in private.get("requirement_ids", [])
                                        if value != requirement_id
                                    ]
                            if needs_result_and_error:
                                owned = [
                                    private
                                    for private in private_callables
                                    if requirement_id
                                    in {
                                        str(value)
                                        for value in private.get("requirement_ids", [])
                                    }
                                ]
                                has_result = any(
                                    (
                                        _deps.re.search(
                                            "(?:result|success|finish|complete)",
                                            str(item.get("method_name") or ""),
                                            flags=_deps.re.IGNORECASE,
                                        )
                                        for item in owned
                                    )
                                )
                                has_error = any(
                                    (
                                        _deps.re.search(
                                            "(?:error|fail)",
                                            str(item.get("method_name") or ""),
                                            flags=_deps.re.IGNORECASE,
                                        )
                                        for item in owned
                                    )
                                )
                                if not has_result:
                                    private_callables.append(
                                        {
                                            "method_name": "_on_worker_result",
                                            "signature": "def _on_worker_result(self, result: object) -> None",
                                            "requirement_ids": [requirement_id],
                                            "rationale": "Receive the explicitly requested worker result path.",
                                        }
                                    )
                                if not has_error:
                                    private_callables.append(
                                        {
                                            "method_name": "_on_worker_error",
                                            "signature": "def _on_worker_error(self, error: str) -> None",
                                            "requirement_ids": [requirement_id],
                                            "rationale": "Receive the explicitly requested worker error path.",
                                        }
                                    )
                            needs_background_dispatch = bool(
                                _deps.re.search(
                                    "\\b(?:outside|off)\\s+(?:of\\s+)?(?:the\\s+)?UI\\s+thread\\b|\\bnon[- ]blocking\\b|\\bbackground\\s+(?:worker|thread|task)\\b",
                                    requirement_text,
                                    flags=_deps.re.IGNORECASE,
                                )
                            )
                            if needs_background_dispatch and (
                                not any(
                                    (
                                        requirement_id
                                        in {
                                            str(value)
                                            for value in private.get(
                                                "requirement_ids", []
                                            )
                                        }
                                        and (
                                            _deps.re.search(
                                                "(?:start|run|execute|dispatch|background)",
                                                str(private.get("method_name") or ""),
                                                flags=_deps.re.IGNORECASE,
                                            )
                                            or (
                                                "worker"
                                                in str(
                                                    private.get("method_name") or ""
                                                ).casefold()
                                                and (
                                                    not _deps.re.search(
                                                        "(?:result|success|finish|complete|error|fail|cleanup|clean_up|release|dispose)",
                                                        str(
                                                            private.get("method_name")
                                                            or ""
                                                        ),
                                                        flags=_deps.re.IGNORECASE,
                                                    )
                                                )
                                            )
                                        )
                                        for private in private_callables
                                    )
                                )
                            ):
                                private_callables.append(
                                    {
                                        "method_name": "_start_background_operation",
                                        "signature": "def _start_background_operation(self) -> None",
                                        "requirement_ids": [requirement_id],
                                        "rationale": "Own the explicitly requested non-blocking dispatch boundary.",
                                    }
                                )
                            if needs_background_dispatch and (
                                not any(
                                    (
                                        requirement_id
                                        in {
                                            str(value)
                                            for value in private.get(
                                                "requirement_ids", []
                                            )
                                        }
                                        and _deps.re.search(
                                            "(?:cleanup|clean_up|release|dispose)",
                                            str(private.get("method_name") or ""),
                                            flags=_deps.re.IGNORECASE,
                                        )
                                        for private in private_callables
                                    )
                                )
                            ):
                                private_callables.append(
                                    {
                                        "method_name": "_cleanup_worker",
                                        "signature": "def _cleanup_worker(self) -> None",
                                        "requirement_ids": [requirement_id],
                                        "rationale": "Own the required worker-finished cleanup path and release the retained worker.",
                                    }
                                )
                        private_callables = [
                            private
                            for private in private_callables
                            if private.get("requirement_ids")
                        ]
                        for private in private_callables:
                            private_name = str(private.get("method_name") or "")
                            if not private_name.startswith("_connect_"):
                                continue
                            private["requirement_ids"] = [
                                requirement_id
                                for requirement_id in private.get("requirement_ids", [])
                                if _deps.re.search(
                                    "\\b(?:connect|wire|bind|attach)\\b",
                                    requirement_text_by_id.get(str(requirement_id), ""),
                                    flags=_deps.re.IGNORECASE,
                                )
                            ]
                        private_callables = [
                            private
                            for private in private_callables
                            if private.get("requirement_ids")
                        ]
                        construction_requirement_ids = {
                            requirement_id
                            for requirement_id, requirement_text in requirement_text_by_id.items()
                            if _deps.re.search(
                                "\\b(?:during|in|from)\\s+construction\\b|\\bconstructor(?:-reachable)?\\b|\\b__init__\\b",
                                requirement_text,
                                flags=_deps.re.IGNORECASE,
                            )
                        }
                        initializer = next(
                            (
                                private
                                for private in private_callables
                                if _deps.re.search(
                                    "(?:^|_)(?:init|initialize|setup|build)(?:_|$).*(?:ui|widget|layout)|(?:^|_)(?:ui|widget|layout)(?:_|$).*(?:init|initialize|setup|build)",
                                    str(private.get("method_name") or ""),
                                    flags=_deps.re.IGNORECASE,
                                )
                            ),
                            None,
                        )
                        if initializer is not None and construction_requirement_ids:
                            retained_private_callables = []
                            for private in private_callables:
                                private_name = str(private.get("method_name") or "")
                                private_ids = {
                                    str(value)
                                    for value in private.get("requirement_ids", [])
                                }
                                if (
                                    private is not initializer
                                    and private_name.startswith("_connect_")
                                    and (private_ids <= construction_requirement_ids)
                                ):
                                    initializer["requirement_ids"] = list(
                                        dict.fromkeys(
                                            [
                                                *initializer.get("requirement_ids", []),
                                                *private.get("requirement_ids", []),
                                            ]
                                        )
                                    )
                                    continue
                                retained_private_callables.append(private)
                            private_callables = retained_private_callables
                        signal_requirement_text = " ".join(
                            requirement_text_by_id.values()
                        )
                        signal_role_handlers: dict[str, dict[str, _deps.Any]] = {}
                        non_signal_role_handlers: list[dict[str, _deps.Any]] = []
                        for private in private_callables:
                            private_name = str(
                                private.get("method_name") or ""
                            ).casefold()
                            role = next(
                                (
                                    candidate_role
                                    for candidate_role in (
                                        "progress",
                                        "error",
                                        "result",
                                    )
                                    if private_name.startswith(("_handle_", "_on_"))
                                    and _deps.re.search(
                                        f"(?:^|_){candidate_role}(?:_|$)", private_name
                                    )
                                ),
                                "",
                            )
                            if not role:
                                non_signal_role_handlers.append(private)
                                continue
                            existing = signal_role_handlers.get(role)
                            signal_specific = "_signal" in private_name
                            prefer_signal_specific = bool(
                                _deps.re.search(
                                    f"\\b{role}\\b[^.!?\\n]{{0,80}}\\bsignals?\\b|\\bsignals?\\b[^.!?\\n]{{0,80}}\\b{role}\\b",
                                    signal_requirement_text,
                                    flags=_deps.re.IGNORECASE,
                                )
                            )
                            if existing is None or (
                                prefer_signal_specific
                                and signal_specific
                                and (
                                    "_signal"
                                    not in str(
                                        existing.get("method_name") or ""
                                    ).casefold()
                                )
                            ):
                                selected = private
                                if existing is not None:
                                    selected["requirement_ids"] = list(
                                        dict.fromkeys(
                                            [
                                                *existing.get("requirement_ids", []),
                                                *selected.get("requirement_ids", []),
                                            ]
                                        )
                                    )
                                signal_role_handlers[role] = selected
                            else:
                                existing["requirement_ids"] = list(
                                    dict.fromkeys(
                                        [
                                            *existing.get("requirement_ids", []),
                                            *private.get("requirement_ids", []),
                                        ]
                                    )
                                )
                        private_callables = [
                            *non_signal_role_handlers,
                            *signal_role_handlers.values(),
                        ]
                    else:
                        explicit_callable_surfaces = list(
                            dict.fromkeys(
                                (
                                    match.group("surface").strip()
                                    for requirement_text in requirement_text_by_id.values()
                                    for match in _deps.re.finditer(
                                        "\\b(?P<surface>[a-z_][A-Za-z0-9_]*\\s*\\(\\s*self\\b[^)]*\\))",
                                        requirement_text,
                                    )
                                )
                            )
                        )
                        if (
                            proposal.get("needs_callable")
                            and len(explicit_callable_surfaces) == 1
                        ):
                            explicit_surface = explicit_callable_surfaces[0]
                            explicit_name = explicit_surface.split("(", 1)[0].strip()
                            if method_name and method_name != explicit_name:
                                proposal["method_name"] = explicit_name
                                proposal["signature"] = (
                                    f"def {explicit_surface} -> object"
                                )
                                proposal["requirement_ids"] = list(
                                    requirement_text_by_id
                                )
                                proposal["rationale"] = (
                                    "Attach all owned behavioral modifiers to the single public callable explicitly declared by the request; do not invent a sibling operation."
                                )
                                method_name = explicit_name
                        if proposal.get("needs_callable") and method_name.startswith(
                            "_"
                        ):
                            public_name = method_name.lstrip("_")
                            proposal["method_name"] = public_name
                            proposal["signature"] = _deps.re.sub(
                                f"^def\\s+{_deps.re.escape(method_name)}\\b",
                                f"def {public_name}",
                                proposal["signature"],
                            )
                        if not proposal.get("needs_callable") and private_callables:
                            promoted = private_callables.pop(0)
                            private_name = str(promoted.get("method_name") or "")
                            public_name = private_name.lstrip("_")
                            proposal["needs_callable"] = True
                            proposal["method_name"] = public_name
                            proposal["signature"] = _deps.re.sub(
                                f"^def\\s+{_deps.re.escape(private_name)}\\b",
                                f"def {public_name}",
                                str(promoted.get("signature") or ""),
                            )
                            proposal["requirement_ids"] = list(
                                promoted.get("requirement_ids") or []
                            )
                            proposal["rationale"] = str(promoted.get("rationale") or "")
                        behavior_text = " ".join(requirement_text_by_id.values())
                        signature = str(proposal.get("signature") or "")
                        if (
                            "progress_callback" in behavior_text
                            and "progress_callback" not in signature
                        ):
                            close_index = signature.rfind(")")
                            if close_index >= 0:
                                separator = (
                                    ""
                                    if signature[:close_index].rstrip().endswith("(")
                                    else ", "
                                )
                                signature = (
                                    signature[:close_index]
                                    + separator
                                    + "progress_callback: Callable[[int, int, str], None] | None = None"
                                    + signature[close_index:]
                                )
                        elif "progress_callback" in behavior_text and _deps.re.search(
                            "\\bprogress_callback\\s*=\\s*None\\b", signature
                        ):
                            signature = _deps.re.sub(
                                "\\bprogress_callback\\s*=\\s*None\\b",
                                "progress_callback: Callable[[int, int, str], None] | None = None",
                                signature,
                            )
                        if _deps.re.search(
                            "\\breturns?\\b", behavior_text, flags=_deps.re.IGNORECASE
                        ) and (
                            "->" not in signature
                            or _deps.re.search("->\\s*None\\s*$", signature)
                        ):
                            if _deps.re.search(
                                "\\bstructured\\b[^.!?\\n]{0,60}\\brecords?\\b|\\brecords?\\b[^.!?\\n]{0,60}\\bstructured\\b",
                                behavior_text,
                                flags=_deps.re.IGNORECASE,
                            ):
                                return_annotation = "list[dict[str, object]]"
                            elif _deps.re.search(
                                "\\b(?:records?|items?|entries|list)\\b",
                                behavior_text,
                                flags=_deps.re.IGNORECASE,
                            ):
                                return_annotation = "list[object]"
                            elif _deps.re.search(
                                "\\b(?:mapping|dictionary|dict)\\b",
                                behavior_text,
                                flags=_deps.re.IGNORECASE,
                            ):
                                return_annotation = "dict[str, object]"
                            else:
                                return_annotation = "object"
                            if "->" in signature:
                                signature = _deps.re.sub(
                                    "->\\s*None\\s*$",
                                    f"-> {return_annotation}",
                                    signature,
                                )
                            else:
                                signature += f" -> {return_annotation}"
                        proposal["signature"] = signature
                        private_callables = []
                    proposal["private_callables"] = private_callables
                return normalized

            self.normalize_declaration_payload = normalize_declaration_payload
            self.declaration_payload = self.normalize_declaration_payload(
                self.declaration_payload
            )

            def declaration_protocol_errors(
                payload: _deps.Mapping[str, _deps.Any],
            ) -> list[str]:
                errors: list[str] = []
                returned = {
                    str(item.get("owner") or ""): item
                    for item in payload.get("owners") or []
                    if isinstance(item, _deps.Mapping)
                }
                for owner, allowed in self.allowed_rows.items():
                    proposal = returned.get(owner)
                    if proposal is None:
                        errors.append(f"{owner}: missing declaration decision")
                        continue
                    requirement_text_by_id = {
                        str(item.get("id") or ""): str(item.get("text") or "")
                        for item in allowed["requirements"]
                    }
                    is_ui_owner = bool(
                        owner.endswith(("Dialog", "Window", "Widget", "Panel", "Dock"))
                        or any(
                            (
                                _deps.re.search(
                                    "\\b(?:Qt|UI|dialog|widget|window)\\b",
                                    text,
                                    flags=_deps.re.IGNORECASE,
                                )
                                for text in requirement_text_by_id.values()
                            )
                        )
                    )
                    method_name = str(proposal.get("method_name") or "").strip()
                    signature = str(proposal.get("signature") or "").strip()
                    if is_ui_owner and proposal.get("needs_callable"):
                        errors.append(
                            f"{owner}: construction/event behavior must use private handlers, not a new public callable"
                        )
                    if not is_ui_owner:
                        if not proposal.get("needs_callable"):
                            errors.append(
                                f"{owner}: executable behavior has no public operation"
                            )
                        elif not _deps.re.fullmatch("[a-z][A-Za-z0-9_]*", method_name):
                            errors.append(
                                f"{owner}: public method `{method_name}` must not start with an underscore"
                            )
                        elif not _deps.re.match(
                            f"def\\s+{_deps.re.escape(method_name)}\\s*\\(\\s*self\\b",
                            signature,
                        ):
                            errors.append(
                                f"{owner}: signature does not declare `{method_name}`"
                            )
                        if _deps.re.search(":\\s*(?:pass|\\.\\.\\.)\\s*$", signature):
                            errors.append(
                                f"{owner}: signature contains a callable body"
                            )
                        behavior_text = " ".join(requirement_text_by_id.values())
                        if (
                            "progress_callback" in behavior_text
                            and "progress_callback" not in signature
                        ):
                            errors.append(
                                f"{owner}: signature omits required progress_callback"
                            )
                        if _deps.re.search(
                            "\\breturns?\\b", behavior_text, _deps.re.IGNORECASE
                        ) and (
                            "->" not in signature
                            or _deps.re.search("->\\s*None\\s*$", signature)
                        ):
                            errors.append(
                                f"{owner}: signature omits the requested return contract"
                            )
                    private_callables = [
                        item
                        for item in proposal.get("private_callables") or []
                        if isinstance(item, _deps.Mapping)
                    ]
                    for private in private_callables:
                        private_name = str(private.get("method_name") or "").strip()
                        private_signature = str(private.get("signature") or "").strip()
                        private_ids = {
                            str(value)
                            for value in private.get("requirement_ids") or []
                            if str(value)
                        }
                        if not _deps.re.fullmatch("_[a-z][A-Za-z0-9_]*", private_name):
                            errors.append(
                                f"{owner}: private handler `{private_name}` must start with one underscore"
                            )
                        if not _deps.re.match(
                            f"def\\s+{_deps.re.escape(private_name)}\\s*\\(\\s*self\\b",
                            private_signature,
                        ):
                            errors.append(
                                f"{owner}: private signature does not declare `{private_name}`"
                            )
                        if _deps.re.search(
                            ":\\s*(?:pass|\\.\\.\\.)\\s*$", private_signature
                        ):
                            errors.append(
                                f"{owner}.{private_name}: signature contains a body"
                            )
                        if not private_ids.issubset(set(allowed["requirement_ids"])):
                            errors.append(
                                f"{owner}.{private_name}: owns non-behavioral or foreign requirement IDs"
                            )
                    for (
                        requirement_id,
                        requirement_text,
                    ) in requirement_text_by_id.items():
                        required_handler_count = 0
                        if _deps.re.search(
                            "\\bconnect\\b|\\bclicked\\b|\\btriggered\\b",
                            requirement_text,
                            flags=_deps.re.IGNORECASE,
                        ):
                            required_handler_count = max(required_handler_count, 1)
                        if _deps.re.search(
                            "\\b(?:result|completion|success)\\b",
                            requirement_text,
                            flags=_deps.re.IGNORECASE,
                        ) and _deps.re.search(
                            "\\b(?:error|failure)\\b",
                            requirement_text,
                            flags=_deps.re.IGNORECASE,
                        ):
                            required_handler_count = max(required_handler_count, 2)
                        owned_handlers = sum(
                            (
                                requirement_id
                                in {
                                    str(value)
                                    for value in private.get("requirement_ids") or []
                                }
                                for private in private_callables
                            )
                        )
                        if owned_handlers < required_handler_count:
                            errors.append(
                                f"{owner}: requirement {requirement_id} needs {required_handler_count} private handler(s), got {owned_handlers}"
                            )
                return list(dict.fromkeys(errors))

            self.declaration_protocol_errors = declaration_protocol_errors
            self.declaration_errors = self.declaration_protocol_errors(
                self.declaration_payload
            )
            if self.declaration_errors:
                if self.status_callback:
                    self.status_callback(
                        "Refining callable ownership before chunk planning: "
                        + " | ".join(self.declaration_errors)
                    )
                self.declaration_response, self.retry_timing = _deps._query_stage(
                    self.declaration_stage,
                    selected_model=self.selected_model,
                    settings=self.settings,
                    timeout=self.timeout,
                    suffix="\n\nREJECTED DECLARATION DECISION:\n"
                    + " | ".join(self.declaration_errors)
                    + "\nReturn a corrected replacement for every owner. Signatures are declarations only and must never contain `pass`, ellipses, or a body.",
                )
                self.retry_timing["strategy_attempt"] = 2
                self.timings.append(self.retry_timing)
                try:
                    self.declaration_payload = _deps.json.loads(
                        self.declaration_response
                    )
                except (TypeError, ValueError, _deps.json.JSONDecodeError):
                    self.declaration_payload = {}
                self.declaration_payload = self.normalize_declaration_payload(
                    self.declaration_payload
                )
                self.declaration_errors = self.declaration_protocol_errors(
                    self.declaration_payload
                )
                if self.declaration_errors:
                    self.declaration_payload = {}
                    if self.status_callback:
                        self.status_callback(
                            "Callable ownership remains invalid; refusing to enrich the plan: "
                            + " | ".join(self.declaration_errors)
                        )
            self.proposals_by_owner = {
                str(item.get("owner") or ""): item
                for item in self.declaration_payload.get("owners") or []
                if isinstance(item, _deps.Mapping)
            }
            for self.manifest_item in self.manifest:
                if not isinstance(self.manifest_item, dict):
                    continue
                for self.symbol in self.manifest_item.get("public_symbols") or []:
                    if not isinstance(self.symbol, dict):
                        continue
                    self.owner = str(
                        self.symbol.get("qualified_name")
                        or self.symbol.get("name")
                        or self.symbol.get("owner")
                        or ""
                    )
                    self.proposal = self.proposals_by_owner.get(self.owner)
                    self.allowed = self.allowed_rows.get(self.owner)
                    if not self.proposal or not self.allowed:
                        continue
                    if self.proposal.get("needs_callable"):
                        self.method_name = str(
                            self.proposal.get("method_name") or ""
                        ).strip()
                        self.signature = str(
                            self.proposal.get("signature") or ""
                        ).strip()
                        self.approved_ids = {
                            str(value)
                            for value in self.proposal.get("requirement_ids") or []
                            if str(value)
                        }
                        if (
                            _deps.re.fullmatch("[a-z_][A-Za-z0-9_]*", self.method_name)
                            and _deps.re.match(
                                f"def\\s+{_deps.re.escape(self.method_name)}\\s*\\(\\s*self\\b",
                                self.signature,
                            )
                            and self.approved_ids
                            and self.approved_ids.issubset(
                                set(self.allowed["requirement_ids"])
                            )
                        ):
                            self.symbol["inferred_callable_signatures"] = [
                                self.signature
                            ]
                            self.symbol["inferred_callable_proposals"] = [
                                {
                                    "method_name": self.method_name,
                                    "signature": self.signature,
                                    "requirement_ids": sorted(self.approved_ids),
                                    "rationale": str(
                                        self.proposal.get("rationale") or ""
                                    ).strip(),
                                    "source": "focused_declaration_reasoning",
                                    "approval_required": True,
                                }
                            ]
                    self.private_proposals: list[dict[str, _deps.Any]] = []
                    for self.private in self.proposal.get("private_callables") or []:
                        if not isinstance(self.private, _deps.Mapping):
                            continue
                        self.private_name = str(
                            self.private.get("method_name") or ""
                        ).strip()
                        self.private_signature = str(
                            self.private.get("signature") or ""
                        ).strip()
                        self.private_ids = {
                            str(value)
                            for value in self.private.get("requirement_ids") or []
                            if str(value)
                        }
                        if (
                            not _deps.re.fullmatch(
                                "_[a-z_][A-Za-z0-9_]*", self.private_name
                            )
                            or not _deps.re.match(
                                f"def\\s+{_deps.re.escape(self.private_name)}\\s*\\(\\s*self\\b",
                                self.private_signature,
                            )
                            or (not self.private_ids)
                            or (
                                not self.private_ids.issubset(
                                    set(self.allowed["requirement_ids"])
                                )
                            )
                        ):
                            continue
                        self.private_proposals.append(
                            {
                                "method_name": self.private_name,
                                "signature": self.private_signature,
                                "requirement_ids": sorted(self.private_ids),
                                "rationale": str(
                                    self.private.get("rationale") or ""
                                ).strip(),
                                "source": "focused_declaration_reasoning",
                                "approval_required": True,
                            }
                        )
                    if self.private_proposals:
                        self.symbol["inferred_private_callable_signatures"] = [
                            item["signature"] for item in self.private_proposals
                        ]
                        self.symbol["inferred_private_callable_proposals"] = (
                            self.private_proposals
                        )

    def _build_work_units_from_manifest(self) -> None:
        self.artifact_file_stages = list(
            _deps.build_project_edit_artifact_file_stages(self.plan, self.manifest)
        )
        for requirement in self.requirement_ledger:
            if isinstance(requirement, dict) and _is_file_scope_requirement(
                str(requirement.get("text") or "")
            ):
                requirement["semantic_role"] = "structure"
            elif isinstance(requirement, dict) and _is_module_constant_requirement(
                str(requirement.get("text") or "")
            ):
                requirement["semantic_role"] = "constant"
            elif isinstance(requirement, dict) and _is_public_surface_requirement(
                str(requirement.get("text") or "")
            ):
                requirement["semantic_role"] = "export"
        self.chunk_generated_by_path: dict[str, str] = {}
        if self.early_cached_approval:
            self.chunk_plan = [
                dict(item) for item in self.early_cached_approval.get("assignments", [])
            ]
            self.unresolved_requirements = []
        else:
            self.chunk_plan, self.unresolved_requirements = (
                _deps.build_deterministic_project_edit_chunk_plan(
                    self.manifest, self.requirement_ledger
                )
            )
            if os.environ.get('TECH_CONNECTOR_SINGLE_CLASS_PLAN_EVIDENCE', '1') == '1':
                from tech_connector.services.class_plan_evidence_service import resolve_single_class_plan
                proven_assignments, self.unresolved_requirements = resolve_single_class_plan(
                    self.manifest, self.requirement_ledger, self.unresolved_requirements)
                self.chunk_plan.extend(proven_assignments)
                if proven_assignments:
                    self.timings.append({'stage':'single_class_plan_evidence','model':'deterministic',
                        'model_call_skipped':True,'resolved_requirements':len(proven_assignments),
                        'reason':'One existing named class, explicit APIs, no competing executable module owner.'})
            self.section_assignments, self.unresolved_requirements = (
                _deps._resolve_structurally_sectioned_module_requirements(
                    self.manifest, self.requirement_ledger, self.unresolved_requirements
                )
            )
            self.section_requirement_ids = {
                str(item.get("requirement_id") or "")
                for item in self.section_assignments
            }
            self.chunk_plan = [
                item
                for item in self.chunk_plan
                if str(item.get("requirement_id") or "")
                not in self.section_requirement_ids
            ]
            self.chunk_plan.extend(self.section_assignments)
            self.requirement_by_id = {
                str(item.get("id") or item.get("requirement_id") or ""): item
                for item in self.requirement_ledger
                if isinstance(item, _deps.Mapping)
            }
            for self.assignment in self.chunk_plan:
                self.requirement_text = str(
                    self.requirement_by_id.get(
                        str(self.assignment.get("requirement_id") or ""), {}
                    ).get("text")
                    or ""
                )
                if _deps.re.search(
                    "^\\s*(?:create|add|build|generate|write)\\b[^.!?\\n]{0,140}\\b(?:package|files?)\\b",
                    self.requirement_text,
                    flags=_deps.re.IGNORECASE,
                ):
                    self.assignment["semantic_role"] = "structure"
                elif _is_file_scope_requirement(self.requirement_text):
                    self.assignment["semantic_role"] = "structure"
                elif _is_module_constant_requirement(self.requirement_text):
                    self.assignment["semantic_role"] = "constant"
                    _assign_module_constant_owner(self.assignment)
                elif _is_public_surface_requirement(self.requirement_text):
                    self.assignment["semantic_role"] = "export"
                elif _deps.re.search(
                    r"\bimports?\b",
                    self.requirement_text,
                    flags=_deps.re.IGNORECASE,
                ):
                    self.assignment["semantic_role"] = "import"
                elif _is_project_edit_quality_requirement(self.requirement_text):
                    self.assignment["semantic_role"] = "quality"
            self.module_owned_behavior_ids = {
                str(item.get("requirement_id") or "")
                for item in self.chunk_plan
                if (
                    not list(item.get("declaration_ids") or [])
                    or all(
                        (
                            str(declaration_id).endswith("_MODULE")
                            for declaration_id in item.get("declaration_ids") or []
                        )
                    )
                )
                and str(
                    item.get("semantic_role")
                    or self.requirement_by_id.get(
                        str(item.get("requirement_id") or ""), {}
                    ).get("semantic_role")
                    or "behavior"
                ).casefold()
                not in {
                    "constant",
                    "entry_point",
                    "export",
                    "import",
                    "module_wiring",
                    "package_wiring",
                    "structure",
                }
            }
            if self.module_owned_behavior_ids:
                self.chunk_plan = [
                    item
                    for item in self.chunk_plan
                    if str(item.get("requirement_id") or "")
                    not in self.module_owned_behavior_ids
                ]
                self.unresolved_ids = {
                    str(item.get("id") or item.get("requirement_id") or "")
                    for item in self.unresolved_requirements
                    if isinstance(item, _deps.Mapping)
                }
                self.unresolved_requirements.extend(
                    (
                        dict(self.requirement_by_id[requirement_id])
                        for requirement_id in sorted(self.module_owned_behavior_ids)
                        if requirement_id in self.requirement_by_id
                        and requirement_id not in self.unresolved_ids
                    )
                )
                if self.status_callback:
                    self.status_callback(
                        "Escalating executable module-only requirements to declaration reasoning: "
                        + ", ".join(sorted(self.module_owned_behavior_ids))
                    )
            self.already_planned_requirement_ids = {
                str(item.get("requirement_id") or "")
                for item in self.chunk_plan
                if item.get("declaration_ids")
            }
            self.unresolved_requirements = [
                item
                for item in self.unresolved_requirements
                if str(item.get("id") or item.get("requirement_id") or "")
                not in self.already_planned_requirement_ids
            ]
        self.chunk_plan_stage = _deps.build_project_edit_chunk_plan_stage(
            self.plan,
            self.manifest,
            self.unresolved_requirements[:1] or self.requirement_ledger,
            grounding_packet=self.preplan_grounding,
        )
        self.requirement_by_id = {
            str(item.get("id") or item.get("requirement_id") or ""): item
            for item in self.requirement_ledger
            if isinstance(item, _deps.Mapping)
        }
        self.declaration_rows = [
            dict(item)
            for item in (self.chunk_plan_stage.metadata or {}).get("declarations", [])
            if isinstance(item, _deps.Mapping)
            and str(item.get("declaration_id") or "")
            and (not str(item.get("declaration_id") or "").endswith("_MODULE"))
        ]
        for self.assignment in self.chunk_plan:
            self.requirement_id = str(self.assignment.get("requirement_id") or "")
            self.requirement = self.requirement_by_id.get(self.requirement_id, {})
            self.requirement_text = str(self.requirement.get("text") or "")
            if str(self.assignment.get("semantic_role") or "").casefold() != "quality":
                continue
            self.explicitly_named = [
                row
                for row in self.declaration_rows
                if str(row.get("owner") or "")
                and _deps.re.search(
                    f"(?<![.\\w]){_deps.re.escape(str(row.get('owner') or ''))}(?![.\\w])",
                    self.requirement_text,
                )
                or (
                    str(row.get("path") or "")
                    and _deps.Path(str(row.get("path") or "")).name.casefold()
                    in self.requirement_text.casefold()
                )
            ]
            self.quality_owners = self.explicitly_named or self.declaration_rows
            self.assignment["declaration_ids"] = list(
                dict.fromkeys(
                    (
                        str(row.get("declaration_id") or "")
                        for row in self.quality_owners
                    )
                )
            )
            if self.status_callback and len(self.quality_owners) > 1:
                self.status_callback(
                    f"Applying unscoped quality requirement {self.requirement_id} to all {len(self.quality_owners)} approved production declarations."
                )
        self.chunk_plan_errors: list[str] = []
        if self.status_callback:
            self.status_callback(
                "Requirement ledger: "
                + "; ".join(
                    (
                        f"{item.get('id') or item.get('requirement_id')}={str(item.get('text') or item.get('requirement') or '')[:180]}"
                        for item in self.requirement_ledger
                    )
                )
            )
            self.status_callback(
                "Owner candidates: "
                + "; ".join(
                    (
                        f"{item.get('declaration_id')}={_deps.Path(str(item.get('path') or '')).name}:{item.get('owner')}"
                        for item in (self.chunk_plan_stage.metadata or {}).get(
                            "declarations", []
                        )
                    )
                )
            )
        self.unresolved_plan_failures: list[str] = []

    def _resolve_outstanding_requirement_assignments(self) -> None:
        (
            self.cloud_batch_assignments,
            self.cloud_batch_timings,
            self.cloud_failed_groups,
        ) = _resolve_cloud_requirement_groups(
            cloud_active=self.resolved_route.cloud_active,
            unresolved=self.unresolved_requirements,
            plan=self.plan,
            manifest=self.manifest,
            grounding_packet=self.preplan_grounding,
            selected_model=self.selected_model,
            settings=self.settings,
            timeout=self.timeout,
        )
        self.timings.extend(self.cloud_batch_timings)
        self.chunk_plan.extend(self.cloud_batch_assignments)
        self.cloud_batch_resolved_ids = {
            str(item["requirement_id"])
            for item in self.cloud_batch_assignments
        }
        if self.cloud_failed_groups and self.status_callback:
            self.status_callback(
                "Cloud ownership batch was incomplete; retrying exact "
                "requirements individually."
            )
        for self.unresolved_index, self.unresolved_requirement in enumerate(
            self.unresolved_requirements, start=1
        ):
            if str(
                self.unresolved_requirement.get("id")
                or self.unresolved_requirement.get("requirement_id")
                or ""
            ) in self.cloud_batch_resolved_ids:
                continue
            self.requirement_stage = _deps.build_project_edit_chunk_plan_stage(
                self.plan,
                self.manifest,
                [self.unresolved_requirement],
                grounding_packet=self.preplan_grounding,
            )
            self.requirement_id = str(
                self.unresolved_requirement.get("id")
                or self.unresolved_requirement.get("requirement_id")
                or ""
            )
            self.requirement_feedback = ""
            self.resolved_assignment: list[dict[str, _deps.Any]] = []
            self.allowed_declarations = [
                dict(item)
                for item in (self.requirement_stage.metadata or {}).get(
                    "declarations", []
                )
                if isinstance(item, _deps.Mapping)
                and str(item.get("declaration_id") or "")
            ]
            if _is_file_scope_requirement(
                str(self.unresolved_requirement.get("text") or "")
            ):
                scope_text = str(self.unresolved_requirement.get("text") or "").casefold()
                module_rows = [
                    row for row in self.allowed_declarations
                    if str(row.get("owner") or "") == "<module>"
                    and _deps.Path(str(row.get("path") or "")).name.casefold()
                    in scope_text
                ]
                module_names = [
                    _deps.Path(str(row.get("path") or "")).name.casefold()
                    for row in module_rows
                ]
                if module_rows and len(module_names) == len(set(module_names)):
                    self.chunk_plan.append({
                        "requirement_id": self.requirement_id,
                        "declaration_ids": [
                            str(row["declaration_id"]) for row in module_rows
                        ],
                        "semantic_role": "structure",
                        "reason": "File-scope directive applies to named module files",
                    })
                    if self.status_callback:
                        self.status_callback(
                            f"Resolved file-scope requirement {self.requirement_id} "
                            "to named modules without model ownership inference"
                        )
                    continue
            preserved_ids = _explicit_preserved_owner_ids(str(self.unresolved_requirement.get("text") or ""), self.allowed_declarations)
            if preserved_ids:
                self.chunk_plan.append({"requirement_id": self.requirement_id,
                    "declaration_ids": preserved_ids, "semantic_role": "export",
                    "reason": "Explicit names map uniquely to approved callable declarations"})
                if self.status_callback:
                    self.status_callback(f"Resolved name-preservation requirement {self.requirement_id} from exact approved declarations")
                continue
            self.named_test_owners = [
                row
                for row in self.allowed_declarations
                if bool(row.get("is_test"))
                and str(row.get("owner") or "") != "<module>"
                and _deps.Path(str(row.get("path") or "")).name.casefold()
                in str(self.unresolved_requirement.get("text") or "").casefold()
            ]
            if (
                len(self.named_test_owners) == 1
                and (
                    str(self.unresolved_requirement.get("semantic_role") or "").casefold()
                    == "verification"
                    or _deps.re.search(
                        r"\b(?:add|write|create|update)\b[^.!?\n]{0,80}"
                        r"\b(?:tests?|unittest|coverage)\b",
                        str(self.unresolved_requirement.get("text") or ""),
                        flags=_deps.re.IGNORECASE,
                    )
                )
            ):
                self.chunk_plan.append({
                    "requirement_id": self.requirement_id,
                    "declaration_ids": [
                        str(self.named_test_owners[0]["declaration_id"])
                    ],
                    "semantic_role": "verification",
                    "reason": "Named test file has one approved test declaration",
                })
                if self.status_callback:
                    self.status_callback(
                        f"Resolved verification requirement {self.requirement_id} "
                        "to the named test declaration without model inference"
                    )
                continue
            self.registry_lookup_owner = _registry_lookup_owner(
                str(self.unresolved_requirement.get("text") or ""),
                self.allowed_declarations,
            )
            if self.registry_lookup_owner:
                self.chunk_plan.append({
                    "requirement_id": self.requirement_id,
                    "declaration_ids": [self.registry_lookup_owner],
                    "semantic_role": "behavior",
                    "reason": "Sole approved callable reading the registry constant",
                })
                if self.status_callback:
                    self.status_callback(
                        f"Resolved registry lookup requirement {self.requirement_id} "
                        "to its sole static reader"
                    )
                continue
            self.prior_failure_fingerprints: set[str] = set()
            for self.chunk_plan_attempt in range(1, 4):
                if self.status_callback:
                    self.strategy_reason = (
                        "initial semantic ownership decision"
                        if self.chunk_plan_attempt == 1
                        else (
                            "retrying with parser findings and the exact approved declaration IDs"
                            if self.chunk_plan_attempt == 2
                            else "escalating the same requirement to the strongest configured local ownership reasoner"
                        )
                    )
                    self.status_callback(
                        f"Resolving ambiguous requirement {self.requirement_id} ({self.unresolved_index}/{len(self.unresolved_requirements)}), strategy {self.chunk_plan_attempt}: {self.strategy_reason}"
                    )
                self.chunk_plan_response, self.chunk_plan_timing = _deps._query_stage(
                    self.requirement_stage,
                    selected_model=_deps._focused_repair_model(
                        self.selected_model, self.chunk_plan_attempt
                    ),
                    settings=self.settings,
                    timeout=self.timeout,
                    suffix=self.requirement_feedback,
                )
                self.resolved_assignment, self.requirement_errors = (
                    _deps.parse_project_edit_chunk_plan(
                        self.chunk_plan_response, stage=self.requirement_stage
                    )
                )
                if _is_file_scope_requirement(
                    str(self.unresolved_requirement.get("text") or "")
                ):
                    for assignment in self.resolved_assignment:
                        assignment["semantic_role"] = "structure"
                elif _is_module_constant_requirement(
                    str(self.unresolved_requirement.get("text") or "")
                ):
                    for assignment in self.resolved_assignment:
                        assignment["semantic_role"] = "constant"
                        _assign_module_constant_owner(assignment)
                elif _is_public_surface_requirement(
                    str(self.unresolved_requirement.get("text") or "")
                ):
                    for assignment in self.resolved_assignment:
                        assignment["semantic_role"] = "export"
                self.chunk_plan_timing.update(
                    {
                        "attempt": self.chunk_plan_attempt,
                        "owner": self.requirement_id,
                        "failure_fingerprint": _deps._checkpoint_hash(
                            self.requirement_errors
                        ),
                    }
                )
                self.timings.append(self.chunk_plan_timing)
                if not self.requirement_errors:
                    self.chunk_plan.extend(self.resolved_assignment)
                    break
                self.failure_fingerprint = _deps._checkpoint_hash(
                    self.requirement_errors
                )
                if (
                    self.failure_fingerprint in self.prior_failure_fingerprints
                    and self.status_callback
                ):
                    self.status_callback(
                        f"Ownership failure for {self.requirement_id} repeated unchanged; discarding the equivalent retry path and changing strategy"
                    )
                self.prior_failure_fingerprints.add(self.failure_fingerprint)
                if len(self.allowed_declarations) == 1:
                    self.sole_owner = self.allowed_declarations[0]
                    self.resolved_assignment = [
                        {
                            "requirement_id": self.requirement_id,
                            "semantic_role": str(
                                self.unresolved_requirement.get("semantic_role")
                                or "behavior"
                            ),
                            "declaration_ids": [
                                str(self.sole_owner.get("declaration_id") or "")
                            ],
                            "depends_on": [],
                            "reason": "deterministic unique-owner recovery after the model returned an owner outside the approved manifest",
                        }
                    ]
                    self.chunk_plan.extend(self.resolved_assignment)
                    if self.status_callback:
                        self.status_callback(
                            f"Recovered {self.requirement_id} without inventing a target: the approved manifest contains exactly one declaration, {self.sole_owner.get('declaration_id')}={_deps.Path(str(self.sole_owner.get('path') or '')).name}:{self.sole_owner.get('owner') or '<module>'}"
                        )
                    break
                if self.status_callback:
                    self.status_callback(
                        f"Rejected ownership for {self.requirement_id} because it violated the approved manifest: "
                        + " | ".join(self.requirement_errors[:4])
                    )
                self.requirement_feedback = (
                    "\n\nResolve this one requirement only. The prior decision failed:\n- "
                    + "\n- ".join(self.requirement_errors[:6])
                    + "\nUse only these exact declaration IDs: "
                    + ", ".join(
                        (
                            str(item.get("declaration_id") or "")
                            for item in self.allowed_declarations
                        )
                    )
                    + ". Do not copy an example ID or create a new ID."
                )
            else:
                self.unresolved_plan_failures.append(
                    f"{self.requirement_id}: " + " | ".join(self.requirement_errors[:4])
                )
        recovered_ids = _recover_unique_callable_owner_assignments(
            self.chunk_plan,
            list((self.chunk_plan_stage.metadata or {}).get("declarations", [])),
            {str(row.get('id') or row.get('requirement_id') or ''):str(row.get('text') or '') for row in self.requirement_ledger},
        )
        if self.status_callback:
            for requirement_id in recovered_ids:
                self.status_callback(
                    f"Recovered {requirement_id} from module-only behavior ownership "
                    "to the file's unique approved callable owner."
                )
        self.required_ids = {
            str(item.get("id") or item.get("requirement_id") or "")
            for item in self.requirement_ledger
        }
        self.planned_ids = {
            str(item.get("requirement_id") or "") for item in self.chunk_plan
        }
        self.missing_plan_ids = sorted(self.required_ids - self.planned_ids)
        if self.unresolved_plan_failures or self.missing_plan_ids:
            self.chunk_plan_errors = list(self.unresolved_plan_failures)
            if self.missing_plan_ids:
                self.chunk_plan_errors.append(
                    "Implementation plan omitted requirement IDs: "
                    + ", ".join(self.missing_plan_ids)
                )
            raise _WorkflowReturn(
                _deps.ProjectEditWorkflowResult(
                    ok=False,
                    status="plan_resolution_failed",
                    errors=self.chunk_plan_errors,
                    timings=self.timings,
                )
            )
        if self.status_callback and self.chunk_plan:
            self.declaration_names = {
                str(
                    item.get("declaration_id") or ""
                ): f"{_deps.Path(str(item.get('path') or '')).name}:{item.get('owner') or '<module>'}"
                for item in (self.chunk_plan_stage.metadata or {}).get(
                    "declarations", []
                )
            }
            self.status_callback(
                f"Accepted chunk ownership plan ({len(self.chunk_plan)} resolved assignments): "
                + "; ".join(
                    (
                        f"{assignment['requirement_id']}->"
                        + ",".join(
                            (
                                self.declaration_names.get(owner, owner)
                                for owner in assignment.get("declaration_ids") or []
                            )
                        )
                        for assignment in self.chunk_plan
                    )
                )
            )
        if self.early_cached_approval:
            self.implementation_plan = dict(
                self.early_cached_approval["implementation_plan"]
            )
            self.manifest = [
                dict(item) for item in self.early_cached_approval.get("manifest", [])
            ]
            self.requirement_ledger = [
                dict(item)
                for item in self.early_cached_approval.get("requirement_ledger", [])
            ]
            self.chunk_plan = [
                dict(item) for item in self.early_cached_approval.get("assignments", [])
            ]
        else:
            self.implementation_plan = _deps.build_user_visible_implementation_plan(
                self.manifest,
                self.requirement_ledger,
                self.chunk_plan,
                plan=self.plan,
                grounding_packet=self.preplan_grounding,
            )

    def _normalize_plan_scope_and_rank_evidence(self) -> None:
        from .plan_requirement_role_normalization_service import normalize_plan_requirement_roles
        self.implementation_plan=normalize_plan_requirement_roles(self.implementation_plan)
        self.evidence_started = _deps.time.perf_counter()
        self.unresolved_plan_evidence: list[str] = []
        self.planned_owner_names = {
            str(chunk.get("owner") or "").rsplit(".", 1)[-1]
            for chunk in self.implementation_plan.get("chunks") or []
            if str(chunk.get("owner") or "") != "<module>"
        }
        self.method_contract_errors: list[str] = []
        from tech_connector.services.file_scope_requirement_service import (
            references_active_editor_context,
        )

        active_file_new_callable = bool(
            references_active_editor_context(self.user_prompt)
            and _deps.re.search(
                r"\b(?:new\s+)?(?:function|method|class|helper)\b",
                self.user_prompt,
                flags=_deps.re.IGNORECASE,
            )
        )
        self.internal_adapter_evidence_required = bool(
            _deps.re.search(
                "\\b(?:internal|existing|project|our)\\s+(?:[A-Za-z0-9_.+-]+\\s+){0,6}(?:adapter|bridge|capability|function|method|api|tool|service)s?\\b|\\b(?:internal|existing|project|our)\\b[^.!?\\n]{0,120}\\b(?:[A-Z][A-Za-z0-9_]*?(?:Adapter|Bridge)|capability|function|method|api|tool|service)\\b|\\bthrough\\s+(?:the\\s+)?(?:internal|existing|project)\\s+(?:[A-Za-z0-9_.+-]+\\s+){0,4}(?:adapter|bridge)\\b|\\bour\\b[^,.;]{0,80}\\b(?:function|method|api|tool|service)\\b|\\b(?:without|rather\\s+than|instead\\s+of)\\s+importing\\s+(?:maya\\.cmds|unreal|bpy|pyfbsdk)\\b",
                self.user_prompt,
                flags=_deps.re.IGNORECASE,
            )
        ) and not active_file_new_callable and not _is_local_documentation_request(
            self.user_prompt
        )
        self.evidence_project_root = (
            _deps.Path(__file__).resolve().parents[2]
            if self.internal_adapter_evidence_required
            else self.root
        )
        if self.status_callback:
            self.status_callback(
                f"Evidence scope: {self.evidence_project_root} (internal_adapter_contract={self.internal_adapter_evidence_required})"
            )

        def _evidence_strength_rank(
            item: _deps.Mapping[str, _deps.Any],
        ) -> tuple[int, str]:
            if bool(item.get("selected_for_generation")):
                priority = 0
            elif bool(item.get("dependency_for_selected")):
                priority = 1
            elif bool(item.get("authoritative_signature")):
                priority = 2
            elif str(item.get("provider") or "") == "official_public_api_research":
                priority = 3
            elif str(item.get("confidence") or "") == "exact":
                priority = 4
            elif "usage" in str(item.get("provider") or ""):
                priority = 6
            else:
                priority = 5
            return (
                priority,
                str(item.get("qualified_name") or item.get("name") or "").casefold(),
            )

        self._evidence_strength_rank = _evidence_strength_rank

        self.explicit_delegation_spec = (
            _deps._explicit_cross_file_delegation_spec(self.user_prompt)
        )

        def _requires_callable_evidence(text: str) -> bool:
            lowered_text = text.casefold()
            if self.explicit_delegation_spec is not None:
                return False
            if _is_active_file_local_host_edit(
                self.user_prompt, self.active_path or ""
            ):
                return False
            if _is_local_documentation_request(text):
                return False
            if _is_local_dcc_owner_clause(
                text,
                {
                    str(item.get("owner") or "").rsplit(".", 1)[-1].casefold()
                    for item in (self.chunk_plan_stage.metadata or {}).get(
                        "declarations", []
                    )
                    if isinstance(item, _deps.Mapping)
                    and str(item.get("owner") or "") not in {"", "<module>"}
                },
            ):
                return False
            if _deps.re.search(
                "\\b[A-Z][A-Za-z0-9_]*\\s+must\\s+(?:expose|define|implement|provide)\\s+[a-z_][A-Za-z0-9_]*\\s*\\(",
                text,
            ):
                return False
            if _deps.re.match(
                r"^\s*(?:in\s+\S+\s+)?imports?\b",
                text,
                flags=_deps.re.IGNORECASE,
            ):
                return False
            qualified_call_roots = {
                root.casefold()
                for root in _deps.re.findall(
                    r"\b([A-Za-z_][A-Za-z0-9_]*)"
                    r"(?:\.[A-Za-z_][A-Za-z0-9_]*)+\s*\(",
                    text,
                )
            }
            standard_or_local_roots = {
                "ast",
                "collections",
                "dataclasses",
                "datetime",
                "functools",
                "itertools",
                "json",
                "math",
                "os",
                "pathlib",
                "re",
                "sys",
                "time",
                "typing",
            }
            standard_or_local_roots.update(
                str(item.get("owner") or "").rsplit(".", 1)[-1].casefold()
                for item in (self.chunk_plan_stage.metadata or {}).get(
                    "declarations", []
                )
                if isinstance(item, _deps.Mapping)
                and str(item.get("owner") or "") not in {"", "<module>"}
            )
            explicit_external_surface = bool(
                _deps.re.search(
                    r"\b(?:API|adapter|bridge|transport|worker|thread|callback|"
                    r"signal|unreal|maya|blender|motionbuilder|bpy|pyfbsdk|"
                    r"PySide|PyQt|Qt|import|export)\b",
                    text,
                    flags=_deps.re.IGNORECASE,
                )
            )
            if (
                qualified_call_roots
                and qualified_call_roots <= standard_or_local_roots
                and not explicit_external_surface
            ):
                return False
            return bool(
                _deps.re.search(
                    "\\b(?:API|adapter|bridge|transport|worker|thread|callback|signal|unreal|maya|blender|motionbuilder|bpy|pyfbsdk|PySide|PyQt|Qt|import|export)\\b",
                    text,
                    flags=_deps.re.IGNORECASE,
                )
                or _deps.re.search(
                    "\\b(?:through|via|using)\\b[^.!?\\n]{0,100}\\b(?:client|dependency|factory|library|manager|module|package)\\b",
                    text,
                    flags=_deps.re.IGNORECASE,
                )
                or _deps.re.search(
                    "\\b[A-Za-z_][A-Za-z0-9_]*(?:\\.[A-Za-z_][A-Za-z0-9_]*)+\\s*\\(",
                    text,
                )
            )

        self._requires_callable_evidence = _requires_callable_evidence

        def _complete_callable_evidence(item: _deps.Mapping[str, _deps.Any]) -> bool:
            """Reject truncated callable signatures before planning can select them."""
            if str(item.get("access_kind") or "").casefold() == "property":
                return bool(str(item.get("signature") or "").strip())
            if str(item.get("kind") or "").casefold() in {"class", "module"}:
                return bool(str(item.get("signature") or "").strip())
            signature = " ".join(str(item.get("signature") or "").split())
            if signature.startswith("def "):
                signature = signature[4:]
            opening = signature.find("(")
            if opening <= 0:
                return False
            depth = 0
            closing = -1
            for index, character in enumerate(signature[opening:], start=opening):
                if character == "(":
                    depth += 1
                elif character == ")":
                    depth -= 1
                    if depth == 0:
                        closing = index
                        break
                if depth < 0:
                    return False
            if closing < 0 or depth != 0:
                return False
            suffix = signature[closing + 1 :].strip().rstrip(":").strip()
            return not suffix or suffix.startswith("->")

        self._complete_callable_evidence = _complete_callable_evidence
        self.indexed_requested_base_records = (
            _deps._indexed_requested_base_owner_records(self.user_prompt, self.root)
        )
