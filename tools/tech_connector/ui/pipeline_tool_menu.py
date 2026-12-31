"""Rank, label and group tools for the pipeline menu."""

from __future__ import annotations

from collections import defaultdict
from typing import Any
import re
from tech_connector.ui.pipeline_node_types import infer_package
from tech_connector.ui.pipeline_utility_nodes import UTILITY_NODE_REGISTRY
from tech_connector.services.tool_search_ranking_service import tool_query_rank, tool_search_tokens


ACTION_GROUP_KEYWORDS = (
    ("Rigging", ("rig", "joint", "skin", "constraint", "ik", "fk", "control", "retarget", "skeleton", "bone")),
    ("Animation", ("anim", "key", "pose", "timeline", "motion", "take", "sequence", "clip")),
    ("Effects", ("fx", "effect", "particle", "niagara", "sim", "simulation", "fluid", "pyro", "vfx", "dop")),
    ("Modeling", ("mesh", "model", "geo", "geometry", "curve", "shape", "primitive", "vertex", "sop")),
    ("Materials", ("material", "shader", "texture", "uv", "render", "lookdev")),
    ("Scene / Files", ("scene", "level", "asset", "file", "import", "export", "selection", "object", "actor", "node")),
)


def _search_tokens(text: str) -> list[str]:
    return tool_search_tokens(text)


def _contains_ordered_terms(tokens: list[str], terms: list[str]) -> bool:
    if not terms:
        return True
    pos = 0
    for token in tokens:
        if token == terms[pos]:
            pos += 1
            if pos == len(terms):
                return True
    return False


def pipeline_tool_query_rank(row: dict[str, Any], terms: list[str]) -> tuple[int, int, str, str]:
    """Rank tool-search rows by closest name match before broader context matches."""
    return tool_query_rank(row, terms)

PROVIDER_TAXONOMIES = {
    "maya": {
        "display": "Maya",
        "order": 10,
        "categories": ["Animation", "Rigging", "Modeling", "Effects", "Rendering", "Scene", "Selection", "Files", "Other"],
    },
    "unreal": {
        "display": "Unreal",
        "order": 20,
        "categories": ["Assets", "Actors", "Animation", "Control Rig", "Sequencer", "Niagara", "Materials", "World", "Other"],
    },
    "blender": {
        "display": "Blender",
        "order": 30,
        "categories": ["Animation", "Rigging", "Modeling", "Materials", "Rendering", "Scene", "Selection", "Files", "Other"],
    },
    "motionbuilder": {
        "display": "MotionBuilder",
        "order": 40,
        "categories": ["Characters", "Animation", "Retargeting", "Scene", "Files", "Other"],
    },
    "substance_painter": {
        "display": "Substance Painter",
        "order": 50,
        "categories": ["Materials", "Textures", "Baking", "Export", "Files", "Other"],
    },
    "github": {
        "display": "GitHub",
        "order": 70,
        "categories": ["Repository", "Branches", "Commits", "Files", "Changes", "Pull Requests", "Issues", "Releases", "Other"],
    },
    "slack": {
        "display": "Slack",
        "order": 80,
        "categories": ["Messages", "Channels", "People", "Notifications", "Files", "Other"],
    },
    "discord": {
        "display": "Discord",
        "order": 82,
        "categories": ["Messages", "Channels", "People", "Notifications", "Other"],
    },
    "confluence": {
        "display": "Confluence",
        "order": 90,
        "categories": ["Pages", "Spaces", "Documentation", "Search", "Attachments", "Publishing", "Other"],
    },
    "jira": {
        "display": "Jira",
        "order": 92,
        "categories": ["Issues", "Projects", "Boards", "Sprints", "Search", "Transitions", "Other"],
    },
    "core": {
        "display": "Core",
        "order": 500,
        "categories": ["Dictionaries", "Lists", "Strings", "Filesystem", "Values", "Control Flow", "Other"],
    },
    "project": {
        "display": "Project",
        "order": 400,
        "categories": ["Project Tools", "Files", "Metadata", "Other"],
    },
}

PROVIDER_ALIASES = {
    "utility": "core",
    "pathlib": "core",
    "os.path": "core",
    "os_path": "core",
    "git": "github",
    "p4": "perforce",
    "substance": "substance_painter",
    "substance painter": "substance_painter",
    "atlassian": "confluence",
}

DCC_CONTEXT_APPS = {
    "blender",
    "houdini",
    "maya",
    "motionbuilder",
    "substance",
    "substance painter",
}
ENGINE_CONTEXT_APPS = {"godot", "unity", "unreal"}
VCS_CONTEXT_APPS = {"azure devops", "azuredevops", "git", "github", "gitlab", "perforce", "p4"}
MESSAGING_CONTEXT_APPS = {
    "discord",
    "gmail",
    "microsoft teams",
    "microsoftteams",
    "slack",
    "teams",
}
OPS_CONTEXT_APPS = {"atlassian", "jira", "jenkins", "linear", "miro", "notion"}


def symbol_search_text(symbol: dict[str, Any]) -> str:
    return " ".join(
        str((symbol or {}).get(key) or "")
        for key in (
            "name", "display_name", "function_display_name", "module", "function_path", "file_path",
            "qualified_name", "qualname", "class_name", "callable_scope",
            "docstring", "description", "signature", "source_package", "package", "provider_id",
            "provider_display_name", "category_id", "category_display_name", "tags",
        )
    ).lower()


def is_context_visible_symbol(symbol: dict[str, Any]) -> bool:
    if not isinstance(symbol, dict) or symbol.get("context_visible") is False:
        return False
    role = _slug(str(symbol.get("context_role") or symbol.get("graph_role") or ""))
    visibility = _slug(str(symbol.get("visibility") or ""))
    category = _slug(str(symbol.get("category") or ""))
    kind = _slug(str(symbol.get("kind") or ""))
    infrastructure = {"adapter", "bridge", "dispatcher", "infrastructure", "rpc", "transport"}
    return not (
        role in infrastructure
        or visibility in {"hidden", "infrastructure", "internal"}
        or category == "bridge"
        or kind == "bridge"
    )


def is_addable_tool_symbol(symbol: dict[str, Any]) -> bool:
    if not isinstance(symbol, dict):
        return False
    if not is_context_visible_symbol(symbol):
        return False
    explicit_public = any(bool(symbol.get(key)) for key in (
        "public_tool", "pipeline_tool", "workflow_node", "tool_action", "capability_action", "utility_kind",
    ))
    if symbol.get("kind") not in {None, "", "function", "class"}:
        return bool(explicit_public and symbol.get("kind") in {"utility", "dcc_operation", "operation", "saved_workflow_step"})
    name = str(symbol.get("name") or "").strip()
    if name == "__init__":
        return False
    if name.startswith("_") and not explicit_public:
        return False
    if symbol.get("private") is True or symbol.get("internal") is True:
        return bool(explicit_public)
    callable_scope = str(symbol.get("callable_scope") or "").strip().lower()
    if not explicit_public and callable_scope in {
        "instance_method",
        "class_method",
        "nested_function",
    }:
        return False
    if (
        not explicit_public
        and symbol.get("class_name")
        and callable_scope != "static_method"
    ):
        return False
    return True


def _slug(value: str) -> str:
    import re
    text = (value or "").strip().lower().replace("&", "and")
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return text or "other"


def provider_metadata(symbol: dict[str, Any]) -> dict[str, Any]:
    explicit_id = str(symbol.get("provider_id") or "").strip()
    inferred = infer_package(symbol) or "Project"
    provider_id = _slug(explicit_id or inferred)
    provider_id = PROVIDER_ALIASES.get(provider_id, provider_id)
    taxonomy = PROVIDER_TAXONOMIES.get(provider_id, {})
    display = (
        symbol.get("provider_display_name")
        or taxonomy.get("display")
        or (inferred if provider_id != "core" else "Core")
        or provider_id.replace("_", " ").title()
    )
    return {
        "id": provider_id,
        "display": str(display),
        "order": int(taxonomy.get("order", 300)),
        "categories": list(taxonomy.get("categories") or ["Other"]),
    }


def _category_from_keywords(symbol: dict[str, Any], provider_id: str, provider_display: str = "") -> str:
    text = symbol_search_text(symbol)
    name = str(symbol.get("name") or "").lower()
    if provider_id in {"maya", "blender"}:
        if any(word in text for word in ("skin", "joint", "constraint", "ik", "fk", "rig", "control", "skeleton")):
            return "Rigging"
        if any(word in text for word in ("anim", "key", "pose", "timeline", "motion", "clip")):
            return "Animation"
        if any(word in text for word in ("mesh", "model", "geo", "curve", "shape", "vertex")):
            return "Modeling"
        if any(word in text for word in ("fx", "effect", "particle", "sim", "fluid", "vfx")):
            return "Effects"
        if any(word in text for word in ("render", "camera", "light")):
            return "Rendering"
        if any(word in text for word in ("select", "selection")):
            return "Selection"
        if any(word in text for word in ("file", "import", "export", "save", "load", "path")):
            return "Files"
        if any(word in text for word in ("scene", "object", "node", "outliner")):
            return "Scene"
    if provider_id == "unreal":
        if "control rig" in text or "control_rig" in text:
            return "Control Rig"
        if "niagara" in text:
            return "Niagara"
        if any(word in text for word in ("sequencer", "sequence", "movie")):
            return "Sequencer"
        if any(word in text for word in ("actor", "pawn", "component")):
            return "Actors"
        if any(word in text for word in ("asset", "content", "package", "uasset")):
            return "Assets"
        if any(word in text for word in ("material", "shader", "texture")):
            return "Materials"
        if any(word in text for word in ("world", "level", "map")):
            return "World"
        if any(word in text for word in ("anim", "skeleton", "montage")):
            return "Animation"
    if provider_id == "motionbuilder":
        if any(word in text for word in ("character", "hik")):
            return "Characters"
        if any(word in text for word in ("retarget", "mapping")):
            return "Retargeting"
        if any(word in text for word in ("anim", "take", "key", "motion")):
            return "Animation"
        if any(word in text for word in ("scene", "object", "selection")):
            return "Scene"
    if provider_id == "github":
        if any(word in text for word in ("pull_request", "pull request", " pr", "review")):
            return "Pull Requests"
        if any(word in text for word in ("issue", "ticket")):
            return "Issues"
        if any(word in text for word in ("branch", "checkout")):
            return "Branches"
        if any(word in text for word in ("commit", "history", "revision")):
            return "Commits"
        if any(word in text for word in ("diff", "change", "stage", "unstage", "status", "dirty", "changelist")):
            return "Changes"
        if any(word in text for word in ("file", "blob", "tree", "path")):
            return "Files"
        if any(word in text for word in ("release", "tag")):
            return "Releases"
        if any(word in text for word in ("repo", "repository", "clone", "remote")):
            return "Repository"
    if provider_id in {"slack", "discord"}:
        if any(word in text for word in ("channel", "conversation", "room")):
            return "Channels"
        if any(word in text for word in ("user", "member", "mention", "people")):
            return "People"
        if any(word in text for word in ("notify", "notification", "alert")):
            return "Notifications"
        if any(word in text for word in ("file", "upload", "attachment")):
            return "Files"
        if any(word in text for word in ("message", "send", "reply", "thread")):
            return "Messages"
    if provider_id == "confluence":
        if any(word in text for word in ("space", "workspace")):
            return "Spaces"
        if any(word in text for word in ("attach", "file", "upload")):
            return "Attachments"
        if any(word in text for word in ("search", "find", "query")):
            return "Search"
        if any(word in text for word in ("publish", "upload", "export")):
            return "Publishing"
        if any(word in text for word in ("doc", "documentation")):
            return "Documentation"
        if any(word in text for word in ("page", "content")):
            return "Pages"
    if provider_id == "core":
        if symbol.get("utility_kind"):
            return str(symbol.get("category_display_name") or symbol.get("category") or "Other")
        if any(word in text for word in ("dict", "json", "key", "value")):
            return "Dictionaries"
        if any(word in text for word in ("list", "array", "item", "append")):
            return "Lists"
        if any(word in text for word in ("string", "str", "text", "format")):
            return "Strings"
        if any(word in text for word in ("path", "file", "dir", "folder", "glob")):
            return "Filesystem"
        if any(word in text for word in ("bool", "int", "float", "value", "literal")):
            return "Values"
    if provider_id == "project":
        if any(word in text for word in ("file", "path", "asset")):
            return "Files"
        if any(word in text for word in ("meta", "version", "manifest")):
            return "Metadata"
        return "Project Tools"
    return "Other"


def tool_category(symbol: dict[str, Any], provider: dict[str, Any] | None = None) -> str:
    provider = provider or provider_metadata(symbol)
    explicit = str(symbol.get("category_display_name") or symbol.get("category") or "").strip()
    if not explicit:
        category_id = str(symbol.get("category_id") or "").strip()
        if category_id:
            categories_by_slug = {_slug(cat): cat for cat in provider.get("categories") or []}
            explicit = categories_by_slug.get(_slug(category_id), category_id.replace("_", " ").title())
    category = explicit or _category_from_keywords(symbol, provider["id"], provider["display"])
    categories = provider.get("categories") or []
    if category not in categories and "Other" in categories:
        category = "Other" if not explicit else category
    return category or "Other"


def core_utility_symbols() -> list[dict[str, Any]]:
    symbols: list[dict[str, Any]] = []
    for definition in UTILITY_NODE_REGISTRY.values():
        symbols.append({
            "name": definition.name,
            "display_name": definition.name,
            "kind": "utility",
            "provider_id": "core",
            "provider_display_name": "Core",
            "category_id": _slug(definition.category),
            "category_display_name": definition.category,
            "source_kind": "utility",
            "package": "Utility",
            "utility_kind": definition.kind,
            "params": [dict(param) for param in definition.params],
            "outputs": [dict(output) for output in definition.outputs],
            "return_annotation": definition.return_annotation,
            "description": definition.description,
            "public_tool": True,
            "tags": ["core", "utility", definition.category],
        })
    return symbols


def public_tool_symbols(symbols: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    public: list[dict[str, Any]] = []
    seen = set()
    for symbol in [*core_utility_symbols(), *(symbols or [])]:
        if not is_addable_tool_symbol(symbol):
            continue
        provider = provider_metadata(symbol)
        category = tool_category(symbol, provider)
        key = (
            provider["id"],
            category,
            str(symbol.get("utility_kind") or symbol.get("name") or ""),
            str(symbol.get("file_path") or ""),
            str(symbol.get("module") or ""),
            str(symbol.get("function_path") or ""),
            str(symbol.get("qualified_name") or symbol.get("qualname") or ""),
            str(symbol.get("class_name") or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        normalized = dict(symbol)
        normalized.setdefault("provider_id", provider["id"])
        normalized.setdefault("provider_display_name", provider["display"])
        normalized.setdefault("category_display_name", category)
        public.append(normalized)
    return public


def is_studio_search_symbol(symbol: dict[str, Any]) -> bool:
    """Keep the type-ahead picker focused on callable studio/project tools."""
    if not is_addable_tool_symbol(symbol):
        return False
    provider = provider_metadata(symbol)
    provider_id = provider["id"]
    if provider_id == "core" or symbol.get("utility_kind"):
        return True
    if provider_id in {
        "builtins",
        "builtin",
        "python",
        "stdlib",
        "os",
        "pathlib",
        "typing",
        "inspect",
        "functools",
        "json",
        "re",
    }:
        return False
    file_path = str(symbol.get("file_path") or symbol.get("source_path") or "").replace("\\", "/").lower()
    if file_path:
        if "/site-packages/" in file_path or "/dist-packages/" in file_path:
            return False
        if "/python" in file_path and "/lib/" in file_path and "/depot/tools/" not in file_path:
            return False
        if file_path.endswith("/lib/os.py") or file_path.endswith("/lib/pathlib.py"):
            return False
        return True
    return any(
        bool(symbol.get(key))
        for key in ("public_tool", "pipeline_tool", "workflow_node", "tool_action", "capability_action")
    )


def tool_action_group(symbol: dict[str, Any], app_name: str = "") -> str:
    provider = provider_metadata(symbol)
    if app_name and _slug(app_name) != provider["id"]:
        provider = dict(provider)
        provider["display"] = app_name
    return tool_category(symbol, provider)


def _legacy_tool_action_group(symbol: dict[str, Any], app_name: str = "") -> str:
    app_key = (app_name or infer_package(symbol) or "").lower().replace("_", " ")
    text = symbol_search_text(symbol)
    if app_key in DCC_CONTEXT_APPS or app_key in ENGINE_CONTEXT_APPS:
        for group, keywords in ACTION_GROUP_KEYWORDS:
            if any(keyword in text for keyword in keywords):
                return group
        return "General"
    if app_key in VCS_CONTEXT_APPS:
        if any(word in text for word in ("pull", "push", "branch", "commit", "merge", "diff", "stash", "tag", "clone")):
            return "Repository"
        if any(word in text for word in ("issue", "ticket", "pull request", "pr", "review", "comment")):
            return "Issues / Reviews"
        if any(word in text for word in ("workflow", "action", "ci", "release", "build")):
            return "CI / Releases"
        return "General"
    if app_key in MESSAGING_CONTEXT_APPS:
        if any(word in text for word in ("message", "send", "reply", "email", "mail", "thread")):
            return "Messages"
        if any(word in text for word in ("channel", "conversation", "room", "space")):
            return "Channels"
        if any(word in text for word in ("user", "member", "mention", "contact")):
            return "People"
        return "General"
    if app_key in OPS_CONTEXT_APPS:
        if any(word in text for word in ("task", "issue", "ticket", "story", "epic", "card")):
            return "Tasks / Tickets"
        if any(word in text for word in ("deploy", "build", "job", "pipeline", "release")):
            return "Builds / Deploys"
        if any(word in text for word in ("incident", "alert", "status", "notify")):
            return "Incidents / Alerts"
        return "General"
    if app_key in {"pathlib", "os.path"}:
        if any(word in text for word in ("path", "file", "dir", "folder", "glob", "exists", "join")):
            return "Paths / Files"
        return "General"
    if app_key == "project":
        for group, keywords in ACTION_GROUP_KEYWORDS:
            if any(keyword in text for keyword in keywords):
                return group
        return "Project Tools"
    if app_key == "utility":
        return "Utility"
    for group, keywords in ACTION_GROUP_KEYWORDS:
        if any(keyword in text for keyword in keywords):
            return group
    return "General"


def tool_group_sort_key(group: str) -> tuple[bool, str]:
    return (group in {"General", "Project Tools", "Utility"}, group.lower())


def tool_menu_label(symbol: dict[str, Any]) -> str:
    return str(symbol.get("function_display_name") or symbol.get("display_name") or symbol.get("name") or "unnamed")


def pipeline_node_title(symbol: dict[str, Any]) -> str:
    """Return a callable-oriented title instead of an execution-stage identifier."""
    explicit = str(symbol.get("function_display_name") or symbol.get("display_name") or "").strip()
    if explicit:
        return explicit
    name = str(symbol.get("name") or "").strip()
    function_path = str(symbol.get("function_path") or symbol.get("qualified_name") or "").strip()
    if function_path and (not name or re.fullmatch(r"stage_\d+_.+", name)):
        parts = [part for part in function_path.split(".") if part]
        if len(parts) >= 2:
            return ".".join(parts[-2:])
        if parts:
            return parts[-1]
    return name or "step"


def compact_tool_label(symbol: dict[str, Any]) -> str:
    provider = provider_metadata(symbol)
    category = tool_category(symbol, provider)
    label = f"{provider['display']} / {category} / {tool_menu_label(symbol)}"
    source_path = str(symbol.get("file_path") or symbol.get("source_path") or "")
    source_name = source_path.replace("\\", "/").rsplit("/", 1)[-1]
    if source_name and str(symbol.get("source_kind") or "").lower() != "utility":
        label = f"{label} [{source_name}]"
    return label


def tool_symbol_identity(symbol: dict[str, Any]) -> tuple[str, ...]:
    provider = provider_metadata(symbol)
    source_path = str(
        symbol.get("file_path")
        or symbol.get("source_path")
        or symbol.get("module")
        or symbol.get("source_package")
        or ""
    ).replace("\\", "/").casefold()
    qualified_name = str(
        symbol.get("qualified_name")
        or symbol.get("qualname")
        or symbol.get("function_path")
        or ".".join(
            part
            for part in (
                str(symbol.get("class_name") or ""),
                str(symbol.get("name") or ""),
            )
            if part
        )
    ).casefold()
    return (
        str(provider.get("id") or "").casefold(),
        source_path,
        qualified_name,
        str(symbol.get("kind") or "").casefold(),
    )


def compact_tool_context(symbol: dict[str, Any]) -> str:
    provider = provider_metadata(symbol)
    app = provider["display"]
    group = tool_category(symbol, provider)
    module = str(symbol.get("module") or symbol.get("source_package") or "")
    pieces = [app]
    if group and group not in {"General", "Project Tools", "Utility"}:
        pieces.append(group)
    if module and module.lower() not in str(app).lower():
        pieces.append(module.rsplit(".", 1)[-1])
    return " / ".join(piece for piece in pieces if piece)


def tool_tooltip(symbol: dict[str, Any]) -> str:
    provider = provider_metadata(symbol)
    category = tool_category(symbol, provider)
    availability = str(symbol.get("availability") or symbol.get("availability_state") or "Available")
    parts = [
        f"{provider['display']} / {category}",
        str(symbol.get("description") or symbol.get("docstring") or ""),
        str(symbol.get("signature") or symbol.get("name") or ""),
        f"Availability: {availability}",
        str(symbol.get("file_path") or symbol.get("module") or symbol.get("source_module") or ""),
    ]
    return "\n".join(part for part in parts if part)


def grouped_tool_symbols(symbols: list[dict[str, Any]], *, per_group_limit: int = 14) -> dict[str, dict[str, list[dict[str, Any]]]]:
    grouped: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    seen = set()
    for symbol in public_tool_symbols(symbols):
        if not is_addable_tool_symbol(symbol):
            continue
        key = (
            symbol.get("name") or "",
            symbol.get("file_path") or "",
            symbol.get("module") or "",
            symbol.get("function_path") or "",
        )
        if key in seen:
            continue
        seen.add(key)
        provider = provider_metadata(symbol)
        app = provider["display"]
        group = tool_category(symbol, provider)
        grouped[app][group].append(symbol)

    sorted_grouped: dict[str, dict[str, list[dict[str, Any]]]] = {}
    provider_order = {
        provider_metadata(symbol)["display"]: provider_metadata(symbol)["order"]
        for symbol in public_tool_symbols(symbols)
    }
    for app in sorted(grouped, key=lambda value: (provider_order.get(value, 300), value.lower())):
        sorted_grouped[app] = {}
        app_symbols = grouped[app]
        sample_provider = None
        for symbol in public_tool_symbols(symbols):
            provider = provider_metadata(symbol)
            if provider["display"] == app:
                sample_provider = provider
                break
        category_order = {name: idx for idx, name in enumerate((sample_provider or {}).get("categories") or [])}
        for group in sorted(app_symbols, key=lambda name: (category_order.get(name, 999), tool_group_sort_key(name))):
            sorted_grouped[app][group] = sorted(
                app_symbols[group],
                key=lambda sym: (
                    str(tool_menu_label(sym)).lower(),
                    str(sym.get("file_path") or "").lower(),
                ),
            )[:per_group_limit]
    return sorted_grouped

HOST_COLORS = {
    "maya": "#3fa7ff",
    "unreal": "#1e9bff",
    "blender": "#5bd000",
    "substance_painter": "#1e9bff",
    "substance": "#1e9bff",
    "unity": "#d7dde5",
    "motionbuilder": "#5bd000",
    "houdini": "#5bd000",
    "utility": "#1e9bff",
    "github": "#1e9bff",
    "project": "#5bd000",
    "general": "#5bd000",
}
