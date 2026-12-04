"""Unified capability specification, registry, compiler, runtime, and package trust layer."""

from .semantic_ir import CapabilityProgram, CapabilityStep, SemanticSymbolRef
from .compiler import CapabilityCompileError, CapabilityProgramCompiler, CompiledCapabilityPlan
from .configuration_composer import CapabilityConfigurationComposer
from .experience import (
    CapabilityExperienceCard, ContextChip, build_experience_card, target_lock_fingerprint,
    validate_target_lock,
)
from .discovery import CapabilityDiscoveryService, CapabilitySuggestion
from .health import capability_health
from .timeline import CapabilityTimeline
from .benchmark import CapabilityBenchmarkResult, benchmark_program
from .bootstrap import CatalogBootstrapReport, bind_native_catalog_runtime, bootstrap_existing_catalogs
from .package import (
    CapabilityPackageManager, CreatorIdentity, PackageInspection, RevocationRegistry,
    UsageLedger, UsageReceipt,
)
from .promotion import CapabilityPromotionLedger, PromotionRecord
from .registry import CanonicalCapabilityRegistry, MigrationReport, is_indexable_source
from .runtime import CapabilityExecutionReceipt, CapabilityRuntime
from .service import CapabilityPlatform
from .spec import (
    SCHEMA_ID,
    CapabilityCompatibility,
    CapabilityDependency,
    CapabilityPort,
    CapabilityProvenance,
    CapabilitySpec,
)

__all__ = [
    "SCHEMA_ID", "CanonicalCapabilityRegistry", "CatalogBootstrapReport", "CapabilityCompileError",
    "CapabilityBenchmarkResult", "CapabilityCompatibility", "CapabilityConfigurationComposer",
    "CapabilityDependency", "CapabilityDiscoveryService", "CapabilityExecutionReceipt",
    "CapabilityPackageManager", "CapabilityPlatform", "CapabilityPort", "CapabilityProgram",
    "CapabilityProgramCompiler", "CapabilityPromotionLedger", "CapabilityProvenance",
    "CapabilityExperienceCard", "CapabilityRuntime", "CapabilitySpec", "CapabilityStep",
    "CapabilitySuggestion", "CapabilityTimeline", "CompiledCapabilityPlan", "ContextChip",
    "CreatorIdentity", "MigrationReport", "PackageInspection", "PromotionRecord",
    "RevocationRegistry", "SemanticSymbolRef", "UsageLedger", "UsageReceipt",
    "benchmark_program", "bind_native_catalog_runtime", "bootstrap_existing_catalogs",
    "build_experience_card", "capability_health", "is_indexable_source",
    "target_lock_fingerprint", "validate_target_lock",
]
