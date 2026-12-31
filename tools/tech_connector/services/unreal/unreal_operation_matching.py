"""Rank Unreal catalog entries and resolve explicit keys, descriptions and labels."""

from __future__ import annotations

import re


_UNREAL_OPERATION_DOMAIN_TERMS = {
    "niagara": ("niagara", "particle", "emitter", "vfx", "fx"),
    "control_rig": ("control rig", "rig", "rigvm"),
    "blueprint": ("blueprint", "bp", "nodes", "pins"),
    "animation": ("animation", "anim", "montage", "notify", "clip"),
    "physics": ("physics", "ragdoll", "collision", "constraint", "body"),
    "skeletal": ("skeletal", "skeleton", "lod", "character", "mesh"),
    "project": ("project", "reference", "dependencies", "bridge", "plugin", "engine association"),
    "material": ("material", "shader", "pbr"),
    "asset": ("asset", "mesh", "texture", "material", "blueprint"),
    "assets": ("asset", "mesh", "texture", "material", "blueprint"),
    "level": ("level", "world", "actor", "outliner"),
    "navigation": ("open", "focus", "frame", "panel", "window", "folder"),
    "runtime": ("runtime", "pie", "play in editor", "game", "character", "key", "input"),
}


def rank_operations(prompt: str, operations, domain_terms_by_name) -> tuple[str, float]:
    """Score all UNREAL_OPERATIONS against the prompt and return (best_key, score)."""
    # Package paths supply arguments, not intent. In particular the /Game/
    # mount point must not select the gameplay domain through prefix matching.
    q = re.sub(r"(?<!\w)/[\w.-]+/[\w./-]*", " ", (prompt or "").lower())
    # Replace underscores with spaces so BP_Lester becomes BP Lester, and include 2-letter tokens like 'bp'
    tokens = {part for part in re.findall(r"\b\w{2,}\b", q.replace("_", " "))}
    if not tokens:
        return "level.scan_loaded", 0.0

    best_key = "level.scan_loaded"
    best_score = 0.0

    def word_matches_any_token(word: str) -> bool:
        w = re.sub(r"\W+", "", word.lower())
        if not w:
            return False
        for tk in tokens:
            if w == tk:
                return True
            # Allow 'bp' to match 'blueprint'
            if w == "blueprint" and tk == "bp":
                return True
            if tk == "blueprint" and w == "bp":
                return True
            # General prefix matching
            if len(w) > 3 and len(tk) > 3:
                if w.startswith(tk) or tk.startswith(w):
                    return True
        return False

    for key, op in operations.items():
        score = 0.0
        domain = key.split(".", 1)[0]
        domain_terms = domain_terms_by_name.get(domain, (domain.replace("_", " "),))
        if not any((term in tokens or term + "s" in tokens) if " " not in term else term in q for term in domain_terms):
            continue

        key_parts = key.lower().replace(".", " ").replace("_", " ").split()
        label_parts = op.label.lower().split()
        desc_parts = op.description.lower().split()

        generic = {"unreal", "project", "create", "make", "build", "add", "set", "get", "list", "inspect", "scan", "configure", "from", "to", "and", "the", "for", "with", "by", "run", "execute", "operation", "asset", "assets"}
        anchors = {part for part in key_parts + label_parts if part not in generic}
        if not any(word_matches_any_token(part) for part in anchors):
            continue

        overlap_count = sum(1 for part in (key_parts + label_parts + desc_parts) if word_matches_any_token(part))
        score += overlap_count * 8.0

        for part in key_parts:
            if word_matches_any_token(part):
                score += 15.0

        if key in q or key.replace(".", " ") in q:
            score += 60.0

        if "niagara" in key or "niagra" in key:
            if any(word_matches_any_token(w) for w in ("niagara", "niagra", "emitter", "emitters")):
                score += 10.0
        if "physics" in key:
            if any(word_matches_any_token(w) for w in ("physics", "body", "constraint", "constraints", "joint")):
                score += 10.0
        if "blueprint" in key:
            if any(word_matches_any_token(w) for w in ("blueprint", "blueprints", "bp")):
                score += 10.0
        if "compile" in key:
            if any(word_matches_any_token(w) for w in ("compile", "recompile", "build")):
                score += 15.0
        if "rollback" in key:
            if any(word_matches_any_token(w) for w in ("rollback", "undo", "revert")):
                score += 20.0

        if score > best_score:
            best_score = score
            best_key = key

    return best_key, best_score


def _bounded_api_key(text: str, key: str) -> bool:
    """Match an exact catalog key without compiling one regex per operation."""
    start = text.find(key)
    while start >= 0:
        end = start + len(key)
        before = text[start - 1] if start else ""
        after = text[end] if end < len(text) else ""
        if (not before or not (before.isalnum() or before == "_")) and (
            not after or not (after.isalnum() or after == "_")
        ):
            return True
        start = text.find(key, start + 1)
    return False


def _longest_match(operations, padded_query, field_name):
    """Return the unique longest phrase, leaving equal-length ties unresolved."""
    matches = []
    for key, operation in operations.items():
        phrase = re.sub(r"[^a-z0-9]+", " ", str(getattr(operation, field_name) or "").lower()).strip()
        if phrase and f" {phrase} " in padded_query:
            matches.append((len(phrase), key))
    if matches:
        longest = max(length for length, _ in matches)
        winners = {key for length, key in matches if length == longest}
        if len(winners) == 1:
            return next(iter(winners))
    return None


def explicit_operation(query: str, operations, bounded_key) -> str | None:
    compact_query = re.sub(r"[^a-z0-9]+", " ", query).strip()
    padded_query = f" {compact_query} "
    description = _longest_match(operations, padded_query, "description")
    if description is not None:
        return description
    exact_keys = [key for key in operations if bounded_key(query, key.lower())]
    if len(exact_keys) == 1:
        return exact_keys[0]
    return _longest_match(operations, padded_query, "label")
