"""Deterministic native media generation for AI-authored Effect Systems."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import random
import struct
from typing import Any, Mapping
import uuid
import wave

from PIL import Image, ImageDraw

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.asset_operations_service import AssetOperationsService
from tech_connector.game_engine.assets.effect_asset_service import EffectAssetService
from tech_connector.game_engine.assets.material_asset_service import MaterialService
from tech_connector.game_engine.authoring.ai_fx_creation_service import effect_fingerprint


AI_FX_MEDIA_SCHEMA = "tech_connector.ai.fx_media_proposal.v1"


def preview_fx_media_generation(
    prompt: str, effect_properties: Mapping[str, Any], *, seed: int = 1,
    resolution: int = 256, frame_count: int = 16,
) -> dict[str, Any]:
    """Plan referenced native media without writing any files or assets."""
    request = " ".join(str(prompt or "").split())
    if not request: raise ValueError("Describe the FX media to generate.")
    size = max(64, min(1024, int(resolution))); frames = max(4, min(64, int(frame_count)))
    lower = request.casefold(); kinds = []
    if any(token in lower for token in ("flipbook", "animated", "explosion", "smoke", "fire", "cloud")): kinds.append("flipbook")
    if any(token in lower for token in ("texture", "noise", "flow", "distortion", "normal", "smoke", "fire", "magic")): kinds.append("texture")
    if any(token in lower for token in ("mesh", "debris", "shard", "ring", "rock", "fragment")): kinds.append("mesh")
    if any(token in lower for token in ("material", "refractive", "glow", "emissive", "dissolve", "distortion")): kinds.append("material")
    if any(token in lower for token in ("audio", "sound", "boom", "explosion", "whoosh", "crackle", "impact")): kinds.append("audio")
    if not kinds: kinds = ["flipbook", "material"]
    kinds = list(dict.fromkeys(kinds))
    plan = []
    for kind in kinds:
        plan.append({
            "kind": kind, "name": f"AI_{kind.title()}", "format": {"flipbook": "png", "texture": "png", "mesh": "obj", "material": "tcmat", "audio": "wav"}[kind],
            "resolution": [size, size] if kind in {"flipbook", "texture"} else None,
            "frame_count": frames if kind == "flipbook" else None,
        })
    return {
        "schema": AI_FX_MEDIA_SCHEMA, "proposal_id": str(uuid.uuid4()), "prompt": request,
        "seed": int(seed), "source_fingerprint": effect_fingerprint(effect_properties),
        "artifacts": plan, "estimated_disk_bytes": _estimate_bytes(plan),
        "provenance": {"generator": "tech_connector.local_procedural_fx.v1", "model": "none", "source": "user_prompt", "seed": int(seed)},
        "safe_to_generate": True,
    }


def generate_and_wire_fx_media(
    project_root: str | Path, database: AssetDatabase, effects: EffectAssetService,
    asset_id: str, proposal: Mapping[str, Any], *, folder: str | Path = "Assets/Effects/Generated",
) -> dict[str, Any]:
    """Generate real source media, import it, and wire asset IDs into the effect."""
    row = deepcopy(dict(proposal or {}))
    if row.get("schema") != AI_FX_MEDIA_SCHEMA or not row.get("safe_to_generate"):
        raise ValueError("FX media proposal is invalid or was not approved for generation.")
    current = effects.properties(asset_id)
    if effect_fingerprint(current) != str(row.get("source_fingerprint") or ""):
        raise RuntimeError("The effect changed after media preview. Generate a fresh media proposal.")
    root = Path(project_root).expanduser().resolve(); source_root = root / ".tech_connector" / "generated_fx_sources" / str(row["proposal_id"])
    source_root.mkdir(parents=True, exist_ok=True)
    operations = AssetOperationsService(root, database); materials = MaterialService(root, database)
    created: list[dict[str, Any]] = []; texture_id = ""; flipbook_id = ""; mesh_id = ""; material_id = ""; audio_id = ""
    prompt, seed = str(row.get("prompt") or ""), int(row.get("seed", 1))
    for artifact in row.get("artifacts") or ():
        kind = str(artifact.get("kind") or "")
        if kind == "flipbook":
            path = source_root / "AI_Flipbook.png"; _generate_flipbook(path, prompt, seed, int(artifact.get("resolution", [256])[0]), int(artifact.get("frame_count", 16)))
            receipt = operations.import_asset(path, folder=folder, type_id="tc.texture", importer_settings={"texture_group": "effects", "srgb": True, "flipbook_frames": int(artifact.get("frame_count", 16))})
            flipbook_id = receipt.asset_id; created.append(_receipt(kind, path, receipt))
        elif kind == "texture":
            path = source_root / "AI_FlowNoise.png"; _generate_noise_texture(path, prompt, seed, int(artifact.get("resolution", [256])[0]))
            receipt = operations.import_asset(path, folder=folder, type_id="tc.texture", importer_settings={"texture_group": "effects", "srgb": False})
            texture_id = receipt.asset_id; created.append(_receipt(kind, path, receipt))
        elif kind == "mesh":
            path = source_root / "AI_FxMesh.obj"; _generate_fx_mesh(path, prompt)
            receipt = operations.import_asset(path, folder=folder, type_id="tc.static_mesh", importer_settings={"collision": "none", "purpose": "fx_particle"})
            mesh_id = receipt.asset_id; created.append(_receipt(kind, path, receipt))
        elif kind == "audio":
            path = source_root / "AI_FxAudio.wav"; _generate_fx_audio(path, prompt, seed)
            receipt = operations.import_asset(path, folder=folder, type_id="tc.audio_clip", importer_settings={"streaming": False, "purpose": "fx_one_shot"})
            audio_id = receipt.asset_id; created.append(_receipt(kind, path, receipt))
        elif kind == "material":
            receipt = materials.create_material(f"M_AI_FX_{str(row['proposal_id'])[:8]}", preset="unlit", blend_mode="additive", folder=folder)
            material_id = receipt.asset_id
            materials.update_properties(material_id, {"domain": "surface", "shading_model": "unlit", "blend_mode": "additive", "two_sided": True, "ai_generated": True, "generation_prompt": prompt, "provenance": row.get("provenance")})
            created.append({"kind": kind, "asset_id": material_id, "source_path": str(receipt.destination_path)})
    before = deepcopy(current); wired = deepcopy(current)
    for emitter in wired.get("emitters") or []:
        for renderer in emitter.get("renderers") or []:
            if material_id: renderer["material_asset_id"] = material_id
            if flipbook_id and renderer.get("type") in {"sprite", "ribbon", "beam", "decal", "volume_sprite"}:
                renderer["texture_asset_id"] = flipbook_id; renderer["flipbook"] = {"frames": next((int(item.get("frame_count", 16)) for item in row["artifacts"] if item.get("kind") == "flipbook"), 16), "mode": "over_life"}
            elif texture_id and renderer.get("type") in {"sprite", "ribbon", "beam", "decal", "volume_sprite"}: renderer["texture_asset_id"] = texture_id
            if mesh_id and renderer.get("type") == "mesh": renderer["mesh_asset_id"] = mesh_id
        if audio_id:
            emitter.setdefault("modules", []).append({"id": f"{emitter['id']}_generated_audio", "type": "event_generator", "phase": "event_handler", "enabled": True, "parameters": {"event": "spawn_audio", "audio_asset_id": audio_id}, "version": 1, "source_extensions": []})
            if emitter.get("simulation_target") == "gpu": emitter["simulation_target"] = "cpu"
    try:
        after = effects.update(asset_id, wired, replace=True)
        errors = [issue for issue in effects.validate(asset_id) if issue.severity == "error"]
        if errors: raise ValueError("Generated FX media wiring is invalid: " + " ".join(issue.message for issue in errors))
    except Exception:
        effects.update(asset_id, before, replace=True); raise
    return {"schema": "tech_connector.ai.fx_media_receipt.v1", "asset_id": asset_id, "proposal_id": row["proposal_id"], "created_assets": created, "before": before, "after_fingerprint": effect_fingerprint(after), "properties": after, "source_directory": str(source_root)}


def undo_fx_media_wiring(effects: EffectAssetService, asset_id: str, receipt: Mapping[str, Any]) -> dict[str, Any]:
    if receipt.get("schema") != "tech_connector.ai.fx_media_receipt.v1" or str(receipt.get("asset_id")) != str(asset_id): raise ValueError("FX media receipt does not belong to this effect.")
    if effect_fingerprint(effects.properties(asset_id)) != str(receipt.get("after_fingerprint") or ""): raise RuntimeError("The effect has newer edits; generated media wiring was not undone.")
    return effects.update(asset_id, dict(receipt.get("before") or {}), replace=True)


def _generate_flipbook(path: Path, prompt: str, seed: int, resolution: int, frames: int) -> None:
    columns = math.ceil(math.sqrt(frames)); rows = math.ceil(frames / columns); frame_size = max(16, resolution // columns)
    image = Image.new("RGBA", (columns * frame_size, rows * frame_size), (0, 0, 0, 0)); draw = ImageDraw.Draw(image, "RGBA"); rng = random.Random(seed)
    color = _prompt_color(prompt)
    for frame in range(frames):
        x0, y0 = (frame % columns) * frame_size, (frame // columns) * frame_size; progress = frame / max(1, frames - 1)
        radius = frame_size * (0.08 + 0.42 * math.sin(math.pi * progress)); alpha = round(255 * (1.0 - progress) ** 1.4)
        for layer in range(9, 0, -1):
            jitter_x, jitter_y = rng.uniform(-2, 2), rng.uniform(-2, 2); r = radius * layer / 9
            draw.ellipse((x0 + frame_size / 2 - r + jitter_x, y0 + frame_size / 2 - r + jitter_y, x0 + frame_size / 2 + r + jitter_x, y0 + frame_size / 2 + r + jitter_y), fill=(*color, max(0, alpha // layer)))
    image.save(path, format="PNG", optimize=True)


def _generate_noise_texture(path: Path, prompt: str, seed: int, resolution: int) -> None:
    rng = random.Random(seed); color = _prompt_color(prompt); pixels = []
    lattice = [[rng.random() for _x in range(17)] for _y in range(17)]
    for y in range(resolution):
        for x in range(resolution):
            gx, gy = x / max(1, resolution - 1) * 16, y / max(1, resolution - 1) * 16; ix, iy = min(15, int(gx)), min(15, int(gy)); fx, fy = gx - ix, gy - iy
            smooth = lambda value: value * value * (3 - 2 * value); sx, sy = smooth(fx), smooth(fy)
            a = lattice[iy][ix] * (1 - sx) + lattice[iy][ix + 1] * sx; b = lattice[iy + 1][ix] * (1 - sx) + lattice[iy + 1][ix + 1] * sx; value = a * (1 - sy) + b * sy
            pixels.append((*[round(channel * value) for channel in color], round(255 * value)))
    image = Image.new("RGBA", (resolution, resolution)); image.putdata(pixels); image.save(path, format="PNG", optimize=True)


def _generate_fx_mesh(path: Path, prompt: str) -> None:
    ring = "ring" in prompt.casefold(); vertices = []; faces = []
    if ring:
        segments = 24
        for index in range(segments):
            angle = 2 * math.pi * index / segments
            for radius in (0.8, 1.0): vertices.append((math.cos(angle) * radius, 0.0, math.sin(angle) * radius))
        for index in range(segments):
            a, b = index * 2, ((index + 1) % segments) * 2; faces.append((a + 1, a + 2, b + 2, b + 1))
    else:
        vertices = [(0, 0.8, 0), (-0.25, -0.4, -0.15), (0.3, -0.35, -0.1), (0.05, -0.2, 0.35)]; faces = [(1, 2, 3), (1, 4, 2), (2, 4, 3), (3, 4, 1)]
    lines = [f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in vertices] + ["f " + " ".join(str(value) for value in face) for face in faces]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _generate_fx_audio(path: Path, prompt: str, seed: int) -> None:
    sample_rate, duration = 44100, 1.5; rng = random.Random(seed); samples = []
    kind = prompt.casefold()
    for index in range(round(sample_rate * duration)):
        t = index / sample_rate; envelope = math.exp(-4.5 * t)
        if "whoosh" in kind: value = math.sin(2 * math.pi * (180 + 620 * t) * t) * envelope
        elif "crackle" in kind: value = (rng.uniform(-1, 1) if rng.random() < 0.08 else 0.0) * envelope
        else: value = (0.65 * rng.uniform(-1, 1) + 0.35 * math.sin(2 * math.pi * 55 * t)) * envelope
        samples.append(max(-32767, min(32767, round(value * 22000))))
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1); stream.setsampwidth(2); stream.setframerate(sample_rate); stream.writeframes(struct.pack("<" + "h" * len(samples), *samples))


def _prompt_color(prompt: str) -> tuple[int, int, int]:
    colors = {"blue": (45, 120, 255), "cyan": (35, 235, 255), "green": (50, 255, 100), "purple": (170, 55, 255), "pink": (255, 60, 170), "red": (255, 45, 20), "orange": (255, 120, 15), "gold": (255, 190, 35), "white": (255, 255, 255)}
    lower = prompt.casefold(); return next((value for key, value in colors.items() if key in lower), (255, 125, 30))


def _receipt(kind: str, path: Path, receipt: Any) -> dict[str, Any]:
    return {"kind": kind, "asset_id": receipt.asset_id, "source_path": str(path), "content_sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "destination_path": str(receipt.destination_path)}


def _estimate_bytes(plan: list[dict[str, Any]]) -> int:
    total = 0
    for row in plan:
        if row["kind"] in {"flipbook", "texture"}: total += int(row["resolution"][0]) ** 2 * 4
        elif row["kind"] == "audio": total += 44100 * 2 * 2
        else: total += 65536
    return total


__all__ = ["AI_FX_MEDIA_SCHEMA", "preview_fx_media_generation", "generate_and_wire_fx_media", "undo_fx_media_wiring"]
