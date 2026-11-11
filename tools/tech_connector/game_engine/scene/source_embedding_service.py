"""Bounded, opt-in embedding of original application source files."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any
import uuid


DEFAULT_MAX_EMBEDDED_SOURCE_BYTES = 256 * 1024 * 1024
DEFAULT_SOURCE_CHUNK_BYTES = 64 * 1024 * 1024


def embed_source_file(
    path: str | Path,
    *,
    enabled: bool,
    max_bytes: int = DEFAULT_MAX_EMBEDDED_SOURCE_BYTES,
    chunk_bytes: int = DEFAULT_SOURCE_CHUNK_BYTES,
) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Return an embedding receipt and blob without reading unless opted in."""
    source = Path(path).expanduser() if path else Path()
    receipt: dict[str, Any] = {
        "schema": "tech_connector.source_embedding_receipt.v1",
        "requested": bool(enabled),
        "embedded": False,
        "source_path": str(path or ""),
        "max_bytes": max(0, int(max_bytes)),
        "reason": "not_requested" if not enabled else "",
    }
    if not enabled:
        return receipt, {}
    if not path or not source.is_file():
        receipt["reason"] = "source_is_not_a_readable_file"
        return receipt, {}
    size = int(source.stat().st_size)
    receipt["source_size"] = size
    if size > max(0, int(max_bytes)):
        receipt["reason"] = "source_exceeds_embedding_limit"
        return receipt, {}
    chunk_limit = max(1024 * 1024, int(chunk_bytes))
    digest_builder = hashlib.sha256()
    blobs: dict[str, bytes] = {}
    chunks: list[dict[str, Any]] = []
    with source.open("rb") as stream:
        index = 0
        while True:
            payload = stream.read(chunk_limit)
            if not payload:
                break
            digest_builder.update(payload)
            chunk_digest = hashlib.sha256(payload).hexdigest()
            chunk_name = f"source_files/chunks/{chunk_digest[:24]}.bin"
            blobs[chunk_name] = payload
            chunks.append({"index": index, "blob": chunk_name, "sha256": chunk_digest, "size": len(payload)})
            index += 1
    digest = digest_builder.hexdigest()
    suffix = source.suffix.lower() or ".bin"
    if len(chunks) == 1:
        blob_name = f"source_files/{digest[:24]}/original{suffix}"
        payload = blobs.pop(chunks[0]["blob"])
        blobs[blob_name] = payload
        chunks[0]["blob"] = blob_name
    receipt.update({
        "embedded": True,
        "reason": "embedded",
        "sha256": digest,
        "source_size": size,
        "original_name": source.name,
        "storage": "single_blob" if len(chunks) == 1 else "chunked_blobs",
        "chunks": chunks,
    })
    if len(chunks) == 1:
        receipt["blob"] = chunks[0]["blob"]
    return receipt, blobs


def restore_embedded_source(
    receipt: dict[str, Any],
    blobs: dict[str, bytes | bytearray | memoryview],
    destination: str | Path,
    *,
    overwrite: bool = False,
) -> Path:
    """Reassemble a verified embedded source without mutating the original reference."""
    target = Path(destination).expanduser()
    if target.exists() and not overwrite:
        raise FileExistsError(str(target))
    chunks = receipt.get("chunks")
    if not isinstance(chunks, list) or not chunks:
        chunks = [{"index": 0, "blob": str(receipt.get("blob") or ""), "sha256": str(receipt.get("sha256") or "")}]
    digest = hashlib.sha256()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.tcrestore-{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as stream:
            for chunk in sorted(chunks, key=lambda item: int(item.get("index", 0))):
                name = str(chunk.get("blob") or "")
                if name not in blobs:
                    raise ValueError(f"Missing embedded source chunk: {name or '<empty>'}")
                payload = bytes(blobs[name])
                expected = str(chunk.get("sha256") or "")
                if expected and hashlib.sha256(payload).hexdigest() != expected:
                    raise ValueError(f"Embedded source chunk hash mismatch: {name}")
                digest.update(payload)
                stream.write(payload)
        expected_source = str(receipt.get("sha256") or "")
        if expected_source and digest.hexdigest() != expected_source:
            raise ValueError("Embedded source hash mismatch")
        temporary.replace(target)
    except Exception:
        if temporary.exists():
            temporary.unlink()
        raise
    return target


__all__ = [
    "DEFAULT_MAX_EMBEDDED_SOURCE_BYTES", "DEFAULT_SOURCE_CHUNK_BYTES",
    "embed_source_file", "restore_embedded_source",
]
