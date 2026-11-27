"""Curated, provenance-checked vendor MCP definitions.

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
