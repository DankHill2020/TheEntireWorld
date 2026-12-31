"""Application context parsing for slash commands and app-scoped mentions."""

from __future__ import annotations

from dataclasses import dataclass
import re
import threading
import time
from typing import Iterable


@dataclass(frozen=True)
class AppContext:
    id: str
    name: str
    category: str
    aliases: tuple[str, ...]
    mention_kinds: tuple[str, ...]
    source: str = "builtin"

    def slash_token(self) -> str:
        return "/" + self.name.replace(" ", "")

    def display(self) -> str:
        return f"{self.slash_token()}  [{self.category}]"


BUILTIN_APP_CONTEXTS: tuple[AppContext, ...] = (
    AppContext("maya", "Maya", "DCC", ("maya",), ("object", "selection", "node", "material")),
    AppContext("blender", "Blender", "DCC", ("blender",), ("object", "selection", "collection", "material")),
    AppContext("houdini", "Houdini", "DCC", ("houdini", "hou"), ("node", "selection", "network", "sop")),
    AppContext("substance_painter", "Substance Painter", "DCC", ("substance", "substancepainter", "painter"), ("texture_set", "material", "project")),
    AppContext("motionbuilder", "MotionBuilder", "DCC", ("motionbuilder", "mobu"), ("scene_object", "take", "character")),
    AppContext("unreal", "Unreal", "Engine", ("unreal", "unrealengine", "ue"), ("asset", "blueprint", "actor", "level")),
    AppContext("unity", "Unity", "Engine", ("unity",), ("scene", "gameobject", "asset")),
    AppContext("slack", "Slack", "Messaging", ("slack",), ("channel", "user", "message_target")),
    AppContext("discord", "Discord", "Messaging", ("discord",), ("channel", "user", "webhook")),
    AppContext("jira", "Jira", "Ops", ("jira",), ("project", "issue", "assignee", "label")),
    AppContext("confluence", "Confluence", "Ops", ("confluence",), ("space", "page", "parent_page")),
)


SLASH_RE = re.compile(r"(^|\s)/([A-Za-z][A-Za-z0-9_-]*)")
_INSTALLED_CONTEXT_CACHE_SECONDS = 300.0
_installed_context_cache: tuple[float, tuple[AppContext, ...]] = (
    0.0,
    BUILTIN_APP_CONTEXTS,
)
_installed_context_lock = threading.Lock()
_installed_context_refreshing = False


def _normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (value or "").lower())


def _contexts_from_packages(packages: Iterable[dict]) -> list[AppContext]:
    contexts: list[AppContext] = []
    for package in packages or []:
        name = str(package.get("name") or package.get("id") or "").strip()
        if not name:
            continue
        package_type = str(package.get("type_label") or package.get("type") or "Integration")
        category = str((package.get("bridge_manifest") or {}).get("group") or package_type)
        aliases = {_normalize(name), _normalize(str(package.get("id") or ""))}
        for alias in package.get("aliases") or []:
            aliases.add(_normalize(str(alias)))
        contexts.append(
            AppContext(
                id=str(package.get("id") or _normalize(name)),
                name=name,
                category=category,
                aliases=tuple(sorted(alias for alias in aliases if alias)),
                mention_kinds=("resource", "target", "channel", "project", "page"),
                source="integration_package",
            )
        )
    return contexts


def installed_app_contexts(*, refresh: bool = False) -> list[AppContext]:
    global _installed_context_cache, _installed_context_refreshing
    now = time.monotonic()
    with _installed_context_lock:
        cached_at, cached = _installed_context_cache
        if not refresh and cached and now - cached_at < _INSTALLED_CONTEXT_CACHE_SECONDS:
            return list(cached)
        if not refresh and cached:
            if not _installed_context_refreshing:
                _installed_context_refreshing = True

                def refresh_in_background():
                    global _installed_context_cache, _installed_context_refreshing
                    try:
                        result = tuple(_load_installed_app_contexts())
                        with _installed_context_lock:
                            _installed_context_cache = (time.monotonic(), result)
                    finally:
                        with _installed_context_lock:
                            _installed_context_refreshing = False

                threading.Thread(
                    target=refresh_in_background,
                    name="tc-app-context-refresh",
                    daemon=True,
                ).start()
            return list(cached)
    result = tuple(_load_installed_app_contexts())
    with _installed_context_lock:
        _installed_context_cache = (time.monotonic(), result)
    return list(result)


def _load_installed_app_contexts() -> list[AppContext]:
    """Load optional packages away from latency-sensitive context lookups."""

    contexts = list(BUILTIN_APP_CONTEXTS)
    try:
        from tech_connector.services.integration_package_service import load_integration_packages

        contexts.extend(_contexts_from_packages(load_integration_packages()))
    except Exception:
        pass
    return dedupe_contexts(contexts)


def dedupe_contexts(contexts: Iterable[AppContext]) -> list[AppContext]:
    seen: set[str] = set()
    out: list[AppContext] = []
    for context in contexts:
        key = context.id.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(context)
    return sorted(out, key=lambda item: (item.category.lower(), item.name.lower()))


def app_context_for_token(token: str, contexts: Iterable[AppContext] | None = None) -> AppContext | None:
    normalized = _normalize(token)
    if not normalized:
        return None
    for context in contexts or installed_app_contexts():
        names = {_normalize(context.id), _normalize(context.name), *context.aliases}
        if normalized in names:
            return context
    return None


def active_app_context(text: str, cursor_pos: int | None = None, contexts: Iterable[AppContext] | None = None) -> AppContext | None:
    before = (text or "")[: cursor_pos if cursor_pos is not None else len(text or "")]
    matches = list(SLASH_RE.finditer(before))
    if not matches:
        return None
    return app_context_for_token(matches[-1].group(2), contexts)


def window_app_context(window, text: str = "") -> AppContext | None:
    """Resolve explicit or already-visible application state without live queries."""

    contexts = installed_app_contexts()
    explicit = active_app_context(text, contexts=contexts)
    if explicit is not None:
        return explicit
    candidates: list[str] = []
    for name in ("active_dcc_host", "selected_dcc_host", "active_host"):
        candidates.append(str(getattr(window, name, "") or ""))
    garden = getattr(window, "_garden_workspace_tab", None)
    if garden is not None:
        candidates.append(str(getattr(garden, "active_dcc_view_provider", "") or ""))
    decision = getattr(window, "_last_prompt_route_decision", None)
    if decision is not None:
        if isinstance(decision, dict):
            candidates.extend(
                [str(decision.get("host") or ""), str(decision.get("detected_host") or "")]
            )
        else:
            candidates.extend(
                [
                    str(getattr(decision, "host", "") or ""),
                    str(getattr(decision, "detected_host", "") or ""),
                ]
            )
    try:
        if hasattr(window, "workspace_tabs"):
            candidates.append(
                str(window.workspace_tabs.tabText(window.workspace_tabs.currentIndex()) or "")
            )
    except Exception:
        pass
    for candidate in candidates:
        context = app_context_for_token(candidate, contexts=contexts)
        if context is not None:
            return context
        normalized = _normalize(candidate)
        for known in contexts:
            if any(alias and alias in normalized for alias in known.aliases):
                return known
    return None


def window_application_selection(window, context: AppContext | None = None) -> dict:
    """Return bounded cached selection facts from the active creative workspace."""

    garden = getattr(window, "_garden_workspace_tab", None)
    if garden is None:
        return {}
    provider = str(getattr(garden, "active_dcc_view_provider", "") or "")
    project_root = str(getattr(garden, "project_root", "") or "")
    selected_provider = getattr(garden, "selected_level_actor_proxies", None)
    if not callable(selected_provider):
        return {"application": (context.id if context else provider), "provider": provider, "project_root":project_root}
    try:
        selected = list(selected_provider() or [])[:25]
    except Exception:
        selected = []
    objects: list[dict] = []
    for item in selected:
        if isinstance(item, dict):
            payload = item
        else:
            payload = {
                "name": getattr(item, "name", ""),
                "native_id": getattr(item, "native_id", ""),
                "entity_id": getattr(item, "entity_id", ""),
                "object_type": getattr(item, "object_type", ""),
                "representation": getattr(item, "representation", ""),
            }
        objects.append(
            {
                key: payload.get(key)
                for key in ("name", "native_id", "entity_id", "object_type", "representation")
                if payload.get(key) not in (None, "")
            }
        )
    return {
        "application": context.id if context else provider,
        "provider": provider,
        "project_root":project_root,
        "selected_objects": objects,
        "selection_count": len(objects),
        "source": "cached_garden_workspace",
    }


def application_selection_context_label(selection: dict | None) -> str:
    """Return a compact, user-visible label for the captured app selection."""

    selected = list((selection or {}).get("selected_objects") or [])
    if not selected:
        return ""
    first_name = str((selected[0] or {}).get("name") or "").strip()
    if len(selected) == 1 and first_name:
        return f"Selected {first_name}"
    return f"Selected objects {len(selected)}"


def slash_suggestions(query: str = "", contexts: Iterable[AppContext] | None = None, limit: int = 12) -> list[AppContext]:
    q = _normalize(query)
    matches = []
    for context in contexts or installed_app_contexts():
        haystack = " ".join([context.id, context.name, context.category, *context.aliases])
        if not q or q in _normalize(haystack):
            matches.append(context)
    return matches[:limit]


def strip_app_slash_prefix(text: str) -> str:
    return SLASH_RE.sub(lambda m: m.group(1), text or "", count=1).strip()


def app_context_prompt_block(text: str) -> str:
    context = active_app_context(text)
    if not context:
        return ""
    kinds = ", ".join(context.mention_kinds)
    return (
        "Selected Application Context:\n"
        f"- app={context.name}\n"
        f"- category={context.category}\n"
        f"- mention_scope={kinds}\n"
        "- Use @mentions as references inside this application context. If a mention is unresolved, ask for clarification or search the configured connector/package before acting."
    )
