"""Offline tests for the staged game distribution evidence review."""

from __future__ import annotations

import json
from pathlib import Path
import shutil

import pytest

from tech_connector.game_engine.integration.game_distribution_preflight import (
    POLICY_SCHEMA, preflight_game_distribution,
)
from tech_connector.game_engine.integration.shipping_package_service import create_shipping_package_manifest


def _review(folder, policy=None):
    return preflight_game_distribution(folder.parent, folder.name, target="windows", policy=policy)


def _policy(inventory):
    records = []
    for item in inventory["artifacts"]:
        source = {
            "origin": "runtime" if item["path"] == "TCPlayer.exe" else "project",
            "source": "project://fixture",
            "revision": "source rev 5",
            "license": "fixture agreement",
            "rights_reference": "fixture scope 5",
            "notice": "not_required",
        }
        records.append({"path": item["path"], "sha256": item["sha256"], "sources": [source]})
    return {
        "schema": POLICY_SCHEMA, "target": "windows", "content_sha256": inventory["content_sha256"],
        "reviewed_by": "fixture reviewer", "runtime_distribution_reference": "fixture policy",
        "artifacts": records,
    }


def _codes(report):
    return {issue["code"] for issue in report["findings"]}


@pytest.fixture
def staged(tmp_path):
    folder = tmp_path / "Game"
    folder.mkdir()
    (folder / "TCPlayer.exe").write_bytes(b"fake player, must never run")
    (folder / "TC_PLAYER_BUILD.json").write_text('{"target":"windows_pc"}', encoding="utf-8")
    return folder


def test_review_is_read_only_and_matches_existing_shipping_digest(staged):
    manifest = create_shipping_package_manifest(staged, product_id="fixture", version="1.0.0")
    before = {p: p.read_bytes() for p in staged.iterdir()}
    result = _review(staged)
    assert result["content_sha256"] == manifest["content_sha256"]
    assert result["artifact_count"] == 2 and _codes(result) == {"policy_missing", "unreviewed_file"}
    assert result["status"] == "needs_review"
    approved = _review(staged, _policy(result))
    assert approved["status"] == "inventory_complete" and not approved["release_authorized"]
    assert approved["findings"] == []
    assert before == {p: p.read_bytes() for p in staged.iterdir()}


def test_review_detects_drift_in_package_and_policy(staged):
    create_shipping_package_manifest(staged, product_id="fixture", version="1.0.0")
    policy = _policy(_review(staged))
    (staged / "TCPlayer.exe").write_bytes(b"changed")
    (staged / "TC_PLAYER_BUILD.json").unlink()
    (staged / "forgotten.keystore").write_bytes(b"must never appear in evidence")
    report = _review(staged, policy)
    assert {"file_missing", "unreviewed_file", "policy_changed", "file_changed",
            "manifest_mismatch", "private_material"} <= _codes(report)
    assert "must never appear" not in json.dumps(report)


@pytest.mark.parametrize("field,value,expected", [
    ("target", "web", "policy_target"), ("reviewed_by", False, "reviewer_missing"),
    ("runtime_distribution_reference", "", "runtime_terms_missing"),
    ("artifacts", "bad", "policy_artifacts"), ("schema", "other", "policy_schema"),
])
def test_invalid_policy_cannot_be_complete(staged, field, value, expected):
    policy = _policy(_review(staged))
    policy[field] = value
    report = _review(staged, policy)
    assert expected in _codes(report) and report["status"] == "needs_review"


def test_mixed_artifact_needs_all_sources_and_only_packaged_notice(staged):
    policy = _policy(_review(staged))
    runtime = next(row for row in policy["artifacts"] if row["path"] == "TCPlayer.exe")
    runtime["sources"].append(dict(runtime["sources"][0], origin="third_party",
                                   rights_reference="", source="vendor SDK"))
    assert "provenance_missing" in _codes(_review(staged, policy))
    runtime["sources"][1].update(rights_reference="review ref", notice="../outside.txt")
    (staged.parent / "outside.txt").write_text("outside", encoding="utf-8")
    assert "notice_missing" in _codes(_review(staged, policy))
    runtime["sources"][1]["notice"] = "not_required"
    runtime["sources"].pop(0)
    assert "runtime_source_missing" in _codes(_review(staged, policy))
    policy["artifacts"].append(runtime)
    assert "ambiguous_record" in _codes(_review(staged, policy))


@pytest.mark.parametrize("raw", [True, False])
def test_renamed_pose_uses_actual_credit_and_checks_notice_contents(staged, raw):
    from tech_connector.game_engine.assets.default_character_service import default_character_directory
    from tech_connector.game_engine.assets.pose_cache_service import materialize_pose_cache

    folder = default_character_directory() / "motions"
    library = json.loads((folder / "library.json").read_text(encoding="utf-8"))
    clip = library["clips"]["crawl_idle"]
    copied = staged / "renamed.dat"
    if raw:
        materialize_pose_cache(folder / clip["file"], copied, expected_sha256=clip["uncompressed_sha256"])
    else:
        shutil.copyfile(folder / clip["file"], copied)
    inventory = _review(staged)
    credit, = inventory["suggested_notices"]
    assert credit["license"] == "CC BY 3.0" and "ACCAD" in credit["credit"]
    assert "source_mismatch" in _codes(_review(staged, _policy(inventory)))

    def review_with_notice(body):
        (staged / "Credits.txt").write_text(body, encoding="utf-8")
        policy = _policy(_review(staged))
        row = next(item for item in policy["artifacts"] if item["path"] == copied.name)
        row["sources"][0].update(origin="third_party", source=credit["source"],
                                 license=credit["license"], notice="Credits.txt")
        return _review(staged, policy)

    assert "notice_incomplete" in _codes(review_with_notice("Unrelated credits"))
    assert review_with_notice("\n".join(credit.values()))["status"] == "inventory_complete"


def test_unsafe_folder_and_target_mismatch(staged):
    with pytest.raises(ValueError):
        preflight_game_distribution(staged.parent, staged / "..", target="windows")
    with pytest.raises(ValueError):
        preflight_game_distribution(staged, staged.parent, target="windows")
    (staged / "TC_PLAYER_BUILD.json").write_text('{"target":"macos"}', encoding="utf-8")
    assert "build_target" in _codes(_review(staged))


def test_credit_policy_covers_new_third_party_assets_without_builtin_names(staged):
    (staged / "sky.bin").write_bytes(b"studio sky asset")
    (staged / "Notices.md").write_text(
        "Polar Observatory, catalog-258, https://creativecommons.org/licenses/by/4.0/\n"
        "Cropped to panoramic projection.", encoding="utf-8",
    )
    policy = _policy(_review(staged))
    sky = next(row["sources"][0] for row in policy["artifacts"] if row["path"] == "sky.bin")
    sky.update(origin="third_party", source="catalog-258", license="CC-BY-4.0")
    assert "notice_missing" in _codes(_review(staged, policy))
    sky["notice"] = "Notices.md"
    assert "notice_incomplete" in _codes(_review(staged, policy))
    sky.update(credit="Polar Observatory", changes="Cropped to panoramic projection.")
    assert _review(staged, policy)["status"] == "inventory_complete"


def test_empty_inventory_and_invalid_envelope_do_not_pass(staged):
    empty = staged.parent / "Empty"
    empty.mkdir()
    assert "empty_package" in _codes(_review(empty, _policy(_review(empty))))
    policy = _policy(_review(staged))
    (staged / "shipping-manifest.json").write_text('{"schema": "broken"}', encoding="utf-8")
    assert "manifest_mismatch" in _codes(_review(staged, policy))


def test_preflight_is_discoverable_and_read_only_through_editor_dispatch(staged):
    from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        execute_native_editor_operation, native_editor_operation,
    )

    key = "native.preflight_game_distribution"
    contract = native_editor_operation(key)
    assert contract.context_read_safe and not contract.mutates_project
    assert contract.required == ("package_directory", "target")
    before = {p: p.read_bytes() for p in staged.iterdir()}
    database = AssetDatabase(staged.parent / ".tech_connector" / "assets.sqlite3")
    report = execute_native_editor_operation(
        str(staged.parent), database, key, {"package_directory": staged.name, "target": "windows"},
    )["result"]
    assert report["status"] == "needs_review" and report["release_authorized"] is False
    assert report["content_sha256"] == _review(staged)["content_sha256"]
    assert before == {p: p.read_bytes() for p in staged.iterdir()}
