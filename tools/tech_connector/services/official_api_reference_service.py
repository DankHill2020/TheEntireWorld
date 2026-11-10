"""Offline, read-only lookup of vendor API names bundled with the guide.

These entries are documentation references, not evidence that a host is
installed or that a call can be dispatched through a DCC bridge.
"""

from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
from typing import Any


INDEX_PATH = Path(__file__).resolve().parents[1] / "docs" / "official_api_name_index.json"

SUPPLEMENTAL_VENDOR_ENTRY_POINTS = (
    {
        "host": "godot",
        "family": "official API entry point",
        "version": "stable",
        "name": "Godot",
        "label": "Godot Engine class reference",
        "url": "https://docs.godotengine.org/en/stable/classes/",
    },
)

_PYTHON_BRIDGE_HOSTS = frozenset({
    "3dsmax", "maya", "unreal", "blender", "houdini",
    "motionbuilder", "substance_painter",
})


@lru_cache(maxsize=1)
def official_api_index_status() -> dict[str, Any]:
    """Describe the bundled multi-DCC vendor API reference index."""
    payload = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    if payload.get("schema") != "tech_connector.official_api_name_index.v1":
        raise ValueError("Unsupported official API reference index")
    hosts: dict[str, dict[str, Any]] = {}
    for item in [*(payload.get("entries") or []), *SUPPLEMENTAL_VENDOR_ENTRY_POINTS]:
        if not isinstance(item, dict):
            continue
        host = str(item.get("host") or "").strip().lower()
        if not host:
            continue
        row = hosts.setdefault(host, {
            "host": host,
            "reference_count": 0,
            "detailed_reference_count": 0,
            "entry_point_count": 0,
            "families": set(),
            "versions": set(),
        })
        family = str(item.get("family") or "")
        row["reference_count"] += 1
        row["families"].add(family)
        row["versions"].add(str(item.get("version") or ""))
        if family == "official API entry point":
            row["entry_point_count"] += 1
        else:
            row["detailed_reference_count"] += 1
    normalized = {}
    for host, row in hosts.items():
        normalized[host] = {
            **row,
            "families": sorted(row["families"]),
            "versions": sorted(row["versions"]),
            "detailed_index_available": bool(row["detailed_reference_count"]),
            "entry_point_available": bool(row["entry_point_count"]),
        }
    return {
        "available": bool(normalized),
        "schema": payload.get("schema"),
        "generated_utc": payload.get("generated_utc"),
        "index_file": str(INDEX_PATH),
        "reference_count": sum(row["reference_count"] for row in normalized.values()),
        "hosts": normalized,
        "sources": list(dict.fromkeys([
            *(payload.get("sources") or []),
            *(item["url"] for item in SUPPLEMENTAL_VENDOR_ENTRY_POINTS),
        ])),
    }


def reference_execution_hint(host: str, name: str) -> dict[str, str]:
    """Explain how a vendor reference relates to a real Tech Connector bridge.

    A documentation name alone is never evidence of a connected host, an
    available method, or serializable arguments and results.
    """
    host_key = str(host or "").strip().lower()
    if host_key in _PYTHON_BRIDGE_HOSTS:
        namespace = f'api.dcc.host("{host_key}")' if host_key == "3dsmax" else f"api.dcc.{host_key}"
        return {
            "kind": "python_bridge_route",
            "call": f'{namespace}.call("{name}", kwargs={{...}})',
            "script": f"{namespace}.execute_python(source)",
            "note": "Validate the member in the installed host. Keep host objects inside one script and return simple values.",
        }
    if host_key == "gimp":
        return {
            "kind": "python_script_bridge_route",
            "call": "",
            "script": 'api.dcc.host("gimp").execute_python(source)',
            "note": "GIMP Python-Fu scripts require a live bridge; this index does not establish callability of individual GI members.",
        }
    return {
        "kind": "documentation_only",
        "call": "",
        "script": "",
        "note": "This reference has no general Python bridge call path in this build; use supported typed operations if available.",
    }


@lru_cache(maxsize=1)
def _entries() -> tuple[dict[str, str], ...]:
    payload = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    if payload.get("schema") != "tech_connector.official_api_name_index.v1":
        raise ValueError("Unsupported official API reference index")
    result = []
    for item in [*(payload.get("entries") or []), *SUPPLEMENTAL_VENDOR_ENTRY_POINTS]:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "")
        if not url.startswith("https://"):
            continue
        result.append({
            "host": str(item.get("host") or ""),
            "family": str(item.get("family") or ""),
            "version": str(item.get("version") or ""),
            "name": str(item.get("name") or ""),
            "url": url,
            "kind": "vendor_documentation",
        })
    return tuple(result)


def search_official_api_references(query: str, *, host: str = "", limit: int = 50) -> dict[str, Any]:
    """Search bundled vendor names without network or a connected host."""
    terms = str(query or "").casefold().split()
    selected_host = str(host or "").strip().casefold()
    maximum = max(1, min(int(limit), 200))
    if not terms and not selected_host:
        return {"total": 0, "results": [], "note": "Enter a name or select a host."}
    matches = []
    for item in _entries():
        if selected_host and item["host"].casefold() != selected_host:
            continue
        name = item["name"].casefold()
        haystack = f"{name} {item['host']} {item['family']} {item['version']}"
        if all(term in haystack for term in terms):
            matches.append(item)
    if terms:
        needle = " ".join(terms)
        matches.sort(key=lambda item: (
            0 if item["name"].casefold() == needle else
            1 if item["name"].casefold().endswith("." + needle) else
            2 if item["name"].casefold().startswith(needle) else 3,
            item["name"].casefold(), item["version"],
        ))
    results = [
        {**item, "execution": reference_execution_hint(item["host"], item["name"])}
        for item in matches[:maximum]
    ]
    return {"total": len(matches), "results": results,
            "note": "Vendor documentation only; callability requires the installed host and bridge."}
