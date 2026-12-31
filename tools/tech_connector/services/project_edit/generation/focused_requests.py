"""Prepare the initial focused edit instructions and scoped writer retries."""
from __future__ import annotations

import ast
import json
import re
import sys


def _focused_edit_system(workflow, allowed, owner_symbols, owner_module):
    """Describe permitted operations and the available disposable test environment."""
    system = (
        "You are a repository edit agent. Return one JSON object only. "
        "Fix the general cause. Never branch on an individual prompt, fixture or expected answer. "
        "Preserve unrelated behavior and existing verification. "
        "Choose either {\"action\":\"search_text\",\"query\":\"literal\"}, "
        "{\"action\":\"read_file\",\"path\":\"relative.py\",\"start_line\":1}, "
        "or {\"action\":\"propose_changes\",\"changes\":[{\"action\":\"replace_symbol\","
        "\"path\":\"owner.py\",\"target_symbol\":\"function_name\","
        "\"new_content\":\"complete Python function source\"}]}. "
        "The complete approved owner source is already in context; do not "
        "request read_file for that same file. Use read/search only if other "
        "repository evidence is necessary; prefer one precise proposal. "
        "Every change MUST have its own action and path. Use replace_symbol for "
        "an existing function or class, and ensure_import "
        "for an import. A from-import change is, for example, "
        "{\"action\":\"ensure_import\",\"path\":\"owner.py\","
        "\"target_symbol\":\"typing\",\"new_content\":\"Union\"}; this creates "
        "`from typing import Union`. A plain module import uses target_symbol "
        "`math` and new_content `import math`. "
        "Do not use replace_text to replace a named function. "
        "Edit only approved manifest paths. Do not invent API behavior. "
        "Every changed function definition MUST annotate every parameter and "
        "its return, even if the original function has no annotations. Example: "
        "def select_names(objects: list[object]) -> list[str]:. Add meaningful "
        "docstrings where required by the project validator. "
        f"The disposable proof runs on Python {sys.version_info.major}."
        f"{sys.version_info.minor}; use syntax and annotations that execute on "
        "that version. In particular, do not use X | Y type annotations on "
        "Python 3.9 without postponed evaluation; use typing.Union instead. "
        "Keep every Python "
        "source line at or below 100 characters. "
        "On validation feedback, repair the exact errors and resend a complete "
        "changes array. Return {\"action\":\"blocked\"} only if repository "
        "evidence is genuinely missing, not for a correctable schema error. "
    )
    if len(allowed) > 1:
        system += (
            "Use create for a new test file. For new tests, import the "
            "owner through its absolute project-root dotted module path, and use "
            "unittest.TestCase with test methods that import and call the owner. "
            "Do not use relative imports in the test. For Windows path fixtures, "
            "build backslash input with chr(92) to avoid string-escape errors. "
            "Define fake objects inside the approved test file; never import fake "
            "helpers from files that are not in the approved paths. Host SDKs such "
            "as bpy, maya, pyfbsdk, unreal, and substance_painter are unavailable "
            "in disposable tests. Split long "
            "assertions into input and expected assignments before asserting. "
            "Include a focused unittest test change when behavior changes and tests "
            "are allowed. Test fakes must honor the production function's input "
            "contract (object attributes are not dict keys). Prove every condition "
            "in the task, including exclusions and ordering. "
        )
    if owner_symbols and len(allowed) > 1:
        from tech_connector.services.explicit_edit_scope_service import protected_declarations
        protected = protected_declarations(workflow.user_prompt, owner_symbols)
        candidates = [name for name in owner_symbols if name not in protected
                      and (len(owner_symbols) == 1 or re.search(rf"\b{re.escape(name)}\b", workflow.user_prompt))]
        system += (
            f" Import only the owner being tested from {owner_module}. "
            f"Explicit candidates: {', '.join(candidates) or 'resolve from the requested change'}. "
            "Do not import a synthetic type from the "
            "owner; define input fakes inside the test file."
        )
    if len(allowed) > 1 and "blender" in owner_module.casefold() and re.search(
        r"\bselected\s+(?:objects?|meshes?|nodes?|items?)\b",
        workflow.user_prompt,
        flags=re.I,
    ):
        system += (
            " For Blender object selection, query each object's select_get() "
            "result. In the proof, make a fake object with name, type, and a "
            "select_get() method. Include both selected and unselected MESH "
            "objects so the test can detect a missing selection filter."
        )
    return system


def _single_owner_response(path, outcomes=(), *, owner=None):
    text = {"type":"string", "minLength":1}
    def obj(action, properties):
        return {"type":"object", "properties":{"action":{"enum":[action]}, **properties},
                "required":["action", *properties], "additionalProperties":False}
    edit = {"type":"object", "required":["action","path","target_symbol","new_content"],
            "properties":{"action":{"enum":["replace_symbol","ensure_import"]},
                          "path":{"enum":[path]}, "target_symbol":text, "new_content":text},
            "additionalProperties":False}
    if owner:
        candidates = [owner] if isinstance(owner, str) else list(owner)
        def action(kind, target):
            return {**edit, "properties":{**edit["properties"], "action":{"enum":[kind]},
                                          "target_symbol":target}}
        edit = {"oneOf":[action("replace_symbol", {"enum":candidates}), action("ensure_import", text)]}
    fields = {}
    if outcomes:
        fields["outcomes"] = {"type":"object", "additionalProperties":False,
                              "required":list(outcomes),
                              "properties":{key: text for key in outcomes}}
    fields["changes"] = {"type":"array","minItems":1,"items":edit}
    return {"oneOf":[obj("propose_changes", fields),
                     obj("search_text", {"query":text}),
                     obj("read_file", {"path":text, "start_line":{"type":"integer","minimum":1}}),
                     obj("blocked", {})]}


def _disputed_targets(dispute, targets):
    """Map cited failures back to source IDs, keeping related alternatives together."""
    parts = set()
    for line in dispute.splitlines():
        start = line.find("{")
        if start < 0:
            continue
        try:
            row = json.loads(line[start:])
        except ValueError:
            continue
        quote = row.get("clause") if isinstance(row, dict) else None
        if isinstance(quote, str) and quote.strip():
            parts.update(key.split("_")[0] for key, text in targets.items() if quote.strip() in text)
    return [key for key in targets if key.split("_")[0] in parts]


def _writer_contract(rules, trace, *, rechecked=()):
    """Give the writer original clause links instead of disputed paraphrases.

    The original task and every clause stay in the writer packet. When two
    subtasks disagreed on the same input, their follow-up predictions are
    still hypotheses. Keep those with the verifier until independently tested.
    """
    groups = []
    linked = set()
    for part in trace:
        if "dependencies" not in part:
            continue
        parents = {key.partition("_")[0] for key in (*part["ids"], *part["dependencies"])}
        related = [key for key in rules if key.partition("_")[0] in parents]
        if related and related not in groups:
            groups.append(related)
            linked.update(related)
    # A later, targeted recheck is new evidence. Do not hide it on the
    # repair pass just because the original interpretation was withdrawn.
    return {key: rule for key, rule in rules.items() if key not in linked or key in rechecked}, groups


def _rebuild_after_contract_error(path, changes, outcomes, errors, *, source="", attempted=None):
    """Keep failed executable code out of a fresh implementation's evidence.

    A verified input access or mutation error invalidates the implementation,
    not the user's requirements. Bind each clause to the original declaration
    in the next writer call without another planning round or model verdict.
    """
    owners = list(dict.fromkeys(row["target_symbol"] for row in changes
                                if row.get("action") == "replace_symbol" and row.get("target_symbol")))
    schema = _single_owner_response(path, list(outcomes), owner=owners[0] if len(owners) == 1 else None)
    role_guidance = ""
    if source and len(owners) == 1:
        functions = [fn for fn in ast.parse(source).body if isinstance(fn, ast.FunctionDef)
                     and fn.name == owners[0]]
        if len(functions) == 1:
            params = functions[0].args
            names = [a.arg for a in (*params.posonlyargs, *params.args, *params.kwonlyargs)]
            if 1 < len(names) <= 12:
                # A data-flow binding is smaller and more useful for recovery
                # than repeating a list of already known natural-language rules.
                schema = _single_owner_response(path, owner=owners[0])
                option = schema["oneOf"][0]
                roles = {"type":"object", "additionalProperties":False, "required":names,
                         "properties":{n:{"type":"string", "minLength":1} for n in names}}
                option["properties"] = {"action":option["properties"]["action"],
                                        "input_roles":roles, "changes":option["properties"]["changes"]}
                option["required"] = list(option["properties"])
                role_guidance = (
                    "For input_roles give an expression using each argument in the algorithm, "
                    "not its type or annotation. Keep the original signature exactly. "
                    "Use these bindings in the implementation. Do not change a read-only "
                    "argument even temporarily. ")
    feedback = json.dumps({
        "declarations": owners, "validation_errors": errors,
        "instruction": (
            "Discard the previous algorithm. Use the original declaration and all requirements. "
            + (role_guidance or "In outcomes give a short expression per ID using the actual parameters. ")
            + "Implement these together in one complete declaration. Prefer a finite traversal of "
            "the data and local state. Ensure progress even on rejected inputs. Recheck effects "
            "on caller data and all observations before returning the full proposal."
        )
    }, separators=(",", ":"))
    if attempted is not None:
        # Ignore candidate line shifts and the diminishing retry counter.
        key = (tuple(owners), tuple(re.sub(r"\bline \d+", "line", e, flags=re.I) for e in errors))
        if key in attempted:
            return None
        attempted.add(key)
    return feedback, schema


def _replanned_owner_request(path, changes, groups, revised, *, source_ids=()):
    """Switch to a fresh implementation when the interpretation itself changed.

    The writer already has the original file, complete brief and revised
    rules. Replaying the rejected implementation here creates a second,
    contradictory specification. Keep that version only in the controller
    for progress comparisons and revalidation on the same independent data.
    """
    selected = dict.fromkeys([key for group in groups for key in group] + list(revised))
    ids = [key for key in (source_ids or selected) if key in selected]
    owners = list(dict.fromkeys(row["target_symbol"] for row in changes
                                if row.get("action") == "replace_symbol" and row.get("target_symbol")))
    feedback = json.dumps({
        "revised_requirements": list(revised),
        "declarations": owners,
        "instruction": ("The previous implementation failed a behavioral check. Rebuild the complete "
                        "declaration from the original file and request. In outcomes, state the executable "
                        "predicate, formula or state update for each indicated ID using the actual inputs. "
                        "Apply these rules directly to all dependent outputs. Preserve unrelated behavior.")
    }, ensure_ascii=False)
    return feedback, _single_owner_response(path, ids, owner=owners[0] if len(owners) == 1 else None)
