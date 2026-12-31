# Building, editing and shipping worlds in Garden

[Audit overview](README.md) · [World and asset register](core.tsv) · [Roadmap](roadmap.md) · [Project trials](project-validation.md)

**Priority decision.** Make an authored location stay the same location across the viewport, terrain mesh, foliage, collision, navigation, streaming and packaged game. An environment artist should be able to lower a bank, move a bridge, regenerate vegetation and trust that the bridge still lands on the road. Current evidence is strongest for individual builders and previews. There are specific places where one system hands another an incomplete or different representation.

This is a review of current source and production workflows. No editor session, external application, packaged run or benchmark was launched for this chapter. Worked examples below are deductions from the cited paths. Proposed thresholds are acceptance targets.

## 1. Establish a reliable world coordinate system

### A lower quality setting can change the terrain

Garden has [sculpting operations](../assets/world_asset_service.py#L460), seeded height generation, erosion and [terrain mesh construction with collision and multiple detail levels](../assets/world_build_service.py#L69). The issue is in the order of these operations.

1. The [target profile](../assets/world_build_service.py#L234) caps resolution. Mobile and web profiles have a cap of 129 in this builder.
2. The [heightfield builder](../assets/world_asset_service.py#L761) generates noise at the capped dimensions. It uses authored heights only when the supplied sample count exactly matches those reduced dimensions. It retains the original cell size.
3. A sculpted 257 × 257 tile contains 66,049 values. A 129 × 129 request expects 16,641. In this path the count check fails, leaving generated heights. At cell size 100 the local mesh spans 12,800 units along an edge instead of 25,600. Source data remains on disk, but the derived shape and extent can change.
4. [Navigation](../assets/world_build_service.py#L99) also requests a capped field. The separate [biome cook](../assets/world_asset_service.py#L267) asks for a maximum of 129 even on desktop. A single project can therefore derive its forest and its terrain from different surfaces.

**Fix first.** Store the original world bounds, coordinate axes, sample spacing and edits. Evaluate the authored surface once, then resample it into each target grid with aligned borders. Preserve locked landmarks, holes, erosion state and splat layers. Give designers a difference view showing displaced collision, changed navigation and invalidated foliage before accepting a quality change. Reject an invalid source grid explicitly.

## 2. Partitioning, streaming and open worlds

**The asset builder and player speak different languages.** The [partition builder](../assets/world_build_service.py#L197) derives fallback positions from the first eight encoded bytes of each asset ID on a 17 × 17 grid. That loop never reads the placed actor's transform or bounds. Two instances of one rock on opposite sides of a valley need distinct spatial records. Moving a rock while keeping its asset ID cannot affect this calculation.

There is a second concrete handoff problem. The builder attaches a data-layer ID to each member. [Open world streaming runtime](../assets/editor_python_api.py#L1875) reads the built file directly. Its [manifest reader](../runtime/world_streaming_runtime_service.py#L76) expects layer membership on the cell and layer definitions at the top level. Those fields are absent in this builder's output. A layer can therefore disappear from preview control, and [toggling it](../runtime/world_streaming_runtime_service.py#L98) can raise an unknown-layer error.

The [player writer](../runtime/player_world_records.py#L125) checks named entities, finite bounds, conflicting memberships and layer references. The [native streaming code](../native/src/tc_world_streaming.cpp#L68) makes real residency decisions with budgets and hysteresis. Distinguish these decisions from actual asynchronous disk reads, GPU uploads, readiness and memory release. The [world HLOD build](../assets/world_build_service.py#L173) estimates reduced triangle counts. A [separate player path](../runtime/_player_hlod.py#L24) builds proxy geometry and [material atlases](../runtime/_player_hlod.py#L253). Label an estimate, a generated mesh and an observed draw separately.

**Design direction.** Generate one versioned spatial manifest from placed instances. Record owner cell, overlapped cells, world bounds, dependencies and layer conditions. Keep global objects explicit. Support additive interiors, alternate mission states, teleport prefetch, unloading with dirty actors and unique identities for repeated level instances. Expose requested, loading, ready, active, proxy and evicted states in a live map. Show why a cell stayed loaded, its measured resource cost and the actors preventing eviction. Compare [Unreal World Partition](https://dev.epicgames.com/documentation/en-us/unreal-engine/world-partition-in-unreal-engine).

Garden already uses a [camera-relative render origin](../native/src/tc_gpu_renderer.cpp#L631). Compare near and distant copies of the same location across picking, decals, collisions, AI and shader motion vectors. Stable image coordinates alone cannot certify large-world precision.

## 3. Foliage, procedural generation and environmental change

Garden exposes [foliage painting](../assets/world_asset_service.py#L513), [biome generation](../assets/world_asset_service.py#L797) and [species filters](../runtime/world_product_runtime_service.py#L49). The [portable rule-set handler](../runtime/world_product_runtime_service.py#L217) merges defaults, counts nodes, copies declared outputs and returns success. It does not evaluate graph connections in that function. Garden separately provides [graph cooking and execution planning](../assets/editor_python_api.py#L1898) plus [spatial work scheduling](../runtime/procedural_runtime_service.py#L183).

Connect the rule-set result to actual generated instance IDs, bounds, source node IDs and diagnostics. Let artists inspect intermediate masks, preserve hand-placed exceptions and bake selected results into editable objects. Derive randomness from stable inputs so changing a local exclusion zone leaves distant forests intact. Budget shadows, wind, collision and distant silhouettes independently. Use persistent instance identities for a felled tree, burnt grove or harvested resource so streaming and saving preserve gameplay changes. Epic's generation modes provide a useful comparison for choosing what to evaluate locally, globally or at runtime. [Unreal procedural generation](https://dev.epicgames.com/documentation/en-us/unreal-engine/using-pcg-generation-modes-in-unreal-engine)

## 4. Roads, rivers and water

The [portable spline evaluator](../runtime/world_product_runtime_service.py#L117) samples connected straight segments by distance. The [water query](../runtime/world_product_runtime_service.py#L151) calculates submerged depth from a surface height and returns flow velocity. The [river preview](../assets/streamed_river_preview.py#L104) separately routes rivers across terrain. This does not establish an editable downstream river running through the player.

Provide tangent, width, bank, cross-section and elevation handles. A single route should drive road mesh, terrain cut and fill, shoulders, collision, material UVs, vegetation exclusions and navigation cost. Support intersections, bridges and tunnels without flattening terrain beneath every span. A water profile should link visible shoreline, depth, buoyancy, current, sound, wetness, splash events and swimming transitions. Show the affected tiles and permit undo of the whole edit. [Unreal landscape splines](https://dev.epicgames.com/documentation/en-us/unreal-engine/landscape-splines-in-unreal-engine)

## 5. Navigation, AI and designer feedback

The [navigation builder](../assets/world_build_service.py#L99) tiles terrain polygons by slope, area and agent name, and records off-mesh links. The [native route query](../native/src/tc_runtime_core.cpp#L523) uses a grid with [agent radius and obstacles](../native/src/tc_runtime_core.cpp#L96). Its disabled-navigation branch can return the requested point directly. A returned destination alone cannot establish traversability.

Give designers an agent selector, walkable surface and clearance overlay, route costs, link direction, rejection reasons and the current navigation revision. Demonstrate two overlapping floors, a narrow doorway, moving platform, destructible bridge and a route crossing a streaming boundary. Invalidate only affected tiles and hold an agent safely when the next tile is absent. Verify arrival, permitted clearance and blocked routes from actual movement. [Unity navigation surfaces](https://docs.unity3d.com/Packages/com.unity.ai.navigation@2.0/manual/NavMeshSurface.html)

## 6. A real 2D production path

The [tile map registration](../assets/asset_type_registry.py#L514) advertises runtime readiness. [Editor tabs](../../ui/game_engine/asset_editor_workspace.py#L109) cover painting, collision and navigation. The [2D service](../assets/ui_2d_asset_service.py#L155) samples sprite animation, while its tile-map branch reports dimensions and layer counts. The [qualification setup](../integration/content_production_qualification_service.py#L1285) creates example cells. Those facts leave the visible and physical result of painting a specific tile unverified.

Require a paintable multi-layer map, terrain connections, reusable patterns, one-way and sloped collision, animated cells, object triggers, per-layer parallax and pixel-aligned camera options. Check changes in a running level and after packaging. Expose collision and navigation overlays independent of artwork. A side camera on 3D platforms serves a different workflow. [Godot tile map editing](https://docs.godotengine.org/en/stable/tutorials/2d/using_tilemaps.html)

## 7. Iteration, modular levels and ownership

The [world production panel](../../ui/game_engine/world_production_panel.py#L111) offers asset creation, validation and builds. [Prefabs](../assets/prefab_service.py#L96) support creation, variants and placement. [Collaboration](../authoring/world_collaboration_service.py#L125) includes locks, transactions, undo and checkpoints. Validate actual level edits across machines before committing a team to this workflow. Show ownership in the outliner, local overrides versus inherited values, conflicting changes and the exact objects affected by a bulk operation. [Unreal actor-level collaboration](https://dev.epicgames.com/documentation/en-us/unreal-engine/one-file-per-actor-in-unreal-engine)

For Blender, Maya or Houdini revisions, distinguish [refreshing the managed source hash](../assets/source_asset_service.py#L300) from [reviewing and applying reimport](../assets/asset_operations_service.py#L702). A new bridge mesh must retain instance identity, sockets, local material choices, collision overrides and nested prefab edits. Preview removed material slots, changed pivots and affected levels. Preserve external composition through [USD where available](../scene/usd_composition_service.py#L160). Report flattened data and retain the original source. [OpenUSD composition and overrides](https://openusd.org/release/intro.html)

## 8. Proposed acceptance order

| Priority | Project exercise | Pass condition |
| --- | --- | --- |
| P0 | Sculpt four adjacent tiles. Rebuild at 257, 129 and 65 samples. | Identical bounds, matching common edge samples within numerical tolerance, and all authored landmarks preserved within declared vertical tolerance. No unexplained procedural substitution. |
| P0 | Place one mesh in three cells, move one instance and toggle two mission layers. | Preview and player agree on every entity and layer. Only the moved instance changes cell. No duplicate gameplay authority. |
| P1 | Regenerate a riverside road, forest and bridge. | Unmodified cells retain their identities and content hashes. Undo restores the original. Two differently sized agents use only legal routes. |
| P1 | Reimport a modular building while another editor changes an instance. | Preserve both edits or identify the exact conflict. Interrupt publication, reopen and verify no duplicate, dangling or missing instance. |
| P1 | Paint a 2D level and replace one tile. | Confirm expected pixels, collision, trigger count and player route in the editor and installed game. |
| P2 | Traverse a large world cold and warm, teleport, save and return ten times. | No missing collision or lost persistent changes. Record p95 and p99 frame times, I/O latency, upload stalls and peak and retained memory against predeclared device budgets. |

The most useful milestone is one small valley that survives a designer's second week of revisions. Expanding its area should follow evidence that a local edit remains local and that artists can identify exactly what changed.
