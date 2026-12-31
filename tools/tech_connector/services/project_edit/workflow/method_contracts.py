"""Build and validate method tasks for the current class in an edit workflow."""
from __future__ import annotations

from tech_connector.services import project_edit_workflow_runner_dependencies as _deps


def _apply_prompt_signatures(workflow: _deps.Any) -> None:
    workflow.method_requirement_text = ".\n".join(
        (
            str(requirement.get("text") or "")
            for requirement in workflow.plan_chunk.get("requirements") or []
            if isinstance(requirement, dict)
        )
    )
    workflow.existing_callable_signatures = [
        str(signature)
        for signature in workflow.declaration_contract.get("callable_signatures")
        or []
    ]
    workflow.existing_callable_names = {
        match.group(1)
        for signature in workflow.existing_callable_signatures
        for match in [
            _deps.re.search("\\bdef\\s+([a-z_][A-Za-z0-9_]*)\\s*\\(", signature)
        ]
        if match
    }
    workflow.prompt_callable_signatures = [
        "def "
        + method_name
        + (
            arguments
            if _deps.re.match("\\(\\s*(?:self|cls)\\b", arguments)
            else "(self"
            + (
                ", " + arguments[1:-1].strip()
                if arguments[1:-1].strip()
                else ""
            )
            + ")"
        )
        + (f" -> {return_type.strip()}" if return_type.strip() else "")
        for method_name, arguments, return_type in _deps.re.findall(
            "\\b([a-z_][A-Za-z0-9_]*)(\\((?:[^()]|\\([^()]*\\))*\\))\\s*(?:->\\s*([^.;\\n]+))?",
            workflow.method_requirement_text,
        )
        if method_name.casefold()
        not in {"callable", "sequence", "tuple", "dict", "list", "set"}
        and method_name not in workflow.existing_callable_names
        and not (
            _deps.re.search(
                rf"\.[ \t]*{_deps.re.escape(method_name)}\s*\(",
                workflow.method_requirement_text,
            )
            and not _deps.re.search(
                rf"\b{_deps.re.escape(workflow.owner_name)}\s*\.\s*"
                rf"{_deps.re.escape(method_name)}\s*\(",
                workflow.method_requirement_text,
            )
        )
        and (
            not (
                method_name.casefold().endswith("_callback")
                and (
                    not _deps.re.search(
                        f"\\b{_deps.re.escape(workflow.owner_name)}\\.{_deps.re.escape(method_name)}\\s*\\(|\\b(?:method|function|callable)\\s+(?:named\\s+)?{_deps.re.escape(method_name)}\\b|\\b(?:implement|define|add)\\s+{_deps.re.escape(method_name)}\\s+method\\b",
                        workflow.method_requirement_text,
                        flags=_deps.re.IGNORECASE,
                    )
                )
            )
        )
    ]
    if workflow.prompt_callable_signatures:
        workflow.existing_callable_signatures = list(
            dict.fromkeys(
                [
                    *workflow.existing_callable_signatures,
                    *workflow.prompt_callable_signatures,
                ]
            )
        )
        workflow.declaration_contract["callable_signatures"] = (
            workflow.existing_callable_signatures
        )
        workflow.declaration_contract["required_methods"] = list(
            dict.fromkeys(
                [
                    *[
                        str(value)
                        for value in workflow.declaration_contract.get(
                            "required_methods", []
                        )
                    ],
                    *[
                        match.group(1)
                        for signature in workflow.prompt_callable_signatures
                        for match in [
                            _deps.re.search(
                                "\\bdef\\s+([a-z_][A-Za-z0-9_]*)\\s*\\(",
                                signature,
                            )
                        ]
                        if match
                    ],
                ]
            )
        )
        workflow.plan_chunk["declaration_contract"] = workflow.declaration_contract
        workflow.existing_method_tasks = {
            str(item.get("name") or ""): dict(item)
            for item in workflow.plan_chunk.get("method_tasks") or []
            if isinstance(item, _deps.Mapping) and str(item.get("name") or "")
        }
        workflow.requirement_rows = [
            item
            for item in workflow.plan_chunk.get("requirements") or []
            if isinstance(item, _deps.Mapping)
        ]
        workflow.mechanics_by_requirement = {
            str(item.get("requirement_id") or ""): list(item.get("steps") or [])
            for item in workflow.plan_chunk.get("implementation_mechanics") or []
            if isinstance(item, _deps.Mapping)
        }
        workflow.validations_by_requirement = {
            str(item.get("requirement_id") or ""): list(
                item.get("checks") or []
            )
            for item in workflow.plan_chunk.get("validation_cases") or []
            if isinstance(item, _deps.Mapping)
        }
        for workflow.signature in workflow.prompt_callable_signatures:
            workflow.method_match = _deps.re.search(
                "\\bdef\\s+([a-z_][A-Za-z0-9_]*)\\s*\\(", workflow.signature
            )
            if not workflow.method_match:
                continue
            workflow.method_name = workflow.method_match.group(1)
            if workflow.method_name in workflow.existing_method_tasks:
                continue
            workflow.behavior_ids = [
                str(item.get("id") or item.get("requirement_id") or "")
                for item in workflow.requirement_rows
                if _deps.re.search(
                    f"(?<![.\\w]){_deps.re.escape(workflow.method_name)}\\s*\\(",
                    str(item.get("text") or ""),
                )
            ]
            workflow.existing_method_tasks[workflow.method_name] = {
                "name": workflow.method_name,
                "signature": workflow.signature,
                "behavior_ids": workflow.behavior_ids,
                "requirement_ids": workflow.behavior_ids,
                "responsibility": f"Implement the exact requested behavior assigned to {workflow.method_name} without placeholders.",
                "implementation_mechanics": list(
                    dict.fromkeys(
                        (
                            step
                            for requirement_id in workflow.behavior_ids
                            for step in workflow.mechanics_by_requirement.get(
                                requirement_id, []
                            )
                        )
                    )
                ),
                "validation_cases": list(
                    dict.fromkeys(
                        (
                            check
                            for requirement_id in workflow.behavior_ids
                            for check in workflow.validations_by_requirement.get(
                                requirement_id, []
                            )
                        )
                    )
                ),
            }
        workflow.plan_chunk["method_tasks"] = list(
            workflow.existing_method_tasks.values()
        )
    workflow.plan_chunk["method_tasks"] = [
        {
            **dict(task),
            "behavior_ids": [
                str(value)
                for value in task.get("requirement_ids") or []
                if str(value)
            ],
        }
        for task in workflow.plan_chunk.get("method_tasks") or []
        if isinstance(task, _deps.Mapping)
    ]


def _identify_handler_methods(workflow: _deps.Any) -> None:
    workflow.behavior_rows = [
        {"id": f"B{index:02d}", "text": clause}
        for index, clause in enumerate(workflow.behavior_clauses, start=1)
    ]
    workflow.connected_handler_groups = _deps.re.findall(
        "\\bto\\s+(?:self\\.)?([a-z_][A-Za-z0-9_]*)(?:\\s+and\\s+(?:self\\.)?([a-z_][A-Za-z0-9_]*))?",
        workflow.method_requirement_text,
        flags=_deps.re.IGNORECASE,
    )
    workflow.explicit_method_names = list(
        dict.fromkeys(
            [
                *_deps.re.findall(
                    "\\b(?:implement|define|add|create|expose)\\s+(?:the\\s+)?([a-z_][A-Za-z0-9_]*)(?=\\s*(?:\\(|method\\b|with\\b|during\\b|that\\b))",
                    workflow.method_requirement_text,
                    flags=_deps.re.IGNORECASE,
                ),
                *_deps.re.findall(
                    "\\b(?:connect|wire)\\b[^\\n.;]{0,160}?\\bto\\s+(?:self\\.)?([a-z_][A-Za-z0-9_]*)\\b",
                    workflow.method_requirement_text,
                    flags=_deps.re.IGNORECASE,
                ),
                *_deps.re.findall(
                    "\\b(?:method|function|callable)\\s+(?:named\\s+)?([a-z_][A-Za-z0-9_]*)\\b",
                    workflow.method_requirement_text,
                    flags=_deps.re.IGNORECASE,
                ),
                *[
                    handler
                    for handler_group in workflow.connected_handler_groups
                    for handler in handler_group
                    if handler
                ],
            ]
        )
    )
    workflow.explicit_method_names = [
        name
        for name in workflow.explicit_method_names
        if name.casefold()
        not in {"a", "an", "asset", "class", "code", "module", "the", "widget"}
    ]
    workflow.approved_attributes = {
        str(attribute.get("name") or "")
        for attribute in workflow.declaration_contract.get("attributes") or []
        if isinstance(attribute, dict) and str(attribute.get("name") or "")
    }
    workflow.ui_suffixes = (
        "_push_button",
        "_tool_button",
        "_check_box",
        "_radio_button",
        "_button",
        "_checkbox",
        "_combobox",
        "_spinbox",
        "_action",
        "_combo",
        "_btn",
    )
    workflow.derived_handler_names: list[str] = []
    workflow.connection_pattern = _deps.re.compile(
        "\\b(?:connect|wire)\\s+(?:self\\.)?(?P<widget>[a-z_][A-Za-z0-9_]*)\\b(?P<body>.*?)(?=\\b(?:and\\s+)?(?:connect|wire)\\b|[.;]|$)",
        flags=_deps.re.IGNORECASE | _deps.re.DOTALL,
    )
    for workflow.connection_match in workflow.connection_pattern.finditer(
        workflow.method_requirement_text
    ):
        workflow.widget_name = workflow.connection_match.group("widget")
        if workflow.widget_name not in workflow.approved_attributes:
            continue
        workflow.connection_body = workflow.connection_match.group("body")
        if _deps.re.search(
            "\\bto\\s+(?:(?:the|a|an)\\s+)?(?:self\\.)?[a-z_][A-Za-z0-9_]*\\s*(?:\\(|method\\b)",
            workflow.connection_body,
            flags=_deps.re.IGNORECASE,
        ):
            continue
        workflow.stem = workflow.widget_name
        for workflow.suffix in workflow.ui_suffixes:
            if workflow.stem.casefold().endswith(workflow.suffix):
                workflow.stem = workflow.stem[: -len(workflow.suffix)]
                break
        workflow.stem = _deps.re.sub("[^A-Za-z0-9_]+", "_", workflow.stem).strip("_")
        if workflow.stem:
            workflow.derived_handler_names.append(f"_on_{workflow.stem}")
    workflow.explicit_method_names = list(
        dict.fromkeys(
            [*workflow.explicit_method_names, *workflow.derived_handler_names]
        )
    )
    if (
        not workflow.explicit_method_names
        and workflow.approved_attributes
        and _deps.re.search(
            "\\b(?:connect|wire)\\b",
            workflow.method_requirement_text,
            flags=_deps.re.IGNORECASE,
        )
    ):
        workflow.explicit_method_names = [
            f"_on_{stem}"
            for attribute_name in sorted(workflow.approved_attributes)
            for stem in [
                next(
                    (
                        attribute_name[: -len(suffix)]
                        for suffix in workflow.ui_suffixes
                        if attribute_name.casefold().endswith(suffix)
                    ),
                    "",
                )
            ]
            if stem
        ]


def _assign_explicit_methods(workflow: _deps.Any) -> None:
    workflow.constructor_markers = _deps.re.compile(
        "\\b(?:add|connect|construct|construction|dialog|layout|qcheckbox|qcombobox|qdialog|qdouble?spinbox|qlabel|qlineedit|qpushbutton|qwidget|signal|spinbox|widget)\\b",
        flags=_deps.re.IGNORECASE,
    )
    workflow.method_tasks: list[dict[str, _deps.Any]] = []
    workflow.signature_by_name = {
        match.group(1): str(signature)
        for signature in workflow.declaration_contract.get(
            "callable_signatures", []
        )
        for match in [
            _deps.re.search(
                "\\bdef\\s+([a-z_][A-Za-z0-9_]*)\\s*\\(", str(signature)
            )
        ]
        if match
    }
    workflow.constructor_ids = [
        row["id"]
        for row in workflow.behavior_rows
        if workflow.constructor_markers.search(row["text"])
        and (
            not any(
                (
                    name.casefold() in row["text"].casefold()
                    and _deps.re.search(
                        f"\\b(?:implement|define)\\s+{_deps.re.escape(name)}\\b",
                        row["text"],
                        flags=_deps.re.IGNORECASE,
                    )
                    for name in workflow.explicit_method_names
                )
            )
        )
    ]
    if workflow.constructor_ids:
        workflow.method_tasks.append(
            {
                "name": "__init__",
                "signature": workflow.signature_by_name.get(
                    "__init__", "def __init__(self, parent=None)"
                ),
                "behavior_ids": workflow.constructor_ids,
                "responsibility": "Construct the requested owner, widgets, layout, defaults, and signal connections.",
            }
        )
    workflow.non_constructor_ids = [
        row["id"]
        for row in workflow.behavior_rows
        if row["id"] not in set(workflow.constructor_ids)
    ]
    workflow.method_tokens = {
        method_name: {
            token
            for token in _deps.re.findall(
                "[a-z0-9]+", method_name.removeprefix("_on_").casefold()
            )
            if len(token) >= 3
        }
        for method_name in workflow.explicit_method_names
    }
    workflow.semantic_non_constructor_owners: dict[str, list[str]] = {
        method_name: [] for method_name in workflow.explicit_method_names
    }
    for workflow.behavior_id in workflow.non_constructor_ids:
        workflow.behavior_text = next(
            (
                row["text"]
                for row in workflow.behavior_rows
                if row["id"] == workflow.behavior_id
            )
        )
        workflow.behavior_tokens = set(
            _deps.re.findall("[a-z0-9]+", workflow.behavior_text.casefold())
        )
        workflow.ranked_methods = sorted(
            workflow.explicit_method_names,
            key=lambda method_name: (
                len(workflow.method_tokens[method_name] & workflow.behavior_tokens),
                -workflow.explicit_method_names.index(method_name),
            ),
            reverse=True,
        )
        workflow.semantic_non_constructor_owners[workflow.ranked_methods[0]].append(
            workflow.behavior_id
        )
    for workflow.index, workflow.method_name in enumerate(
        workflow.explicit_method_names
    ):
        workflow.owned_ids = [
            row["id"]
            for row in workflow.behavior_rows
            if workflow.method_name.casefold() in row["text"].casefold()
        ]
        workflow.owned_ids = list(
            dict.fromkeys(
                [
                    *workflow.owned_ids,
                    *workflow.semantic_non_constructor_owners.get(
                        workflow.method_name, []
                    ),
                ]
            )
        )
        if not workflow.owned_ids:
            workflow.owned_ids = workflow.constructor_ids[:1]
        workflow.method_tasks.append(
            {
                "name": workflow.method_name,
                "signature": workflow.signature_by_name.get(
                    workflow.method_name, f"def {workflow.method_name}(self)"
                ),
                "behavior_ids": workflow.owned_ids,
                "responsibility": f"Implement every explicitly requested behavior assigned to {workflow.method_name} without placeholders.",
            }
        )
    workflow.covered_ids = {
        behavior_id
        for method in workflow.method_tasks
        for behavior_id in method["behavior_ids"]
    }
    workflow.missing_ids = [
        row["id"]
        for row in workflow.behavior_rows
        if row["id"] not in workflow.covered_ids
    ]
    if workflow.missing_ids and workflow.method_tasks:
        workflow.method_tasks[-1]["behavior_ids"] = list(
            dict.fromkeys(
                [*workflow.method_tasks[-1]["behavior_ids"], *workflow.missing_ids]
            )
        )
    workflow.declaration_contract["required_methods"] = list(
        dict.fromkeys(
            [
                *[
                    str(value)
                    for value in workflow.declaration_contract.get(
                        "required_methods", []
                    )
                ],
                *workflow.explicit_method_names,
            ]
        )
    )
    workflow.declaration_contract["callable_signatures"] = list(
        dict.fromkeys(
            [
                *[
                    str(value)
                    for value in workflow.declaration_contract.get(
                        "callable_signatures", []
                    )
                ],
                *[method["signature"] for method in workflow.method_tasks],
            ]
        )
    )
    workflow.plan_chunk["declaration_contract"] = workflow.declaration_contract
    workflow.plan_chunk["method_tasks"] = workflow.method_tasks
    if workflow.status_callback:
        workflow.status_callback(
            f"Resolved explicit method contract deterministically for {workflow.plan_chunk.get('owner')}: "
            + ", ".join(
                (method["signature"] for method in workflow.method_tasks)
            )
        )


def _request_method_proposal(workflow: _deps.Any) -> None:
    workflow.method_plan_stage = _deps.ProjectEditPromptStage(
        key="class_method_contract",
        label="Designing method contract for "
        + str(workflow.plan_chunk.get("owner") or "class"),
        system_prompt="Design a concise internal Python class method contract, not code. Return JSON only. Assign every behavior ID to one or more exact method signatures. Use __init__ for construction, event handlers for event input, focused helpers for reusable operations, and cleanup methods for lifecycle restoration. Do not invent external APIs or omit any behavior ID. Worker-helper constructor parameters are infrastructure, not domain method parameters: never copy operation, *args, or **kwargs into the owning UI class operation. Derive that operation's inputs from the approved dependency callable contracts. Give each worker signal a distinct UI handler unless two signals have exactly the same payload contract.",
        user_prompt=_deps.json.dumps(
            {
                "owner": str(workflow.plan_chunk.get("owner") or ""),
                "base": str(workflow.declaration_contract.get("base") or ""),
                "behaviors": workflow.behavior_rows,
                "declaration_contract": workflow.declaration_contract,
                "approved_dependency_contracts": [
                    {
                        "owner": str(dependency_chunk.get("owner") or ""),
                        "callable_signatures": list(
                            (
                                dependency_chunk.get("declaration_contract")
                                or {}
                            ).get("callable_signatures")
                            or []
                        ),
                        "required_methods": list(
                            (
                                dependency_chunk.get("declaration_contract")
                                or {}
                            ).get("required_methods")
                            or []
                        ),
                    }
                    for dependency_id in workflow.plan_chunk.get("depends_on") or []
                    for dependency_chunk in workflow.implementation_plan.get(
                        "chunks", []
                    )
                    if isinstance(dependency_chunk, dict)
                    and str(dependency_chunk.get("chunk_id") or "")
                    == str(dependency_id)
                ],
                "verified_api_evidence": [
                    {
                        "name": str(item.get("name") or ""),
                        "signature": str(item.get("signature") or ""),
                    }
                    for item in workflow.plan_chunk.get("evidence") or []
                    if isinstance(item, dict)
                ],
                "output": {
                    "methods": [],
                    "method_fields": {
                        "name": "a concrete valid Python method identifier",
                        "signature": "a matching Python def signature",
                        "behavior_ids": "one or more IDs from behaviors",
                        "responsibility": "one concise executable responsibility",
                    },
                },
            },
            ensure_ascii=True,
            separators=(",", ":"),
        ),
        model_tier="local_reasoning",
        num_ctx=4096,
        num_predict=-1,
        timeout=60,
        no_progress_seconds=25,
        prefer_coder=True,
        coder_preference="standard",
        response_format="json",
    )
    workflow.method_response, workflow.method_timing = _deps._query_stage(
        workflow.method_plan_stage,
        selected_model=_deps._causal_repair_escalation_model(
            workflow.settings, workflow.selected_model
        ),
        settings=workflow.settings,
        timeout=workflow.timeout,
    )
    workflow.method_timing["owner"] = str(workflow.plan_chunk.get("owner") or "")
    workflow.timings.append(workflow.method_timing)
    try:
        workflow.method_payload = _deps.json.loads(workflow.method_response)
    except (TypeError, ValueError, _deps.json.JSONDecodeError):
        workflow.method_payload = {}
    workflow.method_rows = []
    if isinstance(workflow.method_payload, dict):
        workflow.method_rows = workflow.method_payload.get("methods") or []
        if not workflow.method_rows:
            for workflow.container_key in ("output", "plan", "contract", "result"):
                workflow.container = workflow.method_payload.get(workflow.container_key)
                if isinstance(workflow.container, dict) and workflow.container.get(
                    "methods"
                ):
                    workflow.method_rows = workflow.container.get("methods") or []
                    break
    elif isinstance(workflow.method_payload, list):
        workflow.method_rows = workflow.method_payload


def _validate_proposed_methods(workflow: _deps.Any) -> None:
    workflow.accepted_methods: list[dict[str, _deps.Any]] = []
    workflow.covered_behavior_ids: set[str] = set()
    workflow.valid_behavior_ids = {row["id"] for row in workflow.behavior_rows}
    for workflow.method in workflow.method_rows or []:
        if not isinstance(workflow.method, dict):
            continue
        workflow.method_name = str(workflow.method.get("name") or "").strip()
        workflow.signature = (
            str(workflow.method.get("signature") or "")
            .replace("\\n", "\n")
            .splitlines()[0]
            .strip()
            .rstrip(":")
        )
        workflow.raw_behavior_ids = workflow.method.get("behavior_ids") or []
        if isinstance(workflow.raw_behavior_ids, str):
            workflow.raw_behavior_ids = _deps.re.findall(
                "B\\d{2}", workflow.raw_behavior_ids
            )
        workflow.behavior_ids = [
            str(value)
            for value in workflow.raw_behavior_ids
            if str(value) in workflow.valid_behavior_ids
        ]
        if (
            not _deps.re.fullmatch("[A-Za-z_][A-Za-z0-9_]*", workflow.method_name)
            or not _deps.re.match(
                f"^def\\s+{_deps.re.escape(workflow.method_name)}\\s*\\(",
                workflow.signature,
            )
            or (not workflow.behavior_ids)
        ):
            continue
        workflow.accepted_methods.append(
            {
                "name": workflow.method_name,
                "signature": workflow.signature,
                "behavior_ids": list(dict.fromkeys(workflow.behavior_ids)),
                "responsibility": str(
                    workflow.method.get("responsibility") or ""
                ).strip(),
            }
        )
        workflow.covered_behavior_ids.update(workflow.behavior_ids)


def _apply_worker_contract(workflow: _deps.Any) -> None:
    workflow.worker_helpers = [
        helper
        for helper in workflow.declaration_contract.get("helper_declarations") or []
        if isinstance(helper, dict)
        and isinstance(helper.get("operation_protocol"), dict)
    ]
    workflow.worker_contract: dict[str, _deps.Any] = {}
    if workflow.worker_helpers and workflow.accepted_methods:
        workflow.worker_helper = workflow.worker_helpers[0]
        workflow.helper_signal_rows = [
            signal
            for signal in workflow.worker_helper.get("signals") or []
            if isinstance(signal, dict)
            and str(signal.get("name") or "").strip()
        ]

        def signal_terms(signal_name: str) -> set[str]:
            normalized = signal_name.casefold()
            if normalized in {
                "completion",
                "complete",
                "completed",
                "result",
                "success",
            }:
                return {
                    "completion",
                    "complete",
                    "completed",
                    "result",
                    "success",
                }
            if normalized in {"error", "failed", "failure", "exception"}:
                return {"error", "failed", "failure", "exception"}
            return {normalized}

        workflow.signal_terms = signal_terms
        workflow.ambiguous_signal_methods: list[dict[str, _deps.Any]] = []
        workflow.owner_signal_names = {
            str(signal.get("name") or "").casefold()
            for signal in workflow.declaration_contract.get("signals") or []
            if isinstance(signal, dict) and str(signal.get("name") or "")
        }
        for workflow.method in workflow.accepted_methods:
            workflow.matched_signal_groups = sum(
                (
                    any(
                        (
                            term in workflow.method["name"].casefold()
                            for term in workflow.signal_terms(
                                str(signal.get("name") or "")
                            )
                        )
                    )
                    for signal in workflow.helper_signal_rows
                )
            )
            workflow.emit_without_owner_signal = workflow.method[
                "name"
            ].casefold().startswith("emit_") and (
                not any(
                    (
                        signal_name in workflow.method["name"].casefold()
                        for signal_name in workflow.owner_signal_names
                    )
                )
            )
            if workflow.matched_signal_groups > 1 or workflow.emit_without_owner_signal:
                workflow.ambiguous_signal_methods.append(workflow.method)
        workflow.ambiguous_behavior_ids = list(
            dict.fromkeys(
                (
                    behavior_id
                    for method in workflow.ambiguous_signal_methods
                    for behavior_id in method.get("behavior_ids") or []
                )
            )
        )
        if workflow.ambiguous_signal_methods:
            workflow.accepted_methods = [
                method
                for method in workflow.accepted_methods
                if method not in workflow.ambiguous_signal_methods
            ]
        workflow.operation_candidates = [
            method
            for method in workflow.accepted_methods
            if method["name"] not in {"__init__"}
            and _deps.re.search(
                "(?:execute|run|perform|process|work|operation|background|worker)",
                method["name"],
                flags=_deps.re.IGNORECASE,
            )
            and (
                not _deps.re.search(
                    "(?:complete|result|success|error|fail|finish|handle|emit)",
                    method["name"],
                    flags=_deps.re.IGNORECASE,
                )
            )
            and (not method["name"].casefold().startswith(("on_", "handle_")))
            and (
                not _deps.re.search(
                    "(?:clicked|triggered|pressed|released|toggled|create.*worker|worker.*create)",
                    method["name"],
                    flags=_deps.re.IGNORECASE,
                )
            )
        ]
        if workflow.operation_candidates:
            workflow.operation_method = workflow.operation_candidates[0]
            workflow.operation_method["signature"] = (
                _deps.re.sub(
                    "\\s*->\\s*[^:]+$", "", workflow.operation_method["signature"]
                )
                + " -> object"
            )
            workflow.operation_method["responsibility"] = (
                "Execute only the approved blocking operation in the worker thread, return its result payload, never mutate UI-owned widgets, and let exceptions propagate to the worker error boundary."
            )
            workflow.worker_contract["operation_method"] = workflow.operation_method[
                "name"
            ]
            workflow.worker_contract["operation_source"] = "owner_method"
        else:
            workflow.worker_contract["operation_source"] = (
                "approved_dependency_callable"
            )
        workflow.signal_handlers: list[dict[str, _deps.Any]] = []
        workflow.assigned_handler_names: set[str] = set()
        workflow.behavior_text_by_id = {
            row["id"]: str(row.get("text") or "") for row in workflow.behavior_rows
        }
        for workflow.signal in workflow.helper_signal_rows:
            if not isinstance(workflow.signal, dict):
                continue
            workflow.signal_name = str(workflow.signal.get("name") or "").strip()
            workflow.argument_types = [
                str(value or "object")
                for value in workflow.signal.get("arguments") or []
            ]
            if not workflow.signal_name:
                continue
            workflow.current_signal_terms = workflow.signal_terms(workflow.signal_name)
            workflow.handler = next(
                (
                    method
                    for method in workflow.accepted_methods
                    if any(
                        (
                            term in method["name"].casefold()
                            for term in workflow.current_signal_terms
                        )
                    )
                    and method["name"] not in workflow.assigned_handler_names
                    and (
                        method["name"]
                        != workflow.worker_contract.get("operation_method")
                    )
                ),
                None,
            )
            workflow.relevant_behavior_ids = [
                behavior_id
                for behavior_id, behavior_text in workflow.behavior_text_by_id.items()
                if any(
                    (
                        _deps.re.search(
                            f"\\b{_deps.re.escape(term)}\\w*\\b",
                            behavior_text,
                            flags=_deps.re.IGNORECASE,
                        )
                        for term in workflow.current_signal_terms
                    )
                )
            ]
            if workflow.handler is None:
                workflow.handler_name = f"handle_{workflow.signal_name}"
                workflow.existing_names = {
                    method["name"] for method in workflow.accepted_methods
                }
                workflow.suffix = 2
                while workflow.handler_name in workflow.existing_names:
                    workflow.handler_name = (
                        f"handle_{workflow.signal_name}_{workflow.suffix}"
                    )
                    workflow.suffix += 1
                workflow.handler = {
                    "name": workflow.handler_name,
                    "signature": "",
                    "behavior_ids": workflow.relevant_behavior_ids
                    or [workflow.behavior_rows[0]["id"]],
                    "responsibility": "",
                }
                workflow.accepted_methods.append(workflow.handler)
            workflow.parameter_names = []
            for workflow.argument_index, workflow.argument_type in enumerate(
                workflow.argument_types
            ):
                if (
                    workflow.signal_name.casefold()
                    in {"error", "failed", "failure", "exception"}
                    and workflow.argument_index == 0
                ):
                    workflow.parameter_name = "message"
                elif workflow.argument_index == 0:
                    workflow.parameter_name = "result"
                else:
                    workflow.parameter_name = f"value_{workflow.argument_index + 1}"
                workflow.parameter_names.append(
                    f"{workflow.parameter_name}: {workflow.argument_type}"
                )
            workflow.parameters = ", ".join(["self", *workflow.parameter_names])
            workflow.handler["signature"] = (
                f"def {workflow.handler['name']}({workflow.parameters}) -> None"
            )
            workflow.handler["responsibility"] = (
                f"Handle the worker `{workflow.signal_name}` payload on the UI thread and update only UI-owned presentation state."
            )
            workflow.handler["behavior_ids"] = list(
                dict.fromkeys(
                    [
                        *workflow.handler.get("behavior_ids", []),
                        *workflow.relevant_behavior_ids,
                        *workflow.ambiguous_behavior_ids,
                    ]
                )
            )
            workflow.covered_behavior_ids.update(workflow.handler["behavior_ids"])
            workflow.assigned_handler_names.add(workflow.handler["name"])
            workflow.signal_handlers.append(
                {
                    "signal": workflow.signal_name,
                    "handler": workflow.handler["name"],
                    "argument_types": workflow.argument_types,
                }
            )
        workflow.worker_contract.update(
            {
                "helper_owner": str(workflow.worker_helper.get("owner") or ""),
                "signal_handlers": workflow.signal_handlers,
                "ui_updates_only_in_handlers": True,
            }
        )
        workflow.declaration_contract["worker_contract"] = workflow.worker_contract
