"""Portable TrueType/OpenType inspection, rasterization, and deterministic cooking."""

from __future__ import annotations

import base64
import hashlib
import io
import json
from pathlib import Path
from typing import Any, Mapping

from PIL import Image, ImageDraw, ImageFont

from .asset_database_service import AssetDatabase, DerivedArtifact


class FontRuntimeService:
    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).resolve()
        self.database = database

    def inspect(self, asset_id: str, *, size: int = 32) -> dict[str, Any]:
        record = self._require(asset_id)
        font = _load_font(record.source_path, size)
        ascent, descent = font.getmetrics()
        family, style = font.getname()
        return {
            "schema": "tech_connector.font_runtime.v1", "asset_id": asset_id,
            "family": family, "style": style, "size": int(size),
            "ascent": int(ascent), "descent": int(descent),
            "source_sha256": hashlib.sha256(record.source_path.read_bytes()).hexdigest(),
        }

    def cook(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        record = self._require(asset_id)
        source = record.source_path.read_bytes()
        metadata = self.inspect(asset_id)
        payload = {
            "schema": "tech_connector.font_runtime.v1", "platform": str(platform), "quality": str(quality),
            "metadata": metadata, "font_base64": base64.b64encode(source).decode("ascii"),
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return self.database.store_derived(
            asset_id, f"font_runtime:{platform}:{quality}", encoded,
            metadata={"platform": platform, "quality": quality, "family": metadata["family"],
                      "style": metadata["style"], "source_sha256": metadata["source_sha256"]},
            extension=".tcfont",
        )

    def execute(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        record = self._require(asset_id)
        runtime = dict(context or {})
        text = str(runtime.get("text", "Tech Connector"))
        size = max(1, min(int(runtime.get("size", 32)), 512))
        font = _load_font(record.source_path, size)
        left, top, right, bottom = font.getbbox(text or " ")
        width, height = max(1, right - left), max(1, bottom - top)
        image = Image.new("L", (width, height), 0)
        ImageDraw.Draw(image).text((-left, -top), text, font=font, fill=255)
        pixels = image.tobytes()
        result = {
            "schema": "tech_connector.font_runtime_raster.v1", "status": "succeeded",
            "text": text, "size": size, "width": width, "height": height,
            "advance": round(float(font.getlength(text)), 4),
            "coverage_pixels": sum(1 for value in pixels if value),
            "raster_sha256": hashlib.sha256(pixels).hexdigest(),
        }
        if bool(runtime.get("include_raster", False)):
            buffer = io.BytesIO(); image.save(buffer, format="PNG", optimize=False)
            result["png_base64"] = base64.b64encode(buffer.getvalue()).decode("ascii")
        return result

    def _require(self, asset_id: str):
        record = self.database.asset(str(asset_id))
        if record is None or record.asset_type != "tc.font":
            raise KeyError(asset_id)
        if record.source_path.suffix.casefold() not in {".ttf", ".otf"}:
            raise ValueError("Portable font runtime currently supports TrueType and OpenType sources.")
        return record


def _load_font(path: Path, size: int):
    try:
        return ImageFont.truetype(str(path), int(size))
    except OSError as exc:
        raise ValueError(f"Font source could not be loaded: {path.name}") from exc


__all__ = ["FontRuntimeService"]
