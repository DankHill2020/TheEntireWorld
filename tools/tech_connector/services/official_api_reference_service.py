"""Offline, read-only lookup of vendor API names bundled with the guide.

These entries are documentation references, not evidence that a host is
installed or that a call can be dispatched through a DCC bridge.
"""

from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
from threading import RLock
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


_SEARCH_LOCK = RLock()
_SEARCH_ENTRIES = None
_SEARCH_ROWS: tuple[tuple[dict[str, str], str, str], ...] = ()
_SEARCH_HOST_ROWS: dict[str, tuple[tuple[dict[str, str], str, str], ...]] = {}


@lru_cache(maxsize=1)
def _member_manifest():
    file = INDEX_PATH.with_name("api_members_manifest.json")
    if not file.is_file():
        return {}
    return {host: details for host, details in json.loads(file.read_text("utf8"))["hosts"].items()
            if host.isascii() and host.replace("_", "").isalnum() and INDEX_PATH.with_name(f"api_members_{host}.json").is_file()}


@lru_cache(maxsize=2)
def _member_rows(host):
    # Load only requested host shards. Keep URLs out of the searchable text.
    if host not in _member_manifest():
        return ()
    rows = json.loads(INDEX_PATH.with_name(f"api_members_{host}.json").read_text("utf8"))
    if len(rows) != _member_manifest()[host]["count"]:
        raise ValueError(f"Incomplete API member inventory for {host}")
    return tuple((name.casefold(), name, version, family, url)
                 for name, version, family, url in rows)


def _member(host, row):
    _, name, version, family, url = row
    return {"name": name, "host": host, "version": version, "family": family,
            "url": url, "kind": "vendor_documentation", "requires_live_schema": True}


def iter_api_references(host=""):
    """Enumerate every versioned reference without a top-k search limit."""
    for row in _entries():
        if not host or row["host"] == host:
            yield dict(row)
    for key in ([host] if host else _member_manifest()):
        yield from iter_api_member_references(key)


def iter_api_member_references(host: str):
    """Read one host's supplemental member records without loading other catalogs."""
    for row in _member_rows(host):
        yield _member(host, row)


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
    for host, info in _member_manifest().items():
        row = hosts.setdefault(host, {"host": host, "reference_count": 0, "detailed_reference_count": 0,
                                      "entry_point_count": 0, "families": set(), "versions": set()})
        row["reference_count"] += info["count"]
        row["detailed_reference_count"] += info["count"]
        row["families"].update(info["families"])
        row["versions"].update(info["versions"])
        row["member_inventory"] = dict(info["families"])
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


def _prepare_search_rows() -> None:
    """Prepare one immutable search view per loaded entry tuple.

    Call under _SEARCH_LOCK. Replacing/clearing the entry cache invalidates
    results and drops the previous view, without retaining index generations.
    """
    global _SEARCH_ENTRIES, _SEARCH_ROWS, _SEARCH_HOST_ROWS
    entries = _entries()
    if _SEARCH_ENTRIES is entries:
        return
    rows = []
    hosts: dict[str, list[tuple[dict[str, str], str, str]]] = {}
    for item in entries:
        name = item['name'].casefold()
        row = (item, name, f"{name} {item['host']} {item['family']} {item['version']}".casefold())
        rows.append(row)
        hosts.setdefault(item['host'].casefold(), []).append(row)
    _SEARCH_ROWS = tuple(rows)
    _SEARCH_HOST_ROWS = {host: tuple(values) for host, values in hosts.items()}
    _SEARCH_ENTRIES = entries
    _search_official_api_references_cached.cache_clear()


@lru_cache(maxsize=2048)
def _search_official_api_references_cached(
    query: str,
    host: str,
    limit: int,
) -> tuple[int, tuple[dict[str, str], ...]]:
    """Return immutable-ish cached matches for repeated prompt/API discovery."""
    terms = query.casefold().split()
    selected_host = host.strip().casefold()
    maximum = max(1, min(int(limit), 200))
    matches = []
    rows = _SEARCH_HOST_ROWS.get(selected_host, ()) if selected_host else _SEARCH_ROWS
    for item, name, haystack in rows:
        if all(term in haystack for term in terms):
            matches.append((item, name))
    # Count all documentation hits, but materialize at most one result page
    # per host. A short substring can match tens of thousands of members.
    from heapq import nsmallest
    needle = " ".join(terms)
    total = len(matches)
    for key in ([selected_host] if selected_host else _member_manifest()):
        members = _member_rows(key)
        if not members:
            continue
        longest = max(terms, key=len, default="")
        def matching():
            nonlocal total
            for row in members:
                if longest in row[0] and all(word in row[0] for word in terms):
                    total += 1
                    yield row
        def rank(row):
            name = row[0]
            return (0 if name == needle else 1 if name.endswith("." + needle)
                    else 2 if name.startswith(needle) else 3, name, row[2])
        for row in nsmallest(maximum, matching(), key=rank):
            matches.append((_member(key, row), row[0]))
    if terms:
        matches.sort(key=lambda row: (
            0 if row[1] == needle else
            1 if row[1].endswith("." + needle) else
            2 if row[1].startswith(needle) else 3,
            row[1], row[0]["version"],
        ))
    return total, tuple(item for item, _name in matches[:maximum])


def search_official_api_references(query: str, *, host: str = "", limit: int = 50) -> dict[str, Any]:
    """Search bundled vendor names without network or a connected host.

    Results are cached by normalized query because prompt planning frequently
    asks the same question more than once while validating a transaction.
    Fresh result dictionaries are returned so callers cannot mutate the cache.
    """
    normalized_query = " ".join(str(query or "").casefold().split())
    selected_host = str(host or "").strip().casefold()
    maximum = max(1, min(int(limit), 200))
    if not normalized_query and not selected_host:
        return {"total": 0, "results": [], "note": "Enter a name or select a host."}
    with _SEARCH_LOCK:
        _prepare_search_rows()
        total, matches = _search_official_api_references_cached(
            normalized_query, selected_host, maximum
        )
    results = [
        {**dict(item), "execution": ({"kind": "documentation_only", "call": "", "script": "",
            "note": "Resolve the installed version, owning object and argument schema before use."}
            if item.get("requires_live_schema") else reference_execution_hint(item["host"], item["name"]))}
        for item in matches
    ]
    return {"total": total, "results": results,
            "note": "Vendor documentation only; callability requires the installed host and bridge."}
