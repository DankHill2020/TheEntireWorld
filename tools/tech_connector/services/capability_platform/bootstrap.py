from __future__ import annotations

"""Adapters that promote existing typed operation catalogs into the canonical registry."""

from dataclasses import dataclass
from typing import Any, Iterable

from .registry import CanonicalCapabilityRegistry
from .spec import (
    CapabilityCompatibility, CapabilityPort, CapabilityProvenance, CapabilitySpec,
)


@dataclass(frozen=True)
class CatalogBootstrapReport:
    native_operations: int
    dcc_operations: int
    hosts: tuple[str, ...]

    @property
    def total(self) -> int:
        return self.native_operations + self.dcc_operations


def bootstrap_existing_catalogs(
    registry: CanonicalCapabilityRegistry,
    *,
    include_native: bool = True,
    hosts: Iterable[str] | None = None,
) -> CatalogBootstrapReport:
    specs: list[CapabilitySpec] = []
    native_count = 0
    dcc_count = 0
    selected_hosts: tuple[str, ...]

    if include_native:
        from tech_connector.game_engine.integration.native_editor_operation_service import (
            native_editor_operation_catalog,
        )

        for operation in native_editor_operation_catalog().values():
            inputs = [CapabilityPort(name, "any") for name in operation.required]
            inputs.extend(CapabilityPort(name, "any", required=False) for name in operation.optional)
            specs.append(CapabilitySpec(
                id=operation.key, name=operation.method.replace("_", " ").title(),
                description=operation.description, category="native_editor_operation",
                inputs=tuple(inputs), outputs=(CapabilityPort("result", "any", required=False),),
                effects=("project_write",) if operation.mutates_project else ("read",),
                permissions=("project.write",) if operation.mutates_project else (),
                tags=("native", "engine", "editor"),
                provenance=CapabilityProvenance(
                    source="native_operation_catalog", creator_id="tech-connector",
                    source_uri="tech_connector.game_engine.integration.native_editor_operation_service",
                ),
                compatibility=CapabilityCompatibility(hosts=("tech_connector",)),
            ))
            native_count += 1

    if hosts is None:
        from tech_connector.game_engine.integration.dcc_host_qualification_service import HOST_ROLE_PROFILES

        selected_hosts = tuple(sorted(HOST_ROLE_PROFILES))
    else:
        selected_hosts = tuple(sorted({str(host).strip().lower() for host in hosts if str(host).strip()}))

    from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry

    for host in selected_hosts:
        for operation in dcc_operation_registry(host).values():
            inputs = [CapabilityPort(name, "any") for name in operation.required]
            inputs.extend(
                CapabilityPort(name, "any", required=False, default=default)
                for name, default in operation.optional.items()
            )
            function = str(operation.function or "")
            entrypoint = ""
            if function and "." in function and not function.startswith("ai_studio."):
                module, symbol = function.rsplit(".", 1)
                entrypoint = f"{module}:{symbol}"
            specs.append(CapabilitySpec(
                id=f"dcc.{host}.{operation.key}", name=operation.label,
                description=operation.description, category="dcc_operation",
                entrypoint=entrypoint, inputs=tuple(inputs),
                outputs=(CapabilityPort("result", "any", required=False),),
                effects=("scene_write",) if operation.mutates_project else ("read",),
                permissions=(f"{host}.scene.write",) if operation.mutates_project else (),
                tags=("dcc", host, operation.execution_mode),
                provenance=CapabilityProvenance(
                    source="dcc_operation_registry", creator_id="tech-connector",
                    source_uri="tech_connector.game_engine.integration.dcc_operation_service",
                ),
                compatibility=CapabilityCompatibility(hosts=(host,)),
            ))
            dcc_count += 1

    registry.upsert_many(specs)
    return CatalogBootstrapReport(native_count, dcc_count, selected_hosts)


@dataclass(frozen=True, eq=False)
class _NativeBinding:
    project_root: str
    database: Any
    key: str
    operation: Any

    def __call__(self, **arguments: Any) -> dict[str, Any]:
        return self.operation(self.project_root, self.database, self.key, arguments)


def bind_native_catalog_runtime(
    platform: Any, project_root: str, database: Any, capability_ids: Iterable[str] | None = None
) -> int:
    """Bind existing native operations with their project/database transaction context."""
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        execute_native_editor_operation,
        native_editor_operation_catalog,
    )

    selected = set(capability_ids or ())
    keys = native_editor_operation_catalog()
    if selected:
        keys = {key: operation for key, operation in keys.items() if key in selected}
    count = 0
    for key in keys:
        platform.bind(key, _NativeBinding(project_root, database, key, execute_native_editor_operation))
        count += 1
    return count
