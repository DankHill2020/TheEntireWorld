# Unreal Python API index

Tech Connector already contains an offline Unreal 5.8 Python API index. Do not
regenerate it merely because a project-local reflection database is absent.

Canonical files:

- `cache/5.8/parsed_index_v1.json` — Epic documentation class/type index.
- `cache/5.8/parsed_members_v1.json` — cached class members and methods.
- `cache/5.8/manifest.json` — version and provenance metadata.

Runtime discovery is centralized in
`tech_connector.services.unreal.unreal_api_index_service`. All inventory,
planning, coverage and audit code must use that resolver. Live Unreal
reflection is optional enrichment stored in the DCC intelligence SQLite
database; it is not the only evidence that the API index exists.

The cache root may be redirected with `TECH_CONNECTOR_UNREAL_API_CACHE`.
The live/project intelligence database may be redirected separately with
`TECH_CONNECTOR_INTELLIGENCE_DIR`.

Refresh the checked-in documentation cache only when the Unreal documentation
version changes or the manifest/index fails validation. Refresh live reflection
when installed plugins or engine modules change.
