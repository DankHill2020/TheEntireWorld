# MCP and agent tools

[UI library](ui/README.md) · [Desktop guide](UI_USER_GUIDE.md) · [Connected applications](ui/DCC_WORKFLOWS.md) · [Unreal auto-detection walkthrough](UNREAL_MCP_AUTODETECTION_WALKTHROUGH.md) · [Technical architecture](HOST_MCP_INTEGRATION.md)

MCP lets an assistant discover and use tools exposed by Tech Connector, a DCC application, or another trusted service. It is optional. Direct application controls, Pipelines, and manual workflows continue to work without importing any external MCP server.

## Quick start

1. Open **File > Settings** and find **Source & Runtime**.
2. Leave **Use MCPs from other apps** enabled to automatically detect supported Claude, Codex, Cursor, VS Code, Copilot, Windsurf, and workspace configurations.
3. Choose **MCP Servers** to open **MCP and Agent Tools**. The detected summary shows which clients and how many valid external servers will be available alongside Tech Connector's tools.
4. Choose **Restore built-in MCP tools** (shown as **Restore built-in and vendor MCP tools** in current builds) if the packaged definitions are missing. Existing imported servers are preserved.
5. Review the list. **Configured** means the definition is valid. It does not mean the application is currently open or connected.
6. Open the DCC or engine and its Tech Connector bridge. Use **Apps > Capability Status...** or the application's menu under **Apps > DCC** or **Apps > Engine** to confirm the live bridge.
7. Restart an active routed chat after changing MCP settings.
8. Ask Chat for a read-only check first. For example: `Check Blender through MCP and tell me which scene is open.`

The manager separates **Tech Connector**, **official vendor**, and **Imported** servers, identifies local and remote connections, and hides credential values. Use **Open config folder** when you need to inspect or back up the active file.

## Official vendor MCPs

Tech Connector ships verified definitions for vendor-published MCPs where a safe, stable connection is available:

- **Epic Unreal MCP** — Unreal Engine 5.9's Experimental editor server at `http://127.0.0.1:8000/mcp`. Enable **Unreal MCP** and the desired Toolset plugins in Unreal. It is loaded only for Unreal/DCC sessions so a closed editor does not slow ordinary chat.
- **Autodesk Product Help MCP** — Autodesk's public, no-auth, read-only help endpoint. It provides current documentation for Autodesk products; it does not inspect or change the current Maya, 3ds Max, or MotionBuilder scene. Scene actions continue through the Tech Connector bridge or managed host MCP.
- **Autodesk Maya and 3ds Max MCP Servers** — included with the 2027.3 updates as Tech Previews. Each running application chooses a local port and generates an authentication token, so Tech Connector does not ship a guessed fixed endpoint. Turn the server on in the application's MCP Preferences, copy its `mcp.json` entry, and import it in **MCP and Agent Tools**. Keep script preview enabled and begin with read-only access.
- **Blender Lab MCP** — fully managed from **Install official Blender MCP**. After explicit confirmation, Tech Connector downloads the pinned Blender Foundation v1.0.3 source, verifies commit `2cea8d566dde07fbac28a61d698909d69724e853`, installs the server in an isolated application directory, builds the official extension, and enables it through Blender's extension command in detected Blender 5.1+ installations. Blender's **Online Access** preference must be enabled for the extension to start its loopback-only socket on `localhost:9876`; Tech Connector never changes that privacy preference silently. Blender warns that this server executes model-generated Python without guards that prevent data deletion or exfiltration, so use trusted projects and review every action. The Tech Connector typed Blender bridge remains available as the safer fallback.
- **Unity CLI MCP** — Unity's supported replacement for its deprecated in-Editor MCP. The packaged definition runs `unity mcp` and excludes the unrestricted `eval` tool by default; the Unity CLI and Pipeline package must be installed for live Editor control.
- **Adobe Creative Cloud local MCP** — tracked as an official announced preview for Photoshop (as well as Illustrator, Premiere, and After Effects), but not represented as installed until Adobe publishes a generally installable client definition. Tech Connector's managed Photoshop MCP remains active in the meantime.

“Official vendor” means published by the application vendor. A community server is never relabeled official merely because it is popular or listed in a public registry. For vendors that do not publish an MCP server, the preinstalled Tech Connector-managed host MCP remains the supported route.

## Built-in coverage

### Free open-source options

**MCP and Agent Tools > Explore free open-source MCP options…** opens an
offline catalog also available from each application's MCP connection dialog.
It includes PinWright, UE-MCP and Monolith for Unreal; DCC-MCP Blender and
Kleer001 Blender MCP; DCC-MCP Maya; and optional DCC-MCP Core infrastructure.
These are community projects, separately labeled from official vendor servers.
Their root source licenses were verified as MIT on December 10, 2026. DCC-MCP
Blender's Blender Extensions ZIP is separately GPL-3.0-or-later.

The catalog bundles setup information, source/license links and compatibility
notes. It does not install or start third-party code, enable plugins, generate
guessed ports/tokens, or claim live qualification. Managed installation still
requires a pinned release, dependency/notice review and real host testing.
Use an upstream setup for the chosen provider and import its actual generated
configuration through the existing manager. Keep a preferred provider per
application to avoid redundant server discovery. Existing Tech Connector
bridges remain available.

The same offline list is available through the existing API:

```python
options = api.dcc.open_source_mcp_options(host="unreal")
for key, option in options.items():
    print(option["name"], option["license"], option["source_url"])
```

Source license evidence is not a claim that dependencies or release binaries
have been audited, or that a provider works in every supported application
version. Unlicensed projects and paid/proprietary MCP services are excluded
from this optional catalog. No existing imported server is removed.

Tech Connector provides managed MCP definitions for its knowledge service and the supported DCC and engine bridges:

- Maya
- Unreal Engine
- Blender
- Houdini
- Unity
- MotionBuilder
- 3ds Max
- Substance 3D Painter
- Photoshop
- GIMP
- Godot

Each managed host exposes status, available operations, validation, and controlled execution appropriate to its real bridge. Python-capable hosts can also expose indexed project functions and native API discovery. Applications with command or remote transports use typed operations instead of claiming a Python API they cannot run.

Coverage is release-gated rather than best-effort. The packaged configuration must contain the knowledge service and every host in Tech Connector's supported host registry—Maya, Unreal, Blender, Houdini, Unity, MotionBuilder, 3ds Max, Substance 3D Painter, Photoshop, GIMP, and Godot—plus every safe-by-default official vendor definition. The MCP manager reports the exact covered/required count, and Core/Combined package staging fails if any required definition is missing.

The Unreal server is the high-capability engine route. It exposes session targeting, a searchable 204-operation typed catalog, exact schemas, validation without execution, project and debugging context snapshots, project-indexed functions, live approved Unreal Python namespaces, workflow/qualification evidence, project scan and asset/Blueprint inspection, safe mutation gates, rollback/checkpoint operations through the typed catalog, C++ wrapper planning, and a controlled proxy to Epic's Unreal 5.9 MCP Toolset Registry. This keeps tool discovery compact while retaining the full underlying surface.

## Useful first prompts

Start with inspection so you can confirm routing and connection state without changing a project:

- `Check Maya through MCP. Report the connected session and current scene.`
- `List the Blender MCP operations related to export. Do not run anything.`
- `Search the indexed MotionBuilder tools for take creation and show the exact signature.`
- `Inspect the Unreal project through MCP and summarize the loaded project state.`
- `Tell me which MCP server and tool you would use for this request before running it.`

For a change, name the host, target, and desired result. Tech Connector should show or request the required approval before a mutating tool runs. Inspect the resulting scene, asset, or file afterward.

## What the labels mean

- **Configured**: the server definition has the fields needed to start or contact it.
- **Needs attention**: the definition is incomplete or cannot be translated safely.
- **Local process**: Tech Connector starts a trusted local command for the server.
- **Remote server**: the definition contacts a URL. Network availability and authentication are separate checks.
- **Tech Connector**: a built-in managed definition.
- **Vendor (official)**: a definition whose publisher and endpoint/source were verified against the vendor's own documentation.
- **Imported**: a user-managed definition brought in from another client or configuration file.

Configuration validity is not live readiness. A host can be configured while Maya, Unreal, or another application is closed. A localhost port can also exist without a valid authenticated Tech Connector session. Use a status tool or **Capability Status** to confirm the live connection.

## Automatic detection and manual fallback

With **Use MCPs from other apps** enabled, Tech Connector builds a temporary runtime overlay containing its role-appropriate managed servers plus valid external servers found in supported client and workspace locations. It does not rewrite the source files. Disabled external definitions are not started. Identical definitions are deduplicated, and a conflicting external name is namespaced by its source client so the Tech Connector-managed definition remains intact.

Automatic external discovery is limited to the general and DCC MCP sessions. Code and planning worker sessions do not start every external server again, which avoids duplicate background processes and unnecessary memory use.

The manager detects common Claude Desktop, Claude, Cursor, GitHub Copilot, Windsurf, VS Code workspace, portable workspace, and Codex configurations. Select a detected setup and choose **Import selected**, or choose **Choose file...** for another JSON or TOML configuration.

Manual import remains available for custom locations, unsupported clients, or configurations automatic discovery does not find. It copies translated definitions into the selected Tech Connector configuration, while automatic detection only combines them at runtime.

Before import, Tech Connector asks you to trust the configuration because a local MCP server can start a program with your user permissions. Import behavior is conservative:

- Existing server names are preserved instead of overwritten.
- Invalid definitions are skipped and reported.
- Environment and header values are not displayed in the manager.
- A recoverable backup is created when the target configuration already exists.
- Imported servers remain available when built-in definitions are restored.

Restart an active routed chat after import so it receives the updated tool list.

## Unreal repository auto-detection example

For a complete first-time example with a repository-root `.mcp.json`, an Unreal project selected one folder below it, Epic's session-based HTTP endpoint, a Monolith stdio proxy, report-only Yarin discovery, and `ue_python.py` fallback behavior, follow the [Unreal MCP auto-detection walkthrough](UNREAL_MCP_AUTODETECTION_WALKTHROUGH.md).

The walkthrough also explains the important live-demo boundary: open Unreal before the routed chat when possible, and restart the chat if Epic MCP was unavailable when its session started.

## Safety and approval

Read-only discovery is available without project mutation permission. A mutating built-in operation requires approval on that call and the installation policy `TECH_CONNECTOR_MCP_ALLOW_MUTATION=1`.

Native callable or arbitrary host-code execution also requires `TECH_CONNECTOR_MCP_ALLOW_RAW_EXECUTION=1`. Keep these policies disabled unless the MCP client, configuration, project, and requested operation are trusted. Prefer a registered typed operation when one exists.

Importing a server does not automatically grant it permission to edit a project. The server's own behavior and the client approval path still matter, so inspect third-party definitions before use.

## Troubleshooting

### A built-in server is missing

Open **MCP and Agent Tools** and choose **Restore built-in MCP tools** (the current button reads **Restore built-in and vendor MCP tools**). Confirm the active configuration file shown in the window, then restart the routed chat.

### The server says Configured, but Chat cannot reach the app

Open the application and its Tech Connector bridge. Check **Apps > Capability Status...**. If the status reports an open port but no verified session, restart or refresh the in-app bridge so it creates a current authenticated session.

### Chat does not see newly imported tools

Restart the active routed chat. Tool discovery occurs when the MCP session starts, not every time a prompt is sent.

### A call asks for approval

Read the requested host, operation, parameters, and target. Approve only if they match the intended change. If the installation policies are disabled, use a typed read-only action or ask the installation owner to review the policy.

### A native API is not listed

Confirm that the host bridge supports Python execution and that the requested path is under an approved native namespace. Unity, Photoshop, GIMP, and Godot currently use their typed command transports rather than a Python namespace.

## For integration developers

Every common host sidecar exposes shared tool families for status, sessions, operation catalogs, capability manifests, workflow catalogs, offline qualification, validation, and execution. It also exposes each registered typed operation as an individual MCP tool. Hosts with indexed project functions or live Python namespaces add catalog, schema, and controlled invocation tools.

See [Host MCP integration](HOST_MCP_INTEGRATION.md) for configuration, runtime scoping, policy variables, and server contracts.
