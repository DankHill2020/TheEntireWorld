"""Curated vendor definitions and separately labeled open-source MCP options.

Only servers published by the application vendor belong in this registry.  A
community server may still be imported by a user, but it must never acquire an
``official_vendor`` trust label merely because it is popular or appears in a
public MCP registry.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any


OFFICIAL_VENDOR_MCP_CATALOG: dict[str, dict[str, Any]] = {
    "epic_unreal": {
        "name": "Epic Unreal MCP",
        "publisher": "Epic Games",
        "hosts": ("unreal",),
        "provenance": "official_vendor",
        "availability": "included_with_host",
        "minimum_host_version": "5.9",
        "capabilities": ("inspect", "modify", "automation_tests", "profiling"),
        "risk": "editor_mutation",
        "default_enabled": True,
        "documentation_url": (
            "https://dev.epicgames.com/documentation/unreal-engine/"
            "unreal-mcp-in-unreal-editor"
        ),
        "server_spec": {
            "type": "remote",
            "url": "http://127.0.0.1:8000/mcp",
        },
        "note": (
            "The Experimental Unreal MCP and the desired Toolset plugins must be "
            "enabled in Unreal Editor. The endpoint is loopback-only by default."
        ),
    },
    "autodesk_product_help": {
        "name": "Autodesk Product Help MCP",
        "publisher": "Autodesk",
        "hosts": ("maya", "3dsmax", "motionbuilder"),
        "provenance": "official_vendor",
        "availability": "vendor_hosted",
        "capabilities": ("documentation", "product_discovery"),
        "risk": "read_only",
        "default_enabled": True,
        "documentation_url": (
            "https://help.autodesk.com/cloudhelp/ENU/ADSKMCP-ProductHelpMcp/files/"
            "ADSKMCP_ProductHelpMcp_autodesk_product_help_mcp_server_html.html"
        ),
        "server_spec": {
            "type": "remote",
            "url": "https://developer.api.autodesk.com/knowledge/public/v1/mcp",
        },
        "note": (
            "Public, no-auth, read-only access to Autodesk Help. Scene changes "
            "continue to use the Tech Connector bridge or managed host MCP."
        ),
    },
    "autodesk_maya": {
        "name": "Autodesk Maya MCP Server",
        "publisher": "Autodesk",
        "hosts": ("maya",),
        "provenance": "official_vendor",
        "availability": "included_with_host_dynamic_auth",
        "minimum_host_version": "2027.3",
        "capabilities": ("inspect", "modify", "execute_python", "execute_mel", "undo", "redo"),
        "risk": "authenticated_script_execution",
        "default_enabled": False,
        "documentation_url": (
            "https://www.autodesk.com/support/technical/article/caas/sfdcarticles/"
            "sfdcarticles/Autodesk-Assistant-and-MCP-servers-in-Maya-and-3ds-Max-FAQ.html"
        ),
        "note": (
            "Included with Maya 2027.3+ as a Tech Preview. Maya assigns a port in "
            "27210-27219 and creates an authentication token per session; copy its "
            "mcp.json entry from Maya MCP Preferences so the token is never guessed."
        ),
    },
    "autodesk_3dsmax": {
        "name": "Autodesk 3ds Max MCP Server",
        "publisher": "Autodesk",
        "hosts": ("3dsmax",),
        "provenance": "official_vendor",
        "availability": "included_with_host_dynamic_auth",
        "minimum_host_version": "2027.3",
        "capabilities": ("inspect", "modify", "execute_maxscript", "undo", "redo"),
        "risk": "authenticated_script_execution",
        "default_enabled": False,
        "documentation_url": (
            "https://www.autodesk.com/support/technical/article/caas/sfdcarticles/"
            "sfdcarticles/Autodesk-Assistant-and-MCP-servers-in-Maya-and-3ds-Max-FAQ.html"
        ),
        "note": (
            "Included with 3ds Max 2027.3+ as a Tech Preview. 3ds Max assigns a port "
            "in 27200-27209 and creates an authentication token per session; import "
            "the entry copied from its MCP Preferences."
        ),
    },
    "blender_lab": {
        "name": "Blender Lab MCP",
        "publisher": "Blender Foundation",
        "hosts": ("blender",),
        "provenance": "official_vendor",
        "availability": "managed_verified_install",
        "minimum_host_version": "5.1",
        "capabilities": ("documentation", "inspect", "modify", "execute_python"),
        "risk": "unrestricted_generated_code",
        "default_enabled": True,
        "documentation_url": "https://www.blender.org/lab/mcp-server/",
        "source_url": "https://projects.blender.org/lab/blender_mcp",
        "license": "GPL-3.0-or-later",
        "managed_launcher": "blender_lab_mcp_launcher.py",
        "note": (
            "The vendor warns that this server executes model-generated Python "
            "without data guards. Tech Connector installs the pinned official "
            "release only after explicit confirmation and keeps its typed bridge "
            "available as the safer fallback."
        ),
    },
    "unity_cli": {
        "name": "Unity CLI MCP",
        "publisher": "Unity Technologies",
        "hosts": ("unity",),
        "provenance": "official_vendor",
        "availability": "vendor_cli",
        "capabilities": ("inspect", "modify", "play", "build", "test"),
        "risk": "editor_mutation",
        "default_enabled": True,
        "documentation_url": (
            "https://docs.unity.com/en-us/unity-cli/replace-mcp-server-unity-cli"
        ),
        "server_spec": {
            "type": "stdio",
            "command": "unity",
            "args": ["mcp", "--exclude-tools", "eval"],
        },
        "note": (
            "Uses the supported Unity CLI replacement for the deprecated in-Editor "
            "MCP. The unrestricted eval tool is excluded in Tech Connector's default."
        ),
    },
    "adobe_creative_cloud_preview": {
        "name": "Adobe Creative Cloud local MCP",
        "publisher": "Adobe",
        "hosts": ("photoshop",),
        "provenance": "official_vendor",
        "availability": "announced_preview",
        "capabilities": ("inspect", "modify"),
        "risk": "editor_mutation",
        "default_enabled": False,
        "documentation_url": (
            "https://news.adobe.com/news/2026/11/"
            "adobe-transforms-creative-cloud-tools"
        ),
        "note": (
            "Adobe has announced this local integration as a preview but has not "
            "published a generally installable client definition. Tech Connector "
            "will retain its managed Photoshop MCP until one is available."
        ),
    },
}


OFFICIAL_VENDOR_MCP_SERVER_NAMES = frozenset(
    key
    for key, entry in OFFICIAL_VENDOR_MCP_CATALOG.items()
    if (entry.get("server_spec") or entry.get("managed_launcher"))
    and entry.get("default_enabled")
)


def official_vendor_mcp_catalog() -> dict[str, dict[str, Any]]:
    """Return an isolated copy suitable for UI and diagnostics."""
    return deepcopy(OFFICIAL_VENDOR_MCP_CATALOG)


def official_vendor_mcp_server_specs(
    *, python_command: str = "python",
) -> dict[str, dict[str, Any]]:
    """Return safe, preconfigured vendor servers that need no package download."""
    specs = {
        key: deepcopy(entry["server_spec"])
        for key, entry in OFFICIAL_VENDOR_MCP_CATALOG.items()
        if entry.get("server_spec") and entry.get("default_enabled")
    }
    blender = OFFICIAL_VENDOR_MCP_CATALOG["blender_lab"]
    if blender.get("default_enabled"):
        specs["blender_lab"] = {
            "type": "stdio",
            "command": python_command,
            "args": ["-m", "tech_connector.services.blender_lab_mcp_launcher"],
        }
    return specs


def official_vendor_mcp_provider(server_name: str) -> str:
    entry = OFFICIAL_VENDOR_MCP_CATALOG.get(str(server_name or "").strip())
    return str(entry.get("publisher") or "") if entry else ""


def official_vendor_mcp_roles(server_name: str) -> frozenset[str]:
    entry = OFFICIAL_VENDOR_MCP_CATALOG.get(str(server_name or "").strip()) or {}
    return frozenset(str(value).casefold() for value in entry.get("hosts") or ())


# These are bundled discovery options, not installed servers or execution
# qualifications. Do not merge them into OFFICIAL_VENDOR_MCP_CATALOG or generate
# runnable commands until an exact release/install and host session are bound.
FREE_OPEN_SOURCE_MCP_OPTIONS: dict[str, dict[str, Any]] = {
    "unreal_pinwright": {
        "name": "PinWright", "hosts": ("unreal",), "repository": "PinWright/pinwright-ue",
        "license": "MIT", "license_blob_sha": "ee774d8f2620ae7ff0274fc9149dfc263596eaac",
        "source_branch": "master",
        "purpose": "Blueprint and UI authoring, gameplay inspection, recorded playtests and native editor development.",
        "setup": "Install the source plugin in the chosen project and build it. Import the project-generated MCP configuration and its authentication token.",
        "compatibility": "Upstream documents Unreal 5.5–5.9. Tech Connector integration has not been qualified.",
    },
    "unreal_ue_mcp": {
        "name": "UE-MCP", "hosts": ("unreal",), "repository": "db-lyon/ue-mcp",
        "license": "MIT", "license_blob_sha": "34cb9bf762abf76af20b98409708677326ea5153", "source_branch": "main",
        "purpose": "Broad editor authoring, reusable workflows and multiple editor instances.",
        "setup": "Requires Node.js 20+ and its Unreal bridge plugin. Select and verify a release before using its upstream installer; import the resulting configuration.",
        "compatibility": "Upstream documents Unreal 5.4–5.9 on Windows. Tech Connector integration has not been qualified.",
    },
    "unreal_monolith": {
        "name": "Monolith", "hosts": ("unreal",), "repository": "tumourlove/monolith",
        "license": "MIT", "license_blob_sha": "2c7963f2eef5352fe67d1be24569365698549460", "source_branch": "master",
        "purpose": "Native C++ editor integration with namespaced discovery and reflection.",
        "setup": "Build the project plugin and its proxy, or verify a matching release. Confirm loopback-only binding and authentication before managed installation; upstream documents LAN reachability.",
        "compatibility": "Upstream documents Unreal 5.7 and 5.8. Tech Connector integration has not been qualified.",
    },
    "blender_dcc_mcp": {
        "name": "DCC-MCP Blender", "hosts": ("blender",), "repository": "dcc-mcp/dcc-mcp-blender",
        "license": "MIT", "license_blob_sha": "6a4b18e6e58344c3bc6e182116dd13357678c097", "source_branch": "main",
        "purpose": "Typed Blender production tools and progressive discovery through the DCC-MCP ecosystem.",
        "setup": "Install the matching adapter through a reviewed, pinned upstream release. Use its actual session endpoint, not a guessed fixed port.",
        "compatibility": "Upstream documents Blender 4.5+. Blender 5.1 integration has not been qualified here.",
        "component_licenses": {"source_and_python_package": "MIT", "blender_extensions_zip": "GPL-3.0-or-later"},
    },
    "blender_kleer001": {
        "name": "Kleer001 Blender MCP", "hosts": ("blender",), "repository": "kleer001/blender-mcp",
        "license": "MIT", "license_blob_sha": "5e1ea634155313f8cceb8a071c23e221f13cf8e0", "source_branch": "main",
        "purpose": "Structured modeling, Geometry Nodes, materials, rigging, animation and simulation tools.",
        "setup": "Install a pinned server package in an isolated environment and enable its Blender add-on, then import the generated stdio configuration.",
        "compatibility": "Upstream integration tests target Blender 4.2.5 LTS. Blender 5.1 compatibility remains unverified.",
    },
    "maya_dcc_mcp": {
        "name": "DCC-MCP Maya", "hosts": ("maya",), "repository": "dcc-mcp/dcc-mcp-maya",
        "license": "MIT", "license_blob_sha": "8f0f47b8b88a4810ea722046b7297e0be940c032", "source_branch": "main",
        "purpose": "Typed scene authoring and extensible Maya production workflows.",
        "setup": "Install a reviewed adapter release through the upstream CLI, then select the actual Maya session and import its configuration.",
        "compatibility": "Maya 2023 and the installed Python environment require live qualification before this becomes a managed default.",
    },
    "dcc_mcp_core": {
        "name": "DCC-MCP Core", "hosts": ("maya", "blender", "unreal", "houdini", "photoshop", "3dsmax"),
        "repository": "dcc-mcp/dcc-mcp-core", "source_branch": "main",
        "license": "MIT", "license_blob_sha": "8f0f47b8b88a4810ea722046b7297e0be940c032",
        "purpose": "Optional shared discovery and session routing for DCC-MCP adapters.",
        "setup": "Install a pinned core/CLI release only if the selected adapters require it. Connect through Tech Connector's existing MCP client; do not replace its bridges or start a second mandatory gateway.",
        "compatibility": "Adapter availability is not host qualification. Check the selected adapter and application version separately.",
    },
}


def free_open_source_mcp_options(host: str = "") -> dict[str, dict[str, Any]]:
    """Return offline, license-evidenced options without starting/installing any.

    Root-source MIT evidence is not a transitive dependency or binary review.
    Exact releases, notices, host compatibility and live behavior still need
    qualification before managed redistributable installations are enabled.
    """
    selected = str(host or "").strip().casefold()
    result = {}
    for key, entry in FREE_OPEN_SOURCE_MCP_OPTIONS.items():
        if entry.get("license") != "MIT" or not entry.get("license_blob_sha"):
            continue
        if selected and selected not in entry['hosts']:
            continue
        result[key] = {
            **deepcopy(entry), "provenance": "community_open_source",
            "source_url": "https://github.com/" + entry['repository'],
            "license_url": "https://github.com/" + entry['repository'] + '/blob/' + entry['source_branch'] + '/LICENSE',
            "license_reviewed_on": "2026-12-10", "default_enabled": False,
            "availability": "evaluation_option", "installed_by_catalog": False,
            "managed_install_ready": False, "live_qualified": False,
        }
    return result
