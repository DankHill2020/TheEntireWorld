"""Ollama model install/check/warm helpers for Tech Connector."""

from __future__ import annotations

import atexit
import json
import os
import re
import subprocess
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QThread, Signal


OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "127.0.0.1:11434")
OLLAMA_BASE_URL = f"http://{OLLAMA_HOST}"
_INSTALLED_MODELS_CACHE_TTL_SECONDS = 5.0
_installed_models_cache: tuple[float, tuple[str, ...]] = (0.0, ())
_installed_models_lock = threading.Lock()


FAST_GENERAL_MODEL = "qwen3.5:4b"
FALLBACK_GENERAL_MODEL = "qwen3.5:4b"
VISUAL_MEDIA_MODEL = os.environ.get("AI_STUDIO_VISUAL_MEDIA_MODEL", "qwen3.5:4b")

# The semantic pass is intentionally small and cheap. A separate planning pass
# receives its hypothesis plus resolved context and performs the deeper reasoning.
SEMANTIC_INTENT_MODEL = os.environ.get("AI_STUDIO_SEMANTIC_INTENT_MODEL", "qwen3.5:4b")
FALLBACK_SEMANTIC_INTENT_MODEL = os.environ.get("AI_STUDIO_SEMANTIC_VERIFY_MODEL", "qwen3.5:4b")
SEMANTIC_ALIGNMENT_MODEL = os.environ.get("AI_STUDIO_SEMANTIC_ALIGNMENT_MODEL", "qwen3.5:4b")

FAST_CODE_MODEL = os.environ.get("AI_STUDIO_FAST_CODE_MODEL", "qwen3.5:4b")
FALLBACK_CODE_MODEL = "qwen3.5:4b"
CODE_MODEL_PROFILES = {
    "micro": os.environ.get("AI_STUDIO_MICRO_CODE_MODEL", "qwen3.5:4b"),
    "small": os.environ.get("AI_STUDIO_SMALL_CODE_MODEL", "qwen3.5:4b"),
    "standard": os.environ.get("AI_STUDIO_STANDARD_CODE_MODEL", "qwen3.5:4b"),
    "quality": os.environ.get("AI_STUDIO_QUALITY_CODE_MODEL", "qwen3.5:9b"),
    "deep": os.environ.get("AI_STUDIO_DEEP_CODE_MODEL", "qwen3.5:9b"),
}

EMBEDDING_MODEL = "nomic-embed-text:latest"


AI_MODELS = {
    # Semantic roles produce a cheap first-pass hypothesis only.
    "intent": SEMANTIC_INTENT_MODEL,
    "semantic_router": SEMANTIC_INTENT_MODEL,
    "request_understanding": SEMANTIC_INTENT_MODEL,
    "task_splitter": SEMANTIC_INTENT_MODEL,
    "route_disambiguation": SEMANTIC_INTENT_MODEL,
    "general": FAST_GENERAL_MODEL,
    "plan": FAST_GENERAL_MODEL,
    "docs": FAST_GENERAL_MODEL,
    "visual": VISUAL_MEDIA_MODEL,
    "visual_media": VISUAL_MEDIA_MODEL,
    "image": VISUAL_MEDIA_MODEL,
    "video": VISUAL_MEDIA_MODEL,
    "camera": VISUAL_MEDIA_MODEL,
    "code": FAST_CODE_MODEL,
    "debug": FAST_CODE_MODEL,
    "dcc": FAST_CODE_MODEL,
    "maya": FAST_CODE_MODEL,
    "unreal": FAST_CODE_MODEL,
    "blender": FAST_CODE_MODEL,
    "substance_painter": FAST_CODE_MODEL,
    "motionbuilder": FAST_CODE_MODEL,
    "embed": EMBEDDING_MODEL,
}

REQUIRED_SEMANTIC_MODELS = [
    SEMANTIC_INTENT_MODEL,
    FALLBACK_SEMANTIC_INTENT_MODEL,
]

REQUIRED_CHAT_MODELS = [
    FAST_GENERAL_MODEL,
    FALLBACK_GENERAL_MODEL,
    VISUAL_MEDIA_MODEL,
    CODE_MODEL_PROFILES["standard"],
]

REQUIRED_EMBED_MODELS = [
    EMBEDDING_MODEL,
]

REQUIRED_MODELS = sorted(set(REQUIRED_SEMANTIC_MODELS + REQUIRED_CHAT_MODELS + REQUIRED_EMBED_MODELS))


def _creationflags():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def normalize_ollama_model_name(model):
    model = (model or "").strip()
    if model.startswith("ollama:"):
        model = model.replace("ollama:", "", 1)
    return model


def _parse_ollama_model_size(model_name: str) -> float:
    name = str(model_name or "").strip().lower()
    match = re.search(r"(?<!\d)(\d+(?:\.\d+)?)\s*[bB]\b", name)
    if not match:
        return 0.0
    try:
        return float(match.group(1))
    except ValueError:
        return 0.0


def _build_local_model_candidates(model_name: str) -> list[str]:
    requested = normalize_ollama_model_name(model_name).lower()
    requested_size = _parse_ollama_model_size(requested)
    size_token = None if requested_size == 0.0 else str(requested_size).rstrip("0").rstrip(".") + "b"

    aliases = {
        "1.5b": "qwen2.5-coder:3b",
        "3b": "qwen2.5-coder:3b",
        "7b": "qwen2.5-coder:7b",
        "14b": "qwen2.5-coder:7b",
        "30b": "qwen2.5-coder:7b",
    }
    if requested in aliases:
        return [aliases[requested]]

    if requested in {
        "qwen3-coder:30b",
        "qwen2.5-coder:3b", "qwen2.5-coder:7b", "qwen2.5-coder:30b",
    }:
        return [requested]

    families = ["qwen3.5", "qwen3", "qwen3-coder", "qwen2.5-coder", "qwen2.5", "qwen"]
    if "qwen2.5" in requested:
        families = ["qwen2.5", "qwen2.5-coder", "qwen3.5", "qwen3-coder", "qwen3", "qwen"]
    elif "qwen3.5" in requested:
        families = ["qwen3.5", "qwen3", "qwen3-coder", "qwen2.5-coder", "qwen2.5", "qwen"]
    elif "qwen3" in requested:
        families = ["qwen3", "qwen3.5", "qwen3-coder", "qwen2.5-coder", "qwen2.5", "qwen"]

    candidates = [requested]
    if size_token:
        for family in families:
            candidates.append(f"{family}:{size_token}")
            candidates.append(f"{family}:{size_token.replace('.', '')}b")
        compatibility_fallbacks = (
            ["qwen3.5:9b", "qwen2.5-coder:7b", "qwen3.5:4b", "qwen3:4b-instruct"]
            if requested_size >= 8
            else ["qwen3.5:4b", "qwen3:4b-instruct", "qwen2.5-coder:7b"]
        )
        candidates.extend([*compatibility_fallbacks,
            "qwen2.5:latest",
            "qwen3-coder:latest",
            "qwen3:latest",
            FALLBACK_CODE_MODEL,
        ])
    else:
        candidates.append(FALLBACK_CODE_MODEL)
    return list(dict.fromkeys(candidates))


def resolve_ollama_model_name(model):
    """Resolve short/approximate Ollama model names to an installed local candidate."""
    requested = normalize_ollama_model_name(model)
    if not requested:
        return requested
    # A tagged Ollama name is already an exact transport identifier. Do not put
    # a local-server inventory request on every prompt's routing path merely to
    # return the same string. Untagged family aliases still use discovery.
    if re.fullmatch(r"[^\s:]+(?::[^\s:]+)+", requested):
        return requested
    installed = installed_ollama_models()
    if not installed:
        return requested

    normalized_installed = {name.lower(): name for name in installed}
    if requested.lower() in normalized_installed:
        return normalized_installed[requested.lower()]

    for candidate in _build_local_model_candidates(requested):
        lookup = candidate.lower()
        if lookup in normalized_installed:
            return normalized_installed[lookup]

    # Keep size-only style aliases even if not yet installed; they will
    # trigger a clear install/runtime error instead of silently switching.
    return requested


def estimated_ollama_generation_timeout(model: str) -> int:
    size = _parse_ollama_model_size(model)
    if size <= 0.0:
        return 150
    if size <= 1.6:
        return 120
    if size <= 3.0:
        return 150
    if size <= 7.0:
        return 210
    if size <= 14.0:
        return 240
    if size <= 30.0:
        return 300
    return 420


def as_mcphost_model(model):
    return "ollama:" + normalize_ollama_model_name(model)

def hardware_aware_local_models(settings: dict | None = None) -> dict[str, str]:
    """Return role models sized for the detected GPU, preferring installed models."""
    values = dict(settings or {})
    if settings is None:
        try:
            from tech_connector.services.settings_service import load_settings

            values = load_settings()
        except Exception:
            values = {}
    if str(values.get("local_model_policy") or "").lower() != "hardware_aware":
        return {}
    try:
        from tech_connector.services.local_model_optimizer_service import (
            recommend_local_models,
        )

        return dict(recommend_local_models(installed_ollama_models())["active"])
    except Exception:
        return {}


def short_task_models(role):
    """Reuse the automatic model pair. Do not wake another specialist for binding."""
    from tech_connector.services.local_model_optimizer_service import VISUAL_MODELS, recommend_local_models

    installed = installed_ollama_models()
    if not installed:
        return []
    policy = recommend_local_models(installed)
    if policy["missing_recommended"]:
        return []
    return [name for name in (policy["primary"], policy["secondary"])
            if name and (role != "visual" or name.casefold() in VISUAL_MODELS)]



_ROLE_SETTINGS = {
    "intent": ("semantic_intent_model", "intent semantic_router request_understanding task_splitter route_disambiguation"),
    "general": ("fast_general_model", "general plan docs"),
    "visual": ("visual_media_model", "visual visual_media image video camera"),
    "code": ("fast_code_model", "code debug dcc maya unreal blender substance_painter motionbuilder"),
    "embed": ("embedding_model", "embed"),
}
_LOCAL_ROLES = {name: (role, key) for role, (key, names) in _ROLE_SETTINGS.items() for name in names.split()}


def _role_choice(role, key, group, fallback):
    """A shipped 4B setting is a default, not a reason to wake a third generator."""
    try:
        from tech_connector.services.settings_service import load_settings
        settings = load_settings()
    except Exception:
        return fallback
    custom = settings.get("custom_model_mappings")
    if isinstance(custom, dict) and custom.get(role):
        return custom[role]
    selected = settings.get(key)
    if (not group or group == "embed" or (selected and selected != "qwen3.5:4b")
            or str(settings.get("local_model_policy") or "").lower() != "hardware_aware"):
        return selected or fallback
    # Never probe a second backend in the middle of a provider-locked request.
    from reasoning_runtime.models import current_model_provider_route
    route = current_model_provider_route()
    if route:
        return route.model if route.provider == "ollama" else (selected or fallback)
    active = hardware_aware_local_models(settings)
    return active.get(group) or selected or fallback


def model_for_role(role, default=None):
    """Share automatic models across roles while respecting custom mappings."""
    name = str(role or "").strip().lower()
    group, key = _LOCAL_ROLES.get(name, ("", ""))
    return _role_choice(name, key, group, AI_MODELS.get(name, default or FAST_GENERAL_MODEL))


def semantic_intent_model():
    return _role_choice("intent", "semantic_intent_model", "intent", SEMANTIC_INTENT_MODEL)


def semantic_verifier_model():
    return _role_choice("verifier", "semantic_verifier_model", "intent", FALLBACK_SEMANTIC_INTENT_MODEL)


def semantic_alignment_model():
    return _role_choice("alignment", "semantic_alignment_model", "intent", SEMANTIC_ALIGNMENT_MODEL)


def code_model_for_profile(
    profile: str,
    settings: dict | None = None,
) -> str:
    """
    Return the configured coder for a scoped generation or repair profile.
    :param profile: requested model profile
    :param settings: optional already-loaded application settings
    :return: configured or default model identifier
    """
    normalized = str(profile or "small").strip().lower()
    aliases = {
        "fast": "standard",
        "repair": "standard",
        "large": "quality",
        "large_tool": "quality",
    }
    target_profile = aliases.get(normalized, normalized)

    # Callers that already own settings pass them through so worker startup does
    # not repeatedly read and normalize the settings file.
    resolved_settings = settings
    if resolved_settings is None:
        try:
            from tech_connector.services.settings_service import load_settings

            resolved_settings = load_settings()
        except Exception:
            resolved_settings = {}
    try:
        # An explicit per-profile mapping always wins over automatic sizing.
        custom_mappings = resolved_settings.get("custom_model_mappings", {})
        profile_role = f"profile_{target_profile}"
        if profile_role in custom_mappings:
            return custom_mappings[profile_role]

        active = hardware_aware_local_models(resolved_settings)
        role = "deep" if target_profile in {"quality", "deep"} else "code"
        if active.get(role):
            return active[role]

        if target_profile == "quality" and resolved_settings.get("fast_code_model"):
            return resolved_settings.get("fast_code_model")
    except Exception:
        pass

    return CODE_MODEL_PROFILES.get(target_profile, CODE_MODEL_PROFILES["small"])


def installed_local_quality_model(selected_model: str, settings: dict | None = None) -> str:
    """Select an installed quality coder for automatic local code work."""

    chosen = str(selected_model or "").removeprefix("ollama:").strip()
    values = dict(settings or {})
    if not (
        values.get("model_source_mode") == "local_only"
        and values.get("local_model_policy") == "hardware_aware"
        and chosen.casefold() == "qwen3.5:4b"
    ):
        return chosen
    deep_model = str(code_model_for_profile("quality", values)).removeprefix("ollama:")
    installed = {name.casefold() for name in installed_ollama_models()}
    return deep_model if deep_model.casefold() in installed else chosen


def is_ollama_running(timeout=2):
    try:
        proxy_handler = urllib.request.ProxyHandler({})
        opener = urllib.request.build_opener(proxy_handler)
        with opener.open(f"{OLLAMA_BASE_URL}/api/tags", timeout=timeout) as response:
            response.read()
        return True
    except Exception:
        return False


_runtime_lock = threading.Lock()
_owned_server = None
_desktop_tracking = False
_runtime_closing = False
_seen_models = set()
_desktop_loaded_models = set()


def start_desktop_model_tracking():
    global _desktop_tracking
    with _runtime_lock:
        _desktop_tracking = True


def _model_tag(name):
    return name if ":" in name.rsplit("/", 1)[-1] else name + ":latest"


def track_desktop_model(model):
    """Remember models first loaded by this desktop on a shared Ollama server."""
    name = normalize_ollama_model_name(model)
    key = _model_tag(name)
    with _runtime_lock:
        if _runtime_closing:
            raise RuntimeError("Tech Connector is closing.")
        if not _desktop_tracking or _owned_server is not None or key in _seen_models:
            return
    # Do this once per distinct model, outside the lock used for window close.
    try:
        resident = loaded_ollama_models(raise_on_error=True)
    except Exception:
        # Discovery can fail on older shared servers. Keep their residency policy.
        return
    with _runtime_lock:
        if _runtime_closing:
            raise RuntimeError("Tech Connector is closing.")
        _seen_models.add(key)
        if key not in {_model_tag(item) for item in resident}:
            _desktop_loaded_models.add(name)


def ensure_ollama_server(wait_seconds=8):
    """Connect to a shared server, or start a process tree owned by this client."""
    global _owned_server
    if _runtime_closing:
        return False, "Tech Connector is closing."
    if is_ollama_running():
        return not _runtime_closing, "Ollama already running."

    from tech_connector.services.owned_model_process import OwnedModelProcess

    with _runtime_lock:
        if _runtime_closing:
            return False, "Tech Connector is closing."
        if _owned_server is None or not _owned_server.running():
            if _owned_server is not None:
                _owned_server.close()
                _owned_server = None
            env = os.environ.copy()
            env.setdefault("OLLAMA_HOST", OLLAMA_HOST)
            # Our local queue runs one generation at a time. Do not allocate
            # parallel context slots or override an external server's settings.
            env.setdefault("OLLAMA_NUM_PARALLEL", "1")
            try:
                _owned_server = OwnedModelProcess(["ollama", "serve"], env)
            except Exception as exc:
                return False, f"Could not start Ollama: {exc}"

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline and not _runtime_closing:
        if is_ollama_running(timeout=1):
            return True, "Ollama started."
        time.sleep(0.25)
    return False, "Ollama did not become ready in time."


def _close_owned_server():
    global _owned_server
    with _runtime_lock:
        if _owned_server is None:
            return None
        pid = _owned_server.pid
        _owned_server.close()
        _owned_server = None
        return pid


atexit.register(_close_owned_server)


def shutdown_desktop_models(*, unload_shared=True):
    """Release the owned process tree and unload desktop models from a shared server."""
    global _runtime_closing
    with _runtime_lock:
        if _runtime_closing:
            return
        _runtime_closing = True
        names = tuple(_desktop_loaded_models)
    _close_owned_server()
    if unload_shared and names:
        # Qt can exit immediately. This bounded HTTP cleanup can finish afterwards.
        threading.Thread(
            target=unload_ollama_models, args=(names,), daemon=False, name="release-desktop-models"
        ).start()


def unload_desktop_models_on_idle():
    with _runtime_lock:
        owns_server = _owned_server is not None and _owned_server.running()
        names = tuple(_desktop_loaded_models)
    return unload_all_ollama_models() if owns_server else unload_ollama_models(names)


def installed_ollama_models(*, refresh: bool = False, timeout_seconds: float = 1.5):
    """Return installed models without allowing Ollama discovery to stall routing."""
    global _installed_models_cache
    now = time.monotonic()
    with _installed_models_lock:
        cached_at, cached_models = _installed_models_cache
        if not refresh and now - cached_at < _INSTALLED_MODELS_CACHE_TTL_SECONDS:
            return list(cached_models)
    try:
        request = urllib.request.Request(
            f"{OLLAMA_BASE_URL}/api/tags",
            headers={"Accept": "application/json"},
        )
        with urllib.request.urlopen(
            request, timeout=max(0.1, float(timeout_seconds)),
        ) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception:
        # Negative-cache an unavailable endpoint for the same short TTL. Without
        # this, every UI route waits for the full network timeout while Ollama is
        # stopped, multiplying one outage into a persistent interaction stall.
        with _installed_models_lock:
            current_at, current_models = _installed_models_cache
            if current_at > cached_at:
                return list(current_models)
            _installed_models_cache = (time.monotonic(), cached_models)
        return list(cached_models)

    models = tuple(
        dict.fromkeys(
            str(item.get("name") or item.get("model") or "").strip()
            for item in payload.get("models") or ()
            if isinstance(item, dict)
            and str(item.get("name") or item.get("model") or "").strip()
        )
    )
    with _installed_models_lock:
        _installed_models_cache = (time.monotonic(), models)
    return list(models)


def missing_required_models():
    installed = installed_ollama_models()
    return [m for m in REQUIRED_MODELS if m not in installed]


def warm_ollama_model(
    model: str,
    keep_alive: str | int = "2h",
    *,
    timeout_seconds: float = 120.0,
    options: dict | None = None,
) -> bool:
    """Warm or unload one model through the shared local-provider queue.

    :param model: Ollama model name.
    :param keep_alive: Ollama residency duration, or zero to unload.
    :param timeout_seconds: Maximum time to wait for model activation.
    :param options: Optional residency settings (num_ctx, num_gpu, num_thread).
    :return: True when Ollama accepts and completes the request.
    """

    model = normalize_ollama_model_name(model)
    warm_options = {'num_predict':1}
    for key,value in dict(options or {}).items():
        if key not in {'num_ctx','num_gpu','num_thread'}:
            raise ValueError('Warm-up accepts only context, GPU-layer and CPU-thread residency settings')
        if type(value) is not int or value < (1 if key=='num_ctx' else 0):
            raise ValueError('Warm-up residency settings must be nonnegative integers (positive context)')
        warm_options[key] = value

    def execute_warm_request() -> bool:
        """Perform the serialized Ollama resource request.

        :return: True when the resource request succeeds.
        """

        ok, _msg = ensure_ollama_server()
        if not ok:
            return False
        track_desktop_model(model)
        placement = warm_options
        if keep_alive not in (0, "0", "0s"):
            from tech_connector.services.ollama_resource_service import apply_runtime_placement

            placement = apply_runtime_placement(model, warm_options, settings=settings)
        payload = json.dumps(
            {
                "model": model,
                # A minimal chat turn is more reliable than an empty
                # /api/generate request across Ollama versions; some servers
                # leave the empty generation pending indefinitely.
                "messages": [{"role": "user", "content": "."}],
                "stream": False,
                "think": False,
                "keep_alive": keep_alive,
                "options": placement,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{OLLAMA_BASE_URL}/api/chat",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            proxy_handler = urllib.request.ProxyHandler({})
            opener = urllib.request.build_opener(proxy_handler)
            with opener.open(
                req, timeout=max(1.0, float(timeout_seconds))
            ) as response:
                response.read()
            return True
        except Exception:
            return False

    from tech_connector.services.llm_request_queue_service import (
        LLMQueueError,
        global_llm_request_queue,
        llm_queue_lane_options,
    )
    from tech_connector.services.settings_service import load_settings

    settings = load_settings()
    try:
        return bool(
            global_llm_request_queue().submit(
                execute_warm_request,
                provider="ollama",
                model=model,
                category="background",
                supersede_key=f"ollama-warm:{model}",
                **llm_queue_lane_options(settings, "ollama"),
            )
        )
    except LLMQueueError:
        return False


def _resident_ollama_rows(*, timeout_seconds: float, raise_on_error: bool = False):
    try:
        request = urllib.request.Request(
            f"{OLLAMA_BASE_URL}/api/ps",
            headers={"Accept": "application/json"},
        )
        proxy_handler = urllib.request.ProxyHandler({})
        opener = urllib.request.build_opener(proxy_handler)
        with opener.open(
            request, timeout=max(0.1, float(timeout_seconds))
        ) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception:
        if raise_on_error:
            raise
        return []
    rows = payload.get("models") if isinstance(payload, dict) else None
    return rows if isinstance(rows, list) else []


def resident_planning_window(model: str, requested: int, maximum: int) -> int:
    """Reuse an already allocated context across planning and review within the user's cap."""
    if not model or requested >= maximum:
        return requested
    target = _model_tag(model)
    for row in _resident_ollama_rows(timeout_seconds=0.15):
        if not isinstance(row, dict):
            continue
        name = row.get("name") or row.get("model")
        if not isinstance(name, str) or _model_tag(name) != target:
            continue
        size = row.get("context_length")
        if type(size) is int and requested <= size <= maximum:
            return size
    return requested


def loaded_ollama_models(*, timeout_seconds: float = 0.5, raise_on_error: bool = False):
    """Return resident models without launching a blocking CLI subprocess."""
    return list(dict.fromkeys(
        str(item.get("name") or item.get("model") or "").strip()
        for item in _resident_ollama_rows(timeout_seconds=timeout_seconds, raise_on_error=raise_on_error)
        if isinstance(item, dict)
        and str(item.get("name") or item.get("model") or "").strip()
    ))


def _unload_ollama_model_fast(model: str, *, timeout_seconds: float = 1.0) -> bool:
    payload = json.dumps({
        "model": normalize_ollama_model_name(model),
        "prompt": "",
        "stream": False,
        "keep_alive": 0,
    }).encode("utf-8")
    request = urllib.request.Request(
        f"{OLLAMA_BASE_URL}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        proxy_handler = urllib.request.ProxyHandler({})
        opener = urllib.request.build_opener(proxy_handler)
        with opener.open(
            request, timeout=max(0.1, float(timeout_seconds))
        ) as response:
            response.read()
        return True
    except Exception:
        return False


def unload_all_ollama_models():
    """Unload every resident model while leaving the lightweight server available."""
    models = loaded_ollama_models()
    with ThreadPoolExecutor(max_workers=max(1, min(4, len(models)))) as pool:
        values = list(pool.map(_unload_ollama_model_fast, models)) if models else []
    results = dict(zip(models, values))
    return {
        "ok": all(results.values()) if results else True,
        "models": models,
        "results": results,
        "unloaded_count": sum(1 for value in results.values() if value),
    }


def unload_ollama_models(models):
    """Unload the requested resident models while leaving the Ollama server available."""
    normalized_models = []
    for model in models or []:
        normalized = normalize_ollama_model_name(model)
        if normalized and normalized not in normalized_models:
            normalized_models.append(normalized)

    results = {
        model: _unload_ollama_model_fast(model)
        for model in normalized_models
    }
    return {
        "ok": all(results.values()) if results else True,
        "models": normalized_models,
        "results": results,
        "unloaded_count": sum(1 for value in results.values() if value),
    }


def warm_required_models_async(keep_alive="30m"):
    """Warm at most one model in the background.

    Multiple concurrent warm requests caused Ollama to load and evict models on
    8 GB GPUs. Explicit preloads still win, but only the first configured model
    is warmed. Otherwise the semantic-alignment model is warmed.
    """

    def run():
        try:
            from tech_connector.services.settings_service import load_settings

            settings = load_settings()
            if not bool(settings.get("ollama_preload_on_startup", False)):
                return
        except Exception:
            settings = {}

        ok, msg = ensure_ollama_server()
        if not ok:
            print(f"[Ollama] {msg}", flush=True)
            return

        try:
            configured_preloads = [
                normalize_ollama_model_name(model)
                for model in list(settings.get("ollama_preload_models") or [])
                if str(model or "").strip()
            ]
            warm_alignment = bool(
                settings.get("warm_semantic_alignment_model", True)
            )
        except Exception:
            configured_preloads = []
            warm_alignment = True

        primary_model = configured_preloads[0] if configured_preloads else ""
        if not primary_model and warm_alignment:
            primary_model = normalize_ollama_model_name(semantic_alignment_model())

        if not primary_model:
            return

        success = warm_ollama_model(primary_model, keep_alive)
        print(
            f"[Ollama] Warm {'completed' if success else 'failed'}: {primary_model}",
            flush=True,
        )

    threading.Thread(target=run, daemon=True).start()


def terminate_orphan_model_runtime_processes(include_ollama_server: bool = False) -> dict:
    """Only release a server tree started by this process."""
    pid = _close_owned_server() if include_ollama_server else None
    return {"ok": True, "stopped": [{"pid": pid, "process": "ollama"}] if pid else [], "errors": []}


class ModelInstallWorker(QThread):
    output = Signal(str)
    progress = Signal(int)
    finished_ok = Signal(bool, str)

    ANSI_ESCAPE = re.compile(r"(?:\x1B[@-_][0-?]*[ -/]*[@-~])")
    PERCENT_RE = re.compile(r"(\d{1,3})%")

    def __init__(self, models):
        super().__init__()
        self.models = models
        self._stop = False

    def run(self):
        try:
            ok, msg = ensure_ollama_server()
            self.output.emit(f"\n[Ollama] {msg}\n")
            if not ok:
                self.finished_ok.emit(False, msg)
                return

            for model in self.models:
                if self._stop:
                    self.finished_ok.emit(False, "Model install cancelled.")
                    return

                self.progress.emit(0)
                self.output.emit(f"\n[Ollama] Pulling {model}...\n")

                proc = subprocess.Popen(
                    ["ollama", "pull", model],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    creationflags=_creationflags(),
                )

                for line in proc.stdout:
                    if self._stop:
                        proc.kill()
                        self.finished_ok.emit(False, "Model install cancelled.")
                        return

                    clean = self.ANSI_ESCAPE.sub("", line)
                    self.output.emit(clean)

                    m = self.PERCENT_RE.search(clean)
                    if m:
                        value = max(0, min(100, int(m.group(1))))
                        self.progress.emit(value)

                code = proc.wait()
                if code != 0:
                    self.finished_ok.emit(False, f"Failed pulling {model}. Exit code {code}.")
                    return

                self.progress.emit(100)

            self.finished_ok.emit(True, "Required models installed.")

        except Exception as e:
            self.finished_ok.emit(False, str(e))

    def stop(self):
        self._stop = True
