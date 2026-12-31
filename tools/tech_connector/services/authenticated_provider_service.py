"""Account-backed model providers that leave credentials with official tools."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from typing import Any


@dataclass(frozen=True)
class ProviderAccountStatus:
    """Installation and login state for one official provider client."""

    provider_id: str
    executable: str
    installed: bool
    connected: bool
    detail: str


_STATUS_CACHE: dict[str, tuple[float, ProviderAccountStatus]] = {}
_STATUS_TTL_SECONDS = 15.0


def _provider_environment(provider_id: str) -> dict[str, str]:
    """Keep account checks, login, and requests on one persistent CLI home."""

    environment = os.environ.copy()
    if provider_id == "openai" and not environment.get("CODEX_HOME"):
        # A restricted child process can have a different Windows known-folder
        # profile even while USERPROFILE still points at the signed-in user.
        # Codex then reports a false logout unless its home is explicit.
        profile = environment.get("USERPROFILE") if os.name == "nt" else None
        environment["CODEX_HOME"] = str(Path(profile or Path.home()) / ".codex")
    return environment


def _configured_executable(provider_id: str) -> str:
    try:
        from tech_connector.services.settings_service import load_settings

        configured = load_settings().get("provider_executables") or {}
        return str(configured.get(provider_id) or "").strip()
    except Exception:
        return ""


def _candidate_paths(provider_id: str) -> list[str]:
    names = {
        "openai": ("codex.cmd", "codex.exe", "codex"),
        "anthropic": ("claude.cmd", "claude.exe", "claude"),
        "x": ("grok.cmd", "grok.exe", "grok"),
        "google": ("agy.cmd", "agy.exe", "agy", "gcloud.cmd", "gcloud.exe", "gcloud"),
    }.get(provider_id, ())
    candidates = [_configured_executable(provider_id), *names]

    home = Path.home()
    local_app_data = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
    roaming_app_data = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
    for name in names:
        candidates.extend(
            [
                str(home / ".local" / "bin" / name),
                str(roaming_app_data / "npm" / name),
                str(local_app_data / "Programs" / name),
                str(local_app_data / "OpenAI" / "Codex" / "bin" / name),
            ]
        )
    if provider_id == "openai":
        # The desktop app places its CLI in a versioned child of bin, which is
        # often absent from the environment inherited by another GUI process.
        versioned_bin = local_app_data / "OpenAI" / "Codex" / "bin"
        try:
            versioned = sorted(
                (item for item in versioned_bin.iterdir() if item.is_dir()),
                key=lambda item: item.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            versioned = []
        for folder in versioned[:8]:
            candidates.extend(str(folder / name) for name in names)
    return [candidate for candidate in candidates if candidate]


def resolve_provider_executable(provider_id: str) -> str:
    """Resolve a CLI without mistaking a provider desktop app for its CLI."""
    for candidate in _candidate_paths(provider_id):
        path = Path(candidate)
        if path.is_file():
            return str(path)
        resolved = shutil.which(candidate)
        if resolved:
            return resolved

    npx_packages = {
        "openai": "@openai/codex",
        "anthropic": "@anthropic-ai/claude-code",
        "x": "grok-cli",
        "google": "@google/agy",
    }
    if provider_id in npx_packages and (shutil.which("npx") or shutil.which("npx.cmd")):
        return f"npx -y {npx_packages[provider_id]}"
    return ""


def _build_cmd(executable: str, args: list[str]) -> list[str]:
    if os.name == "nt":
        if executable.startswith("npx "):
            return ["cmd.exe", "/c", f"{executable} {' '.join(args)}".strip()]
        if executable.lower().endswith((".cmd", ".bat", ".ps1")):
            return ["cmd.exe", "/c", subprocess.list2cmdline([executable, *args])]
    return [executable, *args]


def _status_args(provider_id: str) -> list[str]:
    return {
        "openai": ["login", "status"],
        "anthropic": ["auth", "status"],
        "x": ["models"],
        "google": ["models"],
    }.get(provider_id, [])


def _login_args(provider_id: str) -> list[str]:
    return {
        "openai": ["login"],
        "anthropic": ["auth", "login"],
        "x": ["login"],
        "google": ["auth", "application-default", "login"],
    }.get(provider_id, [])


def provider_account_status(
    provider_id: str,
    *,
    refresh: bool = False,
    timeout: int = 6,
) -> ProviderAccountStatus:
    """Check official client status without reading browser or token storage."""
    if provider_id == "ollama":
        return ProviderAccountStatus(provider_id, "", True, True, "Local provider")

    now = time.monotonic()
    cached = _STATUS_CACHE.get(provider_id)
    if not refresh and cached and now - cached[0] < _STATUS_TTL_SECONDS:
        return cached[1]

    executable = resolve_provider_executable(provider_id)
    if not executable:
        result = ProviderAccountStatus(
            provider_id,
            "",
            False,
            False,
            "Official command-line client is not installed or configured.",
        )
        _STATUS_CACHE[provider_id] = (now, result)
        return result

    try:
        completed = subprocess.run(
            _build_cmd(executable, _status_args(provider_id)),
            env=_provider_environment(provider_id),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=max(1, min(12 if executable.startswith("npx ") else 3, timeout)),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
        connected = completed.returncode == 0
        detail = "Connected through official account login." if connected else "Sign in is required."
    except (OSError, subprocess.SubprocessError) as exc:
        # A transient launch or timeout failure is not a cached sign-out.
        _STATUS_CACHE.pop(provider_id, None)
        return ProviderAccountStatus(
            provider_id, executable, True, False, f"Could not check login status: {exc}"
        )

    result = ProviderAccountStatus(
        provider_id,
        executable,
        True,
        connected,
        detail,
    )
    _STATUS_CACHE[provider_id] = (now, result)
    return result


def account_provider_is_connected(provider_id: str) -> bool:
    return provider_account_status(provider_id).connected


def begin_provider_login(provider_id: str, *, cwd: str | None = None, device_auth: bool = False) -> str:
    """Launch official browser/device sign-in in a visible terminal."""
    pid = provider_id.lower().strip()
    executable = resolve_provider_executable(pid)
    if not executable:
        return f"No official {pid.upper()} login helper is available on this device."
    login_args = ["login", "--device-auth"] if pid == "openai" and device_auth else _login_args(pid)
    if not login_args:
        return f"No login command is configured for {pid.upper()}."
    command = _build_cmd(executable, login_args)
    try:
        subprocess.Popen(
            command,
            cwd=cwd or os.getcwd(),
            env=_provider_environment(pid),
            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
            shell=False,
        )
        if pid == "openai":
            if device_auth:
                return "Opened OpenAI device-code sign-in. Enter the code shown in the terminal."
            return "Opened OpenAI browser sign-in. Approve access in the browser."
        return f"Opened official {pid.upper()} sign-in in a terminal."
    except Exception as exc:
        return str(exc)


def _combined_prompt(
    prompt: str,
    system: str | None,
    response_format: dict | str | None,
) -> str:
    parts = []
    if system:
        parts.append(f"System instructions:\n{system}")
    if system and "Tech Connector scoped development tools v1" in system:
        parts.append("Request scoped operations only through the documented tc_tool JSON. "
                     "Do not edit files directly or use external tools.")
    else:
        parts.append("Do not edit files or run tools. Return only the requested response.")
    if response_format == "json" or isinstance(response_format, dict):
        parts.append("Return valid JSON only, without a Markdown fence.")
    if isinstance(response_format, dict):
        # The CLI transport does not receive the router's structured-output
        # parameter. Include its contract in the prompt so required fields are
        # visible to the account-backed model as well as local Ollama.
        parts.append(
            "Required JSON schema (include every required property):\n"
            + json.dumps(response_format, separators=(",", ":"), ensure_ascii=True)
        )
    parts.append(f"User request:\n{prompt}")
    return "\n\n".join(parts)


def _extract_text(payload: Any) -> str:
    if isinstance(payload, str):
        return payload
    if isinstance(payload, list):
        return "".join(filter(None, (_extract_text(item) for item in payload)))
    if not isinstance(payload, dict):
        return ""
    for key in ("response", "result", "text", "output_text"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value
    for key in ("message", "content", "output"):
        value = _extract_text(payload.get(key))
        if value:
            return value
    return ""


_active_usage = ContextVar("tc_cloud_usage", default=None)


@contextmanager
def collect_cloud_usage():
    """Collect counters for one inference, independent of provider and worker thread."""
    counters = {}
    token = _active_usage.set(counters)
    try:
        yield counters
    finally:
        _active_usage.reset(token)


def record_cloud_usage(response: Any) -> None:
    """Collect only reported numeric usage. Missing fields and prices stay unknown."""
    totals = _active_usage.get()
    if totals is None or not isinstance(response, dict):
        return
    usage = response.get("usage") or response.get("usageMetadata")
    if not isinstance(usage, dict):
        return
    inputs = usage.get("input_tokens_details") or usage.get("prompt_tokens_details")
    outputs = usage.get("output_tokens_details") or usage.get("completion_tokens_details")
    inputs = inputs if isinstance(inputs, dict) else {}
    outputs = outputs if isinstance(outputs, dict) else {}
    counts = {
        "input_tokens": usage.get("input_tokens", usage.get("prompt_tokens", usage.get("promptTokenCount"))),
        "output_tokens": usage.get("output_tokens", usage.get("completion_tokens", usage.get("candidatesTokenCount"))),
        "cached_input_tokens": usage.get("cached_input_tokens", usage.get("cache_read_input_tokens",
                                 usage.get("cachedContentTokenCount", inputs.get("cached_tokens")))),
        "cache_write_input_tokens": usage.get("cache_write_input_tokens", usage.get("cache_creation_input_tokens")),
        "reasoning_output_tokens": usage.get("reasoning_output_tokens",
                                       usage.get("thoughtsTokenCount", outputs.get("reasoning_tokens"))),
    }
    for name, count in counts.items():
        if type(count) is int and count >= 0:
            totals[name] = totals.get(name, 0) + count


def _completed_codex_turn(stdout: str) -> tuple[str, dict[str, Any]] | None:
    """Accept one complete JSONL turn. A partial or failed stream has no final reply."""
    message = ""
    terminal = None
    for line in stdout.splitlines():
        if not line.strip():
            continue
        if terminal is not None:
            return None
        try:
            event = json.loads(line)
        except ValueError:
            return None
        if not isinstance(event, dict):
            return None
        kind = event.get("type")
        if not isinstance(kind, str) or kind in {"turn.failed", "turn.aborted", "turn.cancelled"}:
            return None
        if kind == "turn.started":
            message = ""
        elif kind == "item.completed":
            item = event.get("item")
            if isinstance(item, dict) and item.get("type") == "agent_message":
                text = item.get("text")
                message = text if isinstance(text, str) else ""
        elif kind == "turn.completed":
            terminal = event
    return (message, terminal) if terminal is not None else None


def _run_provider(
    command: list[str],
    *,
    prompt_input: str | None,
    timeout: int,
    cwd: str | Path | None = None,
    env: dict[str, str] | None = None,
) -> str:
    codex_jsonl = command[1:2] == ["exec"] and "--json" in command
    if command:
        command = _build_cmd(command[0], command[1:])
    completed = subprocess.run(
        command,
        input=prompt_input,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="strict",
        timeout=max(1, timeout),
        cwd=cwd,
        env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            (completed.stderr or completed.stdout or "Provider command failed.").strip()
        )

    output = completed.stdout.strip()
    if codex_jsonl:
        turn = _completed_codex_turn(output)
        if turn is None:
            raise RuntimeError("Codex did not complete its turn successfully.")
        message, terminal = turn
        record_cloud_usage(terminal)
        if not message.strip():
            raise RuntimeError("Codex completed without a final agent message.")
        return message
    try:
        response = json.loads(output)
        value = _extract_text(response)
        if value:
            record_cloud_usage(response)
            return value
    except json.JSONDecodeError:
        pass

    final_text = ""
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "turn.completed":
            record_cloud_usage(event)
        if event.get("type") == "item.completed":
            item = event.get("item") or {}
            if item.get("type") == "agent_message":
                final_text = str(item.get("text") or final_text)
        else:
            final_text = _extract_text(event) or final_text
    if final_text:
        return final_text
    raise RuntimeError("Provider completed without a readable response.")


def query_account_provider(
    provider_id: str,
    model: str,
    prompt: str,
    system: str | None,
    response_format: dict | str | None,
    timeout: int,
    *,
    reasoning_effort: str | None = None,
) -> str:
    """Generate through an authenticated official command-line client."""
    executable = resolve_provider_executable(provider_id)
    if not executable:
        raise FileNotFoundError("Official command-line client is not installed or configured.")
    combined = _combined_prompt(prompt, system, response_format)
    environment = _provider_environment(provider_id)

    if provider_id == "openai":
        effort = str(reasoning_effort or "").strip().lower()
        if effort and effort not in {"none", "low", "medium", "high", "xhigh", "max"}:
            raise ValueError(f"Unsupported OpenAI reasoning effort: {effort}")
        command = [
            executable,
            "exec",
            *(["-c", f'model_reasoning_effort="{effort}"'] if effort else []),
            "--ephemeral",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "--json",
            "--model",
            model,
            "-",
        ]
        # The prompt already contains the approved repository context. Launch
        # the CLI outside that repository so its read-only agent cannot spend
        # time indexing unrelated files or infer context outside the prompt.
        with tempfile.TemporaryDirectory(prefix="tc_codex_prompt_") as temporary_root:
            return _run_provider(
                command, prompt_input=combined, timeout=timeout, cwd=temporary_root,
                env=environment,
            )
    if provider_id == "anthropic":
        command = [
            executable,
            "-p",
            "--output-format",
            "json",
            "--model",
            model,
            "--permission-mode",
            "plan",
            "--no-session-persistence",
        ]
        return _run_provider(command, prompt_input=combined, timeout=timeout, env=environment)
    if provider_id == "x":
        command = [
            executable,
            "--no-auto-update",
            "-p",
            combined,
            "--output-format",
            "json",
            "--model",
            model,
            "--no-plan",
        ]
        return _run_provider(command, prompt_input=None, timeout=timeout, env=environment)
    if provider_id == "google":
        command = [
            executable,
            "-p",
            combined,
            "--output-format",
            "json",
            "--model",
            model,
            "--mode",
            "plan",
        ]
        return _run_provider(command, prompt_input=None, timeout=timeout, env=environment)
    raise ValueError(f"Unsupported account provider: {provider_id}")
