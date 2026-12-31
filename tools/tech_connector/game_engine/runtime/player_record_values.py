"""Encode values and asset identifiers for the native player file format."""

from __future__ import annotations

from typing import Any


def stable_runtime_asset_id(asset_type: str, source: str) -> str:
    payload = f"{asset_type.casefold()}\0{_canonical_asset_source(source)}".encode("utf-8")
    value = 1469598103934665603
    for byte in payload:
        value ^= byte
        value = (value * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return f"tc.asset.{value:016x}"


def _canonical_asset_source(source: str) -> str:
    text = str(source).replace("\\", "/").strip()
    return text.casefold() if len(text) > 1 and text[1:2] == ":" else text


def _encode(value: str) -> str:
    return str(value).replace("%", "%25").replace("\t", "%09").replace("\r", "%0D").replace("\n", "%0A")


def _decode(value: str) -> str:
    result = str(value)
    for encoded, plain in (("%0A", "\n"), ("%0D", "\r"), ("%09", "\t"), ("%25", "%")):
        result = result.replace(encoded, plain)
    return result


def _vector(value: Any, size: int, default: tuple[float, ...]) -> tuple[float, ...]:
    if not isinstance(value, (list, tuple)) or len(value) != size:
        return default
    return tuple(float(item) for item in value)


def _number(value: Any) -> str:
    return format(float(value), ".9g")


def _real(value: Any) -> str:
    return format(float(value), ".17g")


def _flag(value: Any) -> str:
    return "1" if bool(value) else "0"
