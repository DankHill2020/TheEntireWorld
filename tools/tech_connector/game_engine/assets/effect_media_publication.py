"""Stage generated FX media and its owning graph as one recoverable publication."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict
from io import BytesIO
import math
from pathlib import Path
import wave
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4, uuid5

from tech_connector.services.execution_journal import fingerprint
from tech_connector.services.state_inspection import _project_target
from ..authoring import ai_fx_media_service as media
from .asset_batch_readback import _bytes, _hash, _publication_keys
from .asset_batch_recovery import PreparedCreation
from .asset_database_service import AssetDatabase
from .asset_operations_service import _ImportState, _import_pair, _reimport_revision
from .asset_schema_service import merge_import_settings
from .effect_asset_service import normalize_effect_properties, validate_effect_properties
from .effect_edit_service import (
    EffectEdit, _REVIEW, _resources, _restore_graph, _source, _source_revision,
)
from .material_asset_service import MATERIAL_SCHEMA, _normalize_material, material_preset

METHODS = {"generate_ai_effect_media", "undo_ai_effect_media"}
_RECEIPT = "tech_connector.ai.fx_media_receipt.v1"
_FILES = {
    "flipbook": ("AI_Flipbook.png", "tc.texture"),
    "texture": ("AI_FlowNoise.png", "tc.texture"),
    "mesh": ("AI_FxMesh.obj", "tc.static_mesh"),
    "audio": ("AI_FxAudio.wav", "tc.audio_clip"),
}


def preview(service, key, prompt, seed, resolution, frame_count):
    with AssetDatabase.read_only_snapshot(service.database.database_path) as db:
        state, document = _source(db, service.project_root, key)
        pins = _resources(db, state.dependencies[0])
    proposal = media.preview_fx_media_generation(
        prompt, document["properties"], seed=seed, resolution=resolution, frame_count=frame_count,
    )
    return {**proposal, "asset_id": key, "source_revision": _source_revision(state, pins)}


def _check_proposal(row, key, graph, revision):
    token = row.get("proposal_id")
    if (not isinstance(token, str) or str(UUID(token)) != token or row.get("safe_to_generate") is not True
            or row.get("schema") != media.AI_FX_MEDIA_SCHEMA):
        raise ValueError("Invalid or unapproved media proposal.")
    if row.get("source_fingerprint") != media.effect_fingerprint(graph):
        raise RuntimeError("The effect changed after media preview. Generate a fresh media proposal.")
    expected = media.preview_fx_media_generation(
        row.get("prompt"), graph, seed=row.get("seed"), resolution=row.get("resolution"),
        frame_count=row.get("frame_count"),
    )
    expected.update(proposal_id=token, asset_id=key, source_revision=revision)
    if _bytes(row) != _bytes(expected):
        raise ValueError("The selected graph, resource versions or requested media differ from the preview.")


def _check_content(role, data, row):
    """Decode the delivered content independently of the procedural generators."""
    if role in {"texture", "flipbook"}:
        from PIL import Image

        size = row["resolution"]
        expected = (size, size)
        if role == "flipbook":
            frames = row["frame_count"]
            columns = math.ceil(math.sqrt(frames))
            cell = max(16, size // columns)
            expected = columns * cell, math.ceil(frames / columns) * cell
        with Image.open(BytesIO(data)) as image:
            if image.format != "PNG" or image.mode != "RGBA" or image.size != expected:
                raise ValueError("Generated image does not match the reviewed layout.")
            image.load()
            if image.getbbox() is None:
                raise ValueError("Generated image is completely transparent.")
    elif role == "audio":
        try:
            with wave.open(BytesIO(data)) as clip:
                if (clip.getnchannels(), clip.getsampwidth(), clip.getframerate(), clip.getnframes()) != (
                        1, 2, 44100, 66150):
                    raise ValueError("Unexpected generated audio format.")
                samples = clip.readframes(clip.getnframes())
                if len(samples) != 132300 or not any(samples):
                    raise ValueError("Generated audio was truncated or silent.")
        except (wave.Error, EOFError) as exc:
            raise ValueError("Invalid WAV clip.") from exc
    elif role == "mesh":
        vertices, faces = [], []
        ring = "ring" in row["prompt"].casefold()
        for line in data.decode("ascii").splitlines():
            tag, *values = line.split()
            if tag == "v" and len(values) == 3 and all(math.isfinite(float(x)) for x in values):
                vertices.append(tuple(map(float, values)))
            elif tag == "f" and len(values) == (4 if ring else 3):
                faces.append(tuple(map(int, values)))
            else:
                raise ValueError("Invalid FX mesh element.")
        if ((len(vertices), len(faces)) != ((48, 24) if ring else (4, 4))
                or len(set(vertices)) != len(vertices) or len(set(faces)) != len(faces)
                or any(len(set(face)) != len(face) for face in faces)
                or {i for face in faces for i in face} != set(range(1, len(vertices) + 1))):
            raise ValueError("Generated mesh has incomplete or invalid geometry.")


def _generate_file(role, path, row):
    prompt, seed = row["prompt"], row["seed"]
    if role == "flipbook":
        media._generate_flipbook(path, prompt, seed, row["resolution"], row["frame_count"])
        settings = {"texture_group": "effects", "srgb": True, "flipbook_frames": row["frame_count"]}
    elif role == "texture":
        media._generate_noise_texture(path, prompt, seed, row["resolution"])
        settings = {"texture_group": "effects", "srgb": False}
    elif role == "mesh":
        media._generate_fx_mesh(path, prompt)
        settings = {"collision": "none", "purpose": "fx_particle"}
    elif role == "audio":
        media._generate_fx_audio(path, prompt, seed)
        settings = {"streaming": False, "purpose": "fx_one_shot"}
    else:
        raise ValueError("Unsupported media type.")
    kind = _FILES[role][1]
    data = path.read_bytes()
    _check_content(role, data, row)
    return {"type_id": kind, "source_bytes": data}, merge_import_settings(kind, settings)


def _material(row):
    return {
        "schema": MATERIAL_SCHEMA, "type_id": "tc.material", "name": "M_AI_FX_" + row["proposal_id"][:8],
        "properties": _normalize_material({
            **material_preset("unlit"), "domain": "surface", "shading_model": "unlit",
            "blend_mode": "additive", "two_sided": True, "ai_generated": True,
            "generation_prompt": row["prompt"], "provenance": row["provenance"],
        }),
    }


def _prepare_media(folder, row, marker):
    documents, sources, roles = {}, {}, {}
    with TemporaryDirectory() as temp:
        for item in row["artifacts"]:
            role = item["kind"]
            if role == "material":
                doc = _material(row)
                path = folder / (doc["name"] + ".material.tcasset")
                metadata = {}
            else:
                path = folder / _FILES[role][0]
                source = folder / "Source" / marker / path.name
                doc, settings = _generate_file(role, Path(temp) / path.name, row)
                sources[source] = doc["source_bytes"]
                metadata = {"import_source": str(source), "importer_settings": settings}
            documents[path] = doc, metadata, ()
            roles[path] = role
    children = PreparedCreation(marker, documents, sources)
    rows = []
    for path, key in children.keys.items():
        rows.append({
            "kind": roles[path], "asset_id": key, "destination_path": str(path),
            "source_path": documents[path][1].get("import_source", str(path)),
            "content_sha256": _hash(children.contents[path]),
        })
    return children, rows


def _measure(db, root, marker, rows):
    """Read every resource, even those without a renderer link. Never rely on a receipt hash alone."""
    versions = []
    for row in rows:
        path = _project_target(root, row["destination_path"])
        key = row["asset_id"]
        if _publication_keys(marker, [path])[path] != key:
            raise ValueError("Media asset does not belong to this publication.")
        state = _ImportState.read(db, path)
        record = state.record
        if (not record or not all(state.files) or record.asset_id != key or db.asset(key) != record
                or record.status != "ready" or record.revision != 1 or state.dependencies[0]
                or record.content_hash != state.files[0][1] or record.content_hash != row["content_sha256"]):
            raise OSError(f"Media document or registration changed at {path}.")
        versions.append([asdict(record), state.files])
        if row["kind"] == "material":
            if record.asset_type != "tc.material" or Path(row["source_path"]) != path:
                raise ValueError("Incorrect generated material.")
            continue
        source = _project_target(root, row["source_path"])
        original, sidecar = _import_pair(source)
        if (source != path.parent / "Source" / marker / path.name or not original or sidecar
                or db.asset_for_path(source) or record.asset_type != _FILES[row["kind"]][1]
                or original[1] != record.content_hash or record.metadata.get("import_source") != str(source)
                or record.metadata.get("import_source_modified_ns") != original[0][3]):
            raise OSError(f"Media source or importer changed at {source}.")
        versions.append(original)
    return fingerprint(versions)


class MediaEdit(EffectEdit):
    """Import sources and wire the effect together. API undo retains reusable media."""

    def __init__(self, root, params, method, publication=None, database=None):
        self.root = Path(root).resolve(strict=True)
        self.database = database or _project_target(self.root, str(self.root / ".tech_connector" / "assets.sqlite3"))
        self.method = method
        self.apply = method == "generate_ai_effect_media"
        field = "proposal" if self.apply else "receipt"
        fields = set(params) - ({"folder"} if self.apply else set())
        if method not in METHODS or fields != {"asset_id", field} or not isinstance(params[field], dict):
            raise ValueError("Expected an effect asset ID and a reviewed media proposal or receipt.")
        self.row = deepcopy(params[field])
        self.key = params["asset_id"]
        self.publication = publication or uuid4().hex
        self.documents = {("reimport", self.key)}
        self.created_ids = set()
        if self.apply:
            folder = params.get("folder", "Assets/Effects/Generated")
            self.folder = _project_target(self.root, str(self.root / folder))
            if self.folder.relative_to(self.root).parts[0].casefold() in {".git", ".tech_connector"}:
                raise ValueError("Invalid destination for generated media.")

    def _prepare_outputs(self):
        self.marker = uuid5(UUID(self.publication), "fx-media.v1").hex
        self.children, self.rows = _prepare_media(self.folder, self.row, self.marker)
        self.created_ids = set(self.children.keys.values())
        self.media_digest = fingerprint([self.rows, [
            [str(path), _hash(data)] for path, data in self.children.contents.items()
        ]])

    def _load_undo(self, db):
        self.marker = uuid5(UUID(self.row["publication_id"]), "fx-media.v1").hex
        self.rows = self.row["created_assets"]
        self.media_digest = self._check_media(db)

    def _check_media(self, db):
        actual = _measure(db, self.root, self.marker, self.rows)
        if db.publication_revision("media:" + self.marker) != actual:
            raise OSError("Generated source, document or registration changed since creation.")
        return actual

    def _capture(self, db, state, document):
        graph = document["properties"]
        pins = _resources(db, state.dependencies[0])
        if self.apply:
            _check_proposal(self.row, self.key, graph, _source_revision(state, pins))
            legacy = self.root / ".tech_connector" / "generated_fx_sources" / self.row["proposal_id"]
            if legacy.exists() or legacy.is_symlink():
                raise FileExistsError("A previous media generation already uses this preview.")
            self._prepare_outputs()
            self.children.check_vacant(db)
            ids = {r["kind"]: r["asset_id"] for r in self.rows}
            output = normalize_effect_properties(media._wire_media(graph, self.row, ids))
            errors = [issue.message for issue in validate_effect_properties(output) if issue.severity == "error"]
            if errors:
                raise ValueError("Invalid media wiring: " + " ".join(errors))
            self.result = {
                "schema": _RECEIPT, "publication_id": self.publication, "asset_id": self.key,
                "proposal_id": self.row["proposal_id"], "created_assets": self.rows,
                "before": graph, "before_fingerprint": media.effect_fingerprint(graph),
                "properties": output, "after_fingerprint": media.effect_fingerprint(output),
                "source_directory": str(self.folder / "Source" / self.marker),
            }
        else:
            output = _restore_graph(db, self.key, self.row, state, graph, schema=_RECEIPT)
            self._load_undo(db)
            self.result = deepcopy(output)
        self._prepare_graph(db, state, document, output, pins)
        self.original["media"] = self.media_digest

    def check_inputs(self, db):
        super().check_inputs(db)
        if not self.apply:
            self._check_media(db)

    def save_undo(self, batch, saved):
        super().save_undo(batch, saved)
        batch.record_publication("media:" + self.marker, _measure(batch, self.root, self.marker, self.rows))

    def expected(self):
        return {**super().expected(), "media": self.media_digest}

    def read(self):
        with AssetDatabase.read_only_snapshot(self.database) as db:
            state, document = _source(db, self.root, self.key)
            seal = db.publication_revision(self.publication)
            if seal is None:
                self._capture(db, state, document)
                return self.vacant()
            if seal != _reimport_revision(state):
                raise OSError("The edited graph or its registration changed.")
            if self.apply:
                self._prepare_outputs()
            else:
                self._load_undo(db)
            observed = self._check_media(db)
            if self.apply:
                for path, data in self.children.contents.items():
                    if path.read_bytes() != data:
                        raise OSError(f"Media differs from the reviewed bytes at {path}.")
            edges = state.dependencies[0]
            pins = _resources(db, self.existing_inputs(edges))
            result = self._state(state, edges, state.record.content_hash, state.record.revision, pins)
            return {**result, "media": self.media_digest, "file_revisions": fingerprint([seal, observed])}

    def matches_result(self, serialized):
        return _bytes(self.result) == _bytes(serialized)


def review(root, params, method, database=None):
    active = _REVIEW.get()
    plan = MediaEdit(root, params, method, active.publication if active else None, database)
    plan.require_vacant()
    if active and (plan.root != active.root or plan.database != active.database
                   or plan.vacant() != active.vacant() or plan.expected() != active.expected()):
        raise ValueError("The graph, media or resources changed since approval.")
    return plan


def edit(service, key, **params):
    method = "generate_ai_effect_media" if "proposal" in params else "undo_ai_effect_media"
    plan = review(service.project_root, {"asset_id": key, **params}, method, service.database.database_path)
    return plan.publish(service)
