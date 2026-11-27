"""Process entry point for the pinned official Blender Lab MCP server."""

from tech_connector.services.blender_lab_mcp_service import run_blender_lab_mcp


if __name__ == "__main__":
    raise SystemExit(run_blender_lab_mcp())
