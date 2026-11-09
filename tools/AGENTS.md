# Tech Connector agent guidance

## Unreal API index — do not recreate blindly

The canonical offline Unreal 5.8 Python API index already exists at:

- `tech_connector/data/unreal_docs/cache/5.8/parsed_index_v1.json`
- `tech_connector/data/unreal_docs/cache/5.8/parsed_members_v1.json`
- `tech_connector/data/unreal_docs/cache/5.8/manifest.json`

Use `tech_connector.services.unreal.unreal_api_index_service` to discover and
query it. A missing project-local
`.ai_studio/intelligence/dcc_local_intelligence.sqlite` does **not** mean the
Unreal API index is missing. The SQLite live-reflection index is an optional
installed-engine/plugin enrichment layer.

Before rebuilding any Unreal API index, inspect the canonical status with
`unreal_api_index_status()`. Only regenerate the documentation cache for a new
engine/docs version or after a validation failure. Use live reflection for
installed-module deltas.

## Other DCC API indexes

The canonical cross-DCC vendor-name index is
`tech_connector/docs/official_api_name_index.json`. It covers detailed native
references for Maya, Blender, Houdini, MotionBuilder, Substance Painter, GIMP,
and Unreal, plus official entry points for 3ds Max, Unity, and Photoshop.

Use `tech_connector.api.dcc_api_status()` or
`tech_connector.services.dcc_api_health_service` before concluding that a DCC
API is missing. Keep these layers distinct:

1. vendor reference evidence;
2. bundled Tech Connector wrapper functions;
3. registered typed operations;
4. live-host behavioral qualification.

A host can intentionally have zero bundled Python wrapper files while still
being supported through typed operations or a non-Python bridge. Do not rebuild
the vendor index merely because one of those other layers is empty.
