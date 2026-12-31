# Tech Connector Spatial Game

This Unreal Engine runtime module plays an editable, single-player, top-down
arena. Each map stores its own rules, player, marker actors and references.
The runtime needs the module and the map. The authoring bridge, Python and model
are only needed when building or inspecting a game through Tech Connector.

## Open a generated game

1. Copy this plugin directory to `<project>/Plugins/TCSpatialGame` if absent.
   Enable **Tech Connector Spatial Game** for the project and build the
   matching Unreal Editor target. Keep the plugin enabled when reopening the map.
2. Open **Content → TechConnector → SpatialGames** and double-click the
   generated `L_…` level. Use **Play** with one local player. Click the game
   viewport to give it keyboard focus.
3. Move with **W A S D**. Touch triggers activate as you cross them. For an
   interaction, move into range and press **E**. After a win or loss, use the
   restart key shown on the HUD.

## Edit the level

Select **Player** to edit the objective, speed, timer, win condition, restart
button and ordered marker references. Its position is the spawn point. The
level uses `TCSpatialGameMode` and the pawn auto-possesses player zero. Move
markers in the editor and edit their **Marker** fields in Details. Keep every
marker in the player's list exactly once and give it a unique name.

- Arena width runs along Unreal Y and length along Unreal X. Editor transforms
  are in centimetres. Rule distances are in metres. Resizing the movement
  bounds also requires adjusting the floor mesh.
- Use `touch`, `interact` or `none` for activation. A `score` marker awards its
  points once per round. An `exit` needs the target score. The `win` and `lose`
  effects end a round immediately. A decorative marker uses `none` for both
  activation and effect.
- Touches resolve in travel order. The first win or loss ends the round. An
  interaction requires a fresh **E** press inside the region. Reaching the
  target unlocks the exit, and extra pickups still count toward the score.
  In bridge input calls, use Unreal's key name `SpaceBar` for **Space**.
- Shape choices are `cube`, `sphere` and `cylinder`. Color choices are `gold`,
  `cyan`, `red`, `green`, `purple` and `white`. Color is applied at BeginPlay.
  Contacts use horizontal distance to the marker center, independent of mesh
  size. The pawn and markers do not simulate rigid-body physics.

## Keep the arena colors consistent

For an arena-only project, open **Project Settings → Engine → Rendering →
Default Settings**. Turn off **Auto Exposure** and set **Auto Exposure Bias**
to **0**. Check the darkest floor and the brightest pickups in Play mode.
These settings keep a dark floor from brightening automatically and washing
out the markers. The equivalent entries in the project's `Config/DefaultEngine.ini`
are

```ini
[/Script/Engine.RendererSettings]
r.DefaultFeature.AutoExposure=False
r.DefaultFeature.AutoExposure.Bias=0.0
```

These are project defaults. In a project with other lighting setups, use a
level-specific post-process volume or camera exposure override instead.
Tech Connector leaves the host project's rendering settings unchanged.

An optional `environment` in the design selects a palette and border. The
builder creates non-colliding **TCSpatialSurface** boxes for the floor and
scenery. The camera fits them automatically while movement remains inside the
arena. Their colors apply at BeginPlay. The player's **Arena Palette** and
**Arena Border** describe the authored layout. Editing those fields alone
does not regenerate the boxes. To change the generated layout, build the
revised design in a new map. Existing plain-floor maps still work.

## Author and inspect through Tech Connector

With the editor bridge active and the current level saved, approve
`gameplay.create_spatial_game` with a design validated by
`tech_connector.services.spatial_game_service`. Creation refuses occupied paths.
If a run stops partway through, inspect the current level before retrying.
Use `gameplay.inspect_spatial_game` to read the saved actor settings and
`runtime.inspect_spatial_game` during Play in Editor to check actual possession,
camera, HUD, positions, material colors, active markers, score, time and result.
For generated environments, inspection compares the boxes with the planned
layout and checks live colors in PIE. `surface_count` reports the number of
boxes. Legacy maps have zero generated boxes and `surfaces_verified` is false.
An editor-only inspection cannot establish gameplay or rendering quality.
