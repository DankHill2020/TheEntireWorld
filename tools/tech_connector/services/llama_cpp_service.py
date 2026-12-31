"""Opt-in, local-only llama.cpp transport for the shared inference queue."""
from __future__ import annotations

import http.client
import json
import math
import os
from pathlib import Path
import sys
import time

from tech_connector.services.local_decoder_service import (
    LocalDecoder, LocalReplyError, LocalTruncatedReplyError, check_grammar_error,
    decoder_contract as _decoder_contract,  # Retain the established import for direct callers.
)


# Only the most recent throughput sample is needed. Never cache prompts here.
_last_rates = None
_last_worker = None
_MIN_PREFILL_SAMPLE = 64  # A short cached suffix mostly measures fixed request overhead.


def _rate_cache_path(alias):
    """Only managed local workers keep a cross-process throughput cache."""
    if (not isinstance(alias, str) or not alias or alias in {".", ".."}
            or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
                   for c in alias) or ".." in alias):
        return None
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        return None
    return Path(base) / "TechConnector" / "LocalModels" / alias / "measured-rates.json"


def _worker_identity(alias):
    path = _rate_cache_path(alias)
    if path is None:
        return None
    try:
        worker = json.loads((path.parent / "worker.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return None
    if not isinstance(worker, dict):
        return None
    worker_id = worker.get("id")
    started = worker.get("start")
    if type(worker_id) not in (int, str) or worker_id == "" or not isinstance(started, str) or not started:
        return None
    return f"{worker_id}:{started}"


def _valid_rate(value):
    return (type(value) in (int, float) and math.isfinite(value)
            and 0.01 <= value < 1_000_000)


def _load_measured_rates(alias):
    path = _rate_cache_path(alias)
    key = _worker_identity(alias)
    if path is None or key is None:
        return None
    try:
        if path.stat().st_size > 100_000:
            return None
        stored = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return None
    row = stored.get(key) if isinstance(stored, dict) else None
    if not isinstance(row, dict):
        return None
    prefill, decode = row.get("prefill"), row.get("decode")
    if not (_valid_rate(prefill) and _valid_rate(decode)):
        return None
    return float(prefill), float(decode)


def _save_measured_rates(alias, prefill, decode):
    path = _rate_cache_path(alias)
    key = _worker_identity(alias)
    if path is None or key is None or not (_valid_rate(prefill) and _valid_rate(decode)):
        return
    try:
        try:
            if path.stat().st_size <= 100_000:
                stored = json.loads(path.read_text(encoding="utf-8"))
            else:
                stored = {}
        except (OSError, ValueError, UnicodeError):
            stored = {}
        if not isinstance(stored, dict):
            stored = {}
        stored = {k: v for k, v in stored.items()
                  if isinstance(k, str) and k.startswith(f"{key.split(':', 1)[0]}:")}
        stored[key] = {"prefill": float(prefill), "decode": float(decode),
                       "updated": int(time.time())}
        if len(stored) > 8:
            stored = dict(list(stored.items())[-8:])
        temp = path.with_name(f".measured-rates.{os.getpid()}.tmp")
        temp.write_text(json.dumps(stored, separators=(",", ":")), encoding="utf-8")
        os.replace(temp, path)
    except (OSError, ValueError, TypeError, OverflowError):
        try:
            temp.unlink(missing_ok=True)
        except (OSError, UnboundLocalError):
            pass


def _worker_stamp(alias):
    # Worker files live under model-specific directories. A process identity
    # from a different model cannot qualify or invalidate this model's rates.
    worker = _worker_identity(alias)
    return (alias, worker) if worker is not None else None


def _rates_for(alias):
    global _last_rates, _last_worker
    last = _last_rates
    worker = _worker_stamp(alias)
    recorded = _last_worker if _last_worker and _last_worker[0] == alias else None
    if last and last[0] == alias and recorded == worker:
        return last
    saved = _load_measured_rates(alias)
    if saved is not None:
        _last_rates, _last_worker = (alias, saved[0], saved[1]), worker
        return _last_rates
    return None


def _inference_seconds(last, system, user, output_tokens):
    prefill, decode = (last[1], last[2]) if last else (40.0, 8.0)
    seconds = (len(system) + len(user)) / (3 * prefill) + output_tokens / decode
    return max(45, math.ceil(seconds * 1.2) + 10)


def verification_timeout(alias, system, user, output_tokens):
    """Keep a bounded estimate for optional checks and standalone verification."""
    return min(300, _inference_seconds(_rates_for(alias), system, user, output_tokens))


def planning_call_timeout(alias, system, user, output_tokens, remaining):
    """A required step can use the request's remaining time while a new worker calibrates."""
    rates = _rates_for(alias)
    if rates is None and _worker_identity(alias) is not None:
        return remaining
    return min(remaining, _inference_seconds(rates, system, user, output_tokens))


def _record_timings(metrics, usage, timings):
    """Keep server measurements distinct from total usage and timeout estimates."""
    global _last_rates, _last_worker
    if not isinstance(timings, dict):
        timings = {}
    total = metrics["prompt_eval_count"]
    details = usage.get("prompt_tokens_details")
    counts = {key: timings[key] for key in ("prompt_n", "predicted_n", "cache_n") if key in timings}
    if "cache_n" not in counts and isinstance(details, dict) and "cached_tokens" in details:
        counts["cache_n"] = details["cached_tokens"]
    for key, value in counts.items():
        if type(value) is not int or not 0 <= value < 2**31:
            return
        if key in timings:
            metrics[key] = value
    for key in ("prompt_ms", "predicted_ms"):
        if key in timings:
            value = timings[key]
            if type(value) not in (int, float) or not 0 <= value < 86_400_000:
                return
            metrics[key] = value
    processed, cached = counts.get("prompt_n"), counts.get("cache_n")
    if total and (processed is not None or cached is not None):
        if processed is None:
            processed = total - cached
        if cached is None:
            cached = total - processed
        if min(cached, processed) < 0 or processed + cached != total:
            return
    if processed is not None:
        metrics["processed_prompt_tokens"] = processed
    if cached is not None:
        metrics["cached_prompt_tokens"] = cached

    # Older workers may supply rates without durations or individual counts.
    # Reject contradictory counters without rejecting a valid model answer.
    for stage, count in (("prompt", processed), ("predicted", counts.get("predicted_n"))):
        rate = timings.get(stage + "_per_second")
        if type(rate) not in (int, float) or not 0.01 <= rate < 1_000_000:
            return
        duration = metrics.get(stage + "_ms")
        if duration == 0 or count == 0:
            return
        if duration is not None and count is not None and not math.isclose(
                rate * duration, count * 1000, rel_tol=0.05):
            return
    prefill, decode = timings["prompt_per_second"], timings["predicted_per_second"]
    metrics.update(prefill_tokens_per_second=prefill, decode_tokens_per_second=decode)
    # Never extrapolate a handful of freshly evaluated tokens to a full window.
    sample = processed if processed is not None else total or None
    if sample is None or sample >= _MIN_PREFILL_SAMPLE:
        _last_rates, _last_worker = (metrics["model"], prefill, decode), _worker_stamp(metrics["model"])
        _save_measured_rates(metrics["model"], prefill, decode)


def _local_metadata(path, packet=None):
    """Inspect the same loopback server as generation. Never follow redirects."""
    client = http.client.HTTPConnection("127.0.0.1", 8091, timeout=2)
    try:
        client.request("GET" if packet is None else "POST", path,
                       None if packet is None else json.dumps(packet, allow_nan=False).encode(),
                       {"Content-Type": "application/json"})
        response = client.getresponse()
        if response.status != 200:
            return {}
        body = response.read(4_194_305)
        value = json.loads(body) if len(body) <= 4_194_304 else None
        return value if isinstance(value, dict) else {}
    except (OSError, http.client.HTTPException, ValueError):
        return {}
    finally:
        client.close()


def _slot_size(alias):
    props = _local_metadata("/props")
    if props.get("model_alias") and props["model_alias"] != alias:
        raise RuntimeError("The running llama.cpp server alias does not match the selected planner.")
    settings = props.get("default_generation_settings")
    value = settings.get("n_ctx") if isinstance(settings, dict) else None
    # n_ctx in default_generation_settings is per parallel slot, unlike model training capacity.
    return value if type(value) is int and value > 0 else None


def planning_context_limit(model, settings):
    """Size each request against the running worker, without restarting it."""
    if not str(model).startswith("llamacpp:"):
        return int(settings.get("ollama_max_num_ctx") or 8192)
    capacity = _slot_size(model.split(":", 1)[1].strip()) or 4096
    cap = settings.get("llamacpp_max_num_ctx") or settings.get("ollama_max_num_ctx")
    return min(capacity, int(cap)) if cap else capacity


def check_context_fit(data, capacity):
    """Count the rendered conversation, including role markers and the generation prefix."""
    template = _local_metadata("/apply-template", {
        "messages": data["messages"], "add_generation_prompt": True,
        "chat_template_kwargs": data.get("chat_template_kwargs", {}),
    }).get("prompt")
    if not isinstance(template, str) or not template:
        return None
    tokens = _local_metadata("/tokenize", {
        "content": template, "add_special": False, "parse_special": True,
    }).get("tokens")
    if not isinstance(tokens, list) or not tokens:
        return None
    if len(tokens) + data["max_tokens"] > capacity:
        raise ValueError(f"Planning input uses {len(tokens)} tokens plus {data['max_tokens']} reserved "
                         f"for the response, exceeding {capacity}. No request was truncated or dispatched.")
    return len(tokens)


def _size_planning_reply(model, data, options):
    """Reserve using the estimate, but permit a complete reply in the measured free slot.

    Ordinary API calls retain their explicit max_tokens. Never request an unbounded
    generation or allow context shifting to evict the original instructions.
    """
    capacity = options.get("_planning_context_limit")
    if options.get("_fit_edit_reply"):
        live = _slot_size(model)
        configured = options.get("_configured_context_limit")
        capacity = min(int(configured), live) if live and configured else live
    if not capacity:
        return {}
    capacity = int(capacity)
    estimate = data["max_tokens"]
    # A reservation is an estimate, not a reason to reject a prompt that fits.
    count = check_context_fit({**data, "max_tokens": 1}, capacity)
    if count is None:
        return {"planning_context_limit": capacity, "rendered_prompt_tokens": None}
    available = capacity - count
    if options.get("_reply_ceiling"):
        available = min(available, max(1, int(options["_reply_ceiling"])))
    data["max_tokens"] = available
    return {"planning_context_limit": capacity, "rendered_prompt_tokens": count,
            "estimated_reply_tokens": estimate, "available_reply_tokens": available}


def _windows_headroom():
    """Return available physical and commit capacity. No process list or host reads."""
    if sys.platform != "win32":
        return None
    import ctypes
    counters = (ctypes.c_ulonglong * 8)()
    counters[0] = ctypes.sizeof(counters)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(counters)):
        return counters[2] >> 20, counters[4] >> 20
    return None


def _await_capacity(timeout):
    """Let the shared-worker monitor return pages before submitting another call."""
    observed = _windows_headroom()
    if observed is None:
        return {}, timeout
    ram, commit = observed
    if ram >= 1536 and commit >= 1024:
        return {"available_ram_mib": ram, "available_commit_mib": commit, "memory_wait_ms": 0}, timeout
    start = time.monotonic()
    budget = min(12.0, max(0.0, timeout - 1))
    while ram < 1536 or commit < 1024:
        remaining = budget - (time.monotonic() - start)
        if remaining <= 0:
            raise TimeoutError("Local inference is waiting for desktop memory. "
                               "The worker is still available. Retry when memory recovers.")
        time.sleep(min(0.5, remaining))
        current = _windows_headroom()
        if current is None:
            raise RuntimeError("Unable to confirm recovery of desktop memory")
        ram, commit = current
    elapsed = time.monotonic() - start
    return {"available_ram_mib": ram, "available_commit_mib": commit,
            "memory_wait_ms": round(elapsed * 1000)}, max(0.001, timeout - elapsed)


def _chat_input(prompt, system, think=False):
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    return {"messages": messages, "chat_template_kwargs": {"enable_thinking": bool(think)}}


def measured_prompt_fit(prompt, system, *, capacity, response_tokens, think=False):
    """Confirm disputed character estimates with the active local chat template.

    No text generation, changes to slot state or cross-request prompt cache.
    Unavailable metadata leaves the caller's conservative splitting policy intact.
    """
    try:
        return check_context_fit({**_chat_input(prompt, system, think), "max_tokens": response_tokens}, capacity)
    except ValueError:
        return None


def _read_plan_stream(response, monitor, model, deadline):
    """Only public content deltas form a proposal. Require an explicit terminal event."""
    parts = []
    result = {}
    finish = None
    size = 0
    while True:
        if time.monotonic() >= deadline:
            raise TimeoutError("Planning stream deadline reached")
        line = response.readline(4_194_305 - size)
        size += len(line)
        if size > 4_194_304:
            raise LocalReplyError("Local llama.cpp response exceeded 4 MiB")
        if not line:
            raise LocalTruncatedReplyError("Planning stream ended prematurely",
                                           partial_response="".join(parts))
        if not line.startswith(b"data:"):
            continue
        event = line[5:].strip()
        if event == b"[DONE]":
            break
        chunk = json.loads(event)
        if chunk.get("error") or chunk.get("model", model) != model:
            raise LocalReplyError("Unexpected local planning stream source or error")
        for key in ("model", "usage", "timings"):
            if chunk.get(key):
                result[key] = chunk[key]
        for choice in chunk.get("choices", ()):
            if choice.get("index", 0) != 0 or finish is not None:
                raise LocalReplyError("Ambiguous local planning stream")
            text = choice.get("delta", {}).get("content")
            if text:
                monitor.feed(text)
                parts.append(text)
            finish = choice.get("finish_reason")
    if result.get("model") != model:
        raise LocalReplyError("No confirmed model for local planning stream")
    if not finish:
        raise LocalTruncatedReplyError("No completion reason for local planning stream",
                                       partial_response="".join(parts))
    result["choices"] = [{"finish_reason":finish, "message":{"content":"".join(parts)}}]
    return json.dumps(result).encode()


def _submit(data, response_format, timeout, *, monitor=None):
    packet = data.copy()
    deadline = time.monotonic() + timeout
    if monitor is not None:
        packet.update(stream=True, stream_options={"include_usage":True})
    if isinstance(response_format, dict):
        packet["response_format"] = {"type": "json_schema", "json_schema": {
            "name": "response", "strict": True, "schema": response_format}}
    elif response_format == "json":
        packet["response_format"] = {"type": "json_object"}
    client = http.client.HTTPConnection("127.0.0.1", 8091, timeout=timeout)
    try:
        client.request("POST", "/v1/chat/completions", json.dumps(packet, allow_nan=False).encode(),
                       {"Content-Type": "application/json"})
        response = client.getresponse()
        if response.status != 200:
            if response.status in (400, 422, 500):
                check_grammar_error(response.status, response.read(16384).decode("utf-8", errors="replace"))
            raise RuntimeError(f"Local llama.cpp returned HTTP {response.status} for {data['model']}")
        if monitor is not None and "text/event-stream" in (response.getheader("Content-Type") or ""):
            return _read_plan_stream(response, monitor, data["model"], deadline)
        raw = response.read(4_194_305)
        if len(raw) > 4_194_304:
            raise RuntimeError("Local llama.cpp response exceeded 4 MiB")
        return raw
    finally:
        client.close()


def complete(model, prompt, system, response_format, options, timeout):
    """Use only the loopback listener, with no redirects, proxy, or cloud keys."""
    options = options or {}
    data = {
        "model": model, **_chat_input(prompt, system, options.get("think")), "stream": False,
        # Reuse only an identical token prefix in the local model slot.
        # Always send fresh context, run generation and revalidate the reply.
        "cache_prompt": bool(options.get("cache_prompt", True)),
        "max_tokens": min(8192, max(1, int(options.get("num_predict") or 2048))),
    }
    for key in ("temperature", "top_p", "top_k", "seed", "repeat_penalty", "presence_penalty"):
        if key in options:
            data[key] = options[key]
    if response_format and not isinstance(response_format, dict) and response_format != "json":
        raise ValueError("Unsupported local response format")
    decoder = LocalDecoder("llamacpp", model, response_format)

    resource_metrics, timeout = _await_capacity(timeout)
    context_metrics = _size_planning_reply(model, data, options)
    started = time.monotonic()
    try:
        def submit(fmt, remaining):
            if isinstance(response_format, dict):
                from .prompt.plan_generation import PlanStream
                monitor = PlanStream(response_format)
                if monitor.tools:
                    return _submit(data, fmt, remaining, monitor=monitor)
            return _submit(data, fmt, remaining)
        raw = decoder.generate(submit, timeout)
        result = json.loads(raw)
        if result.get("model") != model:
            raise RuntimeError("Local llama.cpp loaded a different model. Check the server alias.")
        choice = result["choices"][0]
        if choice.get("finish_reason") == "length":
            partial = (choice.get("message") or {}).get("content")
            raise LocalTruncatedReplyError("Local llama.cpp returned an incomplete answer",
                                           partial_response=partial if isinstance(partial, str) else "")
        if choice.get("finish_reason") != "stop":
            raise RuntimeError("Local llama.cpp returned an incomplete answer")
        content = choice["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise LocalReplyError("Local llama.cpp returned no text")
        decoder.validate(content, provider="Local llama.cpp")
        usage = result.get("usage") or {}
        metrics = {
            "provider": "llamacpp", "model": model,
            "thinking_requested": data["chat_template_kwargs"]["enable_thinking"],
            "prompt_eval_count": int(usage.get("prompt_tokens") or 0),
            "eval_count": int(usage.get("completion_tokens") or 0),
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }
        metrics.update(resource_metrics)
        metrics.update(decoder.metrics)
        _record_timings(metrics, usage, result.get("timings"))
        metrics.update(context_metrics)
        return content, metrics
    except TimeoutError as exc:
        raise TimeoutError(f"Local llama.cpp did not finish within {timeout:g} seconds. "
                           "No complete answer was received.") from exc
    except (OSError, http.client.HTTPException) as exc:
        raise RuntimeError("Local llama.cpp request failed. Check 127.0.0.1:8091 and the server log.") from exc
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
        raise RuntimeError("Local llama.cpp returned an invalid response") from exc
