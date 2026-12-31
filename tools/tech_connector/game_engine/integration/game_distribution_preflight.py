"""Read-only evidence review for a staged Garden game. Never grants publishing rights."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from . import manifest_readback
from .shipping_package_service import DEFAULT_MANIFEST_NAME


POLICY_SCHEMA = "tech_connector.game_distribution_policy.v1"
REPORT_SCHEMA = "tech_connector.game_distribution_preflight.v1"
_ORIGINS = {"project", "generated", "runtime", "third_party"}
_SOURCE_FIELDS = ("source", "revision", "license", "rights_reference", "notice")
_LICENSE_LINKS = {
    "CC-BY-3.0": "https://creativecommons.org/licenses/by/3.0/",
    "CC-BY-4.0": "https://creativecommons.org/licenses/by/4.0/",
}
_RUNTIME_NAMES = {
    "tcplayer", "tcplayer.exe", "tc_player", "tc_graph_runtime.dll", "libtc_graph_runtime.so",
    "libtc_graph_runtime.so.1", "libtc_graph_runtime.dylib", "libtc_android_app.so", "tc_web_app.wasm",
}


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _license_link(value: str) -> str:
    return _LICENSE_LINKS.get("-".join(value.upper().split()), "")


def _finding(code: str, action: str, path: str = "") -> dict[str, str]:
    return {"code": code, "path": path, "action": action}


def _bundled_sources() -> dict[str, list[dict[str, str]]]:
    """A cook may rename a file to its asset ID or expand a compressed pose cache."""
    from ..assets.default_character_service import default_character_directory, load_default_character_manifest

    manifest = load_default_character_manifest()
    index = {
        manifest["sha256"]: [{"source": manifest["source"], "origin": "character"}],
        manifest["native_cache"]["sha256"]: [{"source": manifest["native_cache"]["file"], "origin": "character"}],
    }
    library_path = default_character_directory() / "motions" / "library.json"
    library = json.loads(library_path.read_text(encoding="utf-8"))
    if library.get("schema") != "tech_connector.john_pose_library.v1":
        raise ValueError("Unsupported bundled motion library.")
    for group in library["attributions"]:
        license_id = group["license"]
        entry = {
            "source": group["url"], "license": license_id, "credit": group["credit"],
            "origin": "third_party", "license_url": _license_link(license_id),
            "changes": library.get("changes", ""),
        }
        for role in group["roles"]:
            clip = library["clips"][role]
            for digest in {clip["sha256"], clip.get("uncompressed_sha256")}:
                if digest and entry not in index.setdefault(digest, []):
                    index[digest].append(entry)
    return index


def _evidence_by_path(policy, target, digest, findings):
    if not policy:
        findings.append(_finding("policy_missing", "Supply a reviewed distribution policy for this target and inventory."))
        return {}
    if policy.get("schema") != POLICY_SCHEMA:
        findings.append(_finding("policy_schema", f"Use the {POLICY_SCHEMA} policy format."))
    if policy.get("target") != target:
        findings.append(_finding("policy_target", "Review a policy for this exact target."))
    if policy.get("content_sha256") != digest:
        findings.append(_finding("policy_changed", "Reconcile the measured file list and hashes before renewing review."))
    if not _text(policy.get("reviewed_by")):
        findings.append(_finding("reviewer_missing", "Record who reviewed this inventory."))
    if not _text(policy.get("runtime_distribution_reference")):
        findings.append(_finding("runtime_terms_missing", "Record a reviewed reference covering distribution of the runtime."))
    records = policy.get("artifacts")
    if not isinstance(records, list):
        findings.append(_finding("policy_artifacts", "Provide an artifacts list with one record per file."))
        return {}
    by_path = {}
    for record in records:
        name = _text(record.get("path")) if isinstance(record, Mapping) else ""
        if not name or name != record["path"] or name in by_path:
            findings.append(_finding("ambiguous_record", "Use one exact package-relative path per record.", name))
        else:
            by_path[name] = record
    return by_path


def _read_evidence(root, package, item):
    """Only read paths measured inside the package, never paths supplied by policy."""
    if item["size"] > 8 * 1024 * 1024:
        raise ValueError("Split notice files larger than 8 MiB.")
    data = bytearray()
    state = manifest_readback._file(root, package / item["path"], data)
    if state["sha256"] != item["sha256"]:
        raise ValueError("Evidence changed during review. Rebuild the inventory.")
    return data.decode("utf-8-sig")


def _check_notice(source, credit, path, notices, findings):
    name = source["notice"]
    expected = credit.get("license_url") or _license_link(source["license"])
    if name == "not_required" and not expected:
        return
    text = notices(name) if name != "not_required" and name != path else ""
    if not text:
        findings.append(_finding("notice_missing", "Include a separate nonempty UTF-8 notice up to 8 MiB in the package.", path))
        return
    if expected:
        attributed = credit or source
        required = [attributed["source"], expected, attributed["changes"]]
        if not attributed["credit"] or attributed["credit"] not in text or any(part not in text for part in required if part):
            findings.append(_finding("notice_incomplete", "Supply the source credit, source reference, license link and applicable changes in the notice.", path))


def _check_artifact(item, record, known, notices, findings):
    path = item["path"]
    if not record:
        findings.append(_finding("unreviewed_file", "Add per-source provenance and review evidence for this file.", path))
        return []
    if record.get("sha256") != item["sha256"]:
        findings.append(_finding("file_changed", "Review the current bytes and replace the stale hash.", path))
    sources = record.get("sources")
    if not isinstance(sources, list) or not sources:
        findings.append(_finding("sources_missing", "List all contributing sources, including embedded libraries and content.", path))
        return []
    evidence = []
    for row in sources:
        if not isinstance(row, Mapping) or _text(row.get("origin")) not in _ORIGINS:
            findings.append(_finding("origin_missing", "Identify a project, generated, runtime or third_party origin.", path))
            continue
        source = {key: _text(row.get(key)) for key in ("origin", "credit", "changes", *_SOURCE_FIELDS)}
        missing = [key for key in _SOURCE_FIELDS if not source[key]]
        if missing:
            findings.append(_finding("provenance_missing", "Supply " + ", ".join(missing) + " for this source.", path))
            continue
        evidence.append(source)
        credit = next((entry for entry in known if entry.get("origin") == "third_party"
                       and entry["source"] == source["source"]), {})
        _check_notice(source, credit, path, notices, findings)
    if Path(path).name.casefold() in _RUNTIME_NAMES and not any(row["origin"] == "runtime" for row in evidence):
        findings.append(_finding("runtime_source_missing", "Identify the engine runtime version and distribution reference.", path))
    for entry in known:
        if entry["origin"] == "third_party" and not any(
            row["origin"] == "third_party" and row["source"] == entry["source"]
            and row["license"] == entry["license"] for row in evidence
        ):
            findings.append(_finding("source_mismatch", "Use the bundled source URL and its recorded license.", path))
    return evidence


def preflight_game_distribution(
    project_root: str | Path, package_directory: str | Path, *, target: str,
    policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Inventory a local staging folder and report gaps in digest-bound review records.

    The policy names the target, content_sha256, reviewed_by, runtime_distribution_reference
    and artifacts. Each artifact has path, sha256 and sources. Each source has origin,
    source, revision, license, rights_reference and notice (relative path or not_required).
    For CC BY 3.0 or 4.0, provide credit and any changes unless a matching bundled
    record supplies them. Other licenses need a reviewer to check notice contents.
    Supplied references are declarations only. This never grants release approval.
    """
    root = Path(project_root).resolve(strict=True)
    folder = manifest_readback._project_path(root, root / package_directory)
    if not folder.is_dir():
        raise FileNotFoundError("Choose an existing staging folder inside the project.")
    target = _text(target).casefold()
    if not target or (policy is not None and not isinstance(policy, Mapping)):
        raise ValueError("Provide a target and an optional policy mapping.")
    # Keep the generated shipping envelope outside its own payload digest.
    envelope = folder / DEFAULT_MANIFEST_NAME
    rows = manifest_readback._inventory(root, folder, envelope)
    digest = manifest_readback._digest(rows)
    findings = []
    if not rows:
        findings.append(_finding("empty_package", "Select a staging directory with player files."))
    if envelope.exists():
        try:
            raw = bytearray()
            manifest_readback._file(root, envelope, raw)
            package = manifest_readback._document(raw, "create_shipping_package_manifest")
            if digest != package.get("content_sha256") or digest != manifest_readback._digest(package.get("files")):
                raise ValueError("Inventory differs.")
        except (ValueError, TypeError):
            findings.append(_finding("manifest_mismatch", "Reconcile the shipping manifest against the staged files.",
                                     DEFAULT_MANIFEST_NAME))
    records = _evidence_by_path(policy, target, digest, findings)
    by_path = {row["path"]: row for row in rows}
    notices = {}

    def notice_text(name):
        if name not in notices:
            try:
                notices[name] = _read_evidence(root, folder, by_path[name]).strip() if name in by_path else ""
            except ValueError:
                notices[name] = ""
        return notices[name]

    if "TC_PLAYER_BUILD.json" in by_path:
        try:
            build = json.loads(_read_evidence(root, folder, by_path["TC_PLAYER_BUILD.json"]))
            declared = build.get("target") if isinstance(build, dict) else None
            if ("windows" if declared == "windows_pc" else declared) != target:
                raise ValueError("Target differs.")
        except ValueError:
            findings.append(_finding("build_target", "Check the native build receipt and select its exact target.",
                                     "TC_PLAYER_BUILD.json"))

    try:
        bundled = _bundled_sources()
    except (OSError, ValueError, KeyError, TypeError, ImportError):
        bundled = {}
        findings.append(_finding("source_catalog", "Restore the bundled character and motion provenance metadata."))

    suggested = []
    artifacts = []
    for row in rows:
        path = row["path"]
        known = bundled.get(row["sha256"], [])
        for entry in known:
            if entry.get("license_url") and entry not in suggested:
                suggested.append(entry)
        if Path(path).suffix.casefold() in {".pfx", ".p12", ".key", ".keystore", ".jks"}:
            findings.append(_finding("private_material", "Remove possible private signing material from game payloads.", path))
        sources = _check_artifact(row, records.pop(path, None), known, notice_text, findings)
        artifacts.append({**row, "bundled_sources": known, "sources": sources})
    for path in sorted(records):
        findings.append(_finding("file_missing", "Reconcile this policy entry with the current payload.", path))
    return {
        "schema": REPORT_SCHEMA,
        "target": target,
        "status": "needs_review" if findings else "inventory_complete",
        "scope": "Staged files and declared evidence only. Embedded components require source records.",
        "release_authorized": False,
        "content_sha256": digest,
        "policy_schema": POLICY_SCHEMA,
        "artifact_count": len(rows),
        "artifacts": artifacts,
        "suggested_notices": suggested,
        "findings": findings,
    }
