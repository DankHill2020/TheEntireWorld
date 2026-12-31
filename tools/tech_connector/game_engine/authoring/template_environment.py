"""Material sets and render-only decoration for new Garden starters."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .game_template_catalog import GameTemplateVariant


class _StarterMaterials:
    """Declare a single asset per source, even when several actors share its maps."""

    def __init__(self, art: Path, pixel: bool):
        self.art = art
        self.pixel = pixel
        self.sources: dict[str, str] = {}
        self.texture_sets: dict[str, dict[str, Any]] = {}

    def asset(self, name: str, kind: str = "texture", *, version: int = 1) -> str:
        extension = ".obj" if kind == "mesh" else ".png"
        path = str(self.art / f"{name}_v{version}{extension}")
        self.sources[path] = kind
        return path

    def texture_set(self, name: str) -> dict[str, Any]:
        if name not in self.texture_sets:
            albedo = self.asset("platform_grass_stone_tile" if name == "meadow" else name + "_albedo")
            maps = {
                "material_source": "starter_template_art",
                "base_color_texture": albedo,
                "source_texture": albedo,
                "roughness": 1.0,
                "metallic": 0.0,
            }
            if not self.pixel:
                detail = "arid" if name == "meadow" else name
                maps["roughness_texture"] = self.asset(detail + "_rough")
                if name in {"court_inlay", "ridge", "summit", "hangar", "foundry"}:
                    maps.update(metallic_texture=self.asset(name + "_metal"), metallic=1.0)
                if name not in {"ridge", "summit"}:
                    maps.update(normal_texture=self.asset(detail + "_normal"), surface_role="tile")
            self.texture_sets[name] = maps
        return self.texture_sets[name]

    def prop(self, mesh: str, tint: tuple[float, float, float] = (1.0, 1.0, 1.0)) -> dict[str, Any]:
        palette = mesh.split("_", 1)[0]
        render = dict(self.texture_set(palette), mesh=self.asset(mesh, "mesh"), base_color=list(tint))
        if mesh in _LUMINOUS:
            render["emission_texture"] = self.asset(palette + "_glow")
        return render

    def register(self, world: dict[str, Any]) -> None:
        assets = world.setdefault("assets", [])
        existing = {row["source"] for row in assets}
        assets.extend({"type": kind, "source": path} for path, kind in self.sources.items() if path not in existing)


_LUMINOUS = {
    "summit_midnight", "summit_apron", "summit_orb",
    "ridge_beacon", "ridge_lift", "summit_baffle", "summit_guard", "summit_gallery", "summit_marker", "summit_starport",
    "summit_coupe", "summit_chassis", "summit_gate", "summit_refinery", "summit_district", "summit_dusk", "summit_rover",
}


def add_courtyard_art(world: dict[str, Any], art: Path, *, pixel: bool) -> None:
    """Dress a new level without changing collision geometry or gameplay transforms."""
    materials = _StarterMaterials(art, pixel)
    asset, texture_set, prop = materials.asset, materials.texture_set, materials.prop

    graphic = world["rendering"].get("lighting_model") == "toon"
    if not pixel:
        for actor in world["entities"]:
            render = actor.get("render", {})
            if render.get("mesh") != "builtin:cube":
                continue
            role = actor.get("role")
            if role == "walkable_surface":
                if render.get("surface_role") == "paving":
                    # Toon lighting uses the full diffuse color in direct sun.
                    tint = [0.11, 0.20, 0.24] if graphic else [0.47, 0.55, 0.59]
                    render.update(texture_set("court_stone"), base_color=tint)
                elif render.get("surface_role") == "incline":
                    render.update(texture_set("court_inlay"), base_color=[1.0, 0.95, 0.89])
                else:
                    # Keep higher landings brighter and easier to read in shadow.
                    y = min(1.0, max(0.0, actor["transform"]["position"][1] / 1.5))
                    render.update(prop("ridge_plinth", (0.61 + 0.34 * y, 0.83 + 0.17 * y, 1.0)))
            elif role == "environment_architecture":
                finish = render.get("surface_role")
                if finish in {"trim", "pier", "garden", "landing"}:
                    render.update(prop("ridge_" + finish))
                elif finish == "brass":
                    render.update(prop("ridge_trim", (1.0, 0.79, 0.41)))
                else:
                    render.update(texture_set("court_stone"), base_color=[0.90, 0.80, 0.67])
            elif role == "platforming_obstacle":
                # A bright rim and a recessed thruster make unsupported
                # platforms distinguishable from solid stone stairs.
                render.update(prop("ridge_lift", (0.54, 0.80, 0.97)))
            elif role == "enemy":
                render.update(prop("ridge_sentinel"))

    # Scenery lives outside the playable ground. Each colour layer is independently
    # movable in the editor. No per-tree actors or simulation objects are needed.
    layers = (
        ("MountainRange", "ridge_horizon", [0, 0, 0], [1.0, 1.0, 1.0]),
        ("Aqueduct", "ridge_arcade", [-14, 0, 59], [2.15, 1.72, 2.0]),
        ("CypressGrove", "ridge_grove", [0, 0, 52], [2.53, 1.78, 0.72]),
    )
    low_detail = pixel or world["rendering"].get("quality_profile") in {"low_spec", "performance"}
    for index, (label, name, position, scale) in enumerate(layers):
        if low_detail:
            # The pixel sky supplies the mountains. Keep a low foreground profile.
            radius = 90 - 9 * index
            position = [0, 0, 0]
            scale = [radius, (6 if pixel else 17) - 2 * index, radius]
            tint = (0.24 - 0.08 * index, 0.43 - 0.10 * index, 0.52 - 0.10 * index)
            render = {"mesh": asset("ridge_silhouette", "mesh"), "base_color": list(tint)}
        else:
            tint = (0.53, 1.0, 0.63) if name == "ridge_grove" else (1.0, 1.0, 1.0)
            if graphic:
                tint = ((0.25, 0.49, 0.72), (0.50, 0.64, 0.70), (0.36, 0.86, 0.61))[index]
            render = prop(name, tint)
        world["entities"].append({
            "name": label, "role": "scenery",
            "transform": {"position": position, "scale": scale},
            "render": dict(render, casts_shadow=False),
        })
    _dress_props(world["entities"], materials, "court_stone")
    materials.register(world)


def _surface_material(recipe: GameTemplateVariant) -> str:
    if recipe.camera_mode == "side":
        return "meadow"
    if recipe.movement_mode == "vehicle":
        return "arid" if "offroad_terrain" in recipe.features else "tarmac"
    if "horror_lighting" in recipe.features:
        return "foundry"
    if recipe.camera_mode in {"top_down", "first_person", "fighting"}:
        return "hangar"
    return "court_stone"


def _dress_pixel_surfaces(entities, materials: _StarterMaterials, theme: str) -> None:
    """Use indexed, repeating tiles and preserve contrast between platforms and collectibles."""
    for actor in entities:
        render = actor.get("render", {})
        role = actor.get("role")
        if role == "pickup" and actor.get("pickup_value") and render.get("mesh") in {"builtin:cube", "builtin:sphere"}:
            render.update(mesh=materials.asset("pixel_sun_token", "mesh"), shading_model="unlit",
                          base_color=[0.08, 0.018, 0.0], emission_texture=materials.asset("pixel_sun_token"),
                          casts_shadow=False, metallic=0.0)
            continue
        if render.get("mesh") != "builtin:cube":
            continue
        tile = theme
        if role == "walkable_surface" and theme == "moss":
            tint = [0.95, 0.76, 0.31]
        elif role == "drop_through_platform":
            tile, tint = "panel", [0.55, 1.0, 1.0]
        elif role == "platforming_obstacle":
            tile, tint = "slate", [0.95, 0.56, 0.39]
        elif role in {
            "walkable_surface", "environment_architecture", "environment_prop", "automatic_door",
            "navigation_obstacle", "offroad_obstacle", "stage_boundary", "stage_backdrop",
        }:
            tint = [min(1.0, value * 1.8) for value in render["base_color"]]
        else:
            continue
        texture = materials.asset("pixel_" + tile + "_tile")
        render.update(surface_role="pixel_tile", base_color_texture=texture, source_texture=texture,
                      material_source="starter_template_art", base_color=tint)


_PROP_MESHES = {
    "interactive_prop": "ridge_crate", "navigation_target": "summit_marker", "jump_pad": "summit_marker",
    "navigation_obstacle": "summit_baffle", "automatic_door": "summit_baffle", "enemy": "summit_guard",
    "strategy_unit": "summit_rover", "player_vehicle": "summit_coupe", "race_checkpoint": "summit_gate",
    "course_finish": "summit_gate", "xr_table": "ridge_plinth",
    "offroad_obstacle": "summit_boulder", "health_pickup": "summit_medkit", "ammo_pickup": "summit_ammo",
    "weapon_pickup": "summit_launcher", "stage_boundary": "ridge_pier", "grabbable": "ridge_crate",
    "ar_placeable": "ridge_sentinel", "platforming_obstacle": "summit_moss",
    "drop_through_platform": "ridge_plinth", "interactable": "summit_baffle",
}


_ITEM_ART = {"sword": "ridge_sword", "throwable": "summit_orb", "shield": "ridge_shield"}


def _finish_coupe(actor, materials: _StarterMaterials) -> list[dict[str, Any]]:
    """Bind separate paint, trim and glazing without changing gameplay or wheel bindings."""
    from ..assets.material_asset_service import HARD_SURFACE_PRESETS, material_finish

    def part(name):
        if materials.pixel:
            # The original low-poly mesh split at its existing atlas boundaries.
            return materials.prop(f"summit_pixel_{name}")
        mesh = materials.asset(f"summit_{name}", "mesh", version=2)
        if name == "glass":
            return dict(material_finish(HARD_SURFACE_PRESETS["tinted_glass"]), mesh=mesh, casts_shadow=False)
        return dict(materials.texture_set("summit"), mesh=mesh, base_color=[1., 1., 1.])

    paint = part("chassis")
    if not materials.pixel:
        paint.update(material_finish(HARD_SURFACE_PRESETS["car_paint"], preserve_maps=True))
    actor["render"].update(paint)
    trim = part("trim")
    trim.update(emission_texture=materials.asset("summit_glow"), shading_model="pbr")
    glass = part("glass")
    owner = actor["name"]
    return [{
        "name": f"{owner}.{name}", "role": "vehicle_surface", "owner": owner,
        "attachment": {"parent": owner, "inherit_rotation": True},
        "transform": {key: list(value) for key, value in actor.get("transform", {}).items()
                      if key in ("position", "rotation", "scale")},
        "render": render,
    } for name, render in (("Trim", trim), ("Glass", glass))]


def _dress_props(entities, materials: _StarterMaterials, surface: str) -> None:
    """Finish unbound gameplay pieces in every environment and display style."""
    components = []
    for actor in entities:
        render = actor.get("render", {})
        role = actor.get("role")
        if render.get("mesh") not in {"builtin:cube", "builtin:sphere"}:
            continue
        if render.get("source_texture") or render.get("base_color_texture"):
            continue
        item_mesh = _ITEM_ART.get(actor.get("item", {}).get("kind"))
        if item_mesh:
            render.update(materials.prop(item_mesh))
        elif role == "route_goal" or (role == "pickup" and actor.get("pickup_value")):
            render.update(materials.prop("ridge_beacon"), casts_shadow=False)
        elif role in {"walkable_surface", "environment_architecture", "stage_backdrop", "navigation_link", "navigation_area"} or (
            role == "offroad_obstacle" and render.get("surface_role") == "incline"
        ):
            tint = {
                "stage_backdrop": [0.08, 0.09, 0.17],
                "environment_architecture": [0.42, 0.49, 0.56],
                "navigation_link": [0.95, 0.66, 0.24],
                "navigation_area": [0.91, 0.48, 0.14],
            }.get(role, [0.75, 0.77, 0.81])
            if surface == "meadow" and role == "walkable_surface":
                tint = [0.33, 0.52, 0.55]
            elif render.get("surface_role") == "incline":
                tint = [1.0, 0.91, 0.64]
            render.update(materials.texture_set(surface), base_color=tint)
        elif role == "environment_prop" and surface == "foundry":
            render.update(materials.prop("summit_pipe"))
        elif role == "first_person_viewmodel":
            width, height, length = actor["transform"]["scale"]
            mesh = "summit_sleeve" if length > 2 * max(width, height) else "summit_glove"
            render.update(materials.prop(mesh))
        elif role in _PROP_MESHES:
            mesh = _PROP_MESHES[role]
            if role == "player_vehicle" and actor.get("create_wheel_meshes"):
                components.extend(_finish_coupe(actor, materials))
                continue
            surface_art = materials.prop(mesh)
            if role == "player_vehicle" and not materials.pixel:
                from ..assets.material_asset_service import HARD_SURFACE_PRESETS, material_finish

                surface_art.update(material_finish(HARD_SURFACE_PRESETS["car_paint"], preserve_maps=True))
            if role == "xr_table":
                surface_art.pop("base_color")
            render.update(surface_art)
    entities.extend(components)


def _add_backdrop(world, materials: _StarterMaterials, recipe: GameTemplateVariant, surface: str) -> None:
    """Place geometry away from playable volumes and leave AR backgrounds clear."""
    low_detail = materials.pixel or world["rendering"].get("quality_profile") in {"low_spec", "performance"}

    def layer(name, mesh, position=(0, 0, 0), scale=(1, 1, 1), tint=(1.0, 1.0, 1.0), *, yaw=0.0):
        transform = {"position": list(position), "scale": list(scale)}
        if yaw:
            transform["rotation"] = [0.0, yaw, 0.0]
        world["entities"].append({
            "name": name, "role": "scenery",
            "transform": transform,
            "render": dict(materials.prop(mesh, tint), casts_shadow=False),
        })

    if recipe.camera_mode == "side":
        layer("Hills", "ridge_silhouette" if low_detail else "ridge_horizon",
              scale=(64, 13, 64) if low_detail else (1, 1, 1), tint=(0.23, 0.53, 0.86))
        layer("Canopy", "summit_pines" if low_detail else "summit_islands", (7, -0.64, 11),
              tint=(0.32, 0.55, 0.67))
    elif recipe.camera_mode == "fighting":
        layer("Midnight", "summit_midnight", (0, 0, 12))
        layer("LightStrips", "summit_apron")
        layer("NeonSkyline", "summit_district", (0, 0, 3.94))
        layer("NeonSun", "summit_dusk", (0, 3.4, 4.22))
    elif recipe.movement_mode == "vehicle":
        layer("Canyon", "summit_mesas", (0, 0, 9), (1.1, 1.0, 1.32))
        if surface != "arid":
            layer("Grandstands", "summit_speedway", (0, 0, 1), (1, 1, 1.34))
    elif surface == "foundry":
        layer("PowerConduits", "summit_refinery")
    elif recipe.movement_mode == "vr":
        # Leave the central teleport lane between the gallery's fourteen columns.
        layer("Gallery", "summit_gallery", yaw=180.0 / 14)
        layer("LandingZone", "summit_inlay", scale=(0.61, 1, 0.61))
    elif recipe.camera_mode == "top_down":
        layer("DeploymentZone", "summit_inlay")
    elif "weapons" in recipe.features:
        layer("LaunchPad", "summit_inlay", (0, 0, 6))
        layer("OrbitalDocks", "summit_starport")


def add_starter_art(world: dict[str, Any], art: Path, recipe: GameTemplateVariant, *, courtyard: bool) -> None:
    """Bind starter materials only at creation. Existing projects retain their own art."""
    pixel = world["rendering"].get("render_look") in {"pixel_8bit", "pixel_16bit"}
    materials = _StarterMaterials(art, pixel)
    surface = _surface_material(recipe)
    if pixel:
        theme = "moss" if recipe.camera_mode == "side" else (
            "panel" if surface in {"foundry", "hangar"} and not courtyard else "slate"
        )
        _dress_pixel_surfaces(world["entities"], materials, theme)
    if courtyard:
        add_courtyard_art(world, art, pixel=pixel)
    else:
        _dress_props(world["entities"], materials, surface)
        _add_backdrop(world, materials, recipe, surface)
    materials.register(world)
