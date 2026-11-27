from __future__ import annotations

from tech_connector.game_engine.integration.production_shipping_qualification_service import (
    qualify_production_shipping_parity,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    build_unreal_parity_scorecard,
)


def _package(path, payload: bytes):
    path.mkdir()
    (path / "TCPlayer.exe").write_bytes(payload)
    (path / "runtime.dll").write_bytes(payload + b"-runtime")
    (path / "Content").mkdir()
    (path / "Content" / "main.tcruntime").write_bytes(payload + b"-scene")
    return path


def test_shipping_qualification_requires_signatures_and_proves_update_rollback(tmp_path, monkeypatch):
    import tech_connector.game_engine.integration.shipping_package_service as shipping

    monkeypatch.setattr(
        shipping, "_authenticode_status",
        lambda path: "valid" if path.suffix.casefold() in {".exe", ".dll", ".msi"} else "not_applicable",
    )
    signer = "A" * 40
    monkeypatch.setattr(
        shipping, "_authenticode_evidence",
        lambda path: {
            "status": "valid", "signer_thumbprint": signer,
            "code_signing_eku": True, "self_signed": False,
            "timestamped": True, "timestamp_thumbprint": "B" * 40,
        },
    )
    installed = _package(tmp_path / "installed-source", b"v1")
    candidate = _package(tmp_path / "candidate-source", b"v2")

    result = qualify_production_shipping_parity(
        tmp_path, tmp_path / "evidence", installed, candidate,
        product_id="tech-connector-player", installed_version="1.0.0",
        candidate_version="1.1.0", trusted_signer_thumbprints=(signer,),
    )

    assert result["status"] == "passed", result["failed_checks"]
    assert all(result["checks"].values())
    assert result["metrics"]["signed_binary_count"] == 4
    scorecard = build_unreal_parity_scorecard(tmp_path, receipts=[result["receipt"]])
    production = next(row for row in scorecard["dimensions"] if row["dimension_id"] == "production_depth")
    assert next(row for row in production["gates"] if row["gate_id"] == "production.shipping")["status"] == "passed"


def test_shipping_qualification_fails_closed_for_unsigned_binaries(tmp_path, monkeypatch):
    import tech_connector.game_engine.integration.shipping_package_service as shipping

    monkeypatch.setattr(
        shipping, "_authenticode_status",
        lambda path: "notsigned" if path.suffix.casefold() in {".exe", ".dll", ".msi"} else "not_applicable",
    )
    installed = _package(tmp_path / "installed-source", b"v1")
    candidate = _package(tmp_path / "candidate-source", b"v2")

    result = qualify_production_shipping_parity(
        tmp_path, tmp_path / "evidence", installed, candidate,
        product_id="tech-connector-player", installed_version="1.0.0",
        candidate_version="1.1.0", trusted_signer_thumbprints=("A" * 40,),
    )

    assert result["status"] == "failed"
    assert result["checks"]["all_windows_binary_signatures_valid"] is False
    assert result["receipt"]["status"] == "failed"


def test_shipping_qualification_rejects_unpinned_or_untimestamped_signer(tmp_path, monkeypatch):
    import tech_connector.game_engine.integration.shipping_package_service as shipping

    monkeypatch.setattr(shipping, "_authenticode_status", lambda _path: "valid")
    monkeypatch.setattr(
        shipping, "_authenticode_evidence",
        lambda _path: {
            "status": "valid", "signer_thumbprint": "C" * 40,
            "code_signing_eku": True, "self_signed": False,
            "timestamped": False, "timestamp_thumbprint": "",
        },
    )
    installed = _package(tmp_path / "installed-source", b"v1")
    candidate = _package(tmp_path / "candidate-source", b"v2")

    result = qualify_production_shipping_parity(
        tmp_path, tmp_path / "evidence", installed, candidate,
        product_id="tech-connector-player", installed_version="1.0.0",
        candidate_version="1.1.0", trusted_signer_thumbprints=("A" * 40,),
    )

    assert result["status"] == "failed"
    assert result["checks"]["all_windows_binaries_from_pinned_publisher"] is False
    assert result["checks"]["all_windows_binaries_timestamped"] is False


def test_shipping_qualification_is_available_to_prompts_and_user_tools():
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog,
        native_editor_operation_from_text,
    )

    catalog = native_editor_operation_catalog()
    assert "native.qualify_production_shipping_parity" in catalog
    assert native_editor_operation_from_text(
        "qualify production shipping parity"
    ) == "native.qualify_production_shipping_parity"
    from tech_connector.api import qualify_production_shipping_parity as public_qualify

    assert callable(public_qualify)
