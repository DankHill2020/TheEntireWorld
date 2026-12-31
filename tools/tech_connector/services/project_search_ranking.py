"""Extract search terms and rank function and member matches without accessing the index."""
from __future__ import annotations

import os
from pathlib import Path
import re


def _required_args_from_signature(signature: str) -> list[str]:
    match = re.search(r"\((.*)\)", signature or "")
    if not match:
        return []
    required: list[str] = []
    for raw in match.group(1).split(","):
        part = raw.strip()
        if not part or part in {"self", "cls", "*", "/"} or part.startswith("**") or part.startswith("*"):
            continue
        name = part.split(":", 1)[0].split("=", 1)[0].strip()
        if "=" not in part and name:
            required.append(name)
    return required


def _function_location_terms(question: str, active_path: str | None = None) -> list[str]:
    text = question or ""
    lower = text.lower()
    query_lower = re.split(
        r"\b(?:return|respond|format|output|do not|don't|without)\b",
        lower,
        maxsplit=1,
    )[0].strip() or lower
    stop = {
        "what", "which", "where", "file", "files", "has", "have", "contains", "contain",
        "function", "functions", "method", "methods", "for", "to", "that", "does", "do",
        "a", "an", "the", "my", "project", "codebase", "path", "located", "location",
        "with", "in", "inside", "maya", "unreal", "blender", "houdini", "motionbuilder",
        "can", "could", "would", "i", "use", "using", "name", "names", "and", "paths",
        "only", "edit", "anything", "return", "respond", "format", "output",
        "should", "from", "existing", "exist", "give", "me",
    }
    phrase = ""
    match = re.search(
        r"\b(?:function|method)\s+(?:for|to|that|which)?\s*(?:is\s+)?([A-Za-z0-9_ -]+)",
        query_lower,
    )
    if match:
        phrase = match.group(1)
    if not phrase:
        match = re.search(r"\b(?:file|path)\s+(?:for|to)\s+([A-Za-z_][A-Za-z0-9_ -]+)", query_lower)
        if match:
            phrase = match.group(1)
    if not phrase:
        phrase = query_lower

    terms: list[str] = []

    def add(term: str):
        term = (term or "").strip("_ ").lower()
        if len(term) < 3 or term in stop or term in terms:
            return
        terms.append(term)

    for raw in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", phrase):
        word = raw.lower()
        word = {
            "exports": "export", "exported": "export",
            "imports": "import", "imported": "import",
            "retargets": "retarget", "retargeted": "retarget",
            "bakes": "bake", "baked": "bake",
            "publishes": "publish", "published": "publish",
            "batches": "batch", "batched": "batch",
        }.get(word, word)
        if word.endswith("ing") and len(word) > 5:
            word = word[:-3]
            if word.endswith("at"):
                word += "e"
            elif word == "creat":
                word = "create"
            elif word == "mapp":
                word = "mapping"
        add(word)

    generic_action_terms = {"create", "make", "build", "generate", "add", "setup", "set_up"}
    explicit_names = re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*_[A-Za-z0-9_]+\b", text)
    for name in explicit_names:
        add(name)
    try:
        from tech_connector.services.capability_service import expand_terms
        context = " ".join(str(part or "") for part in (question, active_path))
        return [term for term in expand_terms(terms, context=context) if len(term) >= 3 and term not in stop]
    except Exception:
        return terms


def _function_location_active_scope_requested(question: str) -> bool:
    lower = (question or "").lower()
    return bool(
        re.search(r"\b(this|current|active|open|selected)\s+(?:file|script|module)\b", lower)
        or re.search(r"\bin\s+(?:this|current|active|open|selected)\s+(?:file|script|module)\b", lower)
        or re.search(r"\bfunctions?\s+are\s+in\s+this\s+file\b", lower)
    )


def _function_location_domain_hints(question: str) -> set[str]:
    lower = (question or "").lower()
    hints: set[str] = set()
    for host in ("maya", "unreal", "blender", "houdini", "motionbuilder", "substance"):
        if host in lower:
            hints.add(host)
    if re.search(r"\brig(?:ging)?\b", lower):
        hints.add("rigging")
    if re.search(r"\bcontrol|ctrl\b", lower):
        hints.add("control")
    return hints


def _requested_function_name(question: str) -> str:
    """Find an explicit snake_case callable named by a function lookup request."""
    patterns = (
        r"^\s*(?:find|locate|show|where\s+is)\s+(?:the\s+)?(?:Blender|Maya|Unreal|MotionBuilder|Houdini)\s+([A-Za-z_]\w*_\w+)\b",
        r"^\s*(?:find|locate|show|where\s+is)\s+(?:the\s+)?(?:Blender|Maya|Unreal|MotionBuilder|Houdini)\s+([A-Za-z_]\w*_\w+)\b",
        r"\b(?:function|method|callable)\s+(?:named\s+|called\s+)?([A-Za-z_][A-Za-z0-9_]*_[A-Za-z0-9_]+)\b",
        r"\b([A-Za-z_][A-Za-z0-9_]*_[A-Za-z0-9_]+)\s+(?:function|method|callable)\b",
        r"^\s*(?:find|locate|show|where\s+is)\s+(?:the\s+)?"
        r"([A-Za-z_][A-Za-z0-9_]*_[A-Za-z0-9_]+)\b",
    )
    for pattern in patterns:
        match = re.search(pattern, question or "", re.IGNORECASE)
        if match:
            return match.group(1).lower()
    return ""


def _should_clarify_function_location(question: str, rows: list[dict]) -> bool:
    if len(rows) < 2:
        return False
    if re.search(r"\b(?:what|which)\s+file\s+has\s+a\s+function\s+to\b", question or "", re.IGNORECASE):
        return False
    if re.search(r"\b[A-Za-z_][A-Za-z0-9_]*_[A-Za-z0-9_]+\b", question or ""):
        return False
    scores = [int(row.get("match_score") or 0) for row in rows[:3]]
    if len(scores) >= 2 and scores[0] - scores[1] <= 15:
        return True
    if len(scores) >= 3 and scores[0] < 320 and scores[0] - scores[2] <= 35:
        return True
    return False


def _dedupe_function_location_rows(rows: list[dict]) -> list[dict]:
    deduped: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        path = os.path.normcase(os.path.abspath(str(row.get("path") or row.get("rel_path") or "")))
        key = (
            str(row.get("qualname") or row.get("name") or "").lower(),
            path,
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(row)
    return deduped


def _function_location_score(
    row: dict,
    terms: list[str],
    active_resolved: str = "",
    *,
    domain_hints: set[str] | None = None,
) -> int:
    name = str(row.get("name") or "").lower()
    qualname = str(row.get("qualname") or "").lower()
    signature = str(row.get("signature") or "").lower()
    docstring = str(row.get("docstring") or "").lower()
    kind = str(row.get("kind") or "").lower()
    path = str(row.get("path") or "")
    rel = str(row.get("rel_path") or path).replace("\\", "/").lower()
    is_active_file = bool(active_resolved and path and str(Path(path)).lower() == active_resolved.lower())
    word_match_text = " ".join([name, qualname, signature, docstring])
    score = 0
    snake_terms = [term for term in terms if "_" in term]
    word_terms = [term for term in terms if "_" not in term]
    generic_action_terms = {"create", "make", "build", "generate", "add", "setup", "set_up"}
    domain_terms = [term for term in word_terms if term not in generic_action_terms]
    exact_identifier = any(name == term or qualname.endswith("." + term) for term in snake_terms)
    if domain_terms and not exact_identifier and not any(term in word_match_text for term in domain_terms):
        return 0
    if exact_identifier:
        score += 1000
    requested_operations = {term for term in word_terms if term in {"export", "import", "retarget", "bake", "publish", "batch"}}
    for operation in requested_operations:
        if name == operation or name.startswith(operation + "_"):
            score += 240
        elif operation in name:
            score += 90
        elif any(name.startswith(other + "_") for other in {"export", "import", "retarget", "bake", "publish", "batch", "create", "remove"} - {operation}):
            score -= 150
    name_parts = set(name.split("_"))
    # Score the subject separately from the verb. Short domain names
    # (UV, LOD, rig) carry meaning, and actions are scored below.
    score += 160 * sum(
        term in name_parts for term in domain_terms
        if term not in requested_operations and len(term) >= 2
    )
    hints = domain_hints or set()
    action_terms = [term for term in word_terms if term in generic_action_terms]
    for term in snake_terms:
        if name == term or qualname.endswith("." + term):
            score += 140
        elif term in name or (term in rel and not is_active_file):
            score += 100
        if not is_active_file and Path(rel).name.lower().startswith(term):
            score += 160
    if word_terms and all(term in word_match_text for term in word_terms):
        score += 90
    for term in word_terms:
        if term in name:
            score += 35
        elif term in qualname:
            score += 25
        elif term in signature:
            score += 16
        elif term in docstring:
            score += 14
    arg_count = _signature_arg_count(signature)
    # Count each exact action/subject pair once. Prefixes such as "model"
    # and "modeling" must not both score against the same identifier token.
    subjects = set(domain_terms)
    for action in action_terms:
        for domain in subjects.intersection(name_parts):
            if f"_{action}_{domain}_" in f"_{name}_":
                score += 95
            elif action in name_parts:
                score += 35
    if action_terms:
        target, separator, source = name.partition("_from_")
        # A result noun at the end of the target is stronger evidence than
        # a modifier, e.g. create_full_mesh versus create_mesh_preview.
        if target.rsplit("_", 1)[-1] in subjects and target.partition("_")[0] in generic_action_terms:
            score += 95
            if separator and subjects.intersection(source.split("_")):
                score += 60
        if arg_count and arg_count <= 2:
            score += 30
        elif arg_count and arg_count >= 6:
            score -= 20
    if any(term in {"rig", "rigging"} for term in word_terms):
        if "adapter" in name or "bridge" in name:
            score -= 140
        if any(narrow in name for narrow in ("surface", "finger", "space_switch", "eye_", "brow_")) and not any(
            narrow.replace("_", "") in "".join(word_terms) for narrow in ("surface", "finger", "space_switch", "eye", "brow")
        ):
            score -= 45
    if "full" in name or "entire" in docstring or "entire character" in docstring:
        if any(term in {"rig", "rigging"} for term in word_terms):
            score += 45
    if any(term in {"create", "make", "generate", "add", "setup", "set_up"} for term in word_terms):
        if re.match(r"^(create|make|generate|add|setup|set_up)_", name):
            score += 75
        elif re.match(r"^build_", name):
            score += 40
    if "build" in word_terms:
        if re.match(r"^build_", name):
            score += 75
        elif re.match(r"^(create|make|generate|add|setup|set_up)_", name):
            score += 35
    if "maya" in hints and ("maya_tools" in rel or "/maya" in rel or "\\maya" in rel):
        score += 90
    if "unreal" in hints and ("unreal" in rel or "/content/python/" in rel):
        score += 90
    if "blender" in hints and "blender" in rel:
        score += 90
    if "motionbuilder" in hints and "motionbuilder" in rel:
        score += 130
    if "substance" in hints and "substance" in rel:
        score += 130
    if "rigging" in hints and ("rigging" in rel or "rig" in name or "rig" in docstring):
        score += 80
    if "control" in hints and ("ctrl" in name or "control" in name or "ctrl" in docstring or "control" in docstring):
        score += 55
    if any(term in name for term in ("space_switch", "switch", "helper")):
        if any(term in {"rig", "rigging"} for term in word_terms):
            score -= 25
    if any(term in generic_action_terms for term in word_terms):
        if kind == "function" and not signature.startswith("(self") and "self," not in signature:
            score += 55
        elif kind == "method" or signature.startswith("(self") or "self," in signature:
            score -= 45
    if name.startswith("_") and any(term in generic_action_terms for term in word_terms):
        score -= 120
    if re.search(r"\b(?:tab|ui|window|panel)\b", name) and any(term in {"rig", "rigging", "mapping"} for term in word_terms):
        score -= 90
    if any(term in generic_action_terms for term in word_terms):
        if re.search(r"\b(remove|delete|clear|cleanup|destroy|disconnect|uninstall)\b", name):
            score -= 90
    if any(term in {"remove", "delete", "clear", "cleanup"} for term in word_terms):
        if re.search(r"\b(create|build|make|generate|add|setup)\b", name):
            score -= 90
    if is_active_file and any(term in rel for term in snake_terms):
        score += 220
    if active_resolved and path and any(term in str(Path(path)).lower() for term in snake_terms):
        score += 160
    if "workflows/" in rel or rel.startswith("workflows\\"):
        score -= 80
    if "engine/source" in rel or "/content/python/" in rel or "\\content\\python\\" in rel:
        score -= 80
    if "test" in rel or "/tests/" in rel:
        score -= 25
    return score


def _signature_arg_count(signature: str) -> int:
    match = re.search(r"\((.*)\)", signature or "")
    if not match:
        return 0
    raw = match.group(1).strip()
    if not raw:
        return 0
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    return len([part for part in parts if part not in {"self", "cls"}])


def _member_behavior_terms(behavior: str) -> list[str]:
    noise = {
        "a", "an", "the", "to", "that", "which", "and", "or", "in", "from",
        "function", "functions", "method", "methods", "class", "classes",
        "helper", "helpers",
    }
    terms: list[str] = []
    for token in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", behavior or ""):
        low = token.lower()
        if len(low) < 3 or low in noise:
            continue
        if low.endswith("ing") and len(low) > 5:
            low = low[:-3]
            if low == "creat":
                low = "create"
        elif low.endswith("s") and len(low) > 4:
            low = low[:-1]
        if low not in terms:
            terms.append(low)
    return terms[:10]


def _score_member_behavior(
    row: dict,
    *,
    behavior: str,
    member_type: str,
) -> tuple[float, list[str]]:
    name = str(row.get("name") or row.get("qualname") or "").lower()
    signature = str(row.get("signature") or "").lower()
    doc = str(row.get("docstring") or "").lower()
    source = str(row.get("source") or "").lower()
    kind = str(row.get("kind") or "").lower()
    terms = _member_behavior_terms(behavior)

    score = 0.0
    evidence: list[str] = []

    expected_kinds = {
        "function": {"function"},
        "method": {"method"},
        "class": {"class"},
        "helper": {"function", "method"},
        "symbol": {"function", "method", "class"},
    }.get(member_type, {"function", "method", "class"})
    if kind in expected_kinds:
        score += 4.0
        evidence.append(f"kind:{kind}")
    else:
        score -= 8.0

    action_terms = {
        "create": ("create", "build", "make", "generate", "setup"),
        "build": ("build", "create", "make", "setup"),
        "find": ("find", "get", "resolve", "collect", "filter", "list"),
        "detect": ("detect", "identify", "find", "classify", "filter"),
        "resolve": ("resolve", "find", "get", "map"),
        "handle": ("handle", "process", "dispatch", "route"),
        "validate": ("validate", "verify", "check", "compile", "test"),
    }
    verb = terms[0] if terms else ""
    alternatives = action_terms.get(verb, (verb,) if verb else ())

    if any(name.startswith(prefix + "_") or f"_{prefix}_" in name for prefix in alternatives):
        score += 18.0
        evidence.append("action in symbol name")
    elif any(prefix in name for prefix in alternatives):
        score += 7.0
        evidence.append("related action in symbol name")
    elif any(prefix in doc for prefix in alternatives):
        score += 3.0
        evidence.append("action in docstring")

    object_terms = [
        term for term in terms
        if term not in set(alternatives)
    ]
    matched_object_terms: list[str] = []
    for term_index, term in enumerate(object_terms):
        primary_weight = term_index == 0 and len(object_terms) > 1
        if term in name:
            score += 16.0 if primary_weight else 10.0
            evidence.append(f"name:{term}")
            matched_object_terms.append(term)
        elif term in signature:
            score += 8.0 if primary_weight else 4.0
            evidence.append(f"signature:{term}")
            matched_object_terms.append(term)
        elif term in doc:
            score += 6.0 if primary_weight else 3.0
            evidence.append(f"docstring:{term}")
            matched_object_terms.append(term)
        elif term in source:
            score += 3.0 if primary_weight else 1.0
            evidence.append(f"source:{term}")
            matched_object_terms.append(term)

    if len(object_terms) > 1:
        if object_terms[0] not in matched_object_terms:
            score -= 10.0
            evidence.append(f"missing primary behavior term:{object_terms[0]}")
        elif len(set(matched_object_terms)) == len(set(object_terms)):
            score += 6.0
            evidence.append("complete behavior phrase coverage")

    if verb in {"create", "build", "make", "generate"}:
        if any(token in name for token in ("full", "from_mapping", "entire")):
            score += 8.0
            evidence.append("full-operation naming")
        narrow_tokens = (
            "space_switch", "surface", "finger", "eye", "brow",
            "control", "ctrl", "driver",
        )
        if any(token in name for token in narrow_tokens) and not any(
            token in object_terms for token in narrow_tokens
        ):
            score -= 7.0
            evidence.append("narrow subsystem")

    return round(score, 2), list(dict.fromkeys(evidence))
