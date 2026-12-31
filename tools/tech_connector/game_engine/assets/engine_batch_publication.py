"""One reviewed publication for a complete engine export, including its two archives."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import re

from tech_connector.services.state_inspection import _project_target

from . import asset_batch_readback as batch
from .asset_database_service import AssetDatabase
from .asset_type_registry import builtin_asset_type_registry
from .engine_asset_conversion_service import EngineAssetConversionService, SCHEMA, _run_inventory


METHOD = "convert_engine_asset_batch"
REPORT = "tech_connector.engine_asset_conversion_report.v1"
_DOMAINS = {"audio": "Audio", "effects": "Effects", "data": "Data", "animation": "Animation"}


def _sections(source):
    provider = str(source.get("provider") or "").strip().casefold()
    sections = source.get("sections")
    if (source.get("schema") != SCHEMA or provider not in {"unity", "unreal"}
            or not isinstance(sections, list) or not sections):
        raise ValueError("Review a non-empty Unity or Unreal engine export.")
    ids = []
    for index, row in enumerate(sections):
        if (not isinstance(row, dict) or not isinstance(row.get("domain"), str) or row["domain"] not in _DOMAINS
                or not isinstance(row.get("payload"), dict)):
            raise ValueError("Every reviewed section needs a supported domain and an exported payload.")
        if row["domain"] == "data":
            group, first, second = (("scriptable_objects", "fields", "values") if provider == "unity"
                                    else ("data_assets", "values", "properties"))
            items = row["payload"].get(group)
            if not isinstance(items, list):
                raise ValueError("Supply exported data rows for this engine.")
            for item in items:
                if (not isinstance(item, dict)
                        or any(item.get(k) is not None and not isinstance(item[k], dict) for k in (first, second))
                        or (item.get(first) and item.get(second) and item[first] != item[second])):
                    raise ValueError("A data row must identify one unambiguous set of values.")
        identifier = row.get("id", index)
        if type(identifier) not in (int, str) or not str(identifier).strip():
            raise ValueError("A batch section requires an unambiguous ID.")
        ids.append(str(identifier))
    if len(ids) != len(set(ids)):
        raise ValueError("Conversion section IDs must be unique.")
    return provider, ids


def _binding(marker, index, source_id, source, report, digests):
    return {"publication": marker, "section": index, "source_id": source_id,
            "source": str(source), "source_sha256": digests[0],
            "report": str(report), "report_sha256": digests[1]}


def _verify_archives(marker, documents, read):
    if (not documents or not re.fullmatch("[0-9a-f]{32}", marker)
            or batch._publication_keys(marker, documents) != documents):
        raise ValueError("Unconfirmed batch registration identities.")

    # Derive the only two permitted archive paths from the reserved documents.
    # Never open a path supplied by a document or a conversion report.
    first = next(iter(documents))
    parent = first.parent.parent if first.parent.name == "Schemas" else first.parent
    run = parent.parent
    if not run.is_absolute() or ".." in run.parts or run.name != "import_" + marker:
        raise ValueError("Invalid batch conversion directory.")
    source, report = run / "source.json", run / "report.json"
    original, saved = read(source), read(report)
    digests = batch._hash(original), batch._hash(saved)
    request, result = json.loads(original), json.loads(saved)
    provider, ids = _sections(request)
    if (original != batch._bytes(request) or saved != batch._bytes(result)
            or result["schema"] != REPORT or result["provider"] != provider
            or result["source_archive"] != str(source) or result["standalone_runtime_ready"] is not False
            or result["requires_runtime_validation"] is not True
            or not isinstance(result["sections"], list) or len(result["sections"]) != len(ids)):
        raise ValueError("The conversion report does not describe the archived request.")

    roles = [Counter() for _ in ids]
    mappings = [{} for _ in ids]
    assets = [[] for _ in ids]
    types = builtin_asset_type_registry()
    for path, key in documents.items():
        doc = json.loads(read(path))
        claim = doc["engine_batch"]
        index, role = claim["section"], claim["source_id"]
        if (type(index) is not int or not 0 <= index < len(ids)
                or claim != _binding(marker, index, role, source, report, digests)):
            raise ValueError("Invalid conversion archive ownership.")
        kind = doc["type_id"]
        folder = run / str(index)
        if kind == "tc.data_schema":
            folder /= "Schemas"
        if (path.parent != folder or path.name != doc["name"] + types.require(kind).extensions[0]
                or (role is None) != (kind == "tc.data_schema")):
            raise ValueError("A converted document does not belong to its section.")
        if role is not None:
            if not isinstance(role, str) or not role.strip() or role in mappings[index]:
                raise ValueError("Ambiguous source in a conversion section.")
            mappings[index][role] = key
        roles[index][kind, role] += 1
        assets[index].append(key)

    for index, row in enumerate(request["sections"]):
        item = result["sections"][index]
        domain, payload = row["domain"], row["payload"]
        expected = (batch._animation_roles(provider, payload) if domain == "animation"
                    else batch._conversion_roles(_DOMAINS[domain], provider, payload))
        status = "needs_review" if item["diagnostics"] else "converted_needs_validation"
        if (not assets[index] or roles[index] != Counter(expected)
                or item["domain"] != domain or item["id"] != ids[index]
                or item["provider"] != provider or item["status"] != status
                or not isinstance(item["diagnostics"], list)
                or any(issue.get("severity") == "error" for issue in item["diagnostics"])
                or item.get("succeeded", True) is not True
                or item["asset_ids"] != sorted(assets[index]) or item["source_to_asset"] != mappings[index]
                or domain == "animation" and item["source_archive"] != str(
                    run / str(index) / "Source" / (marker + ".json"))):
            raise ValueError("The report differs from the converted section or its source roles.")
    return {source, report}


def validate_archives(marker, documents, read):
    """Prove ownership from staged files or journal snapshots without opening an editor."""
    try:
        return _verify_archives(marker, documents, read)
    except (OSError, TypeError, KeyError, AttributeError, IndexError, RuntimeError) as exc:
        raise ValueError("Incomplete conversion archive evidence.") from exc


class _Section(batch._Conversion):
    def reserve(self, kind, name, source=None, *, suffix=False, subfolder=""):
        # Each section has a private destination. A competing file must never
        # change the approved name or cause recovery to select a new suffix.
        return super().reserve(kind, name, source, suffix=False, subfolder=subfolder)

    def report(self, identifier, domain):
        result = {"diagnostics": [], **self.result, "id": identifier, "domain": domain,
                  "asset_ids": sorted(self.ids.values())}
        # Engine-local GUIDs and export paths are preserved without a project
        # edge. An explicit Garden ID, however, must resolve before approval.
        external = sorted(key for key, evidence in self.inputs.items() if evidence is None)
        if any(key.strip().casefold().startswith("tc.asset.") for key in external):
            raise ValueError("A conversion section contains an unresolved Garden asset reference.")
        if external:
            result["diagnostics"] = [*result["diagnostics"], {
                "severity": "warning", "code": "external_engine_references", "source_ids": external,
                "message": "External engine references retained without registered Garden links.",
            }]
        result["status"] = "needs_review" if result["diagnostics"] else "converted_needs_validation"
        return result


class EngineBatchReview(batch.Review):
    """Translate the entire request before reserving a single visible output."""

    def __init__(self, root, method, params, publication=None, database=None, *, registry=None):
        self._initialize(root, method, params, publication, database)
        if (method != METHOD or set(params) - {"exported_data", "folder"}
                or not isinstance(params.get("exported_data"), dict)):
            raise ValueError("Expected an exported engine asset batch.")
        folder = params.get("folder", "Assets/Converted")
        if not isinstance(folder, (str, Path)) or not str(folder).strip():
            raise ValueError("Specify the conversion destination.")
        run = _project_target(self.root, str(self.root / folder / ("import_" + self.publication)))
        if any(run.is_relative_to(self.root / private) for private in (".tech_connector", ".git")):
            raise ValueError("Engine conversion requires a project content folder.")
        self.run = run
        source, report = run / "source.json", run / "report.json"
        self.sources[source] = batch._bytes(self.params["exported_data"])
        document = json.loads(self.sources[source])
        provider, ids = _sections(document)
        results, owners, reserved = [], {}, {}
        for index, row in enumerate(document["sections"]):
            domain = row["domain"]
            adapter = domain
            if domain == "data":
                adapter = "scriptable_objects" if provider == "unity" else "data_assets"
            try:
                section = _Section(self.root, self.database, self.publication, f"convert_{provider}_{adapter}",
                                   {"folder": run / str(index), "exported_data": row["payload"]}, reviewed=True)
            except (TypeError, KeyError, AttributeError, IndexError, OverflowError) as exc:
                raise ValueError(f"Malformed {domain} export in section {ids[index]}.") from exc
            for key, evidence in section.inputs.items():
                if self.inputs.setdefault(key, evidence) != evidence:
                    raise ValueError("A dependency changed between conversion sections.")
            if section.documents.keys() & self.documents.keys() or section.archive.keys() & self.sources.keys():
                raise ValueError("Overlapping conversion outputs.")
            self.sources.update(section.archive)
            self.documents.update(section.documents)
            reserved.update(section.ids)
            roles = {path: role for role, path in section.sources.items()}
            for path in section.documents:
                owners[path] = index, roles.get(path)
            results.append(section.report(ids[index], domain))

        if (reserved != batch._publication_keys(self.publication, self.documents)
                or len({path.name.casefold() for path in reserved}) != len(reserved)):
            raise ValueError("Reviewed conversion sections require distinct output filenames.")
        if self.inputs.keys() & (set(reserved.values()) | {role for _, role in owners.values()}):
            raise ValueError("Resolve cross-section references before reviewing a conversion.")
        with AssetDatabase.read_only_snapshot(self.database) as db:
            coverage = EngineAssetConversionService(self.root, db, registry).coverage(provider)
        self.conversion = {"schema": REPORT, "provider": provider, "source_archive": str(source),
                           "sections": results, "standalone_runtime_ready": False,
                           "requires_runtime_validation": True, "coverage": coverage}
        self.sources[report] = batch._bytes(self.conversion)
        digests = batch._hash(self.sources[source]), batch._hash(self.sources[report])
        for path, (doc, metadata, _) in self.documents.items():
            index, role = owners[path]
            binding = _binding(self.publication, index, role, source, report, digests)
            doc["engine_batch"] = binding
            metadata["engine_batch"] = dict(binding)

        def read(path):
            return self.sources[path] if path in self.sources else batch._bytes(self.documents[path][0])

        validate_archives(self.publication, reserved, read)
        self._approved = batch._hash(batch._bytes([self.expected(), self.conversion]))

    def read(self):
        # This run folder belongs to one publication. Proving the individual
        # reserved files cannot explain an extra write by another adapter.
        observed = super().read()
        expected_files = set(map(Path, observed.get("file_revisions", {})))
        expected_ids = {value[0] for path in self.documents if (value := observed["outputs"][str(path)])}
        with AssetDatabase.read_only_snapshot(self.database) as db:
            registered = {row.asset_id for row in db.list_assets() if row.source_path.is_relative_to(self.run)}
        files = _run_inventory(self.run) if self.run.exists() else set()
        if registered != expected_ids or files != expected_files:
            raise ValueError("Unaccounted files or registrations in the conversion folder.")
        return observed


def review_publication(root, method, params, publication=None, database=None):
    return EngineBatchReview(root, method, params, publication, database)


def publish_batch(service, payload, folder, review):
    """Rebuild from actual arguments and commit all sections under the original reservation."""
    if review is not batch.active_review(METHOD, service.project_root) or not isinstance(review, EngineBatchReview):
        raise ValueError("A complete engine batch requires an active publication review.")
    plan = EngineBatchReview(service.project_root, METHOD, {"exported_data": payload, "folder": folder},
                             review.publication, service.database.database_path, registry=service.registry)
    if (plan.inputs != review.inputs or plan.sources != review.sources
            or not review.matches_result(plan.conversion)):
        raise ValueError("The engine conversion changed after approval.")
    batch.publish(service.database, plan.documents)
    tracked = getattr(service.database._capture, "assets", None)
    if tracked is not None:
        tracked.created_sources.update(review.created_sources())
    return plan.conversion
