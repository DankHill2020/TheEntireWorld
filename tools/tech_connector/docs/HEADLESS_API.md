# Tech Connector Headless API

Tech Connector can be used without the Qt desktop UI through the official
headless Python API:

For a concept-first explanation of API version 2 reasoning, contextual threads,
progress events, runtime tools, modular feature discovery, extensions, and
complete examples, read
[REASONING_RUNTIME_API.md](REASONING_RUNTIME_API.md).

```python
from tech_connector.api import TechConnectorHeadlessAPI

api = TechConnectorHeadlessAPI(
    project_root="C:/project",
)

status = api.verify_license()
graph = api.plan_prompt("Create a Maya-to-Unreal export pipeline")
dry_run = api.execute_action_graph(graph, dry_run=True)
```

The same process can run with or without the desktop UI. The UI is the visual
front end for review, confirmation, node editing, and status. The headless API
uses the same planner, action graph, DCC bridge, execution, repair, and
provenance stack for scripts, CI, local services, or another application.

Process-wide LLM queue telemetry and targeted cancellation are also available
through `api.llm_queue_status()` and `api.cancel_llm_request(request_id)`. See
[LLM_QUEUE_MANAGEMENT.md](LLM_QUEUE_MANAGEMENT.md) for scheduling categories,
configuration, deadlines, superseding, and cancellation semantics.

## Simple AI API

For direct generation, use the provider-neutral `api.ai` namespace. It keeps
credentials out of results and makes routing inspectable before a paid call:

```python
from tech_connector.api import create_api

api = create_api(project_root="C:/project")

catalog = api.ai.models()
local = api.ai.local_recommendation()
route = api.ai.route(depth="deep")
result = api.ai.generate(
    "Explain the safest way to refactor this Maya exporter.",
    system="Be concise and cite affected symbols.",
    depth="deep",
)

if not result.ok:
    raise RuntimeError(result.error)
print(result.result["text"])
print(result.result["route"])
```

`local_recommendation()` reports the detected GPU, target models, currently
active installed fallbacks, missing recommended downloads, and runtime guidance.
Use `api.ai.benchmark_local()` for a short Ollama speed probe; it reports load
time and generated tokens per second and does not contact a cloud provider.

Depths are `fast`, `balanced`, `deep`, and `maximum`. With OpenAI automatic
selection enabled they map to GPT-6 Luna, GPT-6.1 Sol, GPT-6.1 Sol with higher
reasoning, and GPT-6 Astra respectively. An explicit unrelated model is
preserved. Cloud failure never silently changes the model during a run;
`allow_local_fallback=True` must be set explicitly.

Use `api.reasoning` when you need project context, planning, tools, progress
events, or the full Tech Connector orchestration pipeline.

## Garden level lighting and display looks

Choose a lighting environment independently of the display look. The Python API
below returns a new settings dictionary. Assign it on a working document,
review it, then use the usual level save or preview path. Both Play in Editor
and the packaged Windows player compile the level's runtime rendering settings.

```python
from tech_connector.game_engine.rendering.lighting_profile_service import (
    RENDER_LOOK_LABELS, apply_render_look, resolve_lighting_settings,
)

world = document.metadata["runtime_world"]
settings = apply_render_look(world.get("rendering"), "pixel_8bit")
settings.update(dithering="none", toon_bands=4)
resolve_lighting_settings(settings)  # Validate prior to applying.
world["rendering"] = settings
```

Use `apply_render_look` to switch an existing level. Changing only the
`render_look` string leaves explicit overrides in force. Presets are
`classic`, `filmic`, `graphic`, `pixel_8bit` and `pixel_16bit`.
The helper records the fields it replaced in `look_base_settings` so switching
away from a pixel look can recover the original resolution and upscaler.
Retain that field on save. A switch leaves actor content and materials intact.

Use `tone_mapper` (classic, filmic or linear), `contact_occlusion` (0–1),
`color_saturation` (0–2), `color_contrast` (0.25–2), `bloom_intensity` (0–2)
and `vignette_intensity` (0–1) for finishing. Use `palette_limit` (0, 32 or 256),
`dithering` (none or ordered), `texture_filter` (linear or nearest) and
`pixel_sky` (boolean) to tune retro output. The scene receives palette mapping
before the HUD. The 8-bit and 16-bit names describe artistic presets.
[Rendering scope and validation](../game_engine/audit/render-review.md)

### Author the sky, light and weather

The same rendering dictionary is used for editor previews, Play and packaging.
Existing fields such as `exposure`, `indirect_intensity`, `global_illumination`
and the cloud controls continue to work. Cloud coverage increases from empty
to overcast. Rain, snow and clouds advance with simulation time.

```python
from tech_connector.game_engine.rendering.lighting_profile_service import (
    apply_render_look, lighting_at_hour, resolve_lighting_settings,
)

world = document.metadata["runtime_world"]
colors, light = lighting_at_hour(17.0)
settings = apply_render_look(world.get("rendering"), "filmic")
settings.update(colors, weather="rain", weather_intensity=0.65, wind_speed=-2.0)
resolve_lighting_settings(settings)
sun = next(actor for actor in world["entities"] if actor.get("role") == "directional_light")
sun["light"] = {**sun["light"], **light}
world["rendering"] = settings
```

This example assumes an existing directional light. `lighting_at_hour` accepts
0–24 hours and returns sky colors and key light parameters for an art-directed
time of day. Call it when authoring an edit. It leaves the game clock alone.

| Rendering key | Meaning |
| --- | --- |
| `sky_lighting` | Boolean. Filmic enables sky fill and a reflection fallback for lit surfaces in probe mode. |
| `reflection_strength` | Specular environment and screen reflection gain from 0 to 4. Set 0 to skip screen reflection tracing. |
| `screen_space_reflections` | Boolean, defaults to false. Trace visible opaque geometry on smooth surfaces and use the existing environment on a miss. |
| `screen_space_bounce` | Boolean, defaults to false. Sample nearby lit surfaces in place of the older per-object estimate. Uses the level's dynamic GI intensity, distance and source count (up to eight samples). |
| `weather_shelter` | Boolean, defaults to false. Use a cached overhead depth map to shelter nearby surfaces and precipitation. |
| `initial_snow_cover` | Fraction from 0 to 1 on exposed upward surfaces, defaults to 0. |
| `snow_accumulation_seconds` | 0 to 86400. Set a positive time for gradual accumulation that remains during play after snowfall. Zero follows instantaneous weather. |
| `distance_fog` | Air extinction from 0 to 0.25 per metre, with a near fade. Filmic starts at 0.0075. |
| `environment_texture` | Path to a panoramic color image. A registered tc.texture ID can also resolve through the level project's asset database. |
| `skybox_visible` | Show the assigned panorama as background. False keeps the image for lighting only. |
| `skybox_rotation` | Rotation in degrees from −360 to 360, also applied to global reflections. |
| `environment_intensity` | Global environment multiplier from 0 to 16. |
| `weather` | `clear`, `mist`, `rain` or `snow`. |
| `weather_intensity` | 0–1, defaults to 0.7. Zero disables weather effects. |
| `wind_speed` | −12 to 12 metres per second along world X for precipitation. |
| `surface_wetness` | 0–1 minimum wetness, independent of rain strength. |

Use **View → Viewport Shading → Use Play Renderer in Lit View** to inspect
these settings on a saved level with unsaved edits. On Windows the live
renderer uses one private shared frame, submits at most one camera at a
time and stops for Play. Lighting-only changes use the same compiled
settings and light records as a full build. Saved project files remain
unchanged until the user saves. The two screen-space effects are optional
for lit PBR or stylized shading with indirect light and a non-integer grid.
Older manifests omit the extension flags. Retro looks retain their palette.

The Windows player accepts these optional fields after the original look
columns. Recompile a level with the updated compiler and player to use them.
See [rendering scope](../game_engine/audit/render-review.md) for limitations.

### Render a game camera still on Windows

Use the compiled level manifest and a new BMP path in a writable directory.
The following command matches Garden's **Preview Game Camera** settings.

```powershell
.\tc_player.exe --scene .\Content\main.tcruntime --preview-frame .\look.bmp --renderer d3d11 --screenshot-frame 12
```

The player uses a hidden graphics target, the game camera and fixed 60 Hz
steps. It suppresses the HUD, input and audio. Omit `--headless` and `--pie`.
The default output is 1280 × 720. Use `--window-width` and `--window-height`
for other sizes. Check for exit code zero, `TC_PREVIEW_FRAME_OK` and a
readable BMP with the requested dimensions. Older binaries can be detected
by checking whether `--help` lists `--preview-frame`.

## Discover and build gameplay in Unreal and Garden

Use `HostMcpFacade("unreal").resolve_api_request(prompt)` to inspect how a request
matches registered operations, indexed project wrappers and native references.
The offline lookup does not require a running editor. Check `coverage` for
`typed_operation_count`, `indexed_tool_count`, `official_reference_count`,
`ranked_limit_per_stage` and `suggested_operation_count`. The last two describe
the ranked page size and distinct suggestions across the workflow. A progressive
lookup can defer the index, in which case `indexed_tool_count` is null.

For Unreal MCP, use `unreal_action_search` with `limit` and `offset`. Its
`total` counts matches across the selected layers. A native search includes
documented symbols and names from the project's last Unreal reflection scan.
Use the returned `canonical_key` with `unreal_action_schema`. A reflected
signature may be stale. Confirm it against the connected editor and check
the owning object before executing. The catalogs overlap and include properties
and classes. The legacy `total_callable_surface` is an aggregate inventory
count and cannot establish the number of executable tools. Filtering by
`mutates_project` only includes operations with declared write semantics.

For authoring, call `plan_development(prompt, host="unreal")` against the selected
bridge or use `host="tech_connector"` with the open Garden project. Review the plan
and approve the desired changes before running it. Examples for new assets follow.

- Unreal — Create an Actor Blueprint at /Game/Prototype/Rules with a gameplay function named CanEnter that returns true when HasKey and not IsLocked.
- Garden — Create a gameplay class named GateRules with a gameplay function named CanEnter that returns true when HasKey and not IsLocked.

A fully specified Boolean function can use the registered operations directly.
Its members start false. The verifier compares each input combination against
the requested expression and checks the saved changes. The direct route accepts
up to six unambiguous Boolean members. Existing asset edits, extra effects and
ambiguous requirements stay in contextual planning. Passing a function test
alone does not show that gameplay calls it or that a whole level works.

## Review a development draft

`TechConnectorHeadlessAPI.preview_development_edit` uses the configured development
provider. Pass project-relative paths. Every target must change. A reference
can be read but cannot be edited. The model can inspect only the listed files.
The controller keeps proposed edits off the source tree.

```python
draft = api.preview_development_edit(
    "Read the existing material settings and let the exporter choose a color space.",
    targets=["tools/exporter.py", "config/export.json"],
    references=["tools/materials.py", "tests/test_exporter.py"],
)
print(draft["status"], draft["verified_behavior"])
for change in draft["changes"]:
    print(change["path"], change["action"])
```

The provider can list the scope, search, request lines, inspect registered
host contracts and stage exact replacements. Registry evidence describes the
integration. It does not establish a live session or grant execution authority.
To require an observation, pass `host`, the selected `session_port` and an
`inspections` dictionary keyed by a descriptive name. Each entry supplies
`operation` and literal `params` for a registered read-only inspector. Garden
uses the selected project without a port. Tech Connector rechecks the
observations before returning the draft. A changed source, reference or host
invalidates the review.

Syntax checks cover Python, JSON, TOML, JavaScript, YAML, XML, Go, Unreal
project and plugin descriptors and Unity assembly definitions and references.
Pass `compiler=True` to check standalone C17 and C++17 units with a trusted
system Clang frontend. Units requiring headers, directives, external modules
or a project build stay unchecked. A missing validator returns
`validation_required`. The
`draft_ready` status means every target changed and the configured checks
passed. The project is still unchanged. Review the changes and use the normal
approval workflow. Neither status certifies full behavioral coverage.

To run Python unittest or JavaScript node:test suites, include test files in
`references`, pass the
same test paths in `test_files`, and provide a trusted local
`approve_test_run` callback. It receives the staged sources, file hashes and
command description for each revision. Only a literal Boolean True authorizes
that snapshot. Python accepts distinct `test_*.py` names. JavaScript accepts
`*.test.*`, `*.spec.*` and `test_*` names ending in .js, .cjs or .mjs.
Each runtime needs its own approval and uses a disposable directory and a
minimal environment. Node requires permission support and checks named test
events for every requested file. Printed totals cannot satisfy this check.
Review all staged code before approving. Tests run under your OS account and
can have network access. Neither temporary directory is an OS sandbox.

The result's `trace` records tool names, status, elapsed time and hashes.
`validation` and `checks` describe the draft. Treat `model_summary` as
unverified text. Tool results may include source content or host data and are
visible to the selected provider. Normal chat does not grant the tool scope.

## Build the same top-down challenge in Garden and Unreal

Use a fresh Garden workspace and an isolated Unreal project with the
[TCSpatialGame runtime](../../plugins/TCSpatialGame/README.md) and the authoring
bridge enabled. Select the exact Unreal session. Save existing work first.
Planning uses the selected model. Each approved build uses the saved design
without another model call. Neither target needs a model during play.

```python
suggestion = api.plan_development_project(brief, host="tech_connector")
if not suggestion.get("ok"):
    raise RuntimeError(suggestion)
project_id = suggestion["project"]["id"]
plan = api.plan_playable_game(project_id)
if not plan["ok"]:
    raise RuntimeError(plan)
print(plan["design"], plan["digest"])
```

Review the objective, rules, timer, contact actions and layout before writing.
A saved development plan from chat can supply the same project ID. Choose a
single-host plan whose parts are still pending. This is an alternative way to
build from its brief. It does not mark the general development stages complete.

```python
# Only after the user approves both destinations and the reviewed digest.
for target, port in [("tech_connector", None), ("unreal", selected_port)]:
    receipt = api.build_playable_game(project_id, host=target, session_port=port,
                                      digest=plan["digest"], approved=True)
    if not receipt.get("ok"):
        raise RuntimeError(receipt)
    print(receipt["level_asset_id"], receipt["operations"])
```

The Unreal facade also requires its normal approved-mutation policy. Garden
writes a level plus geometry and character dependencies. Unreal writes a map
containing editable actors. Both refuse to replace an existing level. Repeating
a successful request rechecks the existing level. If a write was interrupted
before a level ID was confirmed, inspect the destination first. Never assume
a failed connection means nothing was written.

**Verification has two parts.** `saved_verified` compares a separately inspected
level to the reviewed design. `playtested` remains false until separate evidence
is collected. For Garden drive the compiled player with
`editor.inspect_level_runtime_replay` and inspect the event sequence, positions,
HUD and game variables. In Unreal use `runtime.pie_begin`, wait for
`runtime.pie_status`, send press and release pairs via `runtime.inject_key`, read
`runtime.inspect_spatial_game`, then end PIE with `runtime.pie_end`. Verify the
objectives, disallowed transitions, timeout and fresh state after replay.

This mode supports single-player top-down arenas, one-point contacts, goals
with optional prerequisites, hazards, timed survival or deadlines and restart.
Planning estimates travel around touch hazards with a steering margin. Only
runtime playtests establish that the route works. The optional `environment`
settings control the floor palette and non-colliding perimeter. The planner
reviews each request clause against the design before offering a build.
Requests outside these mechanics should use the development stages instead.

## Build a complete project snapshot

Use `api.build_development_project` to run a local build without calling a
provider. For development turns, pass the same `build`, `build_inputs` and
`approve_build_run` to `api.preview_development_edit`. The registered check
is named `project_build`. All providers get the same check and can use its
failure diagnostics to revise the draft. The editor accepts these bindings
in trusted request services under `project_build`, `build_inputs` and
`approve_build_run`. The existing multi-file workflow must also pass its
own review. A failed build prevents a ready preview.

```python
# cmake_path and ninja_path are trusted absolute executable paths.
# review_locally is the controller's approval callback.
recipe = {
    "commands": [
        [cmake_path, "-S", ".", "-B", "out", "-G", "Ninja",
         "-DCMAKE_MAKE_PROGRAM=" + ninja_path],
        [ninja_path, "-C", "out"],
    ],
    "artifacts": ["out/example.exe"],
    "timeout": 180,
}
receipt = api.build_development_project(
    build=recipe,
    build_inputs=["CMakeLists.txt", "src", "include", "resources"],
    approve_build_run=review_locally,
)
print(receipt["status"], receipt.get("artifacts", {}))
```

Choose paths and output names for the specific toolchain. Commands are
fixed argument lists. `cwd` defaults to the staged root. Input and artifact
paths are project-relative even with a different working directory.
The build receives a minimal environment and a search path containing the
selected tools' directories. A toolchain needing an SDK, package cache,
credentials or other environment setup can fail. Verify any additional
toolchain dependencies locally.

Select every required source tree, manifest, script, header and resource.
Directories include all descendants. Use `["."]` only for a clean source
tree. The controller rejects unsafe inputs, including links, private files,
hidden directories such as `.git` and generated folders. Select explicit
non-overlapping roots when the project also contains excluded entries.
An omitted dependency is outside the snapshot. In a draft the target and
reference snapshots are always overlaid. Extra build inputs never expand
the provider's file-reading scope. Compiler diagnostics can reach the
provider, so review the code and tools for appropriate disclosure.

Before each run the callback receives the project root, commands, working
directory, deadline, expected outputs, file digests, text, binary sizes and
digests, and executable hashes. Only literal `True` allows this revision.
The build runs under the current OS account and may access the network or
other files. The temporary directory is not a security sandbox. Use trusted
projects and build tools. A cancellation event or timeout stops the build.
Windows uses a Job Object and POSIX uses a process group.

The build process uses temporary home, preferences and cache directories.
Its search path contains the approved executable directories. On Windows
the controller also supplies SystemRoot, WINDIR and SystemDrive from the
same Windows installation. Supply any SDK or scene plug-in requirements
through the reviewed build recipe. Check a native artifact independently
by reopening it and measuring the requested behavior.

A pass requires successful command exits, unchanged inputs and fresh,
nonempty, regular artifacts. Receipts contain stage results and artifact
hashes. Build products are discarded. A receipt is scoped to that preview.
Rebuild after editing the diff, changing dependencies or selecting a subset.
A successful build cannot prove every file was compiled, override an
unavailable syntax check, authorize application, or establish runtime
behavior. `verified_behavior` remains false.

## Model editable Blender assets from a prompt

Pass the original design brief to `plan_development` with `host="blender"` and
the intended `session_port`. Local and cloud routes share the tool registry,
canonical arguments, approval and readback. The planning model can design a
box-based object with details anchored to six faces. A detail may sit on a
single panel or repeat across a row or column. The controller resolves
support dependencies, spacing, rotation, dimensions and linear colors. The
approved graph contains the resulting mesh and shader parameters. Ask for
the broader tools when a design needs other geometry or existing scene edits.

- `modeling.build_asset(name, materials, parts)` creates a new named hierarchy.
  Each part has a unique name, shape, material, full XYZ size and center.
  Optional fields include XYZ rotation in degrees, bevel width, and a repeat
  count paired with a nonzero XYZ step. The shape choices are box, cylinder,
  cone, sphere and torus. Positive Z points up and the front faces negative Y.
- Materials are named Principled shaders with linear RGB color, metallic
  and roughness. Positive bump adds a noise-driven normal input. Positive
  emission uses the base color. Up to 64 materials, 128 part definitions,
  64 copies per part and 512 mesh objects are supported. No overwrites.
- `modeling.inspect_asset(name)` reads back the hierarchy, base topology,
  transforms, spacing, evaluated geometry, material assignments and live
  shader links. This checks a fresh assembly against its approved plan.
  Review a render separately for appearance, overlap and proportions.

Use a writable local scene in Object Mode. The bridge must be able to
import `blender_tools.asset_assembly`. A saved file requires a separate
approved save. These tools do not sculpt organic forms or unwrap UVs.

### Local Blender drafts with render feedback

For a single new hard-surface assembly, character or creature, choose a local Ollama or llama.cpp model
and select a connected Blender session. Supply an existing writable directory.
Enable bridge mutations only in a trusted authoring session. Preview approval
covers disposable scenes and new PNGs. Applying the returned action graph is
a separate decision.

```python
draft = api.plan_blender_asset(
    prompt, session_port=port, preview_directory=preview_folder,
    approve_previews=True, progress_callback=print,
)
if draft["ok"]:
    for entry in draft["visual_review"]["history"]:
        if entry["stage"] == "render":
            print(entry["filepath"], entry["report"]["metrics"])
    # Run only after reviewing the proposed changes and approving the graph.
    if approved:
        execution = api.execute_action_graph(
            draft["graph"], approved=True,
            policy={"original_prompt": prompt, "require_recoverable_writes": True},
        )
        print(execution["acceptance"])
```

The local designer first identifies components and support surfaces. It then
classifies their physical function. It can leave the form plain or use fitted
sockets, turned or fluted controls, framed panels, graduated scales and
service covers. The editable geometry and every repeated member are present
in the proposed build. On direct calls to `modeling.build_asset`, turned,
fluted and collar profiles face local +Z. Surround, graduations and louvers
face local -Y. These meshes define their own edges. Only primitive parts
accept an additional bevel.

The layout compiler places members in support-local coordinates on boxes,
cylinder caps, cylindrical walls and spheres. Hollow details on curved supports
need a solid backing. The visual designer currently plans front-mounted
assemblies and can add rear construction details.

Principled materials expose linear RGB, roughness and metallic controls.
The shader builder generates directional grain for metal, clear coat on
low-roughness dielectrics, optional noise relief and radial emissive falloff.
The inspector checks the connected graph in addition to the named properties.
Legacy assemblies retain their original material reader.

`render.preview_asset_draft(name, materials, parts, filepath)` renders a
temporary scene. Reserve three fresh paths. With `test.png` as the primary,
the other files are `test_left.png` and `test_rear.png`. The original top-level
measurements describe the front view. The `views` array holds all three, in
front, elevated-left and rear order. Each includes the filepath, camera, pixel
bounds, visibility, mean RGB, highlight fractions and findings per mesh.

The controller requires a matching set of member identities in every view
and visible pixels for each member in at least one view. It compares repeat
spacing and the worst measured highlight or color loss across usable angles.
It records accepted and rejected attempts in `visual_review.history`. Final
acceptance still requires independent inspection. The local process uses
Blender geometry and image measurements. It does not require a vision model
or certify artistic quality, hidden interiors, or mechanical operation.
Remove obsolete previews from the chosen directory when finished.

## Editable characters and creatures

By default `api.plan_figure` uses Ollama or llama.cpp to plan a static
stylized biped or four-legged creature. With a cloud provider selected,
`allow_cloud_design=True` authorizes that text planner to receive the brief
and project context for this design. It does not authorize image transfer.
Rendered Blender previews still require a local route. `host` can be `blender`, `maya`,
`3dsmax` or `tech_connector` (Garden). Use a specific bridge port for a DCC.
For Garden, create the API with the destination project root and omit the
port. Use a fresh name starting with a letter, up to 28 ASCII letters,
digits or underscores. The builder refuses to replace existing work.

```python
prompt = "Model a stout four-legged companion named Rowan with long ears and a plume tail."
plan = api.plan_figure(prompt, host="maya", session_port=maya_port,
                       style={"preset": "vinyl", "palette": "woodland"})
if plan["ok"]:
    design = plan["visual_review"]["design"]
    # Keep the approved anatomy for the next copy. Save this dictionary as JSON for later.
    variant = api.plan_figure(
        "Create RowanDusk with a matte clay finish in Garden and inspect it.",
        host="tech_connector", figure_design={**design, "name": "RowanDusk"},
        style={"preset": "clay", "palette": "twilight",
               "eye_scale": 1.08, "colors": {"Body": "#385477"}},
    )
```

Use `api.figure_styles()` for the supported controls. Finishes are `clay`,
`vinyl`, `plush` and `low_poly`. Palettes are `woodland`, `coastal`, `berry`,
`twilight` and `meadow`. Hex colors on named materials override palette
defaults. A new palette preserves previous explicit color overrides. Use
`head_scale` from 0.85 to 1.20 and `eye_scale` from 0.85 to 1.25. Reusing a
design locks its form, so set a new name and pass changes via `style`.

To review the design from three angles before applying, supply
`preview_directory` and `approve_previews=True`. A non-Blender destination
also needs a separate `preview_session_port` for Blender. Without these
options the native workflow needs no running Blender and reports
`visual_review.rendered=False`. Rendered previews are Blender measurements.
Native lighting, shader features and final pixels vary by renderer. Plush is
a textured surface finish. Each part is an editable mesh. These operations
do not generate groom strands, a skeleton, skin weights or animation.

Review and apply each returned graph separately as in the Blender example.
The writer and independent reader are `modeling.build_asset` and
`modeling.inspect_asset` in Blender, `modeling.build_figure` and
`modeling.inspect_figure` in Maya and 3ds Max, and `editor.build_figure` and
`editor.inspect_figure` in Garden. Garden saves an editable level with linked
meshes under `Assets/Figures/<name>/`. Keep the linked assets with the level.
The shared design uses metres, Z up and a negative Y facing direction.

### Fit a character rig and check it in another application

Choose **Rig and pose a saved figure** in the Garden character designer.
The first preview fits a skeleton without changing the saved level. Select
a piece to see which joint it follows. Set a pivot in world metres or change
the joint assignment. Rotations are in degrees in the preview bind frame.
Other pieces sharing a joint move with it, as do its descendants.
Use **Test pose** and compare rest, posed and side views. **Save separate rig**
publishes the approved result in a single undoable edit.

For a recognized biped the default is the local studio `ArtSource/Rigs/rig_template.ma`.
When that file is absent the portable `tc_biped_v1` is used. A recognized
quadruped uses the packaged skeleton derived from the studio quadruped template.
An invalid studio file requires attention. The tool does not substitute a different
skeleton when reopening an approved fit. Legacy rigs keep their original part hierarchy.

```python
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI

editor = TCEditorAPI(project_root)
draft = editor.preview_figure_rig(figure_name)
print(draft["document"]["capture_metadata"].get("template_id", "assembly"))
print([(p["name"], p.get("joint", p["parent"])) for p in draft["parts"]])

# Choose a part or actual joint from the preview. Inspect the new result before saving.
posed = editor.preview_figure_rig(figure_name, pose=[{"part": selected_name, "rotate": [0, 0, 20]}])
if artist_approved:
    receipt = editor.ingest_dcc_rig(posed["source_asset_id"], posed["document"])
    data = editor.figure_glb_bytes(receipt["rig_definition_asset_id"])
    with open(new_glb_path, "xb") as output:
        output.write(data)
```

For saved characters, `links` rows contain `part` and optionally `joint`,
`pivot` or `detachable`. For generic assemblies use `parent` in place of
`joint`. Do not give one joint conflicting rotations or pivots. The
`editor.preview_figure_rig` reader reports actual moved vertices separately
from an independent deformation probe on each stationary piece. The GLB
contains skin bindings, material factors, normals, UVs and an optional
one-second rest-to-pose-to-rest clip. FK handles, constraints, shader networks
and gameplay stay in the source workflow. Marking a piece detachable does
not implement physics or damage.

For custom meshes, call `editor.inspect_character_template` with `family`
set to `biped` or `quadruped`. This read-only operation returns the selected
template ID, slots, roots and `bones` in metres, including the authored
parent-relative rotation where present. Pass the bones to `editor.create_skeleton`
after review, or load the reference in Garden's HIK panel under a fresh namespace.
Fit to the mesh and check skinning separately. A set of bone names cannot
establish a match to an arbitrary mesh. Maya bridge operations
`rigging.load_biped_template` and `rigging.load_quadruped_template` use their
respective Maya files and require a separate approved import or reference.

Use `editor.inspect_3d_generation_options` to inspect available hardware,
installation state, memory estimates and alternatives before requesting
external generation. It does not install a model or upload assets.

## Fit an imported body and test the skin

In **Garden → Create → Character or Creature… → Rig an imported mesh…**, choose
the registered body and its biped or quadruped template. Set the source's up
and forward axes and metres per source unit (0.01 for centimetres). Choose
**Fit and test poses**. Compare the neutral mesh to the front and side views.
Change a pivot or pose and retest before saving. Save creates a separate rig
and companion assets. Undo removes that set together. The original mesh stays
in place.

Use a biped or quadruped with distinct limbs. Each mesh can be an OBJ,
binary glTF body with embedded triangles, or Garden Editable Mesh under
`Assets`. Coordinates are mesh-local. The reader ignores scene transforms,
source skeleton, weights and animation. Convert FBX first and separate body
geometry from independent costumes, props and other characters. Keep the
same origin, orientation and units on every garment. A separate
UV Layout needs to be baked first. Exact position matches share skin weights,
so separate unrelated touching shells before import. UV seams expand again
on GLB export. No model or live DCC connection is required.

The preview reports redundant triangle and unused point counts in `cleanup`.
It removes them on the rig copy and leaves the original asset unchanged.
Review `placement.review_joints`, `placement.wrist_only` and
`placement.coupled_fingers` before accepting the rig. For an open hand,
the fitter measures the three valleys between the fingers and samples
palm thickness to estimate the knuckle row. A wrist-only bind can pass
the body motion tests without any articulated finger checks.

```python
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI

editor = TCEditorAPI(project_root)
draft = editor.preview_character_rig(source_asset_id, "biped", forward_axis="-Z")
print(draft["fit"]["template_id"], draft["warnings"], draft["repairs"])
print(draft["before"], draft["after_skin"], draft["after"])
if draft["ok"] and approved:
    receipt = editor.ingest_dcc_rig(draft["source_asset_id"], draft["document"])
    rig = receipt["rig_definition_asset_id"]
    pose = draft["test_poses"]["left_arm_bend"]
    matched = editor.match_character_limb(rig, pose, "left_arm", "ik")
    result = editor.evaluate_character_pose(rig, matched)
    print(result["metrics"], result["limbs"], result["corrective_weights"])
    with open(new_glb_path, "xb") as output:
        output.write(editor.character_glb_bytes(rig))
```

The three read-only operations use the same names with the `editor.` prefix
in Tech Connector. Keep the preview document intact when using the reviewed
`editor.ingest_dcc_rig` operation. This rechecks the source revision, template,
ordered geometry, skin and pose tests. `character_glb_bytes` is a Python export
helper. GLB contains the skeleton, UV0 where present, smooth skin, morphs and
a baked 24 fps rest-to-pose-to-rest take. Each pose lasts one second and peaks
at frame 12 of its interval. Live drivers, editable controls and source materials
stay outside the GLB.

* Override `landmarks` with a joint or slot mapped to XYZ metres, Y up and
  Z forward. Pin the returned `template_id` when repeating a fit.
* Inspect `vertices` before passing custom `weights`. Each welded vertex
  requires a normalized mapping of one to four joint IDs to weights.
  `locked_joints` protects painted weights during automatic repair.
  Use `repair=False` to inspect weights without repairing them and
  `correctives=False` to disable generation of corrective shapes.
* Add `pose` to the standard tests with optional `translation`, `fk` and `ik`
  keys. FK maps joint IDs or slots to XYZ degrees. IK maps limb names to
  a required world `target`, optional `pole`, endpoint `rotation` in degrees,
  quadruped `hock` hint and `blend` between 0 (FK) and 1 (IK).
  Use left/right with arm or leg on bipeds, front or hind on quadrupeds,
  such as `right_hind`. Inspect `clamped` and `target_error` for reach.
* The nine body tests exercise each limb's bend and lift plus spine flexion.
  Isolated tests measure unwanted movement across the torso and neighboring
  limbs. Each measured five-finger hand adds two alternating curl tests.
  Select one in **Inspect** to compare the fingers at rest and in motion.
  Clear **Hand close-up** to see the whole body. If the fingers cannot be
  separated, the hand keeps wrist weights and the preview explains why.
* On crouched or asymmetric bodies, check knee and elbow depth and each
  foot contact. If limbs merge in the silhouette, provide interior landmarks
  down the whole ambiguous chain. Templates still require the same limb count.
* Select **Garment → Add** from the closest layer outward. Reorder with
  **Inward** and **Outward**. In Python pass the ordered registered IDs as
  `layer_asset_ids=[inner_id, outer_id]` to `preview_character_rig`. Each
  surface receives its own skin, and pose corrections if needed. Inspect
  `layer_checks` for failed poses, stretch and lost clearance. The saved
  pose returns `posed_layers` in input order and garment reports under
  `metrics["layers"]`. Changing any source invalidates that saved binding.
* Each test compares deformed geometry at its peak and checks triangle
  collapse and edge stretch at the intervening 24 fps samples. Inspect
  `after["poses"][name]["transition"]` for failing frames on the outward
  half of the take. The return retraces the same motion. Clearance uses
  signed gaps at tracked surface sites at the peak. This does not simulate
  cloth, certify that surfaces never intersect, or guarantee other motions.
  Inspect your intended poses and review the accepted and rejected repairs.

## Preview, create and replay a Garden starter

In **The Garden → Game Home → Make Game Template**, choose a starter. The layout shows the starting area, with positions derived from the authored entities. The symbols distinguish pickups, items, enemies and destinations. It is a schematic. Shading and character surfaces appear in the editor. Choose **Open level in editor**, **Play in Editor**, or **Return to Game Home**. The advanced section exposes build target and quality settings. Preview status in the catalog describes maturity.

The public editor and native operation catalogs expose `preview_game_template`. The detached planner operation `editor.preview_game_template` reads a template by its catalog ID without opening a project database. Use `editor.available_game_templates` for the current list of qualified IDs and maturity. Preview IDs, meshes and placements describe the starter. Read actual asset IDs and inventory again after creation. A preview cannot prove runtime behavior.

```python
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI

editor = TCEditorAPI(project_root)
plan = editor.preview_game_template("third_person/none")
print(plan["player_experience"]["objective"], plan["input_bindings"])

# Run only after choosing a new project name and approving creation.
game = editor.create_game_project_from_template(
    template_id="third_person", variant_id="none", project_name="Ridgeline",
)
if not game["ready_to_play"]:
    raise RuntimeError(game["validation"]["issues"])
level = game["level_asset_id"]
before = editor.inspect_level_change(level, "actor_inventory")
replay = editor.inspect_level_runtime_replay(
    level,
    [{"frames": 30}, {"frames": 30, "y": 1.0, "sprint": True}],
    trace_events=True,
)
print(replay["state"]["frame"], replay["events"])
```

Each call starts from the saved level and recompiles it for the local native player. A segment holds the specified controls for that many 60 Hz ticks. Omitted controls return to neutral on the next segment. Include a release segment before repeating a button press. To inspect a later checkpoint, send the complete input history up to it. An event or a zero process exit alone cannot prove that the player reached an objective.

### Replay controls

Use the current Garden player build. The same input contract applies to the Python editor and the registered `editor.inspect_level_runtime_replay` operation. The level's gameplay graph determines which inputs have an effect.

| Input | Meaning |
|---|---|
| `frames` | Required positive integer per segment. The total is at most 21,600 frames, or six minutes. |
| `x`, `y` | Right and forward movement. In vehicles these supply steering and signed throttle or brake. |
| `aim_x`, `aim_y` | Cursor or aim direction. All four axes take finite numbers from −1 through 1 and default to 0. |
| `group`, `assign`, `secondary` | Recall a strategy group with an integer from 1 through 9, hold `assign` to store it or use `secondary` to issue a command. Group 0 selects no group. |
| `jump`, `interact`, `walk`, `sprint`, `dash`, `drop_through`, `flashlight` | Traversal and interaction. |
| `attack`, `aim`, `melee`, `guard`, `throw`, `target_lock`, `dodge`, `reload` | Combat controls. `restart` aliases `reload`. Send only one of those two buttons at a time. The graph determines whether the action reloads, restarts or resets the origin. |
| `handbrake`, `headlights`, `reset_vehicle` | Vehicle controls. |
| `teleport`, `grab`, `place_object`, `reset_ar_session` | Desktop VR and AR simulation. Hold `grab` across the teleport segment to carry an item. |

All buttons take booleans and default to false. Supply 1–512 segments within the 64 KiB recording limit. Combine consecutive identical inputs. Unknown fields, direct state edits, nonfinite axes and numeric button values are rejected. Use the structured controls above instead of supplying coordinates or health as state changes.

```python
# A saved vehicle level with the default driving graph.
drive = editor.inspect_level_runtime_replay(vehicle_level_id, [
    {"frames": 30, "y": 0.6, "headlights": True},
    {"frames": 30, "y": 0.6, "handbrake": True},
    {"frames": 1, "reset_vehicle": True},
    {"frames": 10},
], trace_events=True)
if drive["events_truncated"]:
    raise RuntimeError("Trace incomplete. Inspect a shorter input history.")
vehicle = next(row for row in drive["state"]["entities"] if row["name"] == "PlayerVehicle")
print(vehicle["position"], drive["state"]["variables"]["PlayerVehicle.speed"])
```

Check the requested frame count, ordered events, final actor positions, HUD widgets and gameplay variables. The editor returns `state`, `frames`, `level_asset_id` and a `profile` with frame, graph and physics timings. With `trace_events=True`, inspect `events` and `events_truncated`. The editor stops collecting at the first event line over 512 bytes or after 256 events if another follows. A partial list cannot establish that later events never occurred. A short run, incomplete frame profile or graph diagnostic fails the replay.

### Run native starter gameplay checks

From the tools root, set `$player` to a current Windows player executable and choose a fresh output directory. Supply qualified template IDs to test a subset. Omit the IDs to run the full catalog.

```powershell
$player = "tech_connector/game_engine/native/.tech_connector/cmake/GameplayAuthoring/Release/tc_player.exe"
python -m tech_connector.game_engine.integration.template_loop_qualification_service --player $player --output .tech_connector/qualification/starter-check vehicle/time_trial virtual_reality/standard
```

The runner creates temporary projects and stops at the first error or failed behavioral check. In each template folder, inspect `result.json` for the player and manifest hashes, desktop fallback flag and passed checkpoints. Each checkpoint saves the cumulative input recording as `.txt` and, when an observation is available, the player state and ordered events as `.json.gz`. A failed assertion retains both files. An earlier setup failure can occur before any report is written. Reusing a folder can leave stale evidence from an earlier run.

Qualification reads the full event stream and requires complete tracking data. Blank also requires a D3D11 device to compare hidden player captures before and after saving a new actor, then checks that the edit survives reopening. The VR and AR checks use desktop controls and collision surfaces. They do not qualify headset tracking, mobile camera input or device deployment. Headless playthroughs establish the checked behaviors and leave human playability, rendering performance and alternative routes for separate review.

For changes to a saved level, `editor.apply_playable_world_part` supports a reviewed patch. Inspect actor inventory first. Locked actors and conflicting saves require resolution. Reconcile an interrupted submission against the recorded before and after evidence before considering a retry. Re-read the scene after a successful change. A complete multi-asset creation can still require reconciliation beyond the tracked files and sources.


## Resume a reviewed conditional action

A controller can review a concrete branch without asking the model to
regenerate the workflow. The guarded action must directly depend on a
registered, read-only `query_dcc` or `mcp_read_tool` action. Keep the
original goal, project, session, arguments and target. Each approved branch
requires a fresh Boolean field. Do not use an operation's success flag.
For example, a graph can have a read named `probe` and an edit named
`edit` with `conditional_on="probe"` and `depends_on=["probe"]`.

```python
from tech_connector.services.execution_conditions import review_conditions

# In this example the approved query reads the target asset by asset_path.
review = review_conditions(
    graph,
    {"edit": "result.exists"},
    project_root=api.project_root,
    identities={"probe": {"asset_path": "asset_path"}},
)
report = api.execute_action_graph(
    graph, approved=user_approved, condition_review=review, submission_id=submission_id,
)
```

For DCC reads, `identities` maps each observed target field to a parameter
of that query. A registered result identity remains mandatory when present.
For MCP reads, select a field under `structured_content`. The server, tool
and arguments must match. The controller checks the read in this run and
repeats it before dispatch. A missing target, changed answer or rejected
condition prevents the edit. An `unless` or `else` branch requires a literal
false. A review never authorizes another branch, a replacement write, or
automatic replay of an interrupted submission.

Supply the review separately to `reconcile_submission` when inspecting an
existing submission. A reviewed UI action graph takes the same controller
object in its services. It cannot be reconstructed from the model's JSON.
If a branch still needs runtime argument bindings or a choice between
multiple alternatives, resolve it into a concrete reviewed graph first.

## Continue on a different reviewed branch

Retain the actual submitted graph, policy with its submission ID, and
controller review for each recoverable submission. For a changed choice,
provide the complete alternate graph with the verified prefix intact.
Prepare its own state and readback contracts, refresh reviewed revisions
and review its condition against the original query and target. The
opposite branch may have a different number of guarded writes and matching
readers. It must retain the original request, independent work, prerequisites,
protected fields and session. An interrupted child may also resume its exact
reviewed graph with a new submission ID and approval.

```python
from tech_connector.services.branch_recovery import BranchRecovery

previous = BranchRecovery(old_graph, old_policy, old_review)
result = api.execute_action_graph(
    next_graph, policy=next_policy, approved=approved_for_this_revision,
    condition_review=next_review, branch_recovery=previous,
)
print(result.get("branch_recovery"), result["acceptance"])
```

Use a distinct, stable `next_policy["submission_id"]` for this child.
A reviewed action in the request engine takes `branch_recovery` and
`condition_review` as controller services. Neither belongs in model JSON.
An MCP condition in a pinned session must also return that `session_id`
in `structured_content`.

For a native bridge with a known port, use
`HostMcpFacade(host).session_at(port)` to inspect only that endpoint.
Require a positive identity match before editing. Keep the same reviewed
session snapshot and port in both graphs. Restarting the controller can
preserve the journal. Changing the host process, project or scene requires
a new review. A successful script receipt alone does not prove an edit.
The controller still needs an independent read of the affected target.

The executor inspects prior writes under the project or host lock. It
requires acknowledgement and independent confirmation. It carries the
original preservation baseline and proven identities forward atomically,
reserves one successor per parent and prevents a superseded worker from
updating the parent. The report identifies retained actions. Their writes
do not run again. The executor checks the choice before claiming the
continuation and repeats the read immediately before guarded dispatch.
The new graph must still pass its final checks.

If a continuation stops after claiming its receipt, inspect the child's
submission with `reconcile_submission` using its graph, policy and review.
Use the child as the next parent. An uncertain write, session change,
unresolved output binding, unrelated edit, missing readback or conflicting
revision requires inspection. Only verified Garden creation IDs can replace
a prior writer's returned value. Re-read other outputs explicitly before
reviewing a new plan. External edits after the last observation remain
possible.

## Discovering operations and handling errors

The development session reports `parameter_limits` for inputs whose type
depends on a selected property or a native object. A successful literal
preflight with `status="needs_observation"` and
`arguments_fully_checked=False` still needs the target's actual type.
JSON cannot supply native objects. Optional native callbacks may be omitted
or explicitly null. No preflight result asserts a live connection.

The API is self-describing, so integrations do not need to hard-code every
feature or signature:

```python
overview = api.describe()
matches = api.features.search("material generation")
help_payload = api.features.describe("ai.generate", "generate")

for parameter in help_payload["operations"][0]["parameters"]:
    print(parameter["name"], parameter["required"], parameter["default"])
```

Every `APIResult` keeps the existing `ok`, `result`, and `error` fields and now
also includes `error_detail` with a stable code, retry guidance, and a suggested
next action. Small scripts can use `unwrap()`:

```python
try:
    text = api.ai.generate("Summarize this scene").unwrap()["text"]
except TechConnectorAPIError as exc:
    print(exc.code, exc.retryable, exc.suggestion)
```

### Complete public surface inventory

Use `api.surface()` when building wrappers, bindings, or documentation. It
returns every supported core and namespace operation with its current Python
signature and documentation. Dynamic catalogs are identified separately so a
caller can enumerate them from their authoritative runtime source:

```python
surface = api.surface()

for operation in surface["operations"]:
    print(operation["path"], operation["signature"])

# Dynamic surfaces
dcc_functions = api.dcc.catalog()
dcc_capabilities = api.dcc.capabilities()
dcc_workflows = api.dcc.workflows()
editor_operations = api.kingdom.editor_capabilities().unwrap()
engine_coverage = api.kingdom.capability_report().unwrap()["value"]
runtime_tools = api.reasoning.tools().unwrap()
ui_actions = api.ui.catalog().unwrap()  # requires an attached UI for actions
```

`api.features.get("api.surface")` and
`api.features.invoke("api.surface", "list")` expose the same inventory through
the modular feature registry. The checked-in
[API_FUNCTION_CATALOG.md](API_FUNCTION_CATALOG.md) is generated from the current
DCC packages and documents every public module-level host function, including
functions without a friendly alias.

### Preview breakable obstacles on a tile grid

Call `api.kingdom.editor_call("preview_dynamic_grid_obstacles", spec=spec)` to
preview the shortest cardinal route around off-grid solid objects. The spec
supplies a tile grid, start and goal cells, named obstacle bounds in grid units,
and an ordered list of obstacle IDs to destroy. The result includes the initial
route and a new route after each destruction. A tile remains blocked while any
intact object overlaps it. The preview does not modify the authored grid or
simulate enemy movement.

### Preview a route on a projected tilemap

Call `api.kingdom.editor_call("preview_projected_grid_route", spec=spec)` with
a tile grid, projected origin and two tile-axis vectors, plus a projected
starting point and destination offset. The editor routes through logical
cells and returns projected waypoints, preserving the exact endpoints
inside their tiles. Optional travel distances sample the path and stop at
the destination. The preview does not move an NPC or infer a camera transform.

### Preview tower-defense waypoint progress

Call `api.kingdom.editor_call("preview_waypoint_progress", spec=spec)` with
ordered 2D waypoints, named agents and their distance along the path, and
an optional circular tower range. The preview compiles the route once,
clamps positions to its endpoints, and reports each 2D position plus the
front and back in-range agents by progress. Adjacent duplicate waypoints
are skipped. The preview does not move actors or execute combat.

### Preview dungeon corridor pruning

Call `api.kingdom.editor_call("preview_dungeon_corridors", spec=spec)` with
room IDs, undirected corridor pairs, and an entrance room. The preview keeps
the fewest corridors needed to reach every room, preserves the shortest
hop count from the entrance, and reports the farthest rooms and a suggested
goal. It rejects disconnected inputs and does not edit the dungeon.

### Preview dynamic room navigation

Call `api.kingdom.editor_call("preview_portal_navigation", spec=spec)` to
rehearse navigation through authored room portals without editing the project.
The spec contains room IDs, the exterior ID, weighted portal links, actor
start and goal rooms, protected squad IDs, and ordered change proposals.
Each proposal declares the observed rooms and its intended portal changes.
The result gives shortest paths, occupancy, squad exits, decisions, and route
revisions. Rejected proposals preserve the previous state. Observation is
supplied by the caller, and this does not run viewport visibility or a 3D navmesh.

### Preview cooperative grid navigation

Call `api.kingdom.editor_call("preview_cooperative_navigation", spec=spec)` to
rehearse eight-way unit routes on one millisecond clock. Each agent has a
walk speed. The player and allies can also run. The spec supplies timed
destination and speed updates, independent wander targets and follower
distance thresholds. A speed change between cells keeps the current
position and carries the remaining edge forward. If a new schedule cannot
fit, the preview reports the rejection and keeps the previous routes.

This is a bounded read-only rehearsal. Priority order can reject a route
even if a different joint schedule exists. It does not drive live actors,
generate wander targets or simulate input or 3D collision.

### Preview an RPG encounter and progression schedule

Call `api.kingdom.editor_call("preview_rpg_pacing", spec=spec)` for a read-only
timeline from level 1 to the specified cap. Supply an XP multiplier per
previous level, starting and final fight counts, turns per fight, party size,
equipment thresholds and a seed. The result includes rising cycle baselines,
seeded peaks and valleys, exact level XP totals, per-turn reinforcement
budgets and level-up milestones. Changing the seed changes the pacing
without changing the required XP, turn totals or tier milestones.

These are authored targets, not a combat simulator. The preview does not
spawn enemies, change equipment, write assets or predict player enjoyment.

### Preview streamed river patches

Call `api.kingdom.editor_call("preview_streamed_rivers", spec=spec)` with a
seed, coarse world dimensions, river-head count, world-space radius in
thousandths of a coarse cell, and named windows. Windows use inclusive
`[x0, y0, x1, y1]` bounds and 1, 2, 4, or 8 samples per coarse cell.
The preview solves routes on one bounded coarse height field and generates
only the requested fine samples. It returns raw and carved heights, river
masks and route metadata. Shared coordinates match across query order
and supported sampling densities. It does not run live terrain streaming,
render water, or simulate hydraulics.

### Engine asset reimport and Level mesh binding

The editor Python API can keep a source-linked imported mesh and bind it to a
uniquely named Level actor. Reimport preserves the asset ID and advances its
revision; the next cook/package uses the updated source:

```python
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI

editor = TCEditorAPI("C:/project")
mesh = editor.import_asset("C:/source/Character.obj", type_id="tc.static_mesh")
editor.set_level_actor_render_mesh(level_asset_id, "Player", mesh.asset_id)

# After editing C:/source/Character.obj:
editor.reimport_asset(mesh.asset_id)
```

The current native graphical player imports OBJ render meshes. This binding is
not a full skeletal DCC reimport workflow; preserve vertex topology when using
an existing skin binding, and verify the packaged character before release.

### First-class rendering products

`TCEditorAPI` exposes the same rendering-product path used by editor prompts.
All specialized rendering assets can be validated, cooked deterministically,
and executed without starting a play session. Execution covers portable graph
evaluation, texture and LUT sampling, atlas and virtual-texture addressing,
material parameters, light/HDRI profiles, render-pass planning, shader-library
permutations, and bake jobs:

```python
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI

editor = TCEditorAPI("C:/project")
lut = editor.create_rendering_asset(
    "tc.color_lut", "GameplayGrade", properties={"size": 32}
)
issues = editor.validate_rendering_asset(lut.asset_id)
artifact = editor.cook_rendering_asset(lut.asset_id, platform="desktop")
sample = editor.execute_rendering_asset(
    lut.asset_id, context={"color": [0.18, 0.5, 0.9]}
)
```

Use `editor.capability_contract()["rendering_operations"]` to discover this
surface. `native.execute_rendering_asset` is also available to the shared
prompt operation catalog for context-aware editor requests.

Simulation and FX products use the equivalent
`editor.execute_simulation_asset(asset_id, context=...)` operation. It executes
particle systems and modules, caches, rigid/soft/rope/fluid/pyro/ocean solvers,
destruction, crowds, fields, flipbooks, vertex-animation textures, and
procedural simulation graphs. The prompt catalog exposes the same operation as
`native.execute_simulation_asset`.

Reusable physics products execute through
`editor.execute_physics_product(asset_id, context=...)`, including collision
responses and channels, physical-material masks, joint drives, destructibles
and fracture collections, fields, tire/drive behavior, and buoyancy. Prompt
requests use the same `native.execute_physics_product` operation.

Canonical geometry uses
`editor.execute_canonical_geometry(asset_id, context=...)` for editable meshes,
curves and surfaces, morphs and deformers, UV/attribute/LOD products,
instancing, subdivision, point and volume data, heightfields, CAD/scan plans,
sculpt layers, and procedural modeling graphs. Context-aware prompts route to
the same `native.execute_canonical_geometry` operation.

Build and shipping assets use `editor.execute_pipeline_asset(...)` to resolve
platform/device/quality settings, bundles and labels, cook/package/patch plans,
localization targets, automated-test steps, performance budgets, import/export
presets, validation rules, and plugin dependencies. Prompt requests share the
`native.execute_pipeline_asset` operation.

Audio production assets use `editor.execute_audio_production_asset(...)` for
sample-block graph and DSP processing, submix and bus routing, modulation,
parameters, concurrency, dialogue and voice selection, music timing, and
impulse-response convolution. Capture profiles expose deterministic buffer
plans but remain preview-only until a real input device is opened and verified.

Media production assets use `editor.execute_media_production_asset(...)` for
source and playlist timing, proxy selection, subtitle cue lookup, image-sequence
frame resolution, compositing, camera optics, lens distortion, and color
transforms. Capture profiles expose deterministic recording plans but remain
preview-only until a native encoder or capture device is opened and verified.
Imported video remains separately qualified by real decoded-frame evidence.

Cinematic production uses `editor.execute_animation_production_asset(...)` for
camera-channel sampling, shot selection, filmback and focus calculations, lens
calibration interpolation, and render-queue planning. A render plan reports
whether a renderer was actually started; portable execution alone does not
claim native rendered-frame evidence.

UI/2D products use `editor.execute_ui_2d_asset(...)` for deterministic widget,
style, animation, localization, sprite, tile, font-family, and atlas resolution.
Font-family and atlas products are runtime-ready at the data-contract level;
raw imported fonts and UI documents remain separately gated on native glyph
rasterization and rendered-layout evidence.

Legacy World assets also execute through `editor.execute_world_asset(...)`:
terrain sampling, foliage eligibility, biome instances, navigation queries,
lighting resolution, data-layer state, HLOD selection, and partition residency.
Procedural graphs retain their dedicated cook, simulation, and native-adapter
APIs. These products are promoted only by the connected World qualification.

## Connected Services and Smart Functions

`api.integrations` is the official boundary for Slack, Discord, Jira,
Confluence, ClickUp, connected-account state, and chat smart references such as
`@Slack.pipeline-alerts` and `@Maya.scene.select`.

```python
status = api.integrations.status("slack").unwrap()["value"]
applications = api.integrations.applications().unwrap()["value"]

suggestions = api.integrations.suggest("Slack.pipe").unwrap()["value"]
context = api.integrations.resolve(
    "Send the validation report to @Slack.pipeline-alerts"
).unwrap()["value"]
```

Status results never return raw credentials. Secret fields are either empty or
masked by the connected-account service.

Cached channel/user discovery is side-effect free. Set `refresh=True` only when
the caller wants a live provider request:

```python
cached = api.integrations.targets("slack").unwrap()["value"]
live = api.integrations.targets("slack", refresh=True).unwrap()["value"]
setup = api.integrations.oauth_url("slack").unwrap()["value"]
```

Dispatch is fail-closed. Previewing requires no mutation approval; execution
requires `approved=True` and preserves explicit targets rather than silently
falling back to a different Slack or Discord destination:

```python
preview = api.integrations.dispatch(
    "@Slack.pipeline-alerts Build completed successfully",
    dry_run=True,
)

sent = api.integrations.dispatch(
    "@Slack.pipeline-alerts Build completed successfully",
    approved=True,
)
```

The same operations are discoverable as feature
`integrations.connected_services`. Small scripts may import
`integration_status`, `integration_suggestions`, and `dispatch_integration`
directly from `tech_connector.api`.

## Namespace Coverage

The supported high-level namespaces are:

| Namespace | Purpose | Dynamic discovery |
| --- | --- | --- |
| `api.ai` | Model catalog, routing, local recommendations, benchmarks, generation | `api.ai.models()` |
| `api.reasoning` / `api.runtime` | Context preparation, reasoning, chains, tools | `api.reasoning.capabilities()`, `api.reasoning.tools()` |
| `api.features` | Feature search, signatures, manifests, generic invocation | `api.features.manifest()` |
| `api.integrations` | Connected services, smart references, targets, approved dispatch | `api.integrations.applications()` |
| `api.dcc` | Bundled host wrappers, bridge execution, live native Python discovery | `api.dcc.catalog()`, `api.dcc.native_catalog("maya")` |
| `api.kingdom` / `api.game_engine` | Game-engine runtime and project editor | `api.kingdom.editor_capabilities()` |
| `api.garden` / `api.scene_viewer` | Active scene-viewer commands | `api.garden.commands()` |
| `api.ophanim` / `api.image_editor` | Viewport capture and image editing | `api.describe()` |
| `api.ui` | Actions on an explicitly attached desktop window | `api.ui.catalog()` |

Call `api.describe()` for the stable namespace map and `api.surface()` for the
exact operation list used by the installed version.

Kingdom's API namespace also exposes the full project editor contract without
requiring callers to import internal engine modules:

```python
operations = api.kingdom.editor_capabilities().unwrap()
coverage = api.kingdom.capability_report().unwrap()["value"]
readiness = api.kingdom.competitive_readiness_report().unwrap()["value"]
help_payload = api.kingdom.editor_describe("asset_dependency_graph").unwrap()
graph = api.kingdom.editor_call(
    "asset_dependency_graph",
    asset_id="tc.asset.example",
).unwrap()["value"]
```

`capability_report()` lists all registered asset types by family and maturity,
plus the declared editor operation groups and any missing callable handlers.
`competitive_readiness_report()` translates that inventory into complete user
jobs: creating and prototyping, producing DCC content, building gameplay, and
shipping and supporting a game. It explicitly reports external-host
dependencies, missing competitive workflows, evidence counts, and the next
action without treating registration as parity. The same contract drives the
Game Home production-path summary so headless clients and the desktop UI show
the same readiness truth.

Network and fighting qualifications are available through the same public
surface. `api.qualify_networked_runtime()` covers adverse transport,
prediction, reconciliation, and deterministic fighting replay together;
`api.qualify_fighting_rollback_runtime()` runs the two-player late-input gate
independently. `api.qualify_multiplayer_session_continuity()` verifies signed
reconnect tickets, replay rejection, deterministic host migration, seamless
travel, ownership preservation, and restorable migration snapshots.
`api.qualify_combat_replication_runtime()` independently exercises signed,
server-authored damage receipts through loss, delay, duplication, and
reordering. It requires exact health convergence, one-time presentation replay,
tamper rejection, and a bounded delivery queue.
Project-scoped callers can use
`api.kingdom.editor_call("qualify_fighting_rollback_runtime", frames=240)`.

Temporal debugging records bounded events and checkpoints. Graph play, restart,
network and rollback runs have separate timeline IDs. Choose the ID of the run
you want to inspect from the capture. This example works on the module API
and the corresponding editor methods.

```python
from tech_connector import api

def inspect_run(run_id, frame):
    if run_id not in api.temporal_debug_capture()["timeline_ids"]:
        raise ValueError("Choose a recorded timeline")
    rows = api.temporal_debug_query(end_frame=frame, timeline_id=run_id)
    cause = api.temporal_debug_why("actors.PlayerOne.health", frame=frame, timeline_id=run_id)
    replay = api.temporal_debug_rewind(frame, timeline_id=run_id)
    if not replay["restorable"]:
        print(replay["reason"])
    cost = api.temporal_debug_frame(frame, timeline_id=run_id)
    net = api.inspect_network_replication(timeline_id=run_id)
    memory = api.temporal_debug_memory(timeline_id=run_id)
    return rows, cause, replay, cost, net, memory
```

An unscoped query can include multiple runs. Rewind returns `select_timeline`
when the frame is ambiguous. Check `restorable` before using reconstruction
data. Clipped checkpoints, missing records and evicted events can prevent
reconstruction. Apply only events newer than `checkpoint_sequence` to the
checkpoint. The recorder reports the retained data and never edits a running
scene. Use `api.qualify_temporal_debug_runtime(output_dir)` for a local check.

The editor operations `temporal_debug_capture`, `temporal_debug_query`,
`temporal_debug_rewind`, `temporal_debug_why`,
`temporal_debug_frame`, `inspect_network_replication`, `temporal_debug_memory`,
`export_temporal_debug_capture`, and `clear_temporal_debug_capture` are all
read-only with respect to project assets. Rewind returns reconstruction data; it
does not silently mutate a live play session. Natural requests such as “show the
runtime timeline,” “rewind gameplay to frame 180,” and “why did this change?”
route to the same operations. `qualify_temporal_debug_runtime` verifies bounded
history, subsystem correlation, filtering, causality, checkpoint selection,
frame/thread summaries, replication and rollback drill-down, allocation
tracking, export, and record latency, but does not by itself establish the broader
production-profiling parity gate.

The short `api.kingdom` method list is not the entire editor surface. Use
`editor_describe(operation)` and `editor_call(operation, **kwargs)` for every
declared editor operation. Existing runtime instances can be passed to
`audit_runtime`, `qualify_runtime`, `solve_grounded_animation`, and
`step_vehicle`. For Garden, use `api.garden.search(query, department=...)`
and `api.garden.describe(key)` to inspect its scene-command registry before
`route(key, target)` or an active-viewer execution.
`runtime_ready` describes a usable runtime path; only `production_ready` claims
production qualification. Registry entries, editor pages, and API methods alone
do not establish Unreal or Unity parity. See the
[engine parity program](ENGINE_PARITY_PROGRAM.md) for the required workflows and
evidence gates.

Offline DCC qualification is available without launching vendor applications:

```python
receipt = api.dcc.offline_qualification()
unreal = api.dcc.offline_qualification("unreal")
refreshed = api.dcc.offline_qualification(refresh=True)
```

The normal call reuses a process-local, immutable structural receipt so status
panels and repeated API clients do not rescan the 28k-reference catalog. Each
caller receives an isolated copy. Use `refresh=True` after changing bridge,
plugin, or operation-registry source during development. Direct Unreal Python
contracts are verified against both the plugin capability manifest and their
declared and defined C++ implementation, including split `.inl` sources; this
remains offline contract evidence and does not claim a live Unreal execution.

Durable live-host, source-parity, and production-workflow evidence is exposed
separately from offline capability coverage:

```python
readiness = api.dcc.release_readiness()
maya = api.dcc.release_readiness("maya")
active_maya = api.dcc.release_readiness("maya", verify_live_sessions=True)

receipt = api.dcc.qualify_release_host(
    "maya",
    workspace=".tech_connector/qualification/dcc_release/maya",
    session_port=7003,
    confirm_mutating=False,
)
```

The default readiness call validates durable signed and fingerprint-bound
receipts without requiring all vendor applications to remain open. The active
form verifies current session continuity. `qualify_release_host` performs
read-only identity and source checks by default; production workflow mutations
require the explicit `confirm_mutating=True` argument.

Engine, DCC, FX, production, and current performance evidence can be read from
one fail-closed endpoint:

```python
assessment = api.industry_readiness_report()
```

This endpoint is the canonical product-level claim boundary. It reports the
assessment policy scores alongside current asset maturity, DCC qualification,
UI latency, and local-model performance evidence. It always keeps registration,
offline contract proof, live-host execution, production qualification, and
human evaluation as separate evidence classes.

Starter-template runtime contracts can be qualified independently of device
execution:

```python
receipt = api.qualify_template_runtime_contracts(
    ".tech_connector/qualification/template_runtime_contracts"
)
```

The receipt verifies every catalog variant's input actions, required scene
roles, executable graph operations, entity targets, default gameplay state, and
declared features against the native runtime operation surface. Physical VR and
AR execution remains a separate device-matrix gate; passing this contract check
does not substitute desktop fallback evidence for a real headset or phone.

Combat templates have an additional bounded qualification and an intentionally
separate human-evidence gate:

```python
combat = api.qualify_combat_templates(
    ".tech_connector/qualification/combat_templates"
)
campaign = api.create_combat_playtest_campaign(
    ".tech_connector/playtests/combat_templates", sessions_per_template=5
)
human = api.evaluate_combat_playtests(
    ".tech_connector/playtests/combat_templates"
)
```

The automated receipt verifies native operations, entity targets, hit-reaction
coverage, respawn, authoritative-damage declarations, bounded presentation
pools, rollback policy, and inspection latency for Arena Shooter, Third Person
Combat, and Fighting. The human gate remains blocked until distinct real
participants observe each template's required hits, reactions, AI response,
defeat/restart, marks, penetration or melee sweep, and fighting round behavior.
No participant results are synthesized by qualification.

Crash diagnostics and symbol inventory are also available without an implicit
network transfer:

```python
crash = api.capture_local_crash_report(
    ".tech_connector/crashes",
    exception_type="RuntimeError",
    message="Native player stopped unexpectedly",
    traceback_text=traceback_text,
    app_version="1.4.0",
    build_id="windows-1.4.0-1842",
)
symbols = api.create_symbol_manifest(
    "dist/windows/player",
    ".tech_connector/symbols/windows-1.4.0-1842.json",
    product_id="my-game",
    version="1.4.0",
    build_id="windows-1.4.0-1842",
)
receipt = api.qualify_crash_reporting_runtime(
    ".tech_connector/qualification/crash_reporting"
)
```

Crash reports redact common credential fields, bearer values, and Windows user
names, and can include bounded temporal-debug breadcrumbs. Symbol manifests
content-bind local PDB/MAP/SYM/DBG/DWARF files. Both results explicitly report
that no upload was attempted. Sending reports or symbols to an external service
requires a separate, configured, user-authorized destination. The qualification
proves local redaction, capture, breadcrumb, and hashing behavior; production
shipping still requires protected signing, real symbol storage, clean-machine
installer tests, and operational crash ingestion evidence.

Shipping manifests can be assigned to stable, beta, preview, or internal
channels with deterministic percentage rollouts:

```python
channel = api.create_release_channel_manifest(
    "dist/game/shipping-manifest.json",
    ".tech_connector/release_channels/stable.json",
    channel="stable",
    rollout_percent=10.0,
    minimum_supported_version="1.2.0",
    rollout_salt=rollout_salt,
)
decision = api.release_update_decision(
    channel["manifest_path"],
    installation_id=installation_id,
    current_version="1.4.0",
    requested_channel="stable",
)
```

The installation ID produces a stable cohort bucket, so users do not move in
and out of a rollout between checks. A decision never downloads or activates a
package: eligible clients must still verify the content-bound shipping manifest
and signature, stage the update, and use the existing rollback-safe activation
path. Channel manifests deliberately do not claim publisher authenticity; that
remains the signed-package gate. `qualify_release_channel_runtime()` verifies
content binding, deterministic cohorts, channel isolation, and the absence of
implicit activation.

The first UI authoring tranche is available through the same project editor
surface. It creates and validates a widget hierarchy, evaluates anchor-based
layouts at chosen viewport sizes, and stores a layout preview cook artifact:

```python
created = api.kingdom.editor_call("create_ui_document", name="MainMenu").unwrap()["value"]
asset_id = created["asset_id"]
preview = api.kingdom.editor_call(
    "preview_ui_document", asset_id=asset_id, viewport=(390, 844)
).unwrap()["value"]
```

`update_ui_document`, `validate_ui_document`, and `cook_ui_document` are also
declared editor operations. A Level can bind the validated document's properties
as `runtime_world.ui_document`; the Windows/D3D11 package compiler then embeds
panel, text, button, and packaged-texture image records for the native player.
An image widget must reference a registered `tc.texture` asset and the scene's
`runtime_world.assets` must declare that texture's ID, source, and hash. Missing
packaged textures fail compilation. A button with `on_activate: "save_game"`
invokes the packaged save path. The player now reflows authored anchors and
parent layout at window resize; legacy packages retain their scaled layout.
The acceptance project checks real D3D11 captures at two window sizes. A UI
Document may set `canvas.safe_area` to `[left, top, right, bottom]` pixel
insets; preview and packaged runtime root anchors use the inset rectangle,
including mouse hit-testing. Widgets may also set `min_viewport_width` in
pixels; narrower viewports hide that widget and its descendants from drawing,
mouse activation, and keyboard/gamepad focus. The acceptance project checks
inset and narrow D3D11 captures plus Save button activation. This is still a
limited runtime slice:
platform accessibility, localization, DPI and narrow-device layout matrices,
console-safe-area policies, and cross-platform player UI are not yet qualified,
so the asset remains
`authoring_preview`.

### Player target selection

The explicit target API prevents a Windows package from being mistaken for a
console release:

```python
from tech_connector.game_engine.runtime.tc_player_build_service import (
    build_player_for_target, runtime_platform_capabilities,
)

targets = runtime_platform_capabilities()["targets"]
pc_build = build_player_for_target(scene_path, output_dir, target="windows_pc")
```

`windows_pc` builds the current D3D11/XInput player. `xbox_series_xs` and `ps5`
are visible in the capabilities report but deliberately reject package builds
until native platform implementations and device acceptance exist. The shared
gamepad actions use south/east/west face-button positions; Xbox A/B/X and
PlayStation Cross/Circle/Square are mapped to those positions by platform input
adapters. Today, only the Windows XInput adapter is implemented. Xbox requires
a GDKX console project and Xbox renderer/platform services; PS5 requires
PlayStation partner SDK access and a native renderer/platform layer. Neither
console has a shippable binary, certification result, or hardware acceptance
receipt yet.

Gameplay and UI buttons can be configured in a Level's `runtime_world` before
compilation:

```python
runtime_world["gamepad_bindings"] = {
    "jump": "NORTH", "crouch": "LEFT_SHOULDER", "crawl": "RIGHT_SHOULDER",
    "ui_confirm": "WEST", "ui_cancel": "EAST", "ui_menu": "MENU",
}
```

Supported button names are `SOUTH`, `EAST`, `WEST`, `NORTH`, `LEFT_SHOULDER`,
`RIGHT_SHOULDER`, and `MENU`. Defaults are south/east/west for
jump/crouch/crawl, and south/east/menu for UI confirm/cancel/menu. The compiler
rejects unknown names and duplicate bindings within gameplay or UI context.
In the Windows player, UI buttons with `on_activate` values `rebind_jump`,
`rebind_crouch`, and `rebind_crawl` prompt for the next gamepad face or shoulder
button and update the corresponding gameplay action; an
occupied gameplay button or Menu is rejected without changing the mapping.
The Windows player persists successful rebinds to a versioned, checksummed,
atomically replaced per-scene profile under `%LOCALAPPDATA%/TechConnector/TCPlayer/profiles`.
`--input-profile <path>` overrides that location, including for acceptance runs.
Malformed or checksum-invalid profiles are rejected and authored bindings stay
in force. A failed profile write also rejects the proposed rebind, leaving the
current mapping and button label unchanged. The acceptance harness verifies
save/load across two processes for Jump, Crouch, and Crawl, corrupt-load
rejection, and failed-write rollback with simulated input only. The authored
third-person HUD includes Save and Load buttons. A simulated Xbox Menu → D-pad
→ Confirm route checks that Load receives focus, is visibly highlighted, and
restores the saved slot across player processes. Save/Load actions and F5/F6
now show a temporary HUD result (`Saved`, `Loaded`, `Save failed`, or
`Load failed`); the missing-save path is exercised and captured separately.
A complete settings screen and
physical Xbox/PS5 controller qualification remain open.
When Windows gamepad input is lost, controller-owned UI focus and a pending
rebind are cleared so keyboard controls can resume. The packaged simulated
disconnect check opens UI focus, drops input, then records movement from the
keyboard. It also simulates reconnection and verifies the controller can
reopen UI focus. On reconnect, already-held buttons and a deflected stick are
ignored until released/neutral; fresh movement works before a deliberate Menu
press refocuses the HUD. This does not prove physical hot-plug behavior.
A second route starts a Jump rebind before input loss, then verifies that the
pending capture is cancelled, the original Jump label returns, keyboard
movement works, and reconnecting input can navigate the HUD again.
When XInput ownership moves directly from one connected controller slot to
another, the Windows player clears controller-owned focus and pending capture.
It treats buttons already held on the new controller as held, not fresh presses;
the new owner must release and press Menu again to focus the HUD. A packaged
scripted slot-switch check verifies the owner-change signal, keyboard fallback,
and visibly refocused Save button. Gameplay buttons and a deflected movement
stick present at handoff are also ignored until each returns to neutral; a
later deliberate stick input is accepted. This is simulated input, not physical
multi-controller hot-plug qualification.
The soak verifier accepts `--min-draw-calls` and `--require-motion-search`
for an explicitly scoped imported-character package; the default remains the
260-draw synthetic stress check. Timing and memory receipts must be interpreted
within their named scene, hardware, renderer, and scripted route.
`--require-mixed-motion` additionally checks each complete 240-frame route
cycle for strafing, crouch, crawl, jump, and idle, plus bounded character
position. The player provides `--scripted-motion-soak` to generate that route
after the 380-frame traversal.
The acceptance project also captures a 480×270 outer window (464×231 client)
and clicks the lowest Crawl control, proving that the compact two-column
controls remain reachable in this short Windows viewport. This is not a DPI
or device-scale matrix.

Save migration accepts v1 `POS` and v2 `BODY` records (plus `VAR`) only when records are
complete, finite, non-duplicated, and newline-terminated. Malformed legacy
primaries are rejected without changing the world; a valid `.bak` can still
restore the prior state. This does not cover future save-schema versions or a
full platform storage matrix.
New v3 saves include the source scene ID in a checksummed `SCENE` record. A
save bound to another scene is rejected before applying any world state, even
if entity names match. Older v3 files without `SCENE` remain readable for
migration; their scene origin cannot be authenticated retroactively. Backup
rotation also refuses to copy a valid but foreign-scene primary over this
scene's `.bak`, preserving the last compatible recovery point.

Windows audio telemetry now distinguishes a buffer accepted by XAudio2
(`submitted`) from a buffer-end callback (`completed`). Packaged acceptance
requires a matching completion for the authored cue. This does not establish
audible output quality, latency, or behavior across audio devices.
Source-voice volume setup now fails the cue immediately if XAudio2 rejects it,
rather than reporting a successfully submitted cue with an unusable voice.
The exploration HUD has an `Audio: On` / `Audio: Muted` button that adjusts the
Windows mastering voice volume. A short-window packaged test clicks it twice,
checks both states, and still requires the cue buffer completion receipt. The
mute preference is saved per scene under `%LOCALAPPDATA%/TechConnector/TCPlayer/profiles`
as a versioned, checksummed `.tcaudio` file. `--audio-profile <path>` isolates
acceptance runs. Corrupt preferences fall back to Audio On, and a failed write
rolls the live mute state back. The desired mute state is retained if XAudio2
has no output device at launch and applied when a mastering voice can be
created later. The player opens XAudio2 lazily on the first cue, so a transient
startup device outage is not treated as a failed launch; a failed cue is still
reported as a failed `audio_event`. The audio-device matrix remains open.

Windowed PC saves now use `%LOCALAPPDATA%/TechConnector/TCPlayer/saves/<scene-key>`
instead of writing into installed `Content`. F5 saves and F6 loads the active
slot; authored `save_game` and `load_game` UI actions use the same path.
`--save-dir <path>` isolates a run or lets a distributor choose a stable
location. New packages derive the key from the source scene's persistent ID,
so moving an installation does not change it. On F6, a missing new-format save
can be migrated from the previous path-keyed directory or legacy installed
`Content`; existing legacy files are preserved. Older manifests without a
scene ID retain path-keyed behavior. Headless `--verify-save-roundtrip` still
writes its explicit fixture path.
See Microsoft's [GDK/GDKX overview](https://learn.microsoft.com/en-us/gaming/gdk/_content/gc/intro/overviews/introduction)
and Sony's [PlayStation partner onboarding](https://sonyinteractive.com/en/news/blog/showing-your-game-to-playstation/)
for the platform access paths.

## Reasoning Runtime API

API version 2 exposes the same shared reasoning runtime used by Tech Connector's
request engine:

```python
events = []
result = api.reasoning.run(
    "Find the rig export implementation and explain its dependencies",
    context={
        "active_tab": "Editor",
        "current_file_path": "C:/project/tools/exporter.py",
        "open_file_paths": ["C:/project/tools/exporter.py"],
        "selection_text": "def export_fbx(...): ...",
        "thread": [
            {"role": "user", "content": "We are improving the rig exporter."},
            {"role": "assistant", "content": "The Maya export path is the current focus."},
        ],
    },
    progress_callback=events.append,
)

print(result.result["response"]["action"])
print(result.result["runtime"]["model_route"])
```

The `thread` or `messages` collection is canonical request context. It is
independent of any UI render limit and is sanitized before entering the runtime.
Credential-like keys such as API keys, passwords, cookies, and tokens are
removed from context automatically.

Runtime discovery and preparation are available separately:

```python
features = api.reasoning.capabilities()
snapshot = api.reasoning.snapshot("Inspect the current project")
prepared = api.reasoning.prepare(
    "Explain this function",
    context={"current_file_path": "C:/project/tool.py"},
)
tools = api.reasoning.tools()
```

`api.runtime` is an alias for `api.reasoning`. Module-level helpers are also
available:

```python
from tech_connector.api import (
    prepare_reasoning_request,
    reason,
    reasoning_capabilities,
    reasoning_snapshot,
)

result = reason("Find function create_rig_mapping()", settings=settings)
```

Registered runtime tools preserve their mutability and risk contracts. Read-only
tools may execute directly. Mutating tools require explicit approval:

```python
preview = api.reasoning.execute_tool(
    "dcc.execute",
    {"host": "maya", "operation": "create_locator"},
    dry_run=True,
)

executed = api.reasoning.execute_tool(
    "dcc.execute",
    {"host": "maya", "operation": "create_locator"},
    approved=True,
)
```

Every reasoning response is an `APIResult`. Its `result` includes the stable
schema, serialized response, integer progress events, activity events, and the
reasoning-runtime snapshot. No Qt objects or UI modules are required.

### Modular Feature Registry

Capabilities are registered at feature and runtime-adapter granularity rather
than maintained as one hardcoded list:

```python
manifest = api.features.manifest()
context_features = api.features.list(category="runtime.context")
index_features = api.features.list(category="runtime.index")

tech_context = api.features.invoke(
    "runtime.context.tech_connector_context",
    "active_context",
)
```

Each descriptor includes:

- `feature_id`
- `category`
- `version`
- `description`
- `operations`
- `dependencies`
- `permissions`
- `available`
- `source`
- per-operation schemas and metadata

Installed reasoning-runtime adapters are discovered from the actual kernel.
Context, reasoning, capability, validation, code-policy, and rule adapters
register their directly invokable operations. Code-understanding, knowledge,
index, symbol-lookup, and escalation adapters are exposed as independently
discoverable modules and identify the higher-level runtime operation that owns
their typed execution.

External packages can register features without modifying Tech Connector:

```python
from tech_connector.services.api_feature_registry_service import APIFeatureDescriptor

api.features.register(
    APIFeatureDescriptor(
        feature_id="studio.asset_review",
        category="studio",
        version="1.0",
        description="Review an asset against studio rules.",
        operations=("review",),
        source="studio_tools.asset_review",
    ),
    {"review": review_asset},
)
```

Only operations declared by the descriptor can be invoked. Registration rejects
undeclared handlers and duplicate feature IDs unless replacement is explicitly
requested.

## Running Prompt Chains

Prompt chains let callers run an entire multi-step process from natural
language without manually stitching action graphs:

```python
chain = api.execute_prompt_chain(
    [
        "In Maya, select the top two rig roots and export the hierarchy to FBX",
        "In Unreal, import that FBX into /Game/Characters",
        "Find the imported asset and report the package path",
    ],
    approved=True,
)

for step in chain.result["steps"]:
    print(step["understanding"], step["execution"]["status"])
```

For preview/review flows, plan the chain without running it:

```python
planned = api.plan_prompt_chain(
    "Find the rig export function then build the Maya export action graph"
)
```

Each chain step includes the original prompt, what Tech Connector understood,
the generated action graph, execution status, and errors/results. Set
`dry_run=True` to validate the full chain without executing mutating actions.

## Prompt To Action Order

The UI and headless API use the same official sequence. Use these calls when
experimenting outside the desktop app:

```python
# 1. Create/load the same licensed API boundary the UI uses.
api = TechConnectorHeadlessAPI(
    project_root="C:/project",
)

# 2. Preview what the prompt means.
graph = api.plan_prompt(
    "Find function create_rig_mapping()",
    project_roots=["C:/project/maya_tools/Rigging"],
)

# 3. Preflight the graph without mutating files or DCC state.
dry_run = api.execute_action_graph(graph, dry_run=True)

# 4. Execute only after the caller/user approves mutating work.
report = api.execute_action_graph(graph, approved=True)
```

For multi-step processes, the equivalent UI flow is:

```python
# 1. Plan every prompt step and inspect understanding/graphs.
planned = api.plan_prompt_chain(
    [
        "Find function create_rig_mapping()",
        "Find function create_rig_from_mapping()",
    ],
    project_roots=["C:/project/maya_tools/Rigging"],
)
chain_prompts = [step["prompt"] for step in planned["steps"]]

# 2. Preflight the entire chain.
preview = api.execute_prompt_chain(
    chain_prompts,
    dry_run=True,
    project_roots=["C:/project/maya_tools/Rigging"],
)

# 3. Run the same chain after approval.
result = api.execute_prompt_chain(
    chain_prompts,
    approved=True,
    project_roots=["C:/project/maya_tools/Rigging"],
)
```

`project_roots` is optional. By default Tech Connector uses the primary project,
all secondary folders configured with **+ Add Folder**, and the installed tools
root. The tools root is permanent so built-in APIs remain discoverable even when
the user's project lives on another drive. Passing `project_roots` explicitly
narrows one request to the tagged file/package/workspace scope.

## Calling Functions

Plain Python function access should go through this API boundary:

```python
result = api.call_function(
    "my_tools.exporters.export_fbx",
    kwargs={"selection": ["root"], "path": "C:/tmp/out.fbx"},
    extra_roots=["C:/project"],
    stamp_project_provenance=True,
)

if result.ok:
    print(result.result["value"])
else:
    print(result.error)
```

## Calling DCC Functions

DCC-specific functions should be executed inside their host application instead
of imported in normal Python. Use the official host namespaces for common
operations:

```python
result = api.dcc.maya.create_rig_from_mapping(
    body_joint_map=body_joint_map,
    face_joint_map=face_joint_map,
)

print(result.result["output"])
```

Official aliases mean callers do not need to remember package paths for common
operations:

```python
rig = api.dcc.maya.create_rig(body_joint_map=body_map, face_joint_map=face_map)
mapping = api.dcc.maya.create_rig_mapping(root_joint="origin")
asset = api.dcc.unreal.find_assets("BP_Player", expected_class="Blueprint")
```

Every discovered public DCC function is documented in
[API_FUNCTION_CATALOG.md](API_FUNCTION_CATALOG.md) with its friendly call form,
resolved target function, signature, args/defaults, docstring summary, and
source location. Catalog entries also include related functions, known
prerequisites/consumers, and likely same-module helpers when that relationship
can be inferred from source or workflow rules.

The same aliases are also available under the callable `call_dcc_function`
namespace:

```python
asset = api.call_dcc_function.unreal.find_assets(
    "BP_Player",
    expected_class="Blueprint",
)
```

You can inspect the current alias map:

```python
aliases = api.dcc.aliases()
print(aliases["maya"]["create_rig"])
```

You can inspect the generated catalog in code:

```python
catalog = api.dcc.catalog()
maya_functions = catalog["hosts"]["maya"]
```

For custom or newly discovered functions, use the host namespace escape hatch:

```python
result = api.dcc.maya.call(
    "custom_tools.rig.cleanup",
    kwargs={"delete_unused": True},
)
```

The lower-level form is still available when the full package path is known:

```python
result = api.call_dcc_function(
    "unreal_tools.assets.find_asset_path_by_name",
    "BP_Player",
    host="unreal",
    kwargs={"expected_class": "Blueprint"},
)
```

The API verifies the current entitlement before execution. Personal,
commercial, and enterprise license tokens include `official_api_access`.
Offline community/source-view mode does not unlock programmable API access.

## Argument Reference

### `TechConnectorHeadlessAPI(...)`

- `settings`: Optional non-secret settings dictionary. If omitted, Tech
  Connector loads saved settings and the OS-protected entitlement cache.
- `project_root`: Optional project directory used for prompt planning,
  provenance markers, and Python import roots.
- `license_secret` is a compatibility parameter for source tests using legacy
  tokens. Leave it unset for signed production entitlements.
- `licensing_context`: Optional licensing adapter override for embedded hosts and
  tests. Production clients verify cached entitlements using the public keys in
  `config/licensing.json`; no shared verification secret belongs in a client.
- `commercial_use`: Declares whether the current operation is commercial so
  Community project-registration and accepted-terms rules can be evaluated.
- `app_major_version`: Optional host-version override for embedded tests. Normal
  clients use the current Tech Connector major version automatically.
- `require_entitlement`: Retained for source-development compatibility. Official
  execution remains entitled unless an explicit non-frozen contributor bypass
  is enabled; status and diagnostics remain available while locked.
- `command_router`: Optional router override, mainly for tests or embedded
  services. Normal callers can omit it.

### `api.call_function(entry_point, *args, kwargs=None, extra_roots=None, stamp_project_provenance=False)`

- `entry_point`: Full Python callable path, such as
  `"my_tools.exporters.export_fbx"` or `"my_tools.exporters:export_fbx"`.
- `*args`: Positional arguments passed to the callable.
- `kwargs`: Keyword arguments passed to the callable.
- `extra_roots`: Extra directories added to `sys.path` before importing the
  callable.
- `stamp_project_provenance`: When `True`, writes a transparent
  `.tech_connector/provenance.json` record in `project_root`.

Use this for normal Python functions that can import and run in the current
Python process.

### `api.dcc.<host>.<alias>(*args, **kwargs)`

- `host`: One of the official host namespaces, such as `maya`, `unreal`,
  `blender`, `motionbuilder`, `substance_painter`, `houdini`, or `unity`.
- `alias`: Friendly official API name, such as `create_rig`, `create_rig_mapping`,
  or `find_assets`.
- `*args`: Positional arguments passed through the host bridge to the resolved
  DCC function.
- `**kwargs`: Keyword arguments passed through the host bridge to the resolved
  DCC function.

Use this for the cleanest official API calls. The alias resolves to a canonical
package function and still executes through the same DCC bridge stack.

### `api.dcc.<host>.call(name, *args, kwargs=None, stamp_project_provenance=True)`

- `name`: Either an official alias or a full function path. Full paths are used
  directly, for example `"custom_tools.rig.cleanup"`.
- `*args`: Positional arguments for the DCC function.
- `kwargs`: Keyword arguments for the DCC function.
- `stamp_project_provenance`: Writes a provenance marker by default.

Use this when a function has no friendly alias yet.

### `api.call_dcc_function(entry_point, *args, host="", kwargs=None, stamp_project_provenance=True)`

- `entry_point`: Full DCC function path, such as
  `"maya_tools.Rigging.create_rig.create_rig_from_mapping"`.
- `*args`: Positional arguments passed through the DCC bridge.
- `host`: Optional explicit host. If omitted, Tech Connector tries to infer the
  host from known package domains.
- `kwargs`: Keyword arguments passed through the DCC bridge.
- `stamp_project_provenance`: Writes a provenance marker by default.

Use this lower-level form when you already know the package path.

### `api.plan_prompt(prompt, project_roots=None)`

- `prompt`: Natural-language request to turn into a deterministic action graph.
- `project_roots`: Optional list of directories to search for functions,
  workflows, and dependencies. Defaults to the API project root and Tech
  Connector tools root.

Returns an action graph dictionary.

### `api.plan_prompt_chain(prompts, project_roots=None)`

- `prompts`: Either a list/tuple of prompt steps or a simple text chain split by
  lines, arrows, or the word `then`.
- `project_roots`: Optional list of directories to search for functions,
  workflows, and dependencies.

Returns a prompt-chain dictionary where each step includes the prompt,
understanding, intent, confidence, and generated action graph.

### `api.execute_prompt_chain(prompts, approved=False, dry_run=False, stop_on_error=True, policy=None, project_roots=None)`

- `prompts`: Prompt steps to plan and execute in order.
- `approved`: Set `True` only when the caller has approval to run mutating
  actions.
- `dry_run`: Set `True` to preflight every planned step without executing.
- `stop_on_error`: When `True`, later steps are skipped after the first failed
  execution report.
- `policy`: Optional execution policy overrides applied to each step.
- `project_roots`: Optional planning/search roots.

Returns `APIResult` with per-step prompt understanding, action graph, execution
report, and stop reason when the chain fails.

### `api.execute_action_graph(graph, approved=False, dry_run=False, policy=None)`

- `graph`: Action graph returned by `plan_prompt` or created by another
  official planner.
- `approved`: Set `True` only when the caller has approval to run mutating
  actions.
- `dry_run`: Set `True` to validate/preflight without executing actions.
- `policy`: Optional execution policy overrides. Tech Connector automatically
  adds `official_api`, `license_tier`, and prompt/project metadata.

Returns an execution report dictionary.

### `api.generate_pipeline_from_prompt(prompt, name="headless_pipeline", stamp_provenance=True)`

- `prompt`: Request to resolve into a pipeline graph and generated Python.
- `name`: Function name base for generated pipeline code.
- `stamp_provenance`: When `True`, inserts a Tech Connector provenance header in
  generated code.

Returns `APIResult` with `result["code"]`, `result["graph"]`, and
`result["workflow_plan"]` when successful.

### `api.integrations.status(account_id="")`

- `account_id`: Optional connected-account ID such as `slack`, `discord`,
  `atlassian`, `github`, or `perforce`. Empty returns every account.

Returns a sanitized `APIResult`; configured secrets are masked.

### `api.integrations.suggest(query="", active_hosts=(), limit=20)`

- `query`: Text after the chat `@`, for example `Slack.pipe`, `Maya.scene`, or
  `Jira.ART.b`.
- `active_hosts`: Optional live DCC host identifiers used to prioritize roots.
- `limit`: Maximum suggestions, clamped to 1–100.

### `api.integrations.resolve(text)`

Returns deterministic context for smart references, including connection
readiness and unresolved-target warnings.

### `api.integrations.targets(provider, refresh=False)`

- `provider`: `slack` or `discord`.
- `refresh`: When `False`, returns cached channels/users. When `True`, performs
  live provider discovery and updates only this API instance's in-memory cache.

### `api.integrations.oauth_url(provider, client_id="", redirect_uri="")`

Returns the provider's official setup or OAuth authorization URL. Supported
providers are Slack, Discord, Atlassian/Jira/Confluence, and ClickUp.

### `api.integrations.dispatch(text, default_title="Tech Connector Output", approved=False, dry_run=False)`

- `text`: Inline integration command containing one or more supported `@`
  references.
- `default_title`: Title applied to generated messages, issues, or pages.
- `approved`: Required for external writes.
- `dry_run`: Parses and returns references without contacting an external
  service.

Explicit Slack and Discord targets fail rather than using an unrelated default
webhook.

### `api.surface()`

Returns the complete supported operation inventory, per-namespace counts,
signatures, documentation, and links to dynamic discovery surfaces.

## AI-assisted temporal animation (`TCEditorAPI`)

The temporal assistant extends the deterministic pose preview/apply/undo path
with portable local learning. Approved examples can contain control positions,
xyzw quaternion rotations, named style weights, future root trajectories, and
contact labels.

- `train_temporal_animation_assistant(examples, ...)` creates a deterministic,
  inspectable transform/style/trajectory model.
- `predict_temporal_animation_pose(model, base_pose, targets, ...)` supports
  sparse translation and rotation targets, style and trajectory conditioning,
  environment collision shapes, control locks, and optional ONNX inference.
- `generate_temporal_animation_frames(...)` generates style-timed translation,
  quaternion, root-trajectory, and planted-contact channels.
- `apply_temporal_animation_frames(...)` writes reviewed frames to a separate
  override layer with stale-endpoint checks, atomic rollback, and an exact undo
  snapshot.
- `solve_animation_environment_collisions(...)` projects controls out of
  planes, spheres, and axis-aligned boxes.
- `solve_animation_interactions(...)` resolves shared character, hand, and prop
  contacts without moving explicitly locked endpoints.

ONNX models use an explicit ordered feature manifest. Missing packages, model
files, invalid outputs, and incompatible manifests produce a recorded fallback
diagnostic and retain the local temporal result.

The packaged runtime now includes ONNX and ONNX Runtime plus a content-hashed
`john_temporal_rotation.onnx` model. `bundled_temporal_animation_model()` verifies
its file hash and held-out qualification receipt before use; pass
`neural_model_path="bundled"` to `predict_temporal_animation_pose(...)` to select
it. The model was trained deterministically from 167 attributed John motion clips
across Quaternius, 100STYLE, ACCAD, and KayKit. Thirty-five whole clips are
excluded from training with the split stratified by source. Its normalized
eight-frame translation/quaternion RMSE is 0.460 versus a 0.494 persistence
baseline. Its reviewed scope is deliberately bounded: John-compatible
eight-control temporal prediction with quaternion rotations and a root-trajectory
input. It is not described as general motion synthesis or a
Cascadeur-equivalent system. The earlier pose-completion model remains packaged
as a diagnostic comparison artifact.

Production qualification adds mesh-BVH and SDF collision contacts, one- and
two-hand prop sockets, look-at constraints, multi-actor synthesis, and measured
quality gates for foot sliding, ground penetration, jerk, quaternion continuity,
and trajectory error. `audit_animation_training_library(...)` rejects training
clips without a declared license, required attribution, source file, and matching
content hash. The 167 source caches are stored in the versioned
`tech_connector.pose_cache.v1` format: independently compressed 32-frame chunks
permit partial reads, every decoded chunk is hashed, and hot chunks are cached.
The migration reduced 104,250,816 raw bytes to 46,534,662 packaged bytes while
preserving the source bytes exactly. Native game builds materialize only the
selected runtime clips. Broader quality claims still require recorded human
quality sessions; the deterministic fallback is never relabeled as neural.

Human qualification is collected separately through
`create_animation_fx_human_review(...)`,
`complete_animation_fx_human_review(...)`, and
`evaluate_animation_fx_human_reviews(...)`. The evaluator accepts only unique,
attested sessions lasting at least three minutes, requires 25 by default, and
fails closed for low ratings or any recorded critical issue. It creates no
synthetic sessions and reports **no human quality parity claim** until the real
threshold is met.

## Character facial authoring (`TCEditorAPI`)

- `facs_control_catalog()` returns the editable bilateral FACS Action Unit catalog and ARKit-compatible outputs.
- `create_facs_facial_rig(name, ..., controls=None, correctives=())` creates a first-class `tc.facial_rig` asset.
- `evaluate_facs_facial_rig(rig, values)` resolves animator controls into morph weights and compound correctives.
- `facs_transfer_contract(rig, destination)` describes native Maya, Blender, Houdini, Unreal, or Unity mapping and bake fallback.
- `build_facial_dcc_transfer_package(rig, destination)` packages controls, expressions, RBF correctives, calibrated corrective joints, wrinkle drivers, and the complete skin/eye/mouth/hair profile for Maya, Blender, Houdini, Unreal, Unity, USD, FBX, or glTF. Every layer is marked `native`, `adapter_required`, or `bake_required`; a successful container export is never treated as proof that the face survived.
- `validate_facial_dcc_transfer_package(package)` verifies required layers, transfer routes, and the deterministic content hash before a DCC adapter may apply the package.
- `build_facial_asset_transfer_package(facial_rig_asset_id, destination)` performs the same transfer from a saved `tc.facial_rig` asset and refuses to package it when cross-layer validation has errors.
- `build_facial_dcc_application_plan(package)` converts the package into ordered, transactional host/export operations with a checkpoint, stale-context guard, rollback policy, expected counts, and per-layer readback requirements.
- `verify_facial_dcc_readback(package, readback)` fails closed if any control, expression, corrective, joint, wrinkle region, or surface profile was skipped or changed. A receipt is marked `live_host` only when the adapter supplies an explicit live session identifier; offline contract checks never masquerade as live DCC proof.
- `calibrate_facial_corrective_joint_rig(rig, landmarks, head_origin=..., uniform_scale=...)` fits the corrective skeleton and its motion scale to an individual character without replacing the shared FACS contract.
- `create_pose_space_deformer(name, correctives, ...)` creates multi-driver RBF pose correctives linked to the rig and base mesh.
- `evaluate_pose_space_deformer(correctives, pose_values)` evaluates corrective target weights deterministically for preview, tests, and tools.
- `create_viseme_curves(phonemes, anticipation=..., release=...)` creates normalized, coarticulated speech-shape curves from timed phonemes.
- `evaluate_viseme_curves(curves, time_seconds)` resolves speech shapes and jaw opening for the requested time.
- `evaluate_facial_wrinkles(controls)` drives wrinkle normal, roughness, and micro-displacement regions from FACS values.
- `facial_expression_controls(rig, expression, weight=...)` resolves a named or inline expression/viseme into bounded semantic controls.
- `evaluate_facial_performance(rig, controls=None, expression=..., lod_level=..., surface_material_profile=..., tongue_joint_count=..., oral_cavity_profile=...)` evaluates shapes, corrective joints, wrinkle regions, skin, eye optics, mouth materials, and optional collision-safe tongue/oral contact in one canonical call.
- `compile_facial_evaluation_plan(rig)` validates static FACS controls, pose-space correctives, corrective joints, LOD tiers, and anatomical limits once. Pass the returned process-local plan as `evaluation_plan=` to repeated `evaluate_facial_performance(...)` calls to avoid reparsing the rig on every preview frame.
- `solve_tongue_oral_contact(tongue_solution, jaw_open=..., cavity_width_m=..., cavity_height_m=..., cavity_depth_m=...)` clamps a volume-preserving tongue solve against the teeth, palate, mouth floor, and corners and returns every correction for review.
- `resolve_facial_control_interactions(controls)` exposes the same deterministic conflict policy used by editor and native playback for opposing gaze/jaw directions, blink versus wide-eye, and lip contact versus an opening jaw.
- `solve_eye_gaze(left_eye, right_eye, target, ...)` and `evaluate_eye_gaze_controls(solution, ...)` provide bounded binocular aim, vergence, lid follow, semantic FACS controls, and collision-safe lid aperture diagnostics.
- `evaluate_eye_pupil_adaptation(iris_profile, scene_luminance_lux=..., focus_distance_m=..., previous_pupil_radius=..., delta_seconds=...)` evaluates asymmetric temporal light adaptation and near-focus constriction without mutating the authored iris profile.
- `character_surface_material_profile(quality=...)` returns the unified editable skin, sclera, iris, cornea, tearline, teeth, tongue, hair, and platform-fallback profile.
- `resolve_character_surface_material_lod(profile, distance_m=..., requested_quality=..., platform=...)` resolves the effective texture budget, skin scattering, eye refraction, wet-surface, wrinkle, and hair fallback tier without mutating the authored profile.
- `create_character_surface_materials(name, quality=...)` creates the separate editable material assets while preserving their shared physical profile.
- `plan_character_surface_bindings(mesh_slots, material_set=..., overrides=...)` maps imported mesh/material names onto skin, sclera, iris, cornea, tearline, mouth, hair, lash, and brow roles. Specific semantic names are inferred deterministically; generic names such as `Eye` remain blocked for review rather than being assigned to the wrong shader.
- `validate_character_surface_bindings(plan)` reports ambiguous, unknown, duplicate, unmapped, and missing recommended surfaces. `TCEditorAPI.compile_character_surface_bindings(plan)` emits an apply-ready payload only after all blocking ambiguity is resolved.
- `solve_eye_gaze(left_eye, right_eye, target)` returns bounded binocular gaze and vergence.
- `solve_tongue(joint_count, curl=..., side=..., extension=...)` evaluates a portable procedural tongue-chain pose.

Facial controls and correctives use the same blend-shape deformation stack as
Garden and DCC interchange; they are not stored in a separate character-only
format.

First-class facial assets are validated as one dependency graph. Expressions
and pose-space correctives must reference real controls; corrective-joint
drivers must reference controls or corrective outputs; calibration values must
be finite; wrinkle gains must be valid; and the complete character surface
profile must pass skin, iris, cornea, tearline, mouth, and hair checks. Legacy
minimal rigs remain loadable with explicit upgrade warnings, while malformed
authored layers fail before cook or transfer.

Packaged-player builds preserve sparse blend-shape targets and authored
in-betweens. Morph offsets are evaluated before skeletal skinning in both the
native GPU path and its CPU fallback. Runtime graphs can drive the same
semantic controls with `facial.set_control(rig, control, value)`; the native
runtime resolves FACS outputs into their associated morph targets instead of
requiring baked facial poses.

On the native GPU path, sparse morph deltas are uploaded once as immutable
`MorphInfluence` records. Each frame updates only one compact float per
authored target frame, then the vertex shader accumulates those deltas before
joint skinning. It does not allocate or rewrite the complete skinned vertex
stream when a facial control changes. The guarded limits are 4,096 target
frames, 256 sparse entries per source vertex, and 10 million total entries;
content beyond those limits keeps the quality-preserving CPU deformation
fallback instead of truncating shapes. Frame profiles expose
`gpu_morphed_draws`, `gpu_morph_channels`, `gpu_morph_influences`, and
`gpu_morph_weight_updates`, plus the persistent sparse allocation size in
`gpu_morph_buffer_bytes`. `summarize_gpu_morph_profile(...)` qualifies a
recorded run by requiring GPU-only skinning, exercised morph animation, stable
stream/palette/history allocation counts, bounded p95 and peak render time,
and bounded end-to-end and peak private-memory growth. Stability is measured
as a bounded, constant resource
set rather than an artificial one-surface limit: production characters may
legitimately keep separate GPU skin streams and palettes for body, eyes, mouth,
hair, and clothing.

Runtime graphs can also use
`facial.look_at(rig, left_x, left_y, left_z, right_x, right_y, right_z,
target_x, target_y, target_z, maximum_yaw, maximum_pitch)`. It uses the same
binocular yaw/pitch conventions as `solve_eye_gaze`, clears opposing gaze
directions, and updates both eyes plus collision-safe lid-follow controls in a
single morph/material evaluation. The native API exposes the identical path as
`Runtime::look_at_facial_target(...)`. Continuous targets replace fixed-size
per-rig state rather than appending frame history. Packaged frame diagnostics
expose `facial_gaze_ms` and `facial_gaze_solves` alongside the existing facial
joint, oral-contact, and LOD counters.

The bundled production character assembles skin, sclera, iris, cornea,
tearline, teeth, gums, tongue, hair, eyelashes, and eyebrows as distinct
runtime surface components. Sclera and iris use separate skinned geometry and
textures; eyelashes and eyebrows no longer inherit the scalp-hair slot, and
gums no longer inherit the tongue slot. Character qualification executes this
assembly and verifies every required texture file and surface assignment.
John's facial shape deformer is generated against the actual assembled
`john::combined` vertex topology from sparse facial skin weights. It replaces
the portable starter mannequin deformer when John is attached, retains at
least 40 unique surface-detail shapes, and shares the same `face_facs` control
rig as the corrective-joint skeleton. The production gate rejects stale
starter shapes, mismatched vertex counts, invalid sparse indices, or a FACS rig
that points at another deformer. Macro motion remains joint-driven while the
topology-matched shapes provide eyelid, lip, cheek, nose, and brow surface
detail, avoiding duplicate large deformations. Qualification resolves every
loaded FACS output in the native manifest: all 56 controls must reach a real
shape or mapped corrective joint. The nine intentionally joint-only controls
are the eight binocular eye-look directions and tongue extension; an extra or
unresolved joint-only control fails the production and native-runtime gates.
The bundled John character also ships with a deterministic, source-hash-bound
native extraction cache. Editor and headless startup read the verified 5.30 MB
compressed cache directly instead of launching Blender to extract the immutable
FBX in every fresh process. `qualify_default_character()` and the production
character gate fail closed when the cache is missing, corrupted, or belongs to
another source FBX. Release tooling can reproduce it with
`build_default_character_native_cache()`; this preserves the normal importer's
geometry, skinning, facial targets, and material quality rather than substituting
a reduced preview asset.
Qualification reports both compressed and resident native-buffer bytes. The
resident payload is shared through a one-entry process cache (rather than one
copy per document), is currently below 20 MB, and repeated verification must
hit that same entry. Large-file hashes are streamed, avoiding another complete
FBX or cache-sized allocation during startup integrity checks.
The production-character gate also measures complete John assembly and fails at
eight seconds, preventing a future change from quietly restoring the old
per-launch DCC extraction path or otherwise making character creation
non-interactive.
The Skin, Eyes & Hair editor also accepts imported rows in
`mesh | material slot | current material` form, shows its proposed role per
row, and lets the artist resolve uncertain assignments before Save Asset.

Corrective-joint evaluation applies additive transforms from bind pose, then
normalizes compound scale to a unit determinant so simultaneous smile, cheek,
lip, and jaw drivers do not collapse facial tissue volume. Authoring evaluation
accepts `lod_level=0..3`: LOD0 keeps fine correctives, LOD1 drops tertiary
detail, LOD2 retains primary articulation, and LOD3 uses baked shapes only.
The packaged runtime indexes facial controls once per evaluation, skips the
skeleton traversal when no driver is active, and exposes
`facial_joint_ms`, `facial_driver_candidates`, and `facial_active_drivers` in
the frame profile.

The packaged runtime also exposes `Runtime::set_facial_control(...)` for native
tools and tests. It deliberately executes the same `facial.set_control` graph
operation, so direct calls cannot bypass morph targets, mapped corrective
joints, or material response. Skin materials may bind
`wrinkle_forehead_texture`, `wrinkle_eye_texture`, and
`wrinkle_mouth_texture`; brow, blink/squint/cheek, and smile/frown/lip/jaw
controls respectively drive those normal channels at runtime. The default John
character ships deterministic maps for all three regions. His body, cloth,
shoes, watch, nails, hair, iris/sclera, cornea, tearline, teeth, and tongue are
distinct skinned surface groups with their own material contracts. Small
intra-oral and transmissive surfaces do not submit redundant shadow draws, and
each surface has an authored distance budget.

Eye materials additionally serialize `pupil_min_radius`,
`pupil_max_radius`, and `pupil_adaptation_speed`. The packaged runtime derives
scene luminance from enabled lights and smoothly constricts or dilates every
`eye_iris` surface within those authored limits; this is evaluated in native
play rather than being a preview-only material parameter. Iris depth offsets
the authored radial texture from the tangent-space view direction, and limbus,
caustic, and pupil response are evaluated after that parallax lookup. Cornea
and tearline surfaces render in a late alpha-blended, depth-tested/no-depth-
write pass with Fresnel reflection and IOR-based environment refraction. The
renderer reports `transparent_draws` independently; these surfaces are also
excluded from redundant character shadow submissions.

Skin materials serialize `skin_primary_specular`,
`skin_secondary_specular`, and `skin_secondary_roughness`. The native skin
shader evaluates both microfacet lobes after subsurface/backscatter response,
allowing a broad skin highlight and a tighter oil layer to remain independently
art-directable in Garden, APIs, and packaged play.

### Groom runtime geometry

`TCEditorAPI.qualify_groom_runtime_geometry(asset_id)` distinguishes authored
curve counts from actual playable data. A runtime-qualified Groom must contain
finite point arrays for every strand group plus triangle geometry for each
configured card and mesh fallback. `cook_groom(...)` stores those arrays in the
`tech_connector.groom_runtime.v2` payload and records measured curve, point,
card-index, and mesh-index counts. Older counts-only assets remain editable and
cook with migration warnings, but return `geometry_complete: false` and cannot
serve as evidence of runtime hair playback. Dense geometry is stored once in
integrity-hashed little-endian binary streams (double-precision positions and
UVs, 32-bit indices) rather than duplicated as verbose JSON arrays;
`decode_groom_runtime_payload(...)` verifies and reconstructs those streams for
runtime loaders and tests.

`TCEditorAPI.create_runtime_groom_descriptor(asset_id, representation="auto")`
cooks a qualified asset and returns a row ready for `runtime_world.grooms`.
The scene compiler integrity-checks the cook and selects representations from
the cooked platform and quality: desktop High/Hero/Cinematic retains strands,
then switches to cards at 6 m and mesh at 20 m; medium or constrained
platforms start with cards and switch to mesh at 18 m; low tiers prefer mesh.
The native renderer applies both minimum and maximum draw distances to the
camera and shadow passes, preventing overlapping LOD draws. The compiler
materializes content-addressed OBJ geometry for
the hardened native mesh loader. Explicit strand mode converts each curve to a
width-preserving ribbon; card and mesh modes preserve authored triangles and
UVs. Generated geometry is reused across unchanged PIE launches, and incomplete
counts-only assets fail before packaging rather than silently rendering a cube.

Every simulated strand group emits its own native `GROOMSIM` contract and
strand mesh for the near LOD, preserving its solver, stiffness, damping,
gravity, displacement limit, representative guide tip, and collision state.
An authored `simulation.cluster_count` from 1 through 8 spatially partitions
the group's curve roots at cook time, giving bangs, long hair, tails, and fur
regions independent guide-proxy motion without allocating curve state during
play. Clusters are balanced and deterministic; they inherit the group's solver
settings and receive their own animated root-skin subset.
`TCEditorAPI.configure_groom_simulation(asset_id, group_name, ...)` updates the
group transactionally, validates solver limits and cluster count before saving,
and returns the measured runtime batch summary for prompt and editor feedback.
Non-simulated strand groups remain combined, while card and mesh LODs remain
shared to avoid multiplying distant draw calls. Packaging caps the result at
16 bounded strand batches. `create_runtime_groom_descriptor(...)` exposes bounded
`gravity_scale`, `maximum_displacement`, and `collision_radius` overrides.
Packaged play evaluates a fixed-size spring state from attachment acceleration;
the vertex shader applies the result with squared root-to-tip weighting, so
roots remain pinned and no strand vertex buffer is rebuilt or uploaded each
frame. Current and previous displacements feed motion vectors and every shadow
path. Cards and mesh LODs remain static. Runtime profiles report
`groom_simulation_ms`, `groom_simulated_entities`, and
`groom_collision_corrections`. Profiles also expose the load-stable
`groom_collision_sdf_fields` and `groom_collision_sdf_bytes`, making accidental
per-cluster field duplication visible in automated soaks. The collision radius is an inexpensive bounded
root-shell guard.

`project_groom_binding(..., root_joint_weights=[...])` can additionally store
one normalized animated-joint map per projected root. During packaging, strand
ribbon vertices inherit their curve root's weights and are emitted as ordinary
native skin sidecars. The generated Groom uses the character skeleton's
inverse-bind palette and the existing GPU skinning path before root-to-tip
secondary motion is applied. Invalid, missing, non-normalized, or unknown-joint
maps fail packaging; they never silently fall back to a rigid scalp. Cards and
mesh LODs retain rigid attachment unless they have their own authored skinning.

The descriptor also accepts up to 16 bounded `collision_spheres`. Each sphere
may name a skeleton joint and provide a joint-local center and radius. Native
play transforms those proxies from the current animated joint pose and projects
each simulated group's representative guide tip outside them while removing inward
velocity. This is deterministic, allocation-free guide-proxy collision suited
to head, neck, shoulders, and simple accessories.

The descriptor can also carry up to four sampled `collision_sdfs`. Each field
defines a joint-local center, positive half extents, 2–32 samples per axis, and
at most 32,768 finite signed-distance samples. Packaging writes a
content-addressed float32 sidecar; spatial Groom clusters that use the same
field share one immutable native sample array instead of duplicating it. Native
play performs bounded trilinear sampling and finite-difference gradient
projection at each cluster's representative guide tip. Sampling creates no
per-frame containers and follows the current joint transform. This adds
arbitrary sampled collision volumes for head, shoulders, clothing, and props,
but remains cluster-guide collision—not a claim that every strand vertex is a
separate SDF particle.

Default-character assembly preserves the FBX's authored per-corner UV seams and
tiled coordinates. When a seam requires multiple render vertices, the cooker
remaps the original sparse skin influences to every expanded vertex before
writing the runtime binding. Procedural eye/cornea projection and generated
tearline UVs remain intentionally separate. Qualification metadata reports the
number of source meshes and runtime vertices using authored UVs.

## Garden simulation and staged game checks

The same saved effect can use different solvers on different machines. To inspect the intended solver without advancing time, call the editor API on an existing effect asset.

```python
order = ("gpu_compute", "native_cpu", "reference_cpu")
preview = editor.inspect_effect_execution(asset_id, backend_order=order)
print(preview["metrics"]["effective_preview_backend"], preview["diagnostics"])

trace = editor.debug_effect_system(asset_id, frame_count=3, backend_order=order)
for frame in trace["frames"]:
    print(frame["execution"])
```

`native.inspect_effect_execution` and `native.preflight_game_distribution` are read-only editor operations. The debugger works on a separate world. `tech_connector.api.debug_effect_properties` accepts the same optional order. Pass an ordered list in JSON. Omit the order to use the effect preference. Automatic preview tries native CPU first. Target-specific setup can recommend its own default. An explicit runtime provider takes precedence over the effect. Combine an order only with Auto. Unknown or repeated IDs in an explicit order are errors. The reference solver is always last.

In `simulation_ir.v1` metadata, `planned_backend` is a prediction. `actual_backend` is empty until a tick completes. The legacy `execution_backend` field retains its pre-tick projection. Prefer `execution_state` and `actual_backend`. A GPU allocation can coexist with CPU readback. Check the per-frame `resident_output` and `readback_free` flags separately. The native D3D11 provider reports tick dispatches and workgroups separately. No simulation receipt establishes pixels on a display.

The viewport commands `simulation.start_cache_capture` and `simulation.stop_cache_capture` bracket `simulation.step`. Start includes the current frame. Stop retains the frames in this session. Then use `simulation.build_transfer_manifest` to inspect the proposed handoff.

For a staged game inside the project, run `editor.preflight_game_distribution("Builds/Windows", target="windows")`. Review `artifacts`, `findings` and `suggested_notices`. Supply a reviewed `policy` on the second call. Keep the policy outside the staged payload so it does not change its own digest. A clean inventory always leaves `release_authorized` false. See the [review fields and release boundaries](../game_engine/audit/foundation.md).

## Physics and Simulation

Choose **Tools → Physics and Simulation** in Garden or open it from the Physics menu. Pick a template,
edit the inputs in Setup or Advanced and select Run. The graph saves **initial conditions**. Use
Export data to keep the trajectory, checkpoints and measurements. The history of marked points and
the XY view are analytical graphics. Marker diameter and false color have no physical effect.

The shared editor registry exposes these methods as `editor.<method>` and native editor operations
as `native.<method>`. They take the same inputs for local and cloud providers. Launching a solver
does not require a model, DCC session or plugin. The physics run executes inside Tech Connector.

```python
from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.game_engine.runtime.scientific_simulation import export_data

api = open_editor_api(project_root)
spec = api.available_scientific_simulations("heat_exchange")["spec"]
spec["bodies"][0]["temperature"] = "410 K"
spec["thermal_links"][0]["conductance"] = "8 W/K"
saved = api.create_scientific_simulation("ThermalPair", spec)
asset_id = saved["asset_id"]
start = api.evaluate_scientific_simulation(asset_id=asset_id, until_step=40)["experiment"]
assert start["status"] == "paused" and not start["verified"]
end = api.evaluate_scientific_simulation(
    asset_id=asset_id, checkpoint=start["checkpoint"], include_frames=True,
)["experiment"]
assert end["complete"] and end["verified"]
whole = api.execute_simulation_asset(asset_id)["experiment"]
assert whole["checkpoint"] == end["checkpoint"]
export_data(whole, project_root / "ThermalPair.json")
```

- Call `available_scientific_simulations()` for template IDs, material presets and modes.
  Supply a preset ID for a complete editable definition. With `inspect_scientific_simulation(asset_id)`
  read the stored definition, solver revision, memory estimate and experiment identity. Pass the identity
  in `update_scientific_simulation(asset_id, spec, expected_experiment=identity)` to catch a changed source.
  Native editor writes use the existing approval and undo path. Preserve existing revision checks when
  integrating from a script. The editor check is not an exclusive write lock.
- A saved experiment is a `tc.procedural_simulation_graph` using `tc.science.v1` with one physical domain,
  physical body nodes and thermal contacts, a gas column or a 3D volume grid. Contacts identify bodies by unique name.
  Keep units compatible. Numerical scalars are SI. For example, use `"1 AU"`, `"0.5 kg"`, `"1e3 m/s"`
  or `"20 degC"`. Origin and body positions are separate. Supply offsets relative to the origin so
  resolving a tiny separation never depends on subtracting two rounded astronomical coordinates.
- The read-only `evaluate_scientific_simulation` accepts exactly one asset ID or definition. By default
  the response includes the current checkpoint, definition, diagnostics and sample count. Request
  `include_frames=True` only for analysis that needs the full series. Check the inner experiment's
  status, verification scope, limitations and diagnostics. The editor receipt describes command delivery.
  `tolerance_exceeded` means inspect the errors and revise the physical or numerical inputs.
  A checkpoint can only resume its original definition and solver revision.
- Import `simulate`, `checkpoint_at`, `initial_frame` or `inspect_spec` from
  `tech_connector.game_engine.runtime.scientific_simulation` for scripting. The solver accepts
  `progress(step, total)`, `on_sample(frame)` and a callable `cancelled()`. Use the
  `PhysicalSolver` protocol and `run_experiment` in `runtime.experiment_runner` for trusted
  Python extensions. Keep executable objects out of saved scene data.
- JSON is the lossless experiment exchange format. CSV records sampled motion and scalar channels.
  VTK writes the final sample as a point set or cell-centered structured grid. The two latter formats do not preserve a resumable solver.
  See the [solver audit and evidence](../game_engine/audit/scientific-simulation.md) for limits.

### Link an editable material to the Garden viewport and player

In the material or instance editor, choose **Apply to level…** and select unlocked actors. The operation saves the level. In **Lit view**, enable **View → Viewport Shading → Use Play Renderer in Lit View** on Windows. Saving that material or its parent refreshes the linked surface. The next **Play in Editor** session uses the saved edit. A running game retains its initial snapshot. Use **More → Compare samples…** for optional lighting comparisons and **More → Bake maps…** for texture export. Neither step is required for gameplay.

```python
# api is TCEditorAPI for the open project. Pass an existing saved level and selection.
catalog = api.describe_material_surfaces()
cloth = api.create_material("Coat", preset="denim")
variant = api.create_material_instance(
    "PrintedCoat", cloth.asset_id,
    overrides={"surface_detail.toon": 0.65, "surface_detail.bands": 3},
)
receipt = api.apply_material_to_level_actors(
    level_asset_id, actor_ids, variant.asset_id,
    preserve_maps=True, tint_existing_color=False,
)
bundle = api.bake_material_textures(variant.asset_id, width=512, height=512)
restored = api.import_material_bundle(bundle["source"], "PrintedCoatCopy")
```

The same methods are discoverable as `native.*` and `editor.*` operations. IDs are catalog keys, and actor IDs come from `level_actors`. Registration supports human and agent workflows without requiring a model. Check the saved fields in the assignment receipt separately from a frame capture. Use the native editor operation wrapper for a journal checkpoint. Direct Python and the material dialog save to disk outside viewport undo.

The player resolves one copy per linked material during compilation and checks the inherited source and map revisions. An unresolved link blocks compilation instead of showing an obsolete surface. Imported colors in hex use sRGB. Numeric RGB(A) components and scalar controls are linear. The saved material's maps take priority. Preserved, previously painted albedo stays untinted by default. Set `tint_existing_color=True` to multiply a retained albedo by the new base color. The supported assignment path requires UV0, linear wrap and separate raster image channels. Clearing maps leaves animation, skin bindings and wrinkle sources intact.

Use `describe_material_surfaces()` to discover ranges and `material_finish(asset_id)` for the resolved inline controls. Parameter, constant and supported arithmetic graph outputs can drive base color, roughness, metalness and scalar `surface_detail.*` channels. A saved graph is independently marked `uniform_surface_supported`. If its cooked `source_scope` is `portable_ir_only`, inspect `shader_diagnostic` before applying. The native player uses compiled shading code. It does not execute arbitrary graph source.

`bake_material_textures` exports the procedural contribution, recipe and packed occlusion/roughness/metalness under `Exports/Materials`. OpenGL normals include a glTF sample card. A bundle cannot reproduce view-dependent scattering, pile geometry or lighting. The v1 importer verifies regenerated maps and the original project source chain, then creates an independent editable material. Keep the original source. The importer rejects external map bindings and edited exports. `render_material_preview(asset_ids, lighting="studio", mesh="sphere")` captures one to three saved materials for comparison with the Windows player. The native capture and map paths are project-local.

### Mix surfaces on a single mesh

Open a Garden material. In **Preview → Layers → Examples**, choose **Shoreline**. The base sand, wet sand, shallows, deep water and foam share one mesh. Scrub the time slider. Change the shared `waterline`, `wave_height`, `current` or `sediment` input. Select **Mask** to inspect coverage or **Solo** to check one surface. In **Edit surface** change its colors, shape and lighting response. Reorder layers with **Earlier** and **Later**. Dragging a saved material into Layers copies its editable settings. Changes to the copy leave the original alone.

For a new design choose a base, add a surface, then choose a mask or enter an expression. For example, `smoothstep(0.35,0.7,noise(6*u,9*v+time))` reveals the upper layer gradually. **Paint mask** accepts a painted field or an imported image. **Animate** edits layer weight and named inputs independently of the surface’s own timeline. Save and use **Apply to level…** on a mesh with UVs. Turn off keeping existing maps when replacing the original finish. **Lit view** and the next **Play in Editor** run use the same native player. The small swatch approximates the surface and the instantaneous source of a field. Observe accumulated history in Lit or Play. Save changes and restart an already running game to pick up its new material.

The Python editor and native operations use the same saved properties. Query `api.describe_material_surfaces()["layers"]` for example IDs, mask functions and inputs. Use `api.create_material("Tide", preset="shoreline")` for the editable shoreline or build your own composition.

```python
metal = api.create_material("Enamel study", preset="brushed_aluminum").asset_id
paint = api.create_material("Enamel", preset="car_paint").asset_id
coating = api.resolve_material(paint)["properties"]
coating["base_color"] = "#078687"
receipt = api.set_material_layers(metal, [{
    "name": "Lacquer", "surface": coating,
    "mask": "smoothstep(edge-.05, edge+.05, marble)",
    "animation": {
        "duration": 1., "interpolation": "smooth", "ping_pong": True,
        "tracks": {"weight": [[0, 0], [1, 1]], "parameters.edge": [[0, 1], [1, .14]]},
    },
}], parameters={"edge": .4}, functions={"marble": "noise(4*u+v, 9*v-u)"})
work = api.material_graph_statistics(metal)["statistics"]
api.set_material_animation(metal, {"roughness": [[0, .12], [2, .58]]},
                           duration=2, offset=.25, playback_rate=-1., ping_pong=True)
sample = api.sample_material_animation(metal, .5)
```

- `set_material_layers` replaces the ordered layer list. Passing `[]` clears it. Local `parameters` and `functions` override shared values. A function is a named expression referenced by its name. Nested groups multiply coverage per child. Put field history and weight keys on leaf layers. Texture bindings currently belong to the base. Use a painted mask for per-layer images.
- `set_material_animation` replaces a material or instance clip. Passing `{}` clears it. Use strictly increasing times in seconds and step, linear or smooth interpolation. Color keys use sRGB hex and interpolate in linear light. Looping, ping-pong, start offset and signed playback rates apply to keyframes. The separate procedural speed controls flow. Zero freezes it. Water, lava, fire and laser have continuous motion. Rock and crystal accept keys. Fire and laser use flat UV cards. The beam runs along U.
- A layer with `"mask":"field(u,v)"` can include `"state":{"resolution":64,"source":"smoothstep(0.35,0.45,v+0.2*sin(time))","decay":0.6,"flow":[0.01,0.0]}`. The field updates at 30 Hz. Each texel takes the maximum of the new source and the previous coverage sampled upstream and attenuated by exponential decay. Flow is UV units per second. Optional `initial` holds row-major values between zero and one. Resolution is 2–256 texels per side. History belongs to the actor and restarts with the scene.
- Coverage runs in the Windows D3D11 player. Each enabled layer adds a shaded draw and supports 64 scalar instructions after sharing repeated expressions. Masks accept UV, world position, slope, facing, viewing distance, elapsed time, noise, arithmetic and a stored field. Sources use UV, time and inputs. These expressions execute a restricted instruction set. They cannot run Python or arbitrary shader code.
- `sample_material_animation` inspects keyed values. Rendered pixels and field history require the player. `bake_material_textures` generates static UV maps at zero seconds and keeps the full source in `material.json`. Keep the source for editing and interchange. Lighting, angle-dependent inputs and field history cannot be recovered from a single texture.

### Connect materials to 3D fields, waves and custom pixel shaders

Use **Physics → Physics and Simulation** to run a 3D experiment, then **Bake to level**. Choose a scalar field for density. A dye, speed or pressure field can stand in for physical density. Heat always samples temperature. Choosing temperature for both gives the same signal when the ranges match. Placement, field ranges and time samples belong to the level.

Use **Physics → Volume Layers** to blend up to 16 active layers at each ray sample. Earlier entries form the background. Layers accept `name`, `enabled`, `channel` (density or heat), `low`, `high`, `tint` (sRGB hex), `opacity` and `emission`. Signal thresholds and opacity are 0–1 and emission is 0–16. Swap the thresholds to reverse a fade, match them for a step. An empty stack restores the built-in palette. Turning off every authored layer hides the volume. Clearing **Render the volume in the level** keeps the fields available to surfaces.

```python
# The experiment and level are saved assets in the current project.
api.bake_scientific_volume(
    level_id, simulation_id, channel="speed", playback_seconds=3.,
    center=(0, 1, 0), size=(4, 3, 4),
    transfer_layers=[
        dict(name="Haze", channel="density", low=.05, high=.6, tint="#2388dd", opacity=.35),
        dict(name="Core", channel="heat", low=.3, high=.9, tint="#ff6622", emission=2.),
    ],
)
api.set_volume_appearance(level_id, visible=False)  # Leaves the grid and layer list intact.
api.set_material_layers(material_id, [
    dict(name="Heated surface", surface={"base_color": "#ed5a19", "roughness": .3},
         mask="smoothstep(.15, .7, volume_heat) * (1 - .4 * volume_density)"),
])
api.apply_material_to_level_actors(level_id, [actor_id], material_id)
```

- `set_volume_appearance` validates and saves an existing placement without resimulating. Supplying `transfer_layers=[]` resets the palette. An explicit `replace_existing=True` is required to replace the simulation itself.
- In **Preview → Layers**, use **Volume density** or **Volume heat** in the mask selector. The two inputs use the level's normalized world-space grid, interpolate over the recording and read zero outside its box. They require a real surface position. The flat swatch and baked UV maps cannot evaluate these signals or apply HLSL.
- **Preview in level** streams current samples from the matching simulation asset to the open Lit level. Run again or scrub the experiment. This reuses the saved dimensions and ranges. Uncheck or close the experiment to restore recorded playback. The preview never overwrites the saved samples. In native code, call `World::set_live_volume(density, heat)` between ticks on the world thread with normalized, finite float spans in X-fastest order. Use `World::restore_baked_volume()` to return to the recording. A packaged game needs a producer to drive these updates.
- **Physics → Wave Surface** replaces the selected upright, stationary Garden block's geometry and collider with a traveling triangular sheet. Assign any material and drive foam with height or slope. Width, depth, amplitude and wavelength are world distances, period is seconds, phase is degrees and direction follows local X/Z. The grid needs at least four samples per wavelength in each direction. A solid sheet supports walking. Water mode adds buoyancy, drag, current, angular damping and wakes.

```python
api.set_wave_surface(level_id, actor_id, size=(6., 4.), divisions=64,
                     amplitude=.08, wavelength=1.4, period=2., direction=(.2, 1.))
contact = api.sample_wave_surface(level_id, actor_id, u=.25, v=.5, time_seconds=.5)
# Restore the block and its original collision with enabled=False.
```

### Float objects, steer a current and inspect actual gameplay

Choose **Physics → Wave Surface → Interaction → Water, floats rigid bodies**. Existing solid sheets still support walking. Choose the water mode only on a stationary upright block with positive scale. The top is a free surface, so add separate solid banks and a bed if needed. Give floating actors a dynamic rigid body with a box, sphere or capsule, a matching collision mask, mass and inertia. The [water guide](../game_engine/audit/water-interaction.md) includes a complete project example.

```python
api.set_wave_surface(
    level_id, actor_id, amplitude=.08, period=2., wavelength=1.4, divisions=64,
    water=dict(depth=2., density=1000., drag=1., angular_damping=2.,
               flow=[.15, 0.], wake_strength=.35),
)
observed = api.inspect_level_runtime_replay(
    level_id, [{"frames": 240}], renderer="d3d12", capture_every=30,
)
timing = observed["render_review"]["timing"]
contacts = timing.get("water_contacts", {})
```

Use `water=True` for defaults on a new sheet, `water=False` to restore solid interaction or omit it to retain an existing configuration. Depth is in metres, density in kg/m³ and flow is world X/Z in m/s. Fluid drag uses the body's velocity relative to that flow. Wakes affect the next wave meshes. The CPU wave sampler returns the authored wave only. It cannot predict impacts.

The contact report counts wet ticks and gives mean displacement and lift over those ticks only. It also gives peak relative speed, peak submersion and active surface rings. No contact record means no observed contact. Compare against a dry control and the mass divided by density after settling. Use the retained replay profile for a specific time interval. `simulation_plus_render_ms` measures the simulation and renderer on the host thread after ten startup frames, excluding screenshot reads. GPU timestamps are separate. These measurements do not certify monitor presentation or stutter-free gameplay.

### Select and qualify a Windows gameplay renderer

Use **View → Viewport Shading → Player Renderer** for Lit, Game Camera and the next Play session. The same `renderer` argument on `inspect_level_runtime_replay` and `render_material_preview` selects `d3d11` (default), `d3d12` (D3D11On12) or `vulkan` (optional DXVK). The Windows player executes one scene renderer across these paths. These are translations of the Garden D3D11 stream. Each explicit request requires the selected hardware path. A missing Vulkan runtime fails with setup guidance. Standalone compute checks do not qualify a game.

For Windows x64 MSVC builds, obtain the [official DXVK 3.2.1 archive](https://github.com/doitsujin/dxvk/releases/tag/v3.2.1). From the native directory, run `cmake "-DARCHIVE=<absolute-path-to-dxvk-3.2.1.tar.gz>" "-DPLAYER=<absolute-path-to-tc_player.exe>" -P stage_vulkan.cmake`. This checks the published SHA-256 and places two optional libraries in `backends/vulkan` beside that player. Only explicit Vulkan launches select them. The player checks the actual DXVK device interface. Keep the stock DLL search path and the system installation unchanged. This is a local development setup. The installer does not bundle the optional runtime. Check redistribution terms and include required notices before shipping.

During a Windows cook Garden can turn a material mask graph into a single pixel program. Only graph structure and the surface family are fixed. The authored values, clock, sampled fields and animation curves stay live. Unsupported or small graphs and older tools use the interpreter. The compiler caches up to 64 entries per process and a bounded per-user disk cache. Cook for the player you intend to ship. Rebuild a cooked manifest before opening it with an older player. Cold compilation and driver initialization are separate costs from frame rendering.

**Preview → Layers → Add shader** opens an HLSL function body editor. Return float4 RGBA from local calculations or branches. Inputs include `shaded` (lit RGBA), `uv`, `positionWS`, `normalWS`, `toEye`, `seconds` and `volume` (density, heat). Garden keeps control of coverage, motion and render targets. Clearing the body removes the override. The editor rejects preprocessor directives, new entry points, loops and explicit discard. Compile only trusted project shaders. This is an extension point for the D3D11 pixel pass, with no host scripting or renderer reload required.

```python
body = "float p = .75 + .25 * sin(seconds * 3.); return float4(shaded.rgb * p, shaded.a);"
receipt = api.check_material_shader(body)
api.set_material_layers(material_id, [
    dict(name="Pulse", mask="smoothstep(.12,.56,v)", surface={"base_color": "#1e98aa"}, shader=body)
])
```

A successful compile verifies the pixel program for `ps_5_0`. Inspect the Lit viewport or Play to verify the look. The editor tool compiles an authored body once per source and tool revision in a bounded process cache. Repeated instances share one cooked program per manifest. The player loads its compiled bytecode. A Windows source checkout needs the `tc_bake_shaders` target built alongside the player.

Use **Preview → Layers → Mask → Compare on GPU** to compare an instantaneous mask on a physical adapter with CPU coverage. For a direct call, use `api.verify_material_mask_gpu({"mask": "volume_heat * u"}, backend="vulkan", inputs={"volume_heat": .8})` from the application thread with GPU-capable Qt. D3D11, D3D12 and Vulkan comparisons exercise the compute shader only. They exclude field history, custom HLSL, lighting and whole-scene playback. The editor runs this check in a separate worker.

### Shape an effect with a mesh

For a saved level, open **Physics → Mesh Effects**. **Melt and reform** makes a tinted copy of the
imported OBJ, centers it on its bounds and animates both visible triangles and collision.
**Gather particles on mesh** attaches an effect to one actor and assigns another actor's surface
as its destination. The destination can be an imported static OBJ or a live skinned character.
These actions change the saved level after confirmation. The original mesh stays unchanged.

```python
ring = api.place_mesh_effect(
    level_id, mesh_id, "Soft metal",
    [{"kind": "melt", "axis": "y", "amount": .8, "duration": 1.,
      "threshold": .05, "spread": 1.2, "hold": .5, "return_duration": 1.}],
    position=(-1., 1., 2.), scale=1., color=(.7, .32, .1),
)
api.attach_effect_to_level_actors(
    level_id, [source_actor_id], effect_id,
    parameters={"formation": {"target": target_actor_name, "start": .1, "finish": .65}},
)
```

- The ordered stack also accepts bend, twist and taper. Melt uses local gravity toward the negative
  axis. Amount and threshold are fractions in [0, 1). Spread is nonnegative. Times are seconds.
  With zero duration the melt starts settled. Omit hold and return_duration to leave it melted.
  This is a directed deformation, with no mass, volume or thermal conservation guarantee.
- Formation start and finish are fractions of each particle's lifetime. Keep emission, size and
  alpha high enough to reveal the form. Each seed chooses a stable position by rest triangle area.
  Particle draws follow the target's live transform, skin and attached character sections.
  The underlying simulation continues independently. Screen-space flashes and vignettes have
  no spatial positions. The target mesh remains visible and retains its own collision.

### Bake 3D gas, dye and heat to a level

1. In **Physics and Simulation**, select a volume preset. Optionally choose **Use mesh as source**.
   Solid fill needs a closed manifold. Surface works with open geometry. Padding is a fraction
   of the longest mesh dimension. The fitted initial size uses the imported coordinates in metres.
2. Select **Run simulation** and inspect slices, samples and the verification result. Save the graph.
3. Select **Bake to level**. Choose one channel for opacity, and a sample or playback duration.
   For reassembly, choose a destination mesh and positive formation time. An animation clip
   or a pose can define a skinned destination. Play the saved level with Garden's D3D11 player.

```python
spec = api.available_scientific_simulations("gas_cloud")["spec"]
spec["volume"]["shape"] = [32, 32, 22]  # x, y, z
spec["step"] = "6e-6 s"
spec["backend"] = "auto"
# Optional. Omit this line to start with the procedural source instead.
spec = api.scientific_volume_from_mesh(source_mesh_id, spec, mode="surface", padding=.2)["spec"]
saved = api.create_scientific_simulation("Shaped gas", spec)
result = api.evaluate_scientific_simulation(asset_id=saved["asset_id"])["experiment"]
if result["verified"]:
    receipt = api.bake_scientific_volume(
        level_id, saved["asset_id"], channel="temperature", playback_seconds=.5,
        target_mesh_asset_id=target_mesh_id, form_seconds=2., center=(0., 1., 2.),
        size=(2., 2., 1.375), extinction=8.,
    )
```

- `gas_cloud` uses ideal gas pressure, conservative mass, momentum and energy fluxes, and heat
  conduction. `heated_liquid` carries dye and heat in a periodic liquid with buoyancy, viscosity
  and a pressure projection. There is no free surface. `thermal_diffusion` conducts heat in a solid.
  Set both `volume.melting_point` in K and `volume.latent_heat` in J/kg for fixed-cell phase change.
  A cold mesh in a hot bath uses a negative `temperature_delta` in K. Inspect `solid_fraction` and
  `liquid_fraction`. The cells change phase in place. Molten material does not drain.
- Use `backend="gpu"` for D3D11 hardware gas calculation and `"cpu"` for double precision.
  Auto selects CPU for scientific mode and small grids. Other modes may use GPU at 32,768 cells
  and above when available. Inspect `backend_reason`, `precision`, `execution` and `verification_scope`.
  Scientific mode compares against CPU half steps. Check spatial convergence separately.
- Fields are contiguous ZYX, X fastest, sampled at cell centers. Use `value_range` and
  `temperature_range` for explicit transfer limits. The default ranges cover the full run.
  Playback time is independent of physical time. Target capture takes `target_clip` as a
  registered animation or pose ID and `target_time_s` as clip time. The transfer is an artistic
  transport to a fitted mesh surface, outside solver diagnostics. It ends on the captured pose.
- A level holds one baked field or sequence. Playback stops on the final sample. Total storage
  is limited to 16,777,216 cell samples across frames. Confirm overwrites with
  `replace_existing=True`. Remove with `api.bake_scientific_volume(level_id, "", replace_existing=True)`.
  Re-bake after changing the source. The level embeds a snapshot and the build materializes a
  hashed .tcvol asset. Only two sampled grids are resident on the rendering device during playback.
  A headless build alone does not establish visual support on another backend.

## Gameplay effects, breakable objects and mesh deformation

### Play effects at the actual contact point

The editor, headless operations and Windows player accept the same saved level. Use
`create_effect_system` and pass the returned project asset ID to
`attach_effect_to_level_actors`, `add_effect_to_level` or an event binding.
The first two options create a component. An event binding creates instances on demand.
Avoid attaching a second always-on copy unless that is intentional.

```python
from tech_connector.game_engine.assets.editor_python_api import open_editor_api

api = open_editor_api(project_root)
world = api.inspect_playable_world(level_id)
assert "Player" in world["actors"]
effect = api.create_effect_system("LandingDust", preset="dust", quality="realtime", seed=42)
receipt = api.apply_playable_world_part(level_id, {
    "tick": [{
        "node_id": "show_landings", "operation": "presentation.event_fx",
        "arguments": ["Landing:", "", effect.asset_id, "Player", 1., 1., 1., .6, .18],
    }],
    "begin_play": [{
        "node_id": "example_contact", "operation": "event.impact",
        "arguments": ["Landing:1", "Player", "LandingPad", "soil", "clay",
                      0., .05, 2., 0., 1., 0., 8.],
    }],
})
print(receipt["effects"])
review = api.inspect_level_runtime_replay(
    level_id, [{"frames": 90}], trace_events=True, review_render=True, capture_every=15,
)
```

This example adds two graph nodes to a saved level. Start on a copy and author them
once. Production graphs can emit their own events. Use `HitscanImpact:` or
`FractureBreak:` to observe the native contact and break paths. Each binding sees
every matching event once. The safe playable patch accepts only a project effect
ID and an empty audio field. The full graph editor can also bind a packaged WAV file.

- `event.impact` takes an event name, source, target, surface, material, world XYZ,
  world normal XYZ and nonnegative impulse. Use a distinct event name for each
  impact you want to identify independently in the capture.
- `presentation.event_fx` takes a prefix, audio, effect, fallback actor, three
  tint multipliers, a looping emission window in seconds and width. White tint
  and width 0.18 preserve the authored values. A plain `event.emit` has no
  contact point, so the binding uses the actor position.
- Actor components accept `intensity`, a three-channel `tint` and `size_scale`.
  A socket must resolve to a named joint on the owner's skin or an attached
  descendant. Local-space particles travel with the origin. World-space
  particles remain where emitted. Rotation inheritance for existing particles
  is limited to emitter origin movement.
- Runtime definitions embed a digest of the compiled payload. Recompiling a
  changed source invalidates matching editor snapshots. The build receipt exposes
  `validation.effects` with the simulation backend, render path, payload digests
  and explicit approximations. Missing assets, unreachable or cyclic death
  bindings and unsupported modules must be corrected or baked before playback.
- Windows gameplay uses a CPU particle simulation and a D3D11 particle batch.
  Ribbons become streaks, particle lights use glow, volume sprites are billboards,
  and refractive sprites use alpha. These paths do not provide persistent ribbon
  history, volumetric lighting, scene refraction or general light emission.

### Inspect a replay

For attached effects in the Garden live viewport, use **Pause FX** and the
frame control to revisit a simulation tick at 60 Hz. This does not tick the
game graph. Seeking backwards replays particles from the start.

Open **Tools → Profiler** after Play in Editor. The FX view shows the cost of
simulation, peak particles, draw count, budget misses and the most recent
available rejection. A particle submitted for rendering can be occluded.
Use `compare_gameplay_renders(baseline, candidate)` from
`tech_connector.game_engine.integration.gameplay_render_review` to check matched
capture directories. It verifies the evidence hashes, player, inputs, cadence
and resolution. It reports changed pixel counts, bounding boxes and timings.
A visual difference requires interpretation against the requested behavior.

### Break an authored structure

Pass `fracture_collections` in a playable patch with distinct existing solid
actors. Pieces must have colliders, visible geometry and no separate rigid body.
For example, a fixed base supports a breakable span and a cap.

```python
api.apply_playable_world_part(level_id, {"fracture_collections": [{
    "id": "arch", "minimum_speed": .5,
    "pieces": [
        {"id": "base", "actor": "Base", "anchored": True, "neighbors": ["span"]},
        {"id": "span", "actor": "Span", "mass": 3., "strain_threshold": 10., "neighbors": ["cap"]},
        {"id": "cap", "actor": "Cap", "mass": 2., "strain_threshold": 20.},
    ],
}]})
```

Support follows undirected neighbor links. Once the span releases the cap loses
its last anchor and becomes dynamic. Use a second anchored neighbor to keep the
cap supported. Cosmetic effects may be removed without changing the physics.
Use `navigation_obstacle` on blocking actors only in a level with navigation
enabled. Authenticated packaged fracture snapshots support up to eight pre-cut pieces within
a 4,095-byte packet. Above the transport budget the sender rejects the snapshot.
Localhost reconnect was verified on six pieces. Cross-machine gameplay remains unqualified.

### Deform a solid mesh

Add an ordered `mesh_deformers` list to a new actor with a centered
`triangle_mesh` collider, `collision_asset` and the native mesh display path.
The collider and renderer share the deformed triangles. Use subdivided surfaces.
For example, `[{"kind":"twist","axis":"y","amount":60,"period":2,"phase":0}]`
oscillates over two seconds. Bend and twist use degrees. Taper uses a fractional
change in end radius. Zero period gives a static result. This route excludes
skinned meshes and simultaneous terrain waves. Unresolved external deformer
stages in portable evaluation report partial output and block dependent stages.

## AI-assisted FX authoring (`TCEditorAPI`)

AI FX uses the normal Effect System asset format and its existing emitter,
module, renderer, event, data-channel, scalability, compiler, and profiler
tools. It does not create an opaque model-only particle format.

- `preview_ai_effect(asset_id, prompt, platform=..., quality=..., seed=...)`
  returns a non-mutating structured proposal containing the exact properties,
  graph-level changes, design decisions, validation diagnostics, and cost.
- `apply_ai_effect(asset_id, proposal)` applies only a validated, in-budget
  proposal and rejects it when the asset changed after preview. Failed applies
  roll back atomically.
- `undo_ai_effect(asset_id, receipt)` restores the exact pre-apply properties
  unless a newer edit would be overwritten.
- `create_ai_effect(name, prompt, ...)` creates a normal editable Effect System
  and runs the same preview/validation/apply path.
- `preview_ai_effect_media(asset_id, prompt, ...)` plans non-mutating native
  flipbook, texture, mesh, material, and audio generation with provenance and
  disk estimates.
- `generate_ai_effect_media(asset_id, proposal)` generates real PNG, OBJ, native
  material, and WAV sources; imports them through the asset database; validates
  them; and wires normal asset references into the emitter graph.
- `undo_ai_effect_media(asset_id, receipt)` restores the previous graph without
  destructively deleting recoverable generated source assets.

The Effect System editor exposes this as the **AI Create** page. Applying a
preview stages it in the standard editor session, so emitter-stack inspection,
viewport playback, Save, Undo, cooking, and profiling remain authoritative.
**Preview Native Media** and **Generate Media Assets** expose the referenced-asset
workflow without embedding opaque generated blobs in an Effect System.

## Character damage, hit reactions, and gore (`TCEditorAPI`)

Combat uses one authoritative hit receipt for editor previews, prompt actions,
and native runtime graphs. Gameplay damage and optional presentation are kept
separate so accessibility or age-rating settings never change game balance.

- `create_combat_damage_profile(name, ...)` creates a safe humanoid profile
  with head, torso, arm, and leg zones. Dismemberment starts disabled.
- `configure_combat_body_zone(profile_asset_id, zone_id, ...)` edits one zone
  without replacing other mappings. Enabling severing requires valid detached
  mesh and wound-cap assets.
- `set_combat_gore_mode(profile_asset_id, gore_mode)` selects `none`, `reduced`,
  or `full`; the selected mode affects presentation only.
- `preview_combat_hit(profile_asset_id, hit=..., base_damage=...)` returns the
  authoritative damage receipt plus the bounded FX/audio/reaction presentation
  plan that would be used for the hit.
- Runtime graph operation `combat.resolve_hit` accepts attacker, target, damage,
  body-zone, armor/reaction/sever thresholds, gore mode, and an idempotent trace
  ID. Duplicate hit IDs cannot apply damage twice.
- `combat.melee_sweep` performs a bounded, visibility-tested capsule-style arc
  against multiple targets; `combat.fire_penetrating_hitscan` applies
  material-thickness resistance and retained damage across bounded penetrations.
- `combat.detach_body_zone` hides an explicitly authored skinned zone, creates a
  physics-driven detached mesh and wound cap, and enforces count/lifetime pools.
  `combat.restore_body_zones` restores the source renderable transactionally and
  is also invoked automatically when a player respawns.
- `ai.react_to_damage` consumes the same damage stimulus and deterministically
  selects retaliate, seek-cover, or flee behavior with bounded memory.

Presentation plans can spawn impact FX/audio, drive directional hit reactions,
request knockdown or death reactions, and—only when fully configured—hide a body
zone, attach its wound cap, and spawn a lifetime- and count-bounded detached
part. Missing presentation assets never alter the health result.

### `APIResult`

- `ok`: `True` when the call succeeded.
- `result`: Call-specific return payload.
- `error`: Error text when `ok` is `False`.
- `entitlement`: Verified license/tier metadata used for the call.
- `provenance`: Transparent usage marker generated for the call.

## Provenance

API calls can stamp transparent project provenance in:

```text
.tech_connector/provenance.json
```

The provenance record includes license tier, hashed account/license identifiers,
operation name, no-resale flags, no-AI-training flags, and official-API-required
flags. It does not include raw emails, secrets, or private tokens.

## Policy

This is the authorized path for programmatic function calls. Copying,
extracting, wrapping, reimplementing, training on, or building competing systems
from Tech Connector source, docs, prompts, traces, signatures, or call plans is
not permitted by the license.
# Imported static-mesh runtime

Imported `tc.static_mesh` OBJ assets have a portable runtime path through
`inspect_static_mesh_runtime`, `cook_static_mesh_runtime`, and
`execute_static_mesh_runtime`. The decoder triangulates polygon faces, resolves
positive and negative OBJ indices, preserves UVs and authored normals, generates
missing vertex normals, calculates bounds, and supports deterministic triangle
ray queries. Static-mesh runtime readiness is gated by the content-production
qualification receipt.

# UI document runtime

`execute_ui_document` evaluates responsive `tc.ui_document` assets as a runtime
frame. It emits deterministic render commands, resolves live text bindings,
maintains accessible keyboard/gamepad focus order, and reports pointer or focused
button activation events. `cook_ui_document` produces a runtime-qualified layout
artifact after hierarchy, dependency, safe-area, and accessibility validation.

# Portable video runtime

`inspect_video_runtime`, `cook_video_runtime`, and `execute_video_runtime`
provide deterministic animated GIF/APNG decode, frame timing, loop/clamp sampling,
and pixel inspection. Compressed movie containers such as MP4, MOV, WebM, MKV,
and AVI remain fail-closed unless a movie decoder backend is configured.

# Font runtime

`inspect_font_runtime`, `cook_font_runtime`, and `execute_font_runtime` load
TrueType/OpenType faces, expose real metrics, package source bytes deterministically,
and rasterize text with measurable coverage and advance. WOFF/WOFF2 sources remain
fail-closed until a web-font decoder is configured.

# Source-production readiness

DCC scenes and references, USD stages/layers, geometry/point/volume caches,
MaterialX packages, animation takes, variant sets, dependency manifests, and DCC
publish packages are classified as `production_ready` after provenance hashing,
deep validation, dependency-closure tracking, and deterministic source-manifest
cooking. This is intentionally distinct from `runtime_ready`.

## Self-maintenance and repair

The public Python API exposes incident capture, diagnosis, approved research,
approved repair execution, status, and isolated GitHub candidate staging through
the `maintenance_*` functions in `tech_connector.api`.

GitHub staging is optional and fail-closed. A candidate must come from approved
research for the same incident, is resolved to an exact commit, downloads in a
cancellable background worker, and remains inert under the maintenance state
directory. License, dependency, executable-file, activity, size, per-incident,
and retention checks run before any separate adoption decision. External clients
cannot finalize asynchronous repairs; only the matching internal worker event can
record success and train repair confidence.

## Reviewing rendered Garden gameplay

Use the registered `inspect_level_runtime_replay` operation with the same saved level and controls
used for a normal playtest. Set `review_render=True` for a Windows D3D11 offscreen pass.
The default remains simulation only. No editor window or model session is required.

```python
run = api.inspect_level_runtime_replay(
    level_asset_id,
    [{"frames": 60, "x": -0.25, "y": 0.9, "sprint": True}],
    trace_events=True,
    review_render=True,
)
for flag in run["render_review"]["review"]:
    print(flag)
```

Garden draws every simulation step at 60 Hz simulation time, samples about six frames
including the last, and discards temporary images after recording hashes and measurements.
This is an offscreen throughput test. It does not measure display latency. The report includes
per-track displacement, peak step, center contrast, image change and timings after ten warm-up
ticks. Timing fields can be null on short recordings. GPU timestamps arrive asynchronously.
Render wall samples exclude screenshot readbacks. Use optional event traces to distinguish a
respawn or intentional camera cut from an unexpected jump. A clean review is not a visual sign-off.

For retained evidence, pass a new output directory as `render_evidence` and a positive
`capture_every` interval to the Python helper `authoring.playable_level_service.run_native_replay`
with `qualification=True, trace_events=True`. Recheck the PNGs and compressed history with
`integration.gameplay_render_review.inspect_gameplay_render(output_dir)` under
`tech_connector.game_engine`. Direct player equivalents are `--headless --scene LEVEL --input-replay FILE --capture-dir DIR --capture-every N --renderer d3d11 --require-renderer --trace-graph --debug-snapshot STATE --log LOG`.

`camera.follow` accepts camera, actor, X/Y/Z offsets, look height, look distance, smoothing
and an optional mode. Omitted mode keeps the orbit boom and collision retraction.
`first_person` mounts the view on the actor using a positive forward distance and the same
eye origin as firing. `fixed` keeps the authored angle for side or overhead views without
boom collision. Existing saved cameras keep their authored settings. For a level with a
first-person controller, use equal eye offset Y and look height to align aim.

### Independent character motion and contacts

Give each animated actor its own animation commands. Attach skinned clothing to that actor with its original binding. In a gameplay graph the actor slot follows the existing arguments.

| Operation | Positional arguments | Named actor input |
|---|---|---|
| `animation.play` | `["walk", "restart", "Runner"]` | `actor` |
| `animation.set_speed` | `[0.75, "Runner"]` | `actor` |
| `animation.stop` | `["Runner"]` | `actor` |
| `animation.locomotion` | Keep the character as the first argument and supply compatible idle, gait and transition clips | Use the existing controller target |

Use `animation.play` and `animation.set_speed` on begin-play for free-running clips. Inserting a restart every tick resets the clock each time. For travel-driven playback, put the character's movement and jump nodes before its locomotion node in tick. Locomotion owns the gait speed, including actual post-collision travel. Set step height or snap distance on `character.move` to enable terrain support. A manual clip or stop command should take control in a branch that does not also run locomotion for that actor.

Omitting the actor preserves the legacy primary channel. This is the first registered player among the prebound controllers, with stable entity order as a fallback. A scene with no actor controllers retains standalone preview. An explicitly unknown playback target reports a graph error. The engine shares sampled clip data and binds writable joint poses, transition clocks and footwear state separately. This interface covers skeletal motion. Facial controls, morph tracks and physical-body ownership still require separate authoring.

For an imported character, keep the thigh, knee and ankle hierarchy intact, including the import transform and the skin's original bind data. Use a unique left and right leg pair. The fit uses actual weighted vertices, including boots on directly attached sections with matching transforms. Ambiguous chains, missing weights, invalid scales or physics-owned rigs cannot certify a plant. Inspect the final gameplay mesh after changing a rig. Reopen the level to refit after replacing footwear or changing the import basis.

With `review_render=True`, read `review["character_motion"]["actors"]` by entity ID. Each entry includes clip counts, markers, playback speeds and observed feet. Check `measured_steps` before interpreting `peak_drift_m`. Missing observations have no drift value. A new lock, changed support or missing frame ends the previous measurement. Moving contacts use support-local metres. The report flags peak drift above 2 cm and peak penetration above 1 cm for review. These are human-scale diagnostics. A single-frame contact cannot establish slip. Compare `sustained_contact_frames` with `grounded_frames` and the gait’s stance fraction. The reviewer flags 30 consecutive grounded ticks without a sustained plant, and reports `grounded_without_fit` separately. Jump and preview frames do not advance this warning. `review["timing"]["foot_placement_ms"]` isolates solver cost on measured ticks. The profile also records each actor's clip, time, playback rate, markers and pose ID under `character_motion`.

#### Map imported legs for foot locking

Open **Animation → Rigging & Retargeting → Map Feet for Gameplay…** and review the suggestions. If the names are unfamiliar, use **Clear Choices**, select the two ankle joints, then choose **Fill Missing Joints** to infer their parents. Existing picks stay in place when filling blanks. Choose **Use Mapping**, save the level and restart play. **Remove Saved Mapping** restores native name inference. Mapping edits support undo and redo and leave skin weights and bind transforms intact.

For headless authoring, use the loaded scene's joint IDs. Omit the second argument to start with saved assignments and automatic suggestions.

```python
from tech_connector.game_engine.authoring.rigging_workspace_service import (
    foot_lock_joint_ids, suggest_foot_lock_slots,
)

rig = document.rig_graph
graph = rig.to_dict()
slots = suggest_foot_lock_slots(graph, {"LeftFoot": left_ankle_id, "RightFoot": right_ankle_id})
foot_lock_joint_ids(graph, slots)  # Raises ValueError on an invalid joint chain.
rig.metadata["foot_lock_slots"] = slots
save_federated_scene(output_path, document, blobs=blobs)
```

A saved mapping applies to actors using that skeleton. The compiler emits a `FOOTMAP` record with its skeleton ID followed by `LeftUpLeg`, `LeftLeg`, `LeftFoot`, `RightUpLeg`, `RightLeg` and `RightFoot` joint IDs. The six distinct joints must form two direct thigh → knee → ankle chains sharing a pelvis. Stale or incomplete explicit assignments block compilation. A valid mapping still needs weighted foot geometry for contact measurement.

### Character motion in shared scenes

Use the actor name on `animation.play`, `animation.set_speed`, `facial.set_control` and `facial.look_at` when two performers use the same rig. See [Garden's facial controls](../game_engine/README.md#animate-faces-independently-on-a-shared-rig). Start the actor's animation before setting its expression. An omitted actor keeps the legacy shared control behavior.

Use `TCEditorAPI.generate_runtime_ragdoll(rig_graph, runtime_world, root_joint=joint_id, actor=actor_name)` on a copy of a world with a rigid body for the character. Start at the pelvis. The default `joint_selection="auto"` uses assigned slots, joint roles and anatomy to skip helpers, duplicate pivots and fine detail. Review `joint_selection.selected`, `joint_selection.skipped` and `bind_check` in the result. Override a decision with `include_joints` or `exclude_joints` using rig IDs. Choose `joint_selection="all"` for the original subtree policy. Leaf inclusion remains a separate option. Existing edited bodies are preserved. When changing the selection or refitting shapes, start from a clean copy without the previously generated bodies.

For a playing biped, try `character.recover` with arguments `[actor, skeleton, 0.4, 0.9]`. The first interval blends out of physics. The second brings the character back to standing before releasing movement. The runtime checks the fallen character’s shoulder and spine orientation to select the face-up or face-down take. It uses the pelvis relative to the bind pose when that plane is unclear. If that take is absent, a usable two-leg rig can brace, gather its feet and rise procedurally. The procedural recovery follows the torso when the pelvis is twisted, checks support beneath each limb and carries the target with the underlying platform. During a fall, weighted skin samples help keep limbs above box surfaces while preserving joint lengths. Prefer authored takes for unusual anatomy or specific performance timing. An unmapped rig can still blend back without a procedural rise. Check `ragdoll.recoveries`, `release_ticks`, the subsequent player movement and the rendered poses. During a procedural rise, `start_ratio` and `end_ratio` measure the rendered pelvis above the support plane relative to the standing bind height. A bent-knee idle can finish below 1.0.

The native graph records accept these positional arguments after the operation header.

| Operation | Arguments in order |
| --- | --- |
| `character.ragdoll` | actor, skeleton, entry seconds, muscle strength |
| `character.recover` | actor, skeleton, recovery seconds, get-up seconds, face-up clip, face-down clip |

To check a compiled level with independent playback, keep a new manifest next to the original so relative mesh paths resolve. Use an existing looping clip compatible with the player. The helper copies only rendered skin sections. It leaves input, physics and game logic on the original player.

```python
from tech_connector.game_engine.integration.skinned_crowd_probe import (
    add_animated_crowd, review_animated_crowd,
)
from tech_connector.game_engine.authoring.playable_level_service import run_native_replay

crowd = manifest.with_name("crowd.tcruntime")
actors = add_animated_crowd(manifest, crowd, 31, clip=walk_clip)
result = run_native_replay(
    player_exe, crowd, scratch, ["30 0 0 0 0", "60 0 1 0 0"], 90,
    trace_events=True, level_asset_id="", qualification=True,
    render_evidence=unused_output_directory, capture_every=15,
)
report = result["review"]
playback = review_animated_crowd(report, actors, walk_clip)
```

The playback check covers the added actors, pose ownership and independent clocks. Inspect the PNGs for framing and visual defects. Characters can be occluded or off camera. The test does not model navigation or AI. In `character_motion.actors`, each actor's `face` records control ranges and LOD counts. The `ragdoll` section records phases, blend range, locked intervals and release ticks. Missing telemetry stays unverified.

### Check the skin against the ground

On Windows, use a saved level with skinned actors in view. Replay the same inputs in a fresh native player.

```python
result = api.inspect_level_runtime_replay(
    level_asset_id, segments, mesh_contacts=True, capture_every=5,
)
review = result["render_review"]
for actor in review["character_motion"]["actors"].values():
    measurement = actor["mesh_contact"]
    if measurement:
        print(actor["name"], measurement["worst"], measurement["phases"])
print(review["review"])
```

`mesh_contacts=True` enables rendered replay. For a persistent bundle, pass it to `run_native_replay` with `render_evidence` and a new output directory. With `mesh_contacts=True`, the measurement cadence matches the screenshots. Use `mesh_contacts="all"` for every rendered tick while saving fewer images. Continuous inspection has extra CPU cost, especially in crowds. The final tick is always captured. Normal play skips these measurements.

The D3D11 diagnostic independently evaluates the vertices submitted by visible skinned draws using the active bone palettes, morphs and world transforms. It measures vertical clearance against the enabled simulation floor, oriented box tops and cooked triangle surfaces below the character's body center. A walkway overhead is excluded from the measurement. `contact_captures` counts samples with at least one vertex within 1 cm. A sample can also have a deeper penetration. Use `phases`, the worst tick, dominant influence and support ID to locate issues. The replay profile keeps per-joint minima and support positions. `planted_captures` and `recovery_captures` count measured ticks with at least one tracked foot plant or a recovery transition respectively. `unsupported_captures` flags those ticks with no measured contact or penetration. `worst_support_gap` locates the largest measured gap on those ticks. This excludes ordinary airborne strides. `timing.mesh_contact_ms` isolates measurement cost on capture frames.

A missing draw, an unsupported surface or a fully airborne clip cannot establish contact. Inspect the images too. The measurement covers submitted geometry, including occluded parts. It cannot rule out edge intersections between vertices, collisions with ceilings and walls, or self-intersections. A low vertex on one hand or foot does not prove that every limb is planted.

### Walk a crowd through the level

To give each character an editable destination, open a level with a bounded XZ navigation grid, mark solid obstacles for navigation and choose a skinned source with compatible walk and idle clips. Use the same intents for authoring and review. Positions and destinations use world XYZ. For example, in a level with open space between −6 and +6 on both axes, run the following before saving and compiling the scene.

```python
routes = [
    dict(character_id="VisitorA", position=[-4, 0, 1], goal=[4, 0, -1], radius=.32, preferred_speed=1.6),
    dict(character_id="VisitorB", position=[4, 0, -1], goal=[-4, 0, 1], radius=.32, preferred_speed=1.4),
]
clips = dict(walk_clip="tc_walk", idle_clip="tc_idle")
api.add_navigating_characters(runtime_world, routes, source_actor="Player", **clips)
```

Move `VisitorA_Goal` or `VisitorB_Goal` to change the route. Update the matching review intent to reflect your new goal. Use `run_native_replay` as above with enough time to finish and switch to idle. Then check the captured motion.

```python
from tech_connector.game_engine.integration.skinned_crowd_probe import review_navigating_crowd

check = review_navigating_crowd(result["review"], routes, **clips)
if not check["verified"]:
    print(check["issues"])
```

For walkways at different heights, use solid oriented boxes or cooked triangle mesh colliders. Set each endpoint's Y to the intended surface height plus the root offset. Set `agent_height` to the vertical clearance above the floor that the character needs. Two walkers may share the same XZ coordinates when their occupied height ranges are disjoint. Use the same settings when reviewing the route.

```python
api.add_navigating_characters(
    runtime_world, routes, source_actor="Player", **clips, follow_terrain=True,
    step_height=.2, maximum_slope=30, ground_offset=0, agent_height=1.85,
)
# After compiling and replaying the saved level
check = review_navigating_crowd(result["review"], routes, **clips, follow_terrain=True, agent_height=1.85)
```

Each intent can override the defaults. The optional trailing arguments of `ai.navigate_to` after repath distance are step height, maximum slope in degrees, root offset, agent height (default 1.8 world units) and goal platform name. Omitting all five preserves planar movement. Walkers require continuous support. The safety floor cannot bridge a hole. Use walkable connections such as stairs or ramps between layers. Crowd routes do not support traversal links.

For irregular terrain, cook the same local-space vertices as the rendered mesh, with zero-based triangles. Assign both assets to one entity so they share its transform. Use the collision file's path rather than the OBJ path in the collider. For example, given an authored mesh, vertex list and triangle list, use the following before saving the scene.

```python
from pathlib import Path
from tech_connector.game_engine.assets.tc_collision_cook_service import cook_collision_asset

mesh = Path(mesh_path).resolve()
collision = mesh.with_suffix(".tccollider")
cook_collision_asset(collision, kind="triangle_mesh", vertices=vertices, triangles=triangles)
runtime_world["entities"].append({
    "name": "Hillside", "render": {"mesh": str(mesh)},
    "collider": {"shape": "triangle_mesh", "collision_asset": str(collision)},
})
```

#### Walk and ride a moving platform

A walker on a kinematic support moves with the support. To make the destination move too, set `goal_platform` to the entity's name. Use a kinematic rigid body and a solid collider. Author both endpoints in world space at the deck's starting position. The goal stays attached in the deck's local frame as the platform moves and rotates. For example, for a deck with its top at Y = 1, spanning X = −3 to +3 and Z = −2 to +2, use the following.

```python
riders = [
    dict(character_id="Passenger", position=[-1, 1, 0], goal=[1, 1, 0],
         goal_platform="Ferry", radius=.3, preferred_speed=1.2),
]
api.add_navigating_characters(runtime_world, riders, source_actor="Player", **clips, follow_terrain=True)
# Compile and replay with the deck moving, then use that replay's result.
check = review_navigating_crowd(
    result["review"], riders, **clips, follow_terrain=True, minimum_carry_m=.5,
)
```

`minimum_carry_m` is an optional review requirement for a bound route. It measures how far the platform carried the rider between consecutive supported ticks. The platform can move while the rider walks. Motion of the support alone does not count as walking. Review does not establish scheduled boarding or disembarkation.

The review checks arrival against the original destination, animation advancement, vertical clearance, continuous support, separation and idle playback. For a moving goal it reconstructs the initial world target and checks the deck frame, arrival support and local drift. When mesh capture is requested, a missed draw, excessive penetration, unsupported plant or absent skin contact on the destination deck fails the check. Inspect each actor's `navigation` record for `relative_travel_xz`, ground error, height range, slope, failed frames, stops and path searches. Its optional `platform` record reports measured carry, maximum transform error, drift and arrival contact captures. Arrival does not establish limb-to-limb clearance.

#### Automatic boarding, transfers and disembarking

Use a kinematic box with a shuttle schedule. A stop is the initial transform or that transform translated by `offset`. The deck waits at each stop for `dwell_seconds`, travels with smooth acceleration for `travel_seconds`, then reverses the trip. The first stop starts when play begins. Use a solid, level top. Leave `navigation_obstacle` off the deck.

For two stationary piers centered at X = −6 and +6, give each pier a top height of 1, a width of 2 along X and a depth of 4 along Z. The following two moving decks meet at X = 0. Add them to a world with navigation enabled across the whole route. No boarding events or intermediate destinations are needed.

```python
for name, x, travel in [("West", -4, 3), ("East", 4, -3)]:
    runtime_world["entities"].append({
        "name": name,
        "transform": {"position": [x, .9, 0], "scale": [2, .2, 4]},
        "render": {"mesh": "cube"},
        "collider": {"shape": "box", "half_extents": [.5, .5, .5]},
        "rigid_body": {
            "kinematic": True, "dynamic": False,
            "shuttle": {"offset": [travel, 0, 0], "travel_seconds": 2, "dwell_seconds": 3},
        },
    })
routes = [dict(character_id="Rider", position=[-6, 1, 0], goal=[6, 1, 0],
               radius=.3, preferred_speed=1.8)]
api.add_navigating_characters(runtime_world, routes, source_actor="Player",
                               **clips, follow_terrain=True)
```

Keep both dock edges flush and allow time to cross. The planner finds connections between aligned rectangular surfaces and tests the actual crossing before committing. It uses no jump across open space. Give opposing services overlapping stops. Arbitrary scripted motion has no timetable and cannot be predicted. A continuous stream of traffic or two decks with incompatible timing can leave a rider waiting. This workflow does not reserve elevators or guarantee a departure under all traffic conditions.

After compiling, record a full round trip plus time to reach the destination. For full contact checks use `mesh_contacts="all"`. Require actual movement on both decks with the following review.

```python
check = review_navigating_crowd(result["review"], routes, **clips, follow_terrain=True,
                                 minimum_shuttle_rides=2, minimum_carry_m=5.99)
```

The navigation record includes `support_sequence`, `deck_wait_frames`, per-support `shuttle_travel_m` and `max_carriage_error_m`. A wait is distinct from arrival. Optional idle and walk clips follow `navigation_resting`. The reported carrying distance uses the moving support's translation during continuous contact.

For rolling triangle surfaces, see [Walk on a deforming surface](../game_engine/README.md#walk-on-a-deforming-surface). The walker keeps its authored X/Z goal as the support height changes. `terrain_goal_frames` and `authored_goal_y` let a review check the original destination. Contact reporting removes only measured displacement of the supporting triangle from plant drift.

For two-way traffic, use navigation obstacles around a passage with enough clearance for one walker and space to yield on both approaches. The controller detects single-file spans along the route. Walkers approaching from the other direction yield outside the span. Verify `crowd_separation` and each final position. Radius separation cannot establish that arms or clothing never overlap.

## Footprints, tire tracks and ground grip

In Garden, select a solid floor collider and open **Ground** in the actor details panel. Choose
Mud, Dirt, Sand, Snow, Ice or Wet Paint. Apply, save and run Play in Editor. Use Dry to
remove the response. The visible ground material stays editable separately. This lets an
artist reuse a mesh and vary the behavior of different sections with separate colliders.

```python
presets = api.get_ground_response_presets()
api.set_level_ground_response(level_id, ["Trail"], "mud")
api.set_level_ground_response(level_id, ["Garage"], {
    "kind": "wet_paint", "color": [0.06, 0.24, 0.8], "transfer_m": 3.5, "lifetime": 90.0,
})
saved = api.inspect_level_change(level_id, "ground_response", actor_ids=["Garage"])
```

Use unique actor names or IDs. The same settings work in a playable world patch under
`collider.ground_response`. Optional fields are a grip multiplier, `grip` (0.01–2),
`depth_m` (0–0.15 m), `opacity` (0–1), `lifetime` (0.1–600 seconds), `transfer_m`
(0–50 m) and `color` (three linear RGB channels from 0 to 1). Set opacity to zero for
grip alone. These defaults are artistic controls. They are not measured friction coefficients.

The native player uses a mapped and planted sole or a loaded wheel contact. There is no
need for a per-step graph event. Each shoe and tire tracks its own residue on dry surfaces.
The grip setting affects character acceleration and stopping, wheel traction and rigid-body
contact friction. The D3D11 player projects the marks onto opaque geometry and simulates
depth with shading. The mesh and collision shape remain unchanged. Marks follow rigid
support motion and fade with simulation time. The newest 1,024 marks are retained and a
reload clears them.

Rendered replay reviews include `timing.ground_tracks` on treated levels. This reports
the shapes, material counts, peak active marks, transfers and prints matched to plant
samples. Wheel samples record `force_surface` and `ground_grip`. The level vehicle capture
checks these against the source colliders. When calling `review_vehicle_motion` directly,
supply `ground_responses` keyed by collider name, including untreated areas as `None`.

## Vehicle rigs and wheel animation

In Garden, start with a saved Vehicle level. Open a Vehicle Rig asset, choose **4-wheel preset** or **6-wheel preset**, set the mount positions and save. Click **Bind to Level…**, choose the level and chassis, and confirm replacement if the chassis has a rig. **Create visible wheels for unassigned mounts** adds wheels when the level compiles. Clear it for invisible suspension probes. Save subsequent changes and restart Play in Editor. The level keeps the asset link.

New Vehicle starters use a separate chassis and wheel meshes. Existing levels without a rig retain arcade driving. When converting your own car, remove any static tires from the chassis mesh first. W accelerates, S brakes, R reverses, A/D steer, Space applies the handbrake and Backspace resets the car in the starter.

### Share one setup

Use `tech_connector.game_engine.runtime.tc_vehicle_dynamics_service.normalize_vehicle_rig` before transfer. Version 1 is a JSON object with vehicle properties and an ordered `wheels` array. Keep each `wheel_id` stable across applications. The portable axes are +X right, +Y up and +Z forward. Positions and distances are in metres. Each suspension ray starts at `mount_position` in chassis space and extends down by rest length plus travel plus radius. With zero alignment, steering rotates about +Y and spin about +X.

- Edit mass, engine force, centre of mass, steering limit, drag and anti-roll at vehicle level. Per wheel, set radius, suspension, spring, damping, axle, steering, drive, braking, mask and optional `mesh_binding`. Garden accepts `world_static`, `all` or a nonzero unsigned 32-bit decimal collision mask.
- Garden requires one metre per world unit and a dynamic, independent, unit-scale chassis. Match the chassis pivot between applications before binding. A wheel mount measured from the axle line will sit too low on a chassis whose pivot is at road height. Use distinct, unparented render actors with wheel-centred pivots and correct dimensions for custom wheels. Remove colliders, attachments and other motion owners from wheel actors. The asset link is relative to the project's asset tree. Binding checks the scene before saving and supplies a missing `vehicle.drive` tick. An existing drive keeps its settings.
- Use `wheel_bindings={wheel_id: actor_name, ...}` for project-specific names. An empty name permits generated geometry when `create_wheel_meshes=True`. A missing named actor fails the binding. The generated wheel's diameter tracks the rig. Custom actors keep their authored scale.

### Capture a run

This example creates a new rig in a disposable project with an existing Vehicle level. Use the saved level's ID as `level_id` and a `TCEditorAPI` instance as `api`. Capture needs a current native player. The ground check below assumes a flat test surface at Y = 0. Omit `ground_height` on a varied course.

```python
from tech_connector.game_engine.runtime.tc_vehicle_dynamics_service import vehicle_rig_preset

rig = api.create_asset("tc.vehicle_rig", "Truck", properties=vehicle_rig_preset(axles=3))
api.bind_level_vehicle_rig(level_id, "PlayerVehicle", rig.asset_id)
definition = api.get_vehicle_rig(rig.asset_id)
take = api.capture_vehicle_motion(
    level_id, "PlayerVehicle",
    [{"frames": 45}, {"frames": 48, "y": 0.86},
     {"frames": 22, "x": 0.48, "y": 0.78}, {"frames": 24, "y": -1}],
    ground_height=0.0, require_motion=True, require_steering=True, require_meshes=True,
)
if not take["review"]["verified"]:
    raise RuntimeError(take["review"]["issues"])
```

The result includes the resolved definition, 60 Hz frames, review and profile. Save the definition and frames together. Review measurements check the simulated contacts and actual wheel actor transforms. They cannot tell whether the tire artwork is centred on its pivot. For offline calculations, instantiate `VehicleDynamicsRuntime.from_definition(definition)` once per vehicle and call `step_definition` with the chassis state, controls, ground query and timestep.

### Bind and bake in a host

Run on the host main thread with `host` set to `"maya"`, `"blender"` or `"3dsmax"`. Map every wheel ID to a unique clean transform directly beneath a unit-scale chassis. Put any visual alignment offsets on children of these transforms. Use a fresh copy without keyed or driven wheel channels. The adapters convert host axes and units.

```python
from tech_connector.game_engine.authoring.vehicle_rig_hosts import (
    bake_vehicle_motion, bind_vehicle_rig, read_vehicle_pose, read_vehicle_rig,
)

bind_vehicle_rig(host, chassis, take["definition"], bindings=wheel_nodes)
saved_setup = read_vehicle_rig(host, chassis)
receipt = bake_vehicle_motion(host, chassis, take["frames"])
pose = read_vehicle_pose(host, chassis)
```

Baking measures wheel translation, steer and spin relative to the chassis and leaves its world trajectory under the artist's control. Match the scene to 60 fps for real-time playback. Rebinding to different nodes or overwriting existing animation requires a clean target. Maya and Blender have native save/reopen evidence. 3ds Max still needs live verification.

## Mechanical IK for vehicles

**Vehicle Rig → Wheel Setup → Mechanical IK** enables paired control arms, tie rods on steering wheels and CV halfshafts on driven wheels. Open **Link dimensions and meshes…** to edit the joint spacing and limits. The dialog uses millimetres and degrees. New Vehicle starter levels use this suspension. Existing assets retain their original behaviour until you enable it.

Use **Fit low-speed steering** for a mirrored pair of front steering wheels. It adjusts the steering arm inset so both wheel normals meet at one point on the rear axle line at two-thirds of the steering limit, at rest height. It uses the mean axle location for fixed tandem wheels. A rigid tandem still scrubs in a turn. Other layouts can use manually authored dimensions. A zero value in the dialog requests automatic calculation of safe rack travel on save. An explicit numeric `rack_travel` in JSON sets the limit in metres, including a fixed rack at zero.

Save and use **Bind to Level…**. Leave the link cells blank to generate meshes alongside the wheels. For custom parts, enter the exact actor names. Each needs a separate unparented render actor with pivots at −0.5 and +0.5 on mesh-local X. The player centres the actor and sets the X scale to the current distance between pins. Model thickness on Y and Z. The bind operation validates the complete linkage before replacing the saved level.

### Shared API

```python
from tech_connector.game_engine.runtime.tc_vehicle_dynamics_service import vehicle_rig_preset
from tech_connector.game_engine.runtime.vehicle_linkage import (
    fit_steering_linkage, solve_wheel_linkage, with_vehicle_linkage,
)

rig = with_vehicle_linkage(vehicle_rig_preset(3), arm_length=0.495)
rig = fit_steering_linkage(rig)
asset = api.create_asset("tc.vehicle_rig", "Tandem", properties=rig)
api.bind_level_vehicle_rig(level_id, "PlayerVehicle", asset.asset_id)
take = api.capture_vehicle_motion(
    level_id, "PlayerVehicle",
    [{"frames": 45}, {"frames": 48, "y": .86}, {"frames": 22, "x": .48, "y": .78},
     {"frames": 24, "y": -1}],
    require_meshes=True, require_motion=True, require_steering=True,
)
if not take["review"]["verified"]:
    raise RuntimeError(take["review"]["issues"])
wheel = take["definition"]["wheels"][0]
sample = next(w for w in take["frames"][100]["wheels"] if w["wheel_id"] == wheel["wheel_id"])
parts = solve_wheel_linkage(take["definition"], wheel, sample)
```

The optional `linkage` object uses `type="parallel_wishbone"` or `type="double_wishbone"` according to its dimensions. Its dimensions refer to joint centres in chassis space.

| Field | Meaning |
| --- | --- |
| `arm_length`, `upper_arm_length`, `upright_height` | Lower and upper pivot spans and projected upright height in metres. The upper span defaults to the lower span |
| `static_camber`, `caster` | Signed degrees at zero travel, each between −45° and +45°. Both default to zero |
| `steering_arm`, `steering_inset` | Rearward and inward offsets of the outer tie-rod joint at straight ahead, in metres |
| `rack_travel` | Maximum one-way rack displacement. Omit to derive from the knuckle stop and suspension stroke |
| `shaft_length`, `max_plunge` | Rest distance between CV centres and permitted change in either direction, in metres |
| `max_inboard_angle`, `max_outboard_angle` | Maximum articulation in degrees at each end |
| `bindings` | Optional Garden actor names keyed by wheel ID, then role. Roles are `upper_arm`, `lower_arm`, `tie_rod` and `halfshaft` where present |

`parts["center"]` is the solved wheel centre. Each entry in `parts["links"]` contains chassis-local midpoint, orthonormal axes, length and rest length. Frame data uses radians for steering and unwrapped spin. The review checks actual mesh poses and the distances between reconstructed pivots. Its metrics include `max_link_endpoint_error_m`, `max_link_length_error_m`, `max_link_rotation_error_deg`, `max_cv_plunge_m`, articulation angles, lateral shift and rack offset.

### Suspension alignment and drivetrain

In **Wheel Setup**, enable **Mechanical IK** and open **Link dimensions and meshes…**. Set lower and upper arm lengths separately. Equal lengths and zero alignment preserve the original linkage. Set **Camber at zero travel** negative for inward tilt at the top, or positive for outward tilt. Positive caster places the upper ball joint toward the rear. A shorter upper arm adds negative camber through travel in this layout. The steering angle measures rotation around the inclined kingpin. Its projected heading can differ from that angle. The tie rod can introduce bump steer on steering axles. Fixed wheels cannot steer.

Enable **Geared drivetrain** and open **Gears, locks, ABS and traction**. Start with the defaults or enter measured ratios in descending order, positive reverse reduction, and torque points ordered by increasing RPM. Keep idle below downshift, downshift below upshift, and upshift at or below the rev limit. Set shift time in seconds, wheel inertia in kg·m² and torque in N·m. Efficiency and differential coupling range from zero to one, with efficiency strictly positive. A zero coupling splits torque evenly. Increasing coupling resists differences in wheel speed. These settings apply when the optional axle split is absent. With a custom split, the center and each axle get their own viscous coupling.

`drivetrain={}` enables the same defaults in Python. Omit the key to retain the original engine-force path. Configured rigs use `forward_gears`, `reverse_ratio`, `final_drive`, `torque_curve` (RPM and N·m pairs), `idle_rpm`, `redline_rpm`, `upshift_rpm`, `downshift_rpm`, `shift_time`, `efficiency`, `wheel_inertia`, `differential_lock`, `friction`, `longitudinal_stiffness`, `cornering_stiffness` and `camber_stiffness`. Tire response uses the load after anti-roll transfer and a shared grip budget. Use a higher brake torque to reach lock sooner. Brake and reverse are separate replay inputs. The level's drive speed limit still applies. Optional per-wheel `tire_width` sets the generated tread width in metres. The default contact model uses one ray per wheel. Configure **Tires and pressure** for five-point support.

```python
from tech_connector.game_engine.runtime.vehicle_linkage import fit_turning_circle
from tech_connector.game_engine.integration.vehicle_motion_review import measure_turning_circle

# Editable reference definitions. Keep this asset separate from the starter.
car = api.vehicle_reference_rig("mx5_2020_at")
truck = api.vehicle_reference_rig("mtvr_mk23", fit_published_turn=True)
asset = api.create_asset("tc.vehicle_rig", "TestCar", folder="Assets/Vehicles", properties=car)

# On a custom rig, fit a measured curb diameter and outside tire width in metres.
aligned = fit_turning_circle(car, curb_diameter=9.388, tire_width=.195)
# After a flat right turn, select the outside tire and a sustained turning interval.
# measurement = measure_turning_circle(take["frames"][-300:], "front_l", .195)
```

The two [reference rigs and assumptions](../game_engine/VEHICLE_RIG_AUDIT.md#road-vehicle-references) use a ground-level chassis origin, +Z forward, with dimensions at design load. Give the chassis a matching collider and inertia tensor before driving. Selecting the published turn fit uses the manufacturer's curb diameter during setup. Keep it disabled when evaluating that number independently. The fitted presets use design suspension sag and static axle loads. On custom rigs, `fit_turning_circle` accepts `ride_compression` in metres and `axle_loads` keyed by every axle ID in any consistent weight unit. Omitting those options fits at zero stroke about the nominal fixed axle group.

#### Brakes, torque split and tire stiffness

Start in **Vehicle Rig → Wheel Setup**. Select a calibrated reference and choose **Apply reference**. Save the rig. In **Bind to Level**, the six-wheel reference can optionally replace the modern Vehicle starter body with a cargo body. It keeps paint, trim and glass as distinct attached parts. This also sizes the box collider, inertia, and the standard follow camera. Existing levels retain their bodies unless you choose the option. Use a staging level with free space around the vehicle. The cargo body requires matching wheel spacing, an unlocked chassis and both unlocked surface actors.

```python
truck_asset = api.create_asset("tc.vehicle_rig", "Cargo", folder="Assets/Vehicles", properties=truck)
api.bind_level_vehicle_rig(level_id, "PlayerVehicle", truck_asset.asset_id, fit_cargo_body=True)
take = api.capture_vehicle_motion(
    level_id, "PlayerVehicle",
    [{"frames": 60}, {"frames": 120, "y": .6}, {"frames": 60, "x": .2, "y": -1.}],
    require_motion=True, require_steering=True, require_meshes=True,
)
if not take["review"]["verified"]:
    raise ValueError(take["review"]["issues"])
```

- `abs={}` enables independent service brake pressure on a geared rig. `slip_limit` (.18) releases pressure, `slip_restore` (.10) permits reapplication, and pressure holds between them. `min_speed` (2 m/s) allows stopping. `release_rate` (16/s) and `apply_rate` (5/s) are fractions of requested pressure per second. The handbrake bypasses the controller. Omit `abs` for unmodulated brakes.
- `torque_split` takes a `center_lock` and an `axles` list. Each driven axle ID must appear once with `axle`, `share` and optional `lock`. Shares sum to 1 in the API. The editor uses percentages. Lock values from 0 to 1 adjust coupling strength. A value of 1 is the strongest viscous setting. For a rigid differential set `locked=True` on an axle or `center_locked=True` on the split. The former synchronizes the wheels on that axle. The latter synchronizes driven axle averages and allows open axles to differentiate. Both project the free wheel rates after the tire and brake impulses, conserving angular momentum for the rig's common wheel inertia. `tire.free_omega` is the post-brake rate before projection. `tire.lock_torque` is the signed reaction in N·m. Rigid flags are independent of the stored viscous strengths.
- `traction_control={}` enables drive torque reduction on a geared rig. The loaded driven tires' available torque bounds the initial request. The worst driven slip reduces power at `slip_limit` (.18), holds until `slip_restore` (.10), then reapplies it. `min_speed` (2 m/s) is a denominator floor at launch. `release_rate` (8/s) and `apply_rate` (2/s) are fractions per second. Omit the field to disable it. Inspect `gearbox.raw_output_torque`, `traction_slip`, `traction_before`, `traction_multiplier` and `output_torque`. Brake pressure and engine intervention are independent.
- Set both `pressure_kpa` and `reference_pressure_kpa` on each pressure-enabled wheel, from 1 to 3000 kPa, with positive `tire_width` and `radial_stiffness`. Set both pressures to zero or omit them for the original radial spring. `api.vehicle_tire_footprint(wheel, normal_load)` takes a full rig wheel and load in newtons. It returns `width_m`, `length_m` and `area_m2` for flat ground. Load zero gives an empty patch. In a take, `patch_hits` reports pose support. Use `force_patch_hits`, `force_load_n`, `patch_width_m`, `patch_length_m` and `patch_area_m2` for the last physics substep. An edge can support a shoulder even when the centre misses. Geometry is estimated and unsuitable for selecting inflation settings on a physical vehicle.
- `wheels[i]["radial_stiffness"]` is the radial spring rate in N/m. Zero retains a rigid tire. Use a measured load divided by its change in radius at the intended pressure. Mount height at rest is the loaded radius plus the suspension rest length minus suspension sag. Compression is limited to a quarter of unloaded radius. Use a centred wheel mesh with its hub along local X and the tread at the specified radius.
- `deflection` is the latest tire squash in metres. `force_radius` is the effective radius at the previous force evaluation. `abs_input_pressure` and `abs_pressure` record the pressure fractions before and after that substep. Player captures include these fields when the relevant feature is enabled. The reviewer reconstructs load balance, slip, service pressure, handbrake override, shaft speed and torque distribution from the samples.

`capture_vehicle_motion` reports gear, engine RPM, shift time remaining, driven wheel rate and output torque under `gearbox`. Each wheel reports `camber` in radians relative to the chassis. The `tire` sample captures the last force substep with input and output angular velocities, tire-frame speeds, signed slip ratio, slip angle and road camber in radians, normal load and longitudinal/lateral forces in newtons, and wheel drive/brake torques. Positive tire-frame camber leans toward the tire's right. Use the tire forces for traction. The existing `drive_force` and `brake_force` fields describe equivalent applied torques divided by radius. Final mesh transforms come from the end-of-frame suspension probe, which can have a different load. `step_seconds` is the force integration interval. Independent review checks gear and RPM, differential distribution, friction, slip, impulse balance, hub orientation and link closure. Runtime variables include `<chassis>.engine_rpm` and `<chassis>.gear`.

### Hard-surface finishes

Choose **Car paint**, **Tinted glass**, **Brushed aluminum** or **Tire rubber** in the material editor. On the modern Vehicle starter edit `PlayerVehicle` for the paint, `PlayerVehicle.Glass` for window tint, transmission, roughness and IOR, and `PlayerVehicle.Trim` for trim and cabin. Glass uses a thin translucent layer. It approximates transmission without tracing a refracted view through thick solids. In physical lighting, adjust clear coat and its roughness for a second specular layer. Signed brushing selects the U or V highlight direction. IOR adjusts the nonmetal reflection. Use `actor["render"].update(api.material_finish(asset_id, preserve_maps=True))` to apply a snapshot of the finish while keeping existing color and texture multipliers. Use the default `False` for plain surfaces. Meshes, texture paths and material assets are unchanged. Reapply after changing a material. The shader does not add geometry, new UVs or material slots. Stylized lighting keeps its original path.

### Maya, Blender and 3ds Max

In the host, supply a fresh direct child transform of the chassis for each wheel and each link. Make each link mesh its rest length in host units, centred on the binding transform with the inboard end toward local −X. The host adapter uses relative length scaling. Pass explicit host names independently of the Garden actor names.

```python
from tech_connector.game_engine.authoring.vehicle_rig_hosts import (
    bind_vehicle_rig, bake_vehicle_motion, read_vehicle_link_pose,
)
from tech_connector.game_engine.runtime.vehicle_linkage import link_roles

# This example assumes clean transforms named like front_l_upper_arm already exist.
link_nodes = {
    w["wheel_id"]: {role: f'{w["wheel_id"]}_{role}' for role in link_roles(w)}
    for w in take["definition"]["wheels"]
}
bind_vehicle_rig(host, chassis, take["definition"], bindings=wheel_nodes, link_bindings=link_nodes)
receipt = bake_vehicle_motion(host, chassis, take["frames"])
measured = read_vehicle_link_pose(host, chassis)
```

Omit `link_bindings` for a wheel-only bake. With a link mapping, include every applicable role. The host checks for repeated or driven targets, verifies evaluated poses and rolls back failed writes. Preserve the original chassis animation separately. Maya and Blender have live bake and reopen checks. 3ds Max has offline channel coverage only.

See [mechanical model, research and limitations](../game_engine/VEHICLE_RIG_AUDIT.md#mechanical-ik-implementation).
