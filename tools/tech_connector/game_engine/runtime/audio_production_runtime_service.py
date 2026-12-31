"""Portable block-level execution for authored audio production products."""

from __future__ import annotations

from copy import deepcopy
from graphlib import CycleError, TopologicalSorter
import math
from typing import Any, Mapping


def execute_audio_production(type_id: str, properties: Mapping[str, Any], context: Mapping[str, Any] | None = None) -> dict[str, Any]:
    values = deepcopy(dict(properties or {})); runtime = deepcopy(dict(context or {})); resolved = str(type_id).casefold()
    handlers = {"tc.audio_graph": _graph, "tc.audio_submix": _submix, "tc.dsp_effect_chain": _effects,
                "tc.audio_modulation_patch": _modulation, "tc.audio_parameter_collection": _parameters,
                "tc.audio_concurrency_profile": _concurrency, "tc.dialogue_wave": _dialogue,
                "tc.voice_profile": _voice, "tc.music_sequence": _music,
                "tc.impulse_response": _impulse, "tc.audio_bus": _bus,
                "tc.audio_capture_profile": _capture}
    handler = handlers.get(resolved)
    if handler is None: raise ValueError(f"No portable audio runtime is registered for {type_id}.")
    return {"schema": "tech_connector.audio_production_execution.v1", "type_id": resolved,
            "status": "succeeded", "runtime_state": runtime, **handler(values, runtime)}


def _samples(runtime): return [float(value) for value in runtime.get("samples") or ()]
def _gain(samples, db):
    multiplier = 10.0 ** (float(db) / 20.0); return [value * multiplier for value in samples]


def _graph(values, runtime):
    nodes, links = {}, {}
    for row in values.get("nodes") or ():
        if not isinstance(row, Mapping):
            raise ValueError("Audio graph nodes must be objects.")
        node_id = str(row.get("id") or "")
        if not node_id or node_id in nodes:
            raise ValueError(f"Empty or duplicate audio node ID {node_id!r}.")
        inputs = row.get("inputs") or ()
        if not isinstance(inputs, (tuple, list)):
            raise ValueError(f"Audio node {node_id!r} requires a list of input IDs.")
        nodes[node_id] = row
        links[node_id] = [str(item) for item in inputs]
    output_id = str(values.get("output_node_id") or "output")
    if output_id not in nodes:
        raise ValueError(f"Missing audio output node {output_id!r}.")
    for node_id, inputs in links.items():
        for source in inputs:
            if source not in nodes and source != "input":
                raise ValueError(f"Audio node {node_id!r} references missing input {source!r}.")
    try:
        order = tuple(TopologicalSorter(links).static_order())
    except CycleError as exc:
        raise ValueError(f"Audio graph contains a cycle: {exc.args[1]}") from exc

    original = _samples(runtime)
    state = {"input": original}
    for node_id in order:
        if node_id not in nodes:  # Implicit input bus
            continue
        node = nodes[node_id]
        kind = str(node.get("kind") or "output")
        inputs = links[node_id]
        source = state[inputs[0]] if inputs else original
        if kind == "gain":
            state[node_id] = _gain(source, node.get("gain_db", 0.0))
        elif kind == "mix":
            blocks = [state[item] for item in inputs]
            count = max(map(len, blocks), default=0)
            state[node_id] = [sum(block[i] for block in blocks if i < len(block)) for i in range(count)]
        elif kind in {"constant", "oscillator"}:
            count = max(0, int(runtime.get("frame_count", len(source) or 1)))
            if kind == "constant":
                state[node_id] = [float(node.get("value", 0.0))] * count
                continue
            rate = float(runtime.get("sample_rate", values.get("sample_rate", 48000)))
            frequency = float(node.get("frequency_hz", 440.0))
            amplitude = float(node.get("amplitude", node.get("value", 1.0)))
            phases = runtime.setdefault("oscillator_phases", {})
            phase = float(phases.get(node_id, node.get("phase_radians", 0.0)))
            if rate <= 0 or not all(map(math.isfinite, (rate, frequency, amplitude, phase))):
                raise ValueError(f"Audio node {node_id!r} has invalid oscillator settings.")
            step = math.tau * frequency / rate
            state[node_id] = [amplitude * math.sin(phase + step * i) for i in range(count)]
            phases[node_id] = (phase + step * count) % math.tau
        elif kind in {"input", "output"}:
            state[node_id] = source
        else:
            raise ValueError(f"Audio node {node_id!r} has unsupported kind {kind!r}.")
    output = list(state[output_id])
    return {"samples": output, "frame_count": len(output), "node_count": len(nodes)}


def _submix(values, runtime):
    samples = _gain(_samples(runtime), values.get("gain_db", 0.0)); sends = [{**deepcopy(dict(row)), "samples": _gain(samples, 20 * math.log10(max(1e-9, float(row.get("level", 1.0)))))} for row in values.get("sends") or () if isinstance(row, Mapping)]
    return {"samples": samples, "sends": sends, "parent_asset_id": str(values.get("parent_asset_id") or ""), "effect_chain_asset_id": str(values.get("effect_chain_asset_id") or "")}


def _effects(values, runtime):
    samples = _samples(runtime); applied = []
    if bool(values.get("bypass")): return {"samples": samples, "applied_effects": [], "bypassed": True}
    for row in values.get("effects") or ():
        if not isinstance(row, Mapping) or bool(row.get("bypass")): continue
        kind = str(row.get("type") or "gain");
        if kind == "gain": samples = _gain(samples, row.get("gain_db", 0.0))
        elif kind == "clip":
            limit = abs(float(row.get("threshold", 1.0))); samples = [max(-limit, min(limit, value)) for value in samples]
        elif kind == "delay":
            frames = max(0, int(row.get("frames", 1))); feedback = float(row.get("feedback", 0.0)); original = list(samples); samples = [value + (original[i - frames] * feedback if i >= frames else 0.0) for i, value in enumerate(samples)]
        applied.append(kind)
    return {"samples": samples, "applied_effects": applied, "bypassed": False}


def _modulation(values, runtime):
    state = deepcopy(dict(runtime.get("inputs") or {}));
    for row in values.get("operators") or ():
        if not isinstance(row, Mapping): continue
        op = str(row.get("type") or "multiply"); a = float(state.get(str(row.get("a")), row.get("a", 0.0))); b = float(state.get(str(row.get("b")), row.get("b", 1.0))); state[str(row.get("id") or "result")] = a * b if op == "multiply" else a + b
    outputs = {str(row.get("name") or row.get("parameter") or "output"): state.get(str(row.get("source") or "result"), row.get("default")) for row in values.get("outputs") or () if isinstance(row, Mapping)}
    return {"outputs": outputs, "state": state}


def _parameters(values, runtime):
    overrides = dict(runtime.get("overrides") or {}); parameters = {str(row.get("name")): deepcopy(overrides.get(str(row.get("name")), row.get("default"))) for row in values.get("parameters") or () if isinstance(row, Mapping) and row.get("name")}; return {"parameters": parameters}


def _concurrency(values, runtime):
    requested = max(0, int(runtime.get("requested_voices", 0))); maximum = int(values.get("max_voices") or 1); return {"requested_voices": requested, "active_voices": min(requested, maximum), "voices_resolved": max(0, requested - maximum), "resolution_rule": str(values.get("resolution_rule") or "stop_oldest"), "virtualize": bool(values.get("virtualize"))}


def _dialogue(values, runtime):
    locale = str(runtime.get("locale") or "en"); takes = [deepcopy(dict(row)) for row in values.get("takes") or () if isinstance(row, Mapping)]; selected = next((row for row in takes if str(row.get("locale")) == locale), takes[0] if takes else None); return {"locale": locale, "take": selected, "text_key": str(values.get("text_key") or ""), "subtitle_timing": deepcopy(list(values.get("subtitle_timing") or ()))}


def _voice(values, runtime):
    return {"speaker_id": str(values.get("speaker_id") or ""), "language": str(runtime.get("language") or values.get("language") or "en"), "display_name_key": str(values.get("display_name_key") or ""), "processing_chain_asset_id": str(values.get("processing_chain_asset_id") or "")}


def _music(values, runtime):
    tempo = float(values.get("tempo") or 120); signature = list(values.get("time_signature") or (4, 4)); time = max(0.0, float(runtime.get("time", 0.0))); beat = time * tempo / 60; bar = int(beat // max(1, int(signature[0]))); sections = [dict(row) for row in values.get("sections") or () if isinstance(row, Mapping)]; selected = next((row for row in sections if float(row.get("start_beat", 0)) <= beat < float(row.get("end_beat", math.inf))), None); return {"beat": beat, "bar": bar, "section": deepcopy(selected), "loop": bool(values.get("loop"))}


def _impulse(values, runtime):
    samples = _samples(runtime); impulse = [float(value) for value in runtime.get("impulse") or (1.0,)]; output = [sum(samples[j] * impulse[i - j] for j in range(max(0, i - len(impulse) + 1), min(i + 1, len(samples)))) for i in range(len(samples) + len(impulse) - 1)] if samples else []
    return {"samples": output, "channels": int(values.get("channels") or 1), "length_seconds": float(values.get("length_seconds") or 0)}


def _bus(values, runtime):
    samples = _gain(_samples(runtime), values.get("gain_db", 0.0)); return {"samples": samples, "channels": int(values.get("channels") or 1), "format": str(values.get("format") or "mono"), "submix_asset_id": str(values.get("submix_asset_id") or "")}


def _capture(values, runtime):
    return {"device": str(values.get("device") or "default"), "channels": int(values.get("channels") or 1), "sample_rate": int(values.get("sample_rate") or 48000), "buffer_frames": int(values.get("buffer_frames") or 512), "buffer_seconds": int(values.get("buffer_frames") or 512) / int(values.get("sample_rate") or 48000), "monitor": bool(values.get("monitor")), "hardware_opened": bool(runtime.get("hardware_opened", False))}


__all__ = ["execute_audio_production"]
