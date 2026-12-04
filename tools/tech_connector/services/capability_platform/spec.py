from __future__ import annotations

"""Canonical, language-neutral capability contract."""

from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
import re
from typing import Any, Mapping


SCHEMA_ID = "tech_connector.capability.v2"
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.:/-]{2,255}$")
_VERSION_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:[-+][0-9A-Za-z.-]+)?$")


def version_key(version: str) -> tuple[int, int, int, str]:
    match = _VERSION_RE.fullmatch(version)
    if not match:
        return (-1, -1, -1, version)
    core = version.split("+", 1)[0]
    suffix = core.split("-", 1)[1] if "-" in core else ""
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)), suffix)


def version_satisfies(version: str, constraint: str) -> bool:
    if not constraint or constraint == "*":
        return True
    current = version_key(version)[:3]
    if constraint.startswith(">="):
        return current >= version_key(constraint[2:])[:3]
    if constraint.startswith("^"):
        minimum = version_key(constraint[1:])[:3]
        return current >= minimum and current[0] == minimum[0]
    if constraint.startswith("~"):
        minimum = version_key(constraint[1:])[:3]
        return current >= minimum and current[:2] == minimum[:2]
    return version == constraint


@dataclass(frozen=True)
class CapabilityPort:
    name: str
    type: str = "any"
    required: bool = True
    default: Any = None
    description: str = ""


@dataclass(frozen=True)
class CapabilityDependency:
    capability_id: str
    version: str = "*"
    optional: bool = False


@dataclass(frozen=True)
class CapabilityProvenance:
    source: str = "internal"
    creator_id: str = "tech-connector"
    license: str = "Proprietary"
    source_uri: str = ""
    source_digest: str = ""


@dataclass(frozen=True)
class CapabilityCompatibility:
    tech_connector: str = "*"
    platforms: tuple[str, ...] = ("*",)
    hosts: tuple[str, ...] = ("*",)
    python: str = "*"


@dataclass(frozen=True)
class CapabilitySpec:
    id: str
    name: str
    version: str = "1.0.0"
    description: str = ""
    category: str = "operation"
    language: str = "python"
    entrypoint: str = ""
    inputs: tuple[CapabilityPort, ...] = ()
    outputs: tuple[CapabilityPort, ...] = ()
    dependencies: tuple[CapabilityDependency, ...] = ()
    effects: tuple[str, ...] = ()
    permissions: tuple[str, ...] = ()
    preconditions: tuple[str, ...] = ()
    validators: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    provenance: CapabilityProvenance = field(default_factory=CapabilityProvenance)
    compatibility: CapabilityCompatibility = field(default_factory=CapabilityCompatibility)
    enabled: bool = True
    schema: str = SCHEMA_ID

    def __post_init__(self) -> None:
        if self.schema != SCHEMA_ID:
            raise ValueError(f"Unsupported capability schema: {self.schema}")
        if not _ID_RE.fullmatch(self.id):
            raise ValueError(f"Invalid capability id: {self.id!r}")
        if not _VERSION_RE.fullmatch(self.version):
            raise ValueError(f"Invalid semantic version: {self.version!r}")
        names = [port.name for port in self.inputs]
        if len(names) != len(set(names)):
            raise ValueError("Capability input names must be unique.")

    @property
    def mutating(self) -> bool:
        return any(effect not in {"read", "query", "inspect"} for effect in self.effects)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def canonical_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    @property
    def digest(self) -> str:
        return sha256(self.canonical_json().encode("utf-8")).hexdigest()

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "CapabilitySpec":
        def ports(key: str) -> tuple[CapabilityPort, ...]:
            return tuple(CapabilityPort(**item) for item in payload.get(key, ()) or ())

        dependencies = tuple(
            CapabilityDependency(**item) if isinstance(item, Mapping) else CapabilityDependency(str(item))
            for item in payload.get("dependencies", ()) or ()
        )
        provenance = payload.get("provenance") or {}
        compatibility = payload.get("compatibility") or {}
        return cls(
            id=str(payload["id"]),
            name=str(payload.get("name") or payload["id"]),
            version=str(payload.get("version") or "1.0.0"),
            description=str(payload.get("description") or ""),
            category=str(payload.get("category") or "operation"),
            language=str(payload.get("language") or "python"),
            entrypoint=str(payload.get("entrypoint") or ""),
            inputs=ports("inputs"), outputs=ports("outputs"), dependencies=dependencies,
            effects=tuple(payload.get("effects", ()) or ()),
            permissions=tuple(payload.get("permissions", ()) or ()),
            preconditions=tuple(payload.get("preconditions", ()) or ()),
            validators=tuple(payload.get("validators", ()) or ()),
            tags=tuple(payload.get("tags", ()) or ()),
            provenance=CapabilityProvenance(**provenance),
            compatibility=CapabilityCompatibility(
                tech_connector=str(compatibility.get("tech_connector", "*")),
                platforms=tuple(compatibility.get("platforms", ("*",))),
                hosts=tuple(compatibility.get("hosts", ("*",))),
                python=str(compatibility.get("python", "*")),
            ),
            enabled=bool(payload.get("enabled", True)),
            schema=str(payload.get("schema") or SCHEMA_ID),
        )

    @classmethod
    def from_legacy(cls, payload: Mapping[str, Any]) -> "CapabilitySpec":
        module = str(payload.get("import_module") or "")
        symbol = str(payload.get("import_symbol") or "")
        entrypoint = f"{module}:{symbol}" if module and symbol else str(payload.get("file_path") or "")
        category = str(payload.get("category") or "operation")
        effects = ("read",) if any(word in str(payload.get("name", "")).lower() for word in ("get", "list", "find", "inspect")) else ("execute",)
        return cls(
            id=str(payload["id"]).lower().replace(" ", "_"),
            name=str(payload.get("name") or payload["id"]),
            description=str(payload.get("notes") or ""),
            category=category,
            entrypoint=entrypoint,
            dependencies=tuple(CapabilityDependency(str(item)) for item in payload.get("requires", ()) or ()),
            effects=effects,
            tags=tuple(str(item) for item in payload.get("keywords", ()) or ()),
            provenance=CapabilityProvenance(source=str(payload.get("source") or "internal")),
            compatibility=CapabilityCompatibility(hosts=tuple(payload.get("dcc_hosts", ("*",)) or ("*",))),
            enabled=bool(payload.get("enabled", True)),
        )
