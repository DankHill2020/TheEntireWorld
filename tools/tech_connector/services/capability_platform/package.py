from __future__ import annotations

"""Signed, inspectable capability packages with revocation and usage receipts."""

from base64 import b64decode, b64encode
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import os
import zipfile
from typing import Any, Iterable, Mapping

from .spec import CapabilitySpec
from .spec import version_satisfies


MANIFEST_NAME = "capability-package.json"
SIGNATURE_NAME = "capability-package.sig"


def generate_signing_keypair() -> tuple[bytes, bytes]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    private = Ed25519PrivateKey.generate()
    private_bytes = private.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    public_bytes = private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    return private_bytes, public_bytes


@dataclass(frozen=True)
class CreatorIdentity:
    id: str
    display_name: str
    public_key: str
    profile_uri: str = ""


@dataclass(frozen=True)
class PackageInspection:
    trusted: bool
    revoked: bool
    manifest: dict[str, Any]
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class UsageReceipt:
    package_id: str
    capability_id: str
    creator_id: str
    occurred_at: str
    event_id: str
    compensation_hook: str = ""


class CapabilityPackageManager:
    def create(
        self,
        destination: str | Path,
        *,
        package_id: str,
        version: str,
        creator: CreatorIdentity,
        private_key: bytes,
        specs: Iterable[CapabilitySpec],
        license_id: str,
        compatibility: Mapping[str, Any] | None = None,
        compensation_hook: str = "",
    ) -> Path:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        spec_payloads = [spec.to_dict() for spec in specs]
        manifest = {
            "schema": "tech_connector.capability_package.v1",
            "package_id": package_id,
            "version": version,
            "creator": asdict(creator),
            "license": license_id,
            "compatibility": dict(compatibility or {}),
            "compensation_hook": compensation_hook,
            "capabilities": spec_payloads,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
        signature = Ed25519PrivateKey.from_private_bytes(private_key).sign(encoded)
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(MANIFEST_NAME, encoded)
            archive.writestr(SIGNATURE_NAME, b64encode(signature).decode("ascii"))
        return destination

    def inspect(self, source: str | Path, *, revoked_digests: Iterable[str] = ()) -> PackageInspection:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        errors: list[str] = []
        source = Path(source)
        digest = sha256(source.read_bytes()).hexdigest()
        revoked = digest in set(revoked_digests)
        try:
            with zipfile.ZipFile(source) as archive:
                names = set(archive.namelist())
                if names != {MANIFEST_NAME, SIGNATURE_NAME}:
                    errors.append("Package contains unexpected files.")
                encoded = archive.read(MANIFEST_NAME)
                signature = b64decode(archive.read(SIGNATURE_NAME), validate=True)
            manifest = json.loads(encoded)
            public_key = b64decode(manifest["creator"]["public_key"], validate=True)
            Ed25519PublicKey.from_public_bytes(public_key).verify(signature, encoded)
            for payload in manifest.get("capabilities", ()):
                CapabilitySpec.from_dict(payload)
        except (KeyError, ValueError, json.JSONDecodeError, zipfile.BadZipFile, InvalidSignature) as exc:
            manifest = locals().get("manifest", {})
            errors.append(str(exc) or exc.__class__.__name__)
        if revoked:
            errors.append("Package digest is revoked.")
        return PackageInspection(not errors, revoked, manifest, tuple(errors))

    def load_specs(self, source: str | Path, *, revoked_digests: Iterable[str] = ()) -> list[CapabilitySpec]:
        inspection = self.inspect(source, revoked_digests=revoked_digests)
        if not inspection.trusted:
            raise PermissionError("Capability package is not trusted: " + "; ".join(inspection.errors))
        return [CapabilitySpec.from_dict(item) for item in inspection.manifest.get("capabilities", ())]

    @staticmethod
    def usage_receipt(inspection: PackageInspection, capability_id: str, event_id: str) -> UsageReceipt:
        if not inspection.trusted:
            raise PermissionError("Usage cannot be recorded for an untrusted package.")
        creator = inspection.manifest["creator"]
        return UsageReceipt(
            package_id=inspection.manifest["package_id"], capability_id=capability_id,
            creator_id=creator["id"], occurred_at=datetime.now(timezone.utc).isoformat(),
            event_id=event_id, compensation_hook=inspection.manifest.get("compensation_hook", ""),
        )

    @staticmethod
    def compatible(inspection: PackageInspection, environment: Mapping[str, str]) -> tuple[bool, tuple[str, ...]]:
        requirements = dict(inspection.manifest.get("compatibility") or {})
        errors: list[str] = []
        for key, constraint in requirements.items():
            actual = str(environment.get(key) or "")
            if not actual:
                errors.append(f"Missing environment value: {key}")
                continue
            if key in {"tech_connector", "python"}:
                if not version_satisfies(actual, str(constraint)):
                    errors.append(f"{key} {actual} does not satisfy {constraint}")
            else:
                allowed = constraint if isinstance(constraint, list) else [constraint]
                if "*" not in allowed and actual not in {str(item) for item in allowed}:
                    errors.append(f"{key} {actual} is not in {allowed}")
        return not errors, tuple(errors)


class RevocationRegistry:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def revoke(self, digest: str, *, reason: str, authority: str) -> None:
        payload = self._load()
        payload[digest] = {
            "reason": reason, "authority": authority,
            "revoked_at": datetime.now(timezone.utc).isoformat(),
        }
        self._write(payload)

    def is_revoked(self, digest: str) -> bool:
        return digest in self._load()

    def digests(self) -> tuple[str, ...]:
        return tuple(sorted(self._load()))

    def _load(self) -> dict[str, Any]:
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def _write(self, payload: Mapping[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(temporary, self.path)


class UsageLedger:
    """Durable creator attribution. Compensation is an explicit callback, never an automatic payment."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def record(self, receipt: UsageReceipt, compensation_callback: Any = None) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        rows = []
        if self.path.exists():
            rows = json.loads(self.path.read_text(encoding="utf-8"))
        if any(row.get("event_id") == receipt.event_id for row in rows):
            return
        rows.append(asdict(receipt))
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(rows, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(temporary, self.path)
        if compensation_callback is not None and receipt.compensation_hook:
            compensation_callback(receipt)

    def creator_usage(self, creator_id: str) -> int:
        if not self.path.exists():
            return 0
        return sum(
            1 for row in json.loads(self.path.read_text(encoding="utf-8"))
            if row.get("creator_id") == creator_id
        )
