"""Build-profile validation and dependency-closed package planning."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import platform as host_platform
from typing import Any, Mapping

from tech_connector.game_engine.runtime.android_toolchain_service import android_toolchain_available
from tech_connector.game_engine.runtime.emscripten_toolchain_service import discover_emscripten_toolchain

from .asset_database_service import AssetDatabase


BUILD_PLATFORM_TARGETS = (
    "windows", "linux", "macos", "android", "ios", "web",
    "xbox_series_xs", "ps5",
)


def supported_build_platforms(system: str | None = None) -> tuple[str, ...]:
    """Return package targets actually buildable on this host.

    Explicit ``system`` values remain deterministic for capability tests.  A
    normal host query also includes the cross-compiled Android headless bundle
    when a complete local SDK/NDK toolchain is installed.
    """
    host = str(system or host_platform.system()).strip().casefold()
    targets: tuple[str, ...]
    if host == "windows":
        targets = ("windows",)
    elif host == "linux":
        targets = ("linux",)
    elif host in {"darwin", "macos"}:
        targets = ("macos",)
    else:
        targets = ()
    if system is None and android_toolchain_available():
        targets += ("android",)
    if system is None and discover_emscripten_toolchain().get("available"):
        targets += ("web",)
    return targets


SUPPORTED_BUILD_PLATFORMS = supported_build_platforms()
SUPPORTED_BUILD_CONFIGURATIONS = ("development", "test", "shipping")


@dataclass(frozen=True)
class BuildProfileDiagnostic:
    severity: str
    code: str
    message: str


@dataclass(frozen=True)
class BuildProfilePlan:
    platform: str
    configuration: str
    quality_profile: str
    entry_level: str
    included_levels: tuple[str, ...]
    asset_ids: tuple[str, ...]
    incremental: bool
    output_directory: str
    diagnostics: tuple[BuildProfileDiagnostic, ...]

    @property
    def ready(self) -> bool:
        return not any(item.severity == "error" for item in self.diagnostics)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {"ready": self.ready}


def plan_build_profile(database: AssetDatabase, properties: Mapping[str, Any]) -> BuildProfilePlan:
    platform = str(properties.get("platform") or "windows").casefold()
    configuration = str(properties.get("configuration") or "development").casefold()
    quality = str(properties.get("quality_profile") or "high")
    entry = str(properties.get("entry_level") or "")
    included = tuple(dict.fromkeys(str(item) for item in properties.get("included_levels") or () if str(item)))
    roots = tuple(dict.fromkeys((entry, *included))) if entry else included
    diagnostics: list[BuildProfileDiagnostic] = []
    if platform not in BUILD_PLATFORM_TARGETS:
        diagnostics.append(BuildProfileDiagnostic("error", "unsupported_platform", f"Unsupported build platform: {platform}."))
    elif platform not in SUPPORTED_BUILD_PLATFORMS:
        diagnostics.append(BuildProfileDiagnostic(
            "error", "platform_toolchain_unavailable",
            f"{platform} is a selectable target, but its native package builder and hardware qualification are not installed.",
        ))
    elif platform == "android":
        diagnostics.append(BuildProfileDiagnostic(
            "warning", "android_headless_bundle_only",
            "Android currently builds an ARM64 headless runtime bundle for adb/device integration; "
            "it is not yet an installable, signed, or device-qualified APK/AAB.",
        ))
    elif platform == "web":
        diagnostics.append(BuildProfileDiagnostic(
            "warning", "web_browser_qualification_required",
            "WebAssembly/WebGL 2 packaging is available; qualify the resulting build in the target browser matrix.",
        ))
    if configuration not in SUPPORTED_BUILD_CONFIGURATIONS:
        diagnostics.append(BuildProfileDiagnostic("error", "unsupported_configuration", f"Unsupported build configuration: {configuration}."))
    if not entry:
        diagnostics.append(BuildProfileDiagnostic("error", "missing_entry_level", "Choose an entry level before packaging."))
    for asset_id in roots:
        record = database.asset(asset_id)
        if record is None:
            diagnostics.append(BuildProfileDiagnostic("error", "missing_level", f"Included level is unavailable: {asset_id}."))
        elif record.asset_type != "tc.level":
            diagnostics.append(BuildProfileDiagnostic("error", "invalid_level_type", f"{record.source_path.name} is not a level asset."))
    asset_ids: tuple[str, ...] = ()
    available_roots = tuple(asset_id for asset_id in roots if database.asset(asset_id) is not None)
    if available_roots:
        asset_ids = database.dependency_closure(available_roots)
    if configuration == "shipping" and bool(properties.get("include_debug_symbols", False)):
        diagnostics.append(BuildProfileDiagnostic("warning", "shipping_debug_symbols", "Shipping build includes debug symbols."))
    return BuildProfilePlan(
        platform, configuration, quality, entry, included, asset_ids,
        bool(properties.get("incremental", True)), str(properties.get("output_directory") or "Build"),
        tuple(diagnostics),
    )


__all__ = [
    "BUILD_PLATFORM_TARGETS", "BuildProfileDiagnostic", "BuildProfilePlan", "SUPPORTED_BUILD_CONFIGURATIONS",
    "SUPPORTED_BUILD_PLATFORMS", "plan_build_profile", "supported_build_platforms",
]
