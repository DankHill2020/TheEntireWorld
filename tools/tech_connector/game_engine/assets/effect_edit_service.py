"""Compare approved effect graphs with their saved inputs and publish recoverable edits."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import asdict
import json
from pathlib import Path
import tempfile
from uuid import UUID, uuid4

from tech_connector.services.execution_journal import fingerprint
from tech_connector.services.state_inspection import _project_target
from ..authoring import ai_fx_creation_service as compiler
from .asset_batch_readback import _bytes, _hash
from .asset_database_service import AssetDatabase
from .asset_metadata_service import asset_metadata_path
from .asset_operations_service import (
    _ImportState, _import_pair, _read_asset_document, _reimport_revision,
)
from .effect_asset_service import EFFECT_SYSTEM_SCHEMA, _effect_references, normalize_effect_properties
from .effect_creation_service import _expected_proposal, _KIND, _result

METHODS = {"apply_ai_effect", "undo_ai_effect"}
_REVIEW = ContextVar("reviewed_effect_edit", default=None)


def _source(db, root, key):
    state, document = _read_asset_document(db, root, key, _KIND)
    if (document.get("schema") != EFFECT_SYSTEM_SCHEMA or document.get("type_id") != _KIND
            or not isinstance(document.get("properties"), dict)):
        raise ValueError("Expected a saved native effect graph.")
    graph = normalize_effect_properties(document["properties"])
    if (_bytes(document["properties"]) != _bytes(graph)
            or not _effect_references(graph).issubset(state.dependencies[0])):
        raise ValueError("The saved effect needs normalization or dependency repair before editing.")
    return state, document


def _resources(db, edges):
    """Pin each resource without including reverse links being changed by the edit."""
    pins = {}
    for key, kind in sorted(edges):
        record = db.asset(key)
        if not record:
            raise ValueError(f"Missing {kind} dependency {key}.")
        state = _ImportState.read(db, record.source_path)
        if state.record != record:
            raise ValueError(f"Ambiguous {kind} dependency {key}.")
        pins[key] = fingerprint([state.registry, asdict(record), state.files, state.dependencies[0]])
    return pins


def _source_revision(state, pins):
    return fingerprint([_reimport_revision(state), pins])


def preview(service, key, prompt, platform, quality, seed):
    with AssetDatabase.read_only_snapshot(service.database.database_path) as db:
        state, document = _source(db, service.project_root, key)
        pins = _resources(db, state.dependencies[0])
    proposal = compiler.propose_fx_from_prompt(
        prompt, existing=document["properties"], platform=platform, quality=quality, seed=seed,
    )
    return {**proposal, "asset_id": key, "source_revision": _source_revision(state, pins)}


def _validate_proposal(key, row, state, graph, pins):
    if (row.get("schema") != compiler.AI_FX_PROPOSAL_SCHEMA or row.get("safe_to_apply") is not True
            or not row.get("source_fingerprint") or type(row.get("seed")) is not int
            or any(not isinstance(row.get(k), str) or not row[k].strip()
                   for k in ("prompt", "platform", "quality", "proposal_id"))):
        raise ValueError("Missing or unsafe AI FX proposal. Preview the effect again.")
    if row["source_fingerprint"] != compiler.effect_fingerprint(graph):
        raise RuntimeError("The effect changed after this preview. Generate a fresh proposal before applying it.")
    if str(UUID(row["proposal_id"])) != row["proposal_id"]:
        raise ValueError("Invalid proposal identifier.")
    request = {k: row[k] for k in ("prompt", "platform", "quality", "seed")}
    if compiler._quality_key(request["quality"]) != request["quality"]:
        raise ValueError("Unsupported effect quality.")
    expected = _expected_proposal(request, graph, row["proposal_id"])
    # Standalone previews made from properties only lack an asset identity.
    # The editor always binds both fields, including for same-content replacements.
    if "asset_id" in row or "source_revision" in row:
        expected.update(asset_id=key, source_revision=_source_revision(state, pins))
    if _bytes(expected) != _bytes(row):
        raise ValueError("The request, asset revision or validated effect graph differs from its preview.")
    return expected["properties"]


def _origin(db, state, receipt):
    # Include resources needed only for undo, even after removing their edges.
    edges = set(state.dependencies[0]) | _effect_references(receipt["before"])
    return fingerprint([_reimport_revision(state), _resources(db, edges), _hash(_bytes(receipt))])


def record_origin(batch, state, receipt):
    """Record undo provenance in the transaction that registers the graph."""
    batch.record_publication("effect:" + receipt["publication_id"], _origin(batch, state, receipt))


def _restore_graph(db, key, receipt, state, graph, *, schema="tech_connector.ai.fx_apply_receipt.v1"):
    marker = receipt.get("publication_id")
    before = receipt.get("before")
    if (receipt.get("schema") != schema or receipt.get("asset_id") != key
            or not isinstance(marker, str) or not isinstance(before, dict)
            or receipt.get("before_fingerprint") != compiler.effect_fingerprint(before)):
        raise ValueError("Missing or invalid effect undo evidence.")
    if (receipt.get("after_fingerprint") != compiler.effect_fingerprint(graph)
            or _bytes(receipt.get("properties")) != _bytes(graph)
            or db.publication_revision("effect:" + marker) != _origin(db, state, receipt)):
        raise RuntimeError("The effect or its undo evidence changed. Undo stopped to protect newer edits.")
    return before


def publish_graph(service, before, document, edges, **options):
    """Compare both file versions and replace the full graph and edge list together."""
    record = before.record
    trash = _project_target(service.project_root, str(service.project_root / ".tech_connector" / "trash"))
    trash.mkdir(parents=True, exist_ok=True)
    staged = Path(tempfile.mkdtemp(dir=trash, prefix="import-")) / record.source_path.name
    content = _bytes(document)
    with staged.open("xb") as stream:
        stream.write(content)
    with asset_metadata_path(staged).open("xb") as stream:
        stream.write(asset_metadata_path(record.source_path).read_bytes())
    wanted = _import_pair(staged)
    if not all(wanted) or wanted[0][1] != _hash(content) or wanted[1][1] != before.files[1][1]:
        raise OSError("The prepared effect or identity changed.")

    service.operations._exchange_import(
        record.source_path, record.asset_id, before, staged, wanted, _KIND, record.metadata,
        dependencies=edges, **options,
    )
    if staged.parent.is_dir() and not any(staged.parent.iterdir()):
        staged.parent.rmdir()


class EffectEdit:
    """Pin an edit and compare its predicted graph and edges with a fresh registry read."""

    def __init__(self, root, params, method, publication=None, database=None):
        self.root = Path(root).resolve(strict=True)
        self.database = database or _project_target(self.root, str(self.root / ".tech_connector" / "assets.sqlite3"))
        self.method = method
        self.apply = method == "apply_ai_effect"
        field = "proposal" if self.apply else "receipt"
        if method not in METHODS or set(params) != {"asset_id", field} or not isinstance(params[field], dict):
            raise ValueError("Expected an effect asset ID and a reviewed proposal or receipt.")
        self.row = deepcopy(params[field])
        self.key = params["asset_id"]
        self.publication = publication or uuid4().hex
        self.documents = {("reimport", self.key)}

    def _capture(self, db, state, document):
        graph = document["properties"]
        edges = set(state.dependencies[0])
        pins = _resources(db, edges)
        if self.apply:
            output = _validate_proposal(self.key, self.row, state, graph, pins)
        else:
            output = _restore_graph(db, self.key, self.row, state, graph)
        self._prepare_graph(db, state, document, output, pins)
        if self.apply:
            receipt = _result(self.key, graph, self.row, self.document)["receipt"]
            self.result = {**receipt, "publication_id": self.publication}
        else:
            self.result = deepcopy(output)

    def _prepare_graph(self, db, state, document, output, pins):
        self.before = state
        graph = document["properties"]
        edges = set(state.dependencies[0])
        self.document = {**document, "properties": output}
        self.edges = sorted((edges - _effect_references(graph)) | _effect_references(output))
        if self.key in {key for key, _ in self.edges} or len({key for key, _ in self.edges}) != len(self.edges):
            raise ValueError("Ambiguous or recursive effect references.")
        self.inputs = {**pins, **_resources(db, self.existing_inputs(self.edges))}
        self.original = {"published": False, "state": fingerprint([
            self.method, self.key, _hash(_bytes(self.row)), _source_revision(state, self.inputs),
        ])}

    def existing_inputs(self, edges):
        return [(k, kind) for k, kind in edges if k not in getattr(self, "created_ids", ())]

    def require_vacant(self):
        with AssetDatabase.read_only_snapshot(self.database) as db:
            if db.publication_revision(self.publication) is not None:
                raise ValueError("This effect edit was already published.")
            self._capture(db, *_source(db, self.root, self.key))

    def vacant(self):
        return self.original

    def _state(self, state, edges, digest, revision, pins):
        record = state.record
        return {"published": True, "state": fingerprint([
            self.method, self.publication, _hash(_bytes(self.row)), state.registry, record.asset_id,
            str(record.source_path), record.metadata, record.asset_type, revision, digest,
            state.files[1][1], edges, state.dependencies[1], pins,
        ])}

    def expected(self):
        record = self.before.record
        digest = _hash(_bytes(self.document))
        revision = record.revision + int(record.content_hash != digest)
        return self._state(self.before, self.edges, digest, revision, {k: self.inputs[k] for k, _ in self.existing_inputs(self.edges)})

    @contextmanager
    def guard(self):
        token = _REVIEW.set(self)
        try:
            yield
        finally:
            _REVIEW.reset(token)

    def read(self):
        with AssetDatabase.read_only_snapshot(self.database) as db:
            state, document = _source(db, self.root, self.key)
            seal = db.publication_revision(self.publication)
            if seal is None:
                self._capture(db, state, document)
                return self.vacant()
            graph = self.row.get("properties" if self.apply else "before")
            if seal != _reimport_revision(state) or _bytes(document["properties"]) != _bytes(graph):
                raise OSError("The effect or its registration changed after publication.")
            edges = state.dependencies[0]
            result = self._state(state, edges, state.record.content_hash, state.record.revision, _resources(db, edges))
            return {**result, "file_revisions": seal}

    def confirm(self, db, key):
        current = self.read()
        current.pop("file_revisions", None)
        if key != self.key or self.database != db.database_path or current != self.expected():
            raise ValueError("The saved effect differs from the approved change.")

    def check_inputs(self, db):
        edges = set(self.before.dependencies[0]) | set(self.edges)
        if _resources(db, self.existing_inputs(edges)) != self.inputs:
            raise OSError("A resource used by this effect changed during publication.")

    def save_undo(self, batch, saved):
        record_origin(batch, saved, self.result)

    def publish(self, service):
        publish_graph(
            service, self.before, self.document, self.edges,
            publication=self.publication, check_inputs=self.check_inputs,
            record_evidence=self.save_undo if self.apply else None, children=getattr(self, "children", None),
        )
        self.confirm(service.database, self.key)
        return self.result


def review(root, params, method, database=None):
    active = _REVIEW.get()
    plan = EffectEdit(root, params, method, active.publication if active else None, database)
    plan.require_vacant()
    if active and (plan.root != active.root or plan.database != active.database
                   or plan.vacant() != active.vacant() or plan.expected() != active.expected()):
        raise ValueError("The effect, requested changes or resources changed since approval.")
    return plan


def edit(service, key, method, row):
    field = "proposal" if method == "apply_ai_effect" else "receipt"
    params = {"asset_id": key, field: dict(row or {})}
    plan = review(service.project_root, params, method, service.database.database_path)
    return plan.publish(service)
