# DCC viewport missing geometry: render-path follow-up (2026-11-01)

The user still sees Maya and Blender objects in the Outliner but no geometry in the Garden viewport. This follow-up addresses three paths where a successfully compiled scene could disappear:

- A live DCC image plate suppressed every compiled face from its own provider, even if the image contained no visible object. The plate now draws source mesh outlines as well as optional outlines from other providers. A stale or absent plate continues to fall back to the compiled scene.
- The shaded GPU buffer previously included nonmesh rig bounds placeholders. Those large boxes can occlude actual mesh geometry. The static buffer now excludes them while retaining mesh bounds fallbacks. If filtering leaves no triangles, the CPU surface takes over.
- Imported meshes may have mirrored or reversed face winding. The CPU and static GPU render paths now show both sides of imported faces.

Focused headless checks: `python -m unittest tech_connector.tests.test_scene_proxy_bounds_visibility` passed 8 tests, including a federated Maya helper and Blender mesh case that verifies the shaded index buffer retains the mesh triangle. Python AST parsing and targeted `git diff --check` passed. No viewer window, screenshot, or live Maya/Blender graphical acceptance was run after the user stopped Computer Use. The visible-scene result remains unverified.
