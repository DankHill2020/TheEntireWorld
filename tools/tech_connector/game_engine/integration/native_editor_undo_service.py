"""Persistent, validated undo checkpoints for native editor operations."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import time
import uuid
from typing import Any, Mapping

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.asset_operations_service import (
    AssetOperationsService,
)


UNDO_SCHEMA = "tech_connector.native_editor_undo.v1"


class NativeEditorUndoJournal:
    """Store recoverable pre-edit asset state inside one engine project."""

    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database
        self.root = self.project_root / ".tech_connector" / "native_undo"
        self.root.mkdir(parents=True, exist_ok=True)

    def begin(
        self,
        operation: str,
        arguments: Mapping[str, Any],
    ) -> str:
        """Capture the pre-edit state needed to undo one native operation."""

        token = f"{time.time_ns()}-{uuid.uuid4().hex[:12]}"
        folder = self._folder(token)
        payload_folder = folder / "assets"
        payload_folder.mkdir(parents=True, exist_ok=False)
        before_ids = [record.asset_id for record in self.database.list_assets()]
        requested_ids = tuple(dict.fromkeys(
            str(value)
            for key, value in arguments.items()
            if (key == "asset_id" or key.endswith("_asset_id"))
            and isinstance(value, str)
            and value
            and self.database.asset(value) is not None
        ))
        target_ids: tuple[str, ...] = ()
        if requested_ids:
            target_ids = self.database.affected_assets(requested_ids)
        snapshots: list[dict[str, Any]] = []
        for asset_id in target_ids:
            record = self.database.asset(asset_id)
            if record is None or not record.source_path.is_file():
                continue
            source = record.source_path.resolve()
            try:
                source.relative_to(self.project_root)
            except ValueError:
                continue
            payload_name = f"{asset_id}.bin"
            shutil.copyfile(source, payload_folder / payload_name)
            sidecar = source.with_name(source.name + ".tcmeta")
            sidecar_name = ""
            if sidecar.is_file():
                sidecar_name = f"{asset_id}.tcmeta"
                shutil.copyfile(sidecar, payload_folder / sidecar_name)
            snapshots.append({
                "asset_id": record.asset_id,
                "source_path": str(source),
                "asset_type": record.asset_type,
                "metadata": dict(record.metadata),
                "dependencies": [list(row) for row in self.database.dependency_edges(asset_id)],
                "payload": payload_name,
                "sidecar": sidecar_name,
            })
        self._write_manifest(folder, {
            "schema": UNDO_SCHEMA,
            "token": token,
            "status": "pending",
            "operation": str(operation),
            "arguments": dict(arguments),
            "created_ns": time.time_ns(),
            "before_asset_ids": before_ids,
            "created_asset_ids": [],
            "snapshots": snapshots,
        })
        return token

    def commit(self, token: str) -> dict[str, Any]:
        """Commit a checkpoint only after the associated edit validates."""

        folder = self._folder(token)
        manifest = self._read_manifest(folder)
        if manifest.get("status") != "pending":
            raise RuntimeError(f"Undo checkpoint is not pending: {token}")
        before = {str(value) for value in manifest.get("before_asset_ids") or []}
        after = {record.asset_id for record in self.database.list_assets()}
        manifest["created_asset_ids"] = sorted(after - before)
        original_snapshot_ids = {
            str(row.get("asset_id") or "")
            for row in manifest.get("snapshots") or []
            if isinstance(row, Mapping)
        }
        manifest["deleted_asset_ids"] = sorted(original_snapshot_ids - after)
        manifest["after_snapshots"] = [
            snapshot
            for asset_id in sorted(
                original_snapshot_ids | set(manifest["created_asset_ids"])
            )
            if (snapshot := self._capture_record(folder, asset_id, "after"))
        ]
        manifest["status"] = "committed"
        manifest["committed_ns"] = time.time_ns()
        self._write_manifest(folder, manifest)
        self._prune()
        return self.describe(token)

    def discard(self, token: str) -> None:
        """Discard an uncommitted checkpoint after a failed edit."""

        folder = self._folder(token)
        if folder.is_dir():
            shutil.rmtree(folder)

    def latest(self) -> dict[str, Any] | None:
        """Return the newest committed checkpoint that has not been undone."""

        candidates = []
        for folder in self.root.iterdir():
            if not folder.is_dir():
                continue
            try:
                manifest = self._read_manifest(folder)
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            if manifest.get("status") == "committed":
                candidates.append(manifest)
        if not candidates:
            return None
        newest = max(candidates, key=lambda row: int(row.get("committed_ns") or 0))
        return self.describe(str(newest["token"]))

    def latest_undone(self) -> dict[str, Any] | None:
        """Return the newest checkpoint eligible for redo."""

        candidates = []
        for folder in self.root.iterdir():
            if not folder.is_dir():
                continue
            try:
                manifest = self._read_manifest(folder)
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            if manifest.get("status") == "undone":
                candidates.append(manifest)
        if not candidates:
            return None
        newest = max(candidates, key=lambda row: int(row.get("undone_ns") or 0))
        return self.describe(str(newest["token"]))

    def undo(self, token: str = "latest") -> dict[str, Any]:
        """Restore a committed checkpoint and mark it consumed exactly once."""

        if token == "latest":
            latest = self.latest()
            if latest is None:
                raise RuntimeError("There is no native editor operation to undo.")
            token = str(latest["token"])
        folder = self._folder(token)
        manifest = self._read_manifest(folder)
        if manifest.get("status") != "committed":
            raise RuntimeError(f"Undo checkpoint is not available: {token}")
        operations = AssetOperationsService(self.project_root, self.database)
        removed: list[str] = []
        for asset_id in reversed(list(manifest.get("created_asset_ids") or [])):
            if self.database.asset(str(asset_id)) is None:
                continue
            operations.delete_asset(str(asset_id), _record_undo=False)
            removed.append(str(asset_id))
        restored: list[str] = []
        pending_dependencies: list[tuple[str, list[list[str]]]] = []
        for row in manifest.get("snapshots") or []:
            if not isinstance(row, Mapping):
                continue
            asset_id = str(row.get("asset_id") or "")
            source = Path(str(row.get("source_path") or "")).resolve()
            try:
                source.relative_to(self.project_root)
            except ValueError as exc:
                raise RuntimeError("Undo snapshot targets a path outside the project.") from exc
            source.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(folder / "assets" / str(row["payload"]), source)
            sidecar_name = str(row.get("sidecar") or "")
            if sidecar_name:
                shutil.copyfile(
                    folder / "assets" / sidecar_name,
                    source.with_name(source.name + ".tcmeta"),
                )
            self.database.register_asset(
                source,
                str(row.get("asset_type") or ""),
                asset_id=asset_id,
                metadata=dict(row.get("metadata") or {}),
            )
            pending_dependencies.append(
                (asset_id, [list(value) for value in row.get("dependencies") or []])
            )
            restored.append(asset_id)
        for asset_id, dependencies in pending_dependencies:
            self.database.set_dependencies(
                asset_id,
                [tuple(value) for value in dependencies],
            )
        manifest["status"] = "undone"
        manifest["undone_ns"] = time.time_ns()
        self._write_manifest(folder, manifest)
        return {
            "schema": UNDO_SCHEMA,
            "token": token,
            "operation": str(manifest.get("operation") or ""),
            "status": "undone",
            "restored_asset_ids": restored,
            "removed_asset_ids": removed,
            "verified": all(
                self.database.asset(asset_id) is not None for asset_id in restored
            ) and all(
                self.database.asset(asset_id) is None for asset_id in removed
            ),
        }

    def redo(self, token: str = "latest") -> dict[str, Any]:
        """Reapply one previously undone native editor checkpoint."""

        if token == "latest":
            latest = self.latest_undone()
            if latest is None:
                raise RuntimeError("There is no native editor operation to redo.")
            token = str(latest["token"])
        folder = self._folder(token)
        manifest = self._read_manifest(folder)
        if manifest.get("status") != "undone":
            raise RuntimeError(f"Redo checkpoint is not available: {token}")
        operations = AssetOperationsService(self.project_root, self.database)
        removed: list[str] = []
        for asset_id in reversed(list(manifest.get("deleted_asset_ids") or [])):
            if self.database.asset(str(asset_id)) is None:
                continue
            operations.delete_asset(str(asset_id), _record_undo=False)
            removed.append(str(asset_id))
        restored: list[str] = []
        pending_dependencies: list[tuple[str, list[list[str]]]] = []
        for row in manifest.get("after_snapshots") or []:
            if not isinstance(row, Mapping):
                continue
            asset_id = str(row.get("asset_id") or "")
            source = Path(str(row.get("source_path") or "")).resolve()
            try:
                source.relative_to(self.project_root)
            except ValueError as exc:
                raise RuntimeError("Redo snapshot targets a path outside the project.") from exc
            source.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(folder / "assets" / str(row["payload"]), source)
            sidecar_name = str(row.get("sidecar") or "")
            if sidecar_name:
                shutil.copyfile(
                    folder / "assets" / sidecar_name,
                    source.with_name(source.name + ".tcmeta"),
                )
            self.database.register_asset(
                source,
                str(row.get("asset_type") or ""),
                asset_id=asset_id,
                metadata=dict(row.get("metadata") or {}),
            )
            pending_dependencies.append(
                (asset_id, [list(value) for value in row.get("dependencies") or []])
            )
            restored.append(asset_id)
        for asset_id, dependencies in pending_dependencies:
            self.database.set_dependencies(
                asset_id,
                [tuple(value) for value in dependencies],
            )
        manifest["status"] = "committed"
        manifest["redone_ns"] = time.time_ns()
        manifest["committed_ns"] = time.time_ns()
        self._write_manifest(folder, manifest)
        return {
            "schema": UNDO_SCHEMA,
            "token": token,
            "operation": str(manifest.get("operation") or ""),
            "status": "redone",
            "restored_asset_ids": restored,
            "removed_asset_ids": removed,
            "verified": all(
                self.database.asset(asset_id) is not None for asset_id in restored
            ) and all(
                self.database.asset(asset_id) is None for asset_id in removed
            ),
        }

    def describe(self, token: str) -> dict[str, Any]:
        manifest = self._read_manifest(self._folder(token))
        return {
            "schema": UNDO_SCHEMA,
            "token": str(manifest.get("token") or token),
            "status": str(manifest.get("status") or ""),
            "operation": str(manifest.get("operation") or ""),
            "created_asset_ids": list(manifest.get("created_asset_ids") or []),
            "snapshot_asset_ids": [
                str(row.get("asset_id") or "")
                for row in manifest.get("snapshots") or []
                if isinstance(row, Mapping)
            ],
            "recoverable": str(manifest.get("status") or "") == "committed",
            "redo_available": str(manifest.get("status") or "") == "undone",
        }

    def _capture_record(
        self,
        folder: Path,
        asset_id: str,
        prefix: str,
    ) -> dict[str, Any] | None:
        record = self.database.asset(asset_id)
        if record is None or not record.source_path.is_file():
            return None
        source = record.source_path.resolve()
        try:
            source.relative_to(self.project_root)
        except ValueError:
            return None
        payload_name = f"{prefix}-{asset_id}.bin"
        shutil.copyfile(source, folder / "assets" / payload_name)
        sidecar = source.with_name(source.name + ".tcmeta")
        sidecar_name = ""
        if sidecar.is_file():
            sidecar_name = f"{prefix}-{asset_id}.tcmeta"
            shutil.copyfile(sidecar, folder / "assets" / sidecar_name)
        return {
            "asset_id": record.asset_id,
            "source_path": str(source),
            "asset_type": record.asset_type,
            "metadata": dict(record.metadata),
            "dependencies": [
                list(row) for row in self.database.dependency_edges(asset_id)
            ],
            "payload": payload_name,
            "sidecar": sidecar_name,
        }

    def _folder(self, token: str) -> Path:
        if not token or not all(char.isalnum() or char in "-_" for char in token):
            raise ValueError("Invalid native undo token.")
        folder = (self.root / token).resolve()
        if folder.parent != self.root.resolve():
            raise ValueError("Native undo token escapes the journal root.")
        return folder

    @staticmethod
    def _read_manifest(folder: Path) -> dict[str, Any]:
        value = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        if not isinstance(value, dict) or value.get("schema") != UNDO_SCHEMA:
            raise ValueError("Invalid native undo manifest.")
        return value

    @staticmethod
    def _write_manifest(folder: Path, value: Mapping[str, Any]) -> None:
        path = folder / "manifest.json"
        temporary = folder / "manifest.json.tmp"
        temporary.write_text(
            json.dumps(dict(value), indent=2, sort_keys=True, default=str) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, path)

    def _prune(self, limit: int = 50) -> None:
        folders = sorted(
            (folder for folder in self.root.iterdir() if folder.is_dir()),
            key=lambda path: path.stat().st_mtime_ns,
            reverse=True,
        )
        for folder in folders[max(1, int(limit)):]:
            if folder.parent == self.root:
                shutil.rmtree(folder)


__all__ = ["NativeEditorUndoJournal", "UNDO_SCHEMA"]
