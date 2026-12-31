"""Summarize validation errors and relevant source excerpts for the next edit."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.source.approved_changes import (
    _MAX_CONTEXT_CHARS,
)


def summarize_validation_errors(
    changes: list[dict[str, Any]], errors: list[Any], request_prompt: str = "",
) -> str:
    """Keep actionable validation feedback ahead of bounded prior source."""

    def compact_error(message: str, limit: int) -> str:
        if len(message) <= limit:
            return message
        marker = "\n...[validation detail omitted]...\n"
        head = min(180, max(40, limit // 3))
        tail = limit - head - len(marker)
        return message[:head] + marker + message[-tail:]

    messages = [str(error) for error in errors[:4]]
    guidance = [
        "Repair the proposal. Include action/path/new_content for every returned "
        "change. Omitted previously proposed files are retained and revalidated. "
        "Edits to other symbols, imports and distinct anchors in the same file are retained too.",
    ]
    combined = "\n".join(messages).casefold()
    if "'dict' object has no attribute" in combined:
        guidance.append(
            "A generated test fake used a dict where production expects object "
            "attributes. Keep the production attribute-based API; change the test "
            "fake to an object with those attributes (import SimpleNamespace from "
            "types, not unittest.mock)."
        )
    if "'bool' object is not callable" in combined and "select_get" in combined:
        guidance.append(
            "The test fake made select_get a boolean, but production calls "
            "select_get(). Define a select_get method on the fake that returns "
            "the selection boolean; preserve the production call."
        )
    if "unsupported operand type(s) for |" in combined:
        guidance.append(
            "The disposable Python runtime cannot evaluate that union type "
            "annotation. In the generated file, use typing.Union/Optional or "
            "postponed annotations compatible with the runtime; do not change "
            "production behavior to mask a test-annotation error."
        )
    if "fixture variables never consumed" in combined:
        guidance.append(
            "Pass each constructed fixture collection into the edited function "
            "and assert its returned value; unused fixture setup is not proof."
        )
    if "explicitly invalid boolean inputs are not proven rejected" in combined:
        guidance.append(
            "The implementation must explicitly reject bool before numeric "
            "conversion because bool is an int subclass. Test True and False "
            "with assertRaises(ValueError)."
        )
        for change in changes:
            if change.get("action") != "replace_symbol":
                continue
            try:
                parsed = ast.parse(str(change.get("new_content") or ""))
            except SyntaxError:
                continue
            if len(parsed.body) != 1 or not isinstance(parsed.body[0], ast.FunctionDef):
                continue
            function = parsed.body[0]
            arguments = [*function.args.posonlyargs, *function.args.args]
            if len(arguments) == 1:
                argument = arguments[0].arg
                guidance.append(
                    f"In {function.name}, add `if isinstance({argument}, bool): "
                    "raise ValueError(...)` before comparisons or conversion. "
                    "Return a changed owner callable; resending the previous "
                    "function cannot pass this check."
                )
                break
    if "undefined names" in combined and re.search(r"\bmath\b", combined):
        guidance.append(
            "The production callable refers to math without importing it. "
            "Add an ensure_import change on the owner path with "
            "target_symbol `math` and new_content `import math`, or put "
            "`import math` inside that callable. "
            "Importing math only in the test file does not define it for production."
        )
    if "undefined names" in combined and re.search(r"\b(?:union|optional)\b", combined):
        guidance.append(
            "The edited owner uses Union or Optional annotations without "
            "defining those names. For one typing name, use an ensure_import "
            "change on the approved owner module with target_symbol `typing` "
            "and new_content `Union` or `Optional`; that creates a from-import. "
            "Alternatively use an annotation that needs no typing "
            "name. A test-file import cannot fix an owner-module NameError."
        )
    if "undefined names" in combined and not re.search(
        r"\b(?:math|union|optional)\b", combined,
    ):
        guidance.append(
            "A named type or helper is absent from the approved owner source. "
            "Do not import an invented type. Use an available runtime-safe "
            "annotation such as list[object] when the input is a sequence, "
            "and define fake input objects only in the approved test file."
        )
    if "split text is not stripped after splitting" in combined:
        guidance.append(
            "Calling value.strip().split(':') only trims the outside of the "
            "whole input. Normalize the split segments themselves before any "
            "validation, for example parts = [part.strip() for part in "
            "value.split(':')]. Validate and return those normalized parts. "
            "Test whitespace on both sides of the separator and reject blank "
            "segments after trimming when the task requires nonempty parts."
        )
    if "empty split segment is not rejected" in combined:
        guidance.append(
            "Checking only the number of split parts does not reject an empty "
            "part. After trimming, reject any blank part, for example "
            "if not all(parts): raise ValueError('empty segment'). Test both "
            "':operation' and 'host:' (including whitespace-only parts)."
        )
    if "no module named 'bpy" in combined or "no module named 'maya" in combined:
        guidance.append(
            "The host DCC SDK is unavailable in disposable unit tests. Do not "
            "import host SDK types into the generated test; define a small fake "
            "object with the production function's required attributes instead."
        )
    if "unicodeescape" in combined or "truncated \\uxxxxxxxx" in combined:
        guidance.append(
            "Correct Python string escaping in the generated test, especially "
            "Windows backslash paths. Build the backslash input with chr(92) "
            "inside the Python test to avoid JSON/Python double escaping; do "
            "not change production behavior to mask a test-source syntax error."
        )
    if "unexpected character after line continuation character" in combined:
        guidance.append(
            "The proposed Python source contains a bare backslash outside a "
            "string. Check the reported line, write a valid Python string "
            "literal, and JSON-encode new_content exactly once. Preserve the "
            "intended path-normalization behavior."
        )
    if "python syntax validation failed" in combined:
        guidance.append(
            "Fix the indicated Python syntax error in the generated file. "
            "Return complete corrected source for that approved path; do not "
            "substitute prose or omit the required test file."
        )
    if "line exceeds 100 characters" in combined:
        guidance.append(
            "Shorten the offending Python source line below 100 characters. "
            "Use short relative test paths and separate assignments; avoid "
            "long escaped Windows path literals in test fixtures."
        )
    if "eof while scanning triple-quoted string literal" in combined:
        guidance.append(
            "The proposed Python function has an unclosed triple-quoted "
            "docstring or string. Return a complete function with balanced "
            "quotes; do not replace executable code with prose."
        )
    if "ran 0 tests" in combined:
        guidance.append(
            "The generated test file did not provide discoverable behavioral "
            "proof. Include a unittest.TestCase with a test_* method that "
            "imports and calls the edited function."
        )
    if "assertionerror" in combined or "assertion failed" in combined:
        guidance.append(
            "A generated test assertion failed. Compare its expected output "
            "with the user's stated rule and the actual output before changing "
            "production code. If the expected value contradicts the request, "
            "correct the test expectation; otherwise repair the implementation. "
            "Return the corrected approved file and rerun the same behavior."
        )
    if "valueerror not raised" in combined and re.search(
        r"\b(?:trim|strip)\b", request_prompt, flags=re.I,
    ):
        guidance.append(
            "The request says to trim input. A generated test must not expect "
            "ValueError merely because an otherwise valid input has surrounding "
            "whitespace. Normalize first, then apply the requested validity "
            "checks. Correct that test expectation if whitespace is its only "
            "reason for rejection; keep tests for genuinely invalid inputs."
        )
    if "behavior-changing work requires a focused test file" in combined:
        guidance.append(
            "The proposal omitted the required test artifact. Keep the owner "
            "edit and add a separate create change for the approved test path; "
            "its complete source must contain a unittest.TestCase with a "
            "test_* method covering the requested behavior."
        )
    if "imported callable members do not exist" in combined:
        guidance.append(
            "An imported callable or class is absent from the approved project "
            "source. Preserve the exact original function/class declaration name "
            "in the owner edit. Do not invent an SDK or project symbol. Import "
            "only the existing owner callable under test, and define any small "
            "input fake locally in the approved test file."
        )
        for change in changes:
            path = Path(str(change.get("path") or ""))
            symbol = str(change.get("target_symbol") or "")
            if path.name.startswith("test_") or not symbol.isidentifier():
                continue
            module = ".".join(path.with_suffix("").parts)
            guidance.append(
                f"The approved owner import is `from {module} import {symbol}`. "
                "Use that exact import in the test."
            )
            break
    if "capability gap: imported calls lack" in combined or "invalid imported symbol" in combined:
        guidance.append(
            "The disposable test must import only the edited owner callable "
            "using its project-root package path, for example `from "
            "substance_painter_tools.texture_sets import "
            "enabled_texture_set_names`. Define fake input objects inside the "
            "test file; do not import them from the owner module or use a "
            "relative parent import."
        )
    if "fake_objects" in combined or "mathutils" in combined:
        guidance.append(
            "Do not import invented fake_objects modules or a host-only DCC "
            "SDK for this pure-Python test. Define a tiny fake class in the "
            "approved test file with only the attributes or methods the owner "
            "actually reads."
        )
    payload = {
        "instruction": " ".join(guidance),
        "validation_errors": [compact_error(message, 850) for message in messages],
        "rejected_proposal": (
            [
                {
                    key: change[key]
                    for key in ("action", "path", "target_symbol")
                    if key in change
                }
                for change in changes
            ]
            if "explicitly invalid boolean inputs are not proven rejected" in combined
            else changes
        ),
    }
    serialized = json.dumps(payload, ensure_ascii=False)
    if len(serialized) <= _MAX_CONTEXT_CHARS:
        return serialized
    # Slicing serialized JSON can leave the repair model with an unterminated
    # source string. Keep the error and approved paths in valid JSON, and mark
    # long source as an excerpt instead of silently presenting it as complete.
    payload["validation_errors"] = [compact_error(message, 500) for message in messages]
    excerpts = [
        {
            **{
                key: change[key]
                for key in ("action", "path", "target_symbol")
                if key in change
            },
            "new_content_excerpt": str(change.get("new_content") or "")[:600],
            "source_truncated": len(str(change.get("new_content") or "")) > 600,
        }
        for change in changes
    ]
    payload["rejected_proposal"] = excerpts
    serialized = json.dumps(payload, ensure_ascii=False)
    while len(serialized) > _MAX_CONTEXT_CHARS and any(
        row["new_content_excerpt"] for row in excerpts
    ):
        for row in excerpts:
            row["new_content_excerpt"] = row["new_content_excerpt"][:
                len(row["new_content_excerpt"]) // 2
            ]
            row["source_truncated"] = True
        serialized = json.dumps(payload, ensure_ascii=False)
    if len(serialized) > _MAX_CONTEXT_CHARS:
        payload["validation_errors"] = [
            compact_error(message, 200) for message in messages[:2]
        ]
        serialized = json.dumps(payload, ensure_ascii=False)
    while len(serialized) > _MAX_CONTEXT_CHARS and payload["instruction"]:
        payload["instruction"] = payload["instruction"][:
            max(0, len(payload["instruction"]) - (len(serialized) - _MAX_CONTEXT_CHARS) - 16)
        ]
        serialized = json.dumps(payload, ensure_ascii=False)
    while len(serialized) > _MAX_CONTEXT_CHARS and excerpts:
        excerpts.pop()
        serialized = json.dumps(payload, ensure_ascii=False)
    return serialized
