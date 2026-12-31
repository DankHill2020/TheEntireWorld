"""Publish a deterministic preset-based effect once, with a reviewed editable graph."""
from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path
import re
from uuid import UUID, uuid5

from tech_connector.services.state_inspection import _project_target
from ..authoring import ai_fx_creation_service as compiler
from .asset_batch_readback import (
    Review, _bytes, _conversion_inputs, _hash, _publication_keys, active_review, publish,
)
from .asset_operations_service import _safe_asset_name
from .asset_type_registry import builtin_asset_type_registry
from .effect_asset_service import (
    EFFECT_SYSTEM_SCHEMA, _effect_references, effect_system_defaults, estimate_effect_cost,
    normalize_effect_properties, validate_effect_properties,
)


METHOD = "create_ai_effect"
_KIND = "tc.effect_system"
_MOBILE = {"android", "ios", "mobile"}


def _request(root, params):
    if set(params) - {"name", "prompt", "folder", "platform", "quality", "seed"}:
        raise ValueError("Unsupported effect creation arguments.")
    name, prompt = params.get("name"), params.get("prompt")
    folder = params.get("folder", "Assets/Effects")
    platform, quality = params.get("platform", "desktop"), params.get("quality", "high")
    seed = params.get("seed", 1)
    if any(not isinstance(value, str) or not value.strip() or "\0" in value
           for value in (name, prompt, platform, quality)):
        raise ValueError("Specify an effect name, prompt, platform and quality as non-empty text.")
    if type(seed) is not int:
        raise ValueError("An effect seed must be an integer.")
    if not isinstance(folder, (str, Path)) or not str(folder).strip():
        raise ValueError("Specify a project content folder.")
    quality = quality.strip().casefold()
    if compiler._quality_key(quality) != quality:
        raise ValueError("Unsupported effect quality.")
    name = _safe_asset_name(name)
    extension = builtin_asset_type_registry().require(_KIND).extensions[0]
    path = _project_target(root, str(root / folder / (name + extension)))
    reserved = os.path.isreserved(path) if hasattr(os.path, "isreserved") else path.is_reserved()
    if reserved or any(path.is_relative_to(root / private) for private in (".git", ".tech_connector")):
        raise ValueError("Choose a project content path for the effect.")
    return name, path, {"prompt": " ".join(prompt.split()), "platform": platform.strip(),
                        "quality": quality, "seed": seed}


def _starter(request):
    """Match the original editable starter's JSON shape, without registering it."""
    graph = effect_system_defaults(preset="sparks", quality=request["quality"], seed=request["seed"])
    return normalize_effect_properties(json.loads(_bytes(graph)))


def _density(graph, scale=1.0):
    """Compare emitters, capacities, rates and bursts before budget clamping."""
    def quantity(value):
        return max(1, round(int(value) * scale)) if scale != 1.0 else int(value)

    return [(e["id"], quantity(e["capacity"]), e["spawn_rate"] * scale,
             [quantity(b["count"]) for b in e.get("bursts", [])]) for e in graph["emitters"]]


def _requested_color(text):
    rgb = re.search(r"#([0-9a-f]{6})(?:[0-9a-f]{2})?\b", text)
    if rgb:
        return [value / 255.0 for value in bytes.fromhex(rgb[1])] + [1.0]
    return next((color for name, color in compiler._NAMED_COLORS.items()
                 if re.search(rf"\b{re.escape(name)}\b", text)), None)


def _color_slots(graph):
    return [(e["id"], i, m["type"]) for e in graph["emitters"] for i, m in enumerate(e["modules"])
            if (m["type"] == "initialize" and "color" in m["parameters"])
            or (m["type"] == "color_over_life" and m["parameters"].get("colors"))]


def _check_features(request, graph, original_slots):
    """Check recognized prompt fields independently of the proposal's claims."""
    text = request["prompt"].casefold()
    emitters = graph["emitters"]
    if (not emitters or graph["scalability"] != request["quality"]
            or graph["simulation"]["seed"] != request["seed"]):
        raise ValueError("Missing effect emitters or incorrect seed or quality.")
    one_shot = any(k in text for k in ("one shot", "one-shot", "single burst", "non-looping"))
    looping = any(k in text for k in ("looping", "loop forever", "continuous", "ambient"))
    if (one_shot or looping) and any(item["loop"] != (not one_shot) for item in [graph, *emitters]):
        raise ValueError("The effect does not implement the requested loop mode.")
    duration = re.search(r"(?:duration|last(?:s|ing)?(?: for)?)\s*(?:of|:|=)?\s*(\d+(?:\.\d+)?)\s*(?:s|sec|seconds?)?\b", text)
    if duration and graph["duration"] != min(300.0, max(0.05, float(duration[1]))):
        raise ValueError("The effect duration differs from the request.")
    color = _requested_color(text)
    if color and original_slots != _color_slots(graph):
        raise ValueError("The effect lost a requested color control.")
    mobile = request["platform"].casefold() in _MOBILE
    target = "gpu" if "gpu" in text else "cpu" if "cpu" in text else None
    for emitter in emitters:
        modules = emitter["modules"]
        kinds = {item["type"] for item in modules}
        if ("collision" in text or "bounce" in text) and "collision" not in kinds:
            raise ValueError("The requested collision module is absent.")
        cpu_only = kinds.intersection({"event_generator", "event_receiver", "data_channel_write"})
        if target and emitter["simulation_target"] != ("cpu" if cpu_only else target):
            raise ValueError("Incorrect simulation target for this emitter.")
        if mobile and (emitter["capacity"] > 2048 or emitter["spawn_rate"] > 240
                       or any(row["type"] in {"volume", "volume_sprite", "metaball"} for row in emitter["renderers"])):
            raise ValueError("The proposed effect exceeds the mobile preset limits.")
        if color:
            for module in modules:
                values = module["parameters"]
                if module["type"] == "initialize" and "color" in values and values["color"] != list(color):
                    raise ValueError("Incorrect particle initialization color.")
                if module["type"] == "color_over_life" and values.get("colors"):
                    if values["colors"] != [[0.0, list(color)], [1.0, [*color[:3], 0.0]]]:
                        raise ValueError("Incorrect particle color gradient.")


def _expected_proposal(request, before, proposal_id):
    """Project the native preset and modifiers without calling the proposal writer."""
    text = request["prompt"].casefold()
    quality = request["quality"]
    preset = next((name for words, name in compiler._INTENT_PRESETS if any(word in text for word in words)),
                  before.get("preset") if before.get("preset") in compiler.effect_preset_names() else "sparks")
    if compiler._is_edit_request(text):
        graph = deepcopy(before)
        decisions = ["Preserved the current emitter graph and applied the requested changes."]
    else:
        graph = effect_system_defaults(preset=preset, quality=quality, seed=request["seed"])
        graph["preset"] = "ai_authored"
        decisions = [f"Started from the native '{preset}' production graph."]
    scale = 1.0
    if any(word in text for word in ("huge", "massive", "intense", "dense", "more particles")):
        scale = 1.75
    elif any(word in text for word in ("subtle", "small", "gentle", "sparse", "fewer particles")):
        scale = 0.55
    density = _density(graph, scale)
    original_slots = _color_slots(graph)
    compiler._apply_prompt_modifiers(graph, text, decisions)
    if _density(graph) != density:
        raise ValueError("Effect emitters or density differ from the requested preset.")
    graph["scalability"] = quality
    graph["simulation"]["seed"] = request["seed"]
    if request["platform"].casefold() in _MOBILE:
        compiler._make_mobile_safe(graph, decisions)
    graph = normalize_effect_properties(graph)
    decisions.extend(compiler._repair_budget(graph, quality=quality))
    graph = json.loads(_bytes(graph))
    _check_features(request, graph, original_slots)
    issues = validate_effect_properties(graph, platform=request["platform"], quality=quality)
    cost = estimate_effect_cost(graph, quality=quality).to_dict()
    if any(item.severity == "error" for item in issues) or cost["status"] == "over_budget":
        raise ValueError("The proposed graph failed effect validation or budget checks.")
    return {"schema": compiler.AI_FX_PROPOSAL_SCHEMA, "proposal_id": proposal_id, "seed": request["seed"],
            "prompt": request["prompt"], "platform": request["platform"], "quality": quality,
            "source_fingerprint": compiler.effect_fingerprint(before), "preset_basis": preset,
            "properties": graph, "summary": compiler._proposal_summary(graph, cost),
            "changes": compiler._effect_diff(before, graph), "decisions": decisions,
            "diagnostics": [item.to_dict() for item in issues], "cost": cost, "safe_to_apply": True}


def _document(name, graph):
    properties = normalize_effect_properties(graph)
    return {"name": name, "schema": EFFECT_SYSTEM_SCHEMA, "type_id": _KIND, "properties": properties}


def _result(key, before, proposal, document):
    # The ordinary undo_ai_effect command restores the starting preset. Native
    # creation undo separately owns the whole newly published asset.
    after = document["properties"]
    receipt = {"schema": "tech_connector.ai.fx_apply_receipt.v1", "asset_id": key,
               "proposal_id": proposal["proposal_id"], "before": before,
               "before_fingerprint": compiler.effect_fingerprint(before),
               "after_fingerprint": compiler.effect_fingerprint(after), "properties": deepcopy(after)}
    return {"asset_id": key, "proposal": proposal, "receipt": receipt}


class EffectCreationReview(Review):
    """Bind the prompt, native graph, dependency set, asset ID and proposal ID to one publication."""

    def __init__(self, root, method, params, publication=None, database=None):
        if method != METHOD:
            raise ValueError("Unknown effect creation operation.")
        self._initialize(root, method, params, publication, database)
        name, path, request = _request(self.root, self.params)
        self.request_digest = _hash(_bytes(request))
        key = _publication_keys(self.publication, [path])[path]
        self.proposal_id = str(uuid5(UUID(self.publication), "effect-proposal"))
        before = _starter(request)
        proposal = _expected_proposal(request, before, self.proposal_id)
        graph = proposal["properties"]
        document = {"schema": EFFECT_SYSTEM_SCHEMA, "name": name, "type_id": _KIND, "properties": graph}
        edges = sorted(_effect_references(graph))
        self.inputs = _conversion_inputs(self.root, self.database, [ref for ref, _ in edges])
        if any(value is None for value in self.inputs.values()) or len(self.inputs) != len(edges):
            raise ValueError("Unresolved or ambiguous effect dependency.")
        self.documents[path] = document, {}, edges
        self.conversion = _result(key, before, proposal, document)
        self.conversion["receipt"]["publication_id"] = self.publication
        self._approved = _hash(_bytes([self.expected(), self.conversion]))

    def record_edit_origin(self, batch):
        from .asset_operations_service import _ImportState
        from .effect_edit_service import record_origin

        saved = _ImportState.read(batch, next(iter(self.documents)))
        record_origin(batch, saved, self.conversion["receipt"])

    def vacant(self):
        # Different prompts can produce identical preset bytes.
        return {**super().vacant(), "effect_request": self.request_digest}


def create_effect(api, name, prompt, platform, quality, seed, folder):
    params = {"name": name, "prompt": prompt, "platform": platform, "quality": quality,
              "seed": seed, "folder": folder}
    review = active_review(METHOD, api.project_root)
    if review is None:
        review = EffectCreationReview(api.project_root, METHOD, params, database=api.database.database_path)
    name, path, request = _request(api.project_root, params)
    if path not in review.documents or _hash(_bytes(request)) != review.request_digest:
        raise ValueError("Effect request or destination differs from the reviewed creation.")
    key = _publication_keys(review.publication, [path])[path]
    before = _starter(request)
    proposal = compiler.propose_fx_from_prompt(existing=deepcopy(before), **request)
    # The standalone preview issues a fresh identifier. A reviewed creation
    # must use its reserved ID across dispatch, inspection and lost replies.
    proposal["proposal_id"] = review.proposal_id
    document = _document(name, proposal["properties"])
    result = _result(key, before, proposal, document)
    result["receipt"]["publication_id"] = review.publication
    if not review.matches_result(result):
        raise ValueError("Effect proposal or receipt differs from the reviewed preset and prompt.")
    edges = sorted(_effect_references(document["properties"]))
    with review.guard():
        publish(api.database, {path: (document, {}, edges)})

    def undo():
        review.confirm()
        return api.effects.operations.delete_asset(key, _record_undo=False)

    api.effects.operations._remember_undo("Create " + name, undo)
    return result
