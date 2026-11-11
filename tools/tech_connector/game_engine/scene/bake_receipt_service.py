"""Evidence-based receipts for evaluated interchange fallbacks."""

from __future__ import annotations

from typing import Any


BAKE_RECEIPT_SCHEMA = "tech_connector.interchange_bake_receipt.v1"


def build_bake_receipt(
    *,
    provider: str,
    source_packet: dict[str, Any],
    procedural_interchange: dict[str, Any],
    conversion_path: str,
    interchange_format: str = "",
    animation_take_count: int = 0,
    native_rig_node_count: int = 0,
    source_proxy_count: int = 0,
) -> dict[str, Any]:
    """Describe what is native, evaluated, source-only, or unavailable."""
    procedural_entries = [
        item for item in procedural_interchange.get("entries") or [] if isinstance(item, dict)
    ]
    evaluated = str(conversion_path or "").lower() in {
        "fbx", "usd", "alembic", "gltf", "native_interchange"
    } or bool(interchange_format)
    portable_entries = [item for item in procedural_entries if isinstance(item.get("portable_graph"), dict)]
    source_only = sorted({
        str(item.get("feature") or "procedural") for item in procedural_entries
        if not isinstance(item.get("portable_graph"), dict)
    })
    limitations: list[str] = []
    if evaluated and source_only:
        limitations.append(
            "Evaluated geometry/animation may be portable while native procedural graph semantics remain source-only."
        )
    if source_proxy_count:
        limitations.append(f"{source_proxy_count} graph node(s) still require source evaluation.")
    if not animation_take_count and any(source_packet.get(key) for key in ("actions", "takes", "clips", "animation")):
        limitations.append("Source animation evidence exists but no TC animation take was emitted.")
    return {
        "schema": BAKE_RECEIPT_SCHEMA,
        "source_provider": str(provider or "").strip().lower().split(":", 1)[0],
        "conversion_path": str(conversion_path or "direct_packet"),
        "interchange_format": str(interchange_format or ""),
        "evaluated_fallback_used": evaluated,
        "runtime_native": {
            "geometry": True,
            "rig_node_count": int(native_rig_node_count),
            "animation_take_count": int(animation_take_count),
        },
        "preserved_source_only_features": source_only,
        "portable_tc_procedural_graph_count": len(portable_entries),
        "source_proxy_count": int(source_proxy_count),
        "semantic_limitations": limitations,
        "discarded_without_evidence": [],
        "source_evidence_preserved": True,
    }
