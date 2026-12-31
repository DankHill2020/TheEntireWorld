"""Build an isolated, UV-mapped comparison scene and capture the actual player shader."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from .procedural_mesh_service import create_uv_sphere_mesh
from .material_assignment import _bound_maps, _resolve
from ..assets.material_asset_service import material_finish
from ..scene.federated_scene_service import FederatedSceneDocument

_LIGHTS = {
    # Direction of light travel, linear RGB, intensity, sky, ground
    "studio": ((.55, -.68, .5), (1., .94, .88), 3.1, (.27, .32, .41), (.04, .05, .07)),
    "daylight": ((-.38, -.84, .43), (1., .97, .91), 4.4, (.31, .47, .68), (.17, .15, .12)),
    "grazing": ((.94, -.24, .15), (1., .84, .68), 4.2, (.17, .19, .26), (.035, .036, .05)),
    "backlight": ((-.35, -.42, -.84), (1., .79, .59), 5., (.13, .15, .22), (.027, .031, .04)),
}


def _sphere():
    mesh = create_uv_sphere_mesh(radius=1., segments=112, rings=60)
    lines, uvs = [], []
    for x, y, z in mesh.vertices:
        lines.extend((f"v {x:.8f} {y:.8f} {z:.8f}", f"vn {x:.8f} {y:.8f} {z:.8f}"))
        uvs.append((math.atan2(x, -z) / math.tau + .5, math.asin(max(-1., min(1., y))) / math.pi + .5))
    # Keep the longitude seam on the back and avoid interpolating across a whole UV tile.
    for shift in (0, 1):
        lines.extend(f"vt {u+shift:.8f} {v:.8f}" for u, v in uvs)
    for face in mesh.faces:
        wrap = max(uvs[i][0] for i in face) - min(uvs[i][0] for i in face) > .5
        lines.append("f " + " ".join(
            f"{i+1}/{i+1+(len(uvs) if wrap and uvs[i][0]<.5 else 0)}/{i+1}" for i in reversed(face)
        ))
    return lines


def _fabric():
    # Draped sheet with smooth folds. Analytic derivatives keep the weave continuous.
    lines = []
    cols, rows = 128, 64
    for j in range(rows+1):
        for i in range(cols+1):
            u, v = i/cols, j/rows
            a, b = 17*u + 1.8*v*v, 28*u - 1.1*v
            z = .16*math.sin(a) + .065*math.sin(b)
            dx = (.16*17*math.cos(a) + .065*28*math.cos(b)) / 1.94
            dy = (.16*3.6*v*math.cos(a) - .065*1.1*math.cos(b)) / 1.96
            length = math.hypot(dx, dy, 1.)
            lines.extend((f"v {(u-.5)*1.94:.7f} {(v-.5)*1.96:.7f} {z:.7f}", f"vt {u:.7f} {v:.7f}",
                          f"vn {dx/length:.7f} {dy/length:.7f} {-1/length:.7f}"))
            if j and i:
                w = j*(cols+1)+i+1
                lines.append("f " + " ".join(f"{k}/{k}/{k}" for k in (w-cols-2, w-1, w, w-cols-1)))
    return lines


def _plane(horizontal=False):
    # Use the entire UV tile. Upright cards have their origin at bottom left in OBJ.
    vertices = ((-1, -.99, 0), (1, -.99, 0), (1, .99, 0), (-1, .99, 0))
    lines = [f"v {x} {0 if horizontal else y} {y if horizontal else z}" for x, y, z in vertices]
    lines.extend(("vt 0 0", "vt 1 0", "vt 1 1", "vt 0 1",
                  "vn 0 1 0" if horizontal else "vn 0 0 -1", "f 1/1/1 4/4/1 3/3/1 2/2/1"))
    return lines


def preview_scene(folder: Path, finishes: list[dict], lighting: str, mesh: str):
    shapes = {"sphere": _sphere, "fabric": _fabric, "plane": _plane, "pool": lambda: _plane(True)}
    if lighting not in _LIGHTS or mesh not in shapes:
        raise ValueError("Select sphere, fabric, plane or pool with studio, daylight, grazing or backlight.")
    path = folder / "swatch.obj"
    lines = shapes[mesh]()
    path.write_text("\n".join(lines)+"\n", encoding="ascii")
    direction, color, power, sky, ground = _LIGHTS[lighting]
    count = len(finishes)
    distance = (3.22, 3.42, 4.48)[count-1]
    horizontal = mesh == "pool"
    height = .14 if horizontal else 1.
    eye = [0, height + .71*distance, -.72*distance] if horizontal else [0, 1.42, -distance]
    entities = [
        dict(name="Camera", transform={"position": eye},
             camera=dict(active=True, field_of_view=(43., 46., 49.)[count-1], look_at=[0, height, 0])),
        dict(name="Sun", role="directional_light",
             light=dict(direction=direction, color=color, intensity=power, casts_shadow=True,
                        angular_radius_degrees=2.8)),
    ]
    for name, pos, scale in (("Floor", [0, -.1, 0], [22, .2, 22]), ("Wall", [0, 2.5, 3], [22, 8, .2])):
        entities.append(dict(name=name, transform=dict(position=pos, scale=scale),
                             render=dict(mesh="builtin:cube", base_color=[.077, .088, .112],
                                         roughness=.72, casts_shadow=False)))
    for index, finish in enumerate(finishes):
        position = [(index-(count-1)*.5)*2.15, height, 0.]
        if horizontal:
            # Inlaid lines behind the surface make transparency and distortion visible.
            for row in range(-3, 4):
                entities.append(dict(name=f"Inlay{index}_{row}",
                                     transform=dict(position=[position[0], .01, row*.28], scale=[2., .02, .023]),
                                     render=dict(mesh="builtin:cube", base_color=[.43, .46, .41], casts_shadow=False)))
        entities.append(dict(name=f"Surface{index}", transform=dict(position=position),
                             render=dict(mesh=str(path), **finish)))
    rendering = dict(lighting_model="physically_based", sky_lighting=True, lighting_profile="studio_softbox",
                     reflection_strength=1.15, dynamic_resolution=False, atmosphere_enabled=False,
                     dynamic_diffuse_gi=False, exposure=.91, sky_color=list(sky), ground_color=list(ground),
                     horizon_color=[.65,.71,.78], bloom_intensity=0., cloud_coverage=0., distance_fog=0.,
                     contact_occlusion=.62)
    return FederatedSceneDocument(name="Surface comparison", scene_id="surface-preview",
                                  metadata={"runtime_world": dict(entities=entities, rendering=rendering)})


def _store_preview(output: Path, payload: bytes) -> tuple[Path, str]:
    """Publish an immutable frame. Only expire intact images this cache created."""
    from ..assets.asset_database_service import _file_hash

    digest = hashlib.sha256(payload).hexdigest()
    target = output / f"garden-{digest}.png"
    try:
        with target.open("xb") as stream:
            stream.write(payload)
    except FileExistsError:
        if target.is_symlink() or not target.is_file() or _file_hash(target) != digest:
            raise ValueError("The cached preview has been edited. Move it before rendering again.")
    # Rendering can finish concurrently in another editor. Never evict the
    # current frame or an image with user edits. Skip files still in use.
    candidates = []
    for file in output.glob("garden-*.png"):
        if file == target or len(file.stem) != 71 or file.is_symlink():
            continue
        try:
            stat = file.stat()
        except FileNotFoundError:
            continue
        candidates.append((stat.st_mtime_ns, stat.st_size, file))
    size = len(payload)
    for index, (_, length, file) in enumerate(sorted(candidates, reverse=True), 1):
        size += length
        if index >= 32 or size > 64 * 1024 * 1024:
            try:
                if file.is_file() and not file.is_symlink() and _file_hash(file) == file.stem[7:]:
                    file.unlink()
            except (FileNotFoundError, PermissionError):
                continue
    return target, digest


def render_material_preview(api, asset_ids, lighting, mesh, *, renderer=None):
    from PIL import Image
    from .playable_level_service import run_native_replay, encode_replay_inputs
    from ..runtime.tc_player_build_service import _resolve_player_executable, compile_tcscene_for_runtime

    if not isinstance(asset_ids, (list, tuple)) or not 1 <= len(asset_ids) <= 3:
        raise ValueError("Choose one to three saved materials or instances.")
    player = _resolve_player_executable(None)
    finishes, revisions, textures = [], [], []
    for asset_id in asset_ids:
        resolution, properties = _resolve(api, asset_id)
        revisions.append(resolution.fingerprint)
        finishes.append(dict(material_finish(properties), **_bound_maps(api, properties, textures)))
    root = Path(api.project_root).resolve()
    with TemporaryDirectory(prefix=".tc_preview_", dir=root) as work:
        folder = Path(work)
        doc = preview_scene(folder, finishes, lighting, mesh)
        manifest = folder / "preview.tcruntime"
        compile_tcscene_for_runtime(folder / "preview.tcscene", manifest, _document=doc, _blobs={})
        frames = 12
        lines, count = encode_replay_inputs([dict(frames=frames)])
        capture = folder / "run"
        replay = run_native_replay(
            player, manifest, folder, lines, count, trace_events=True, level_asset_id="surface-preview",
            qualification=True, render_evidence=capture, capture_every=frames, renderer=renderer,
        )
        timing = replay["review"]["timing"]
        image = capture / f"frame_{frames:06d}.png"
        with Image.open(image) as pixels:
            if pixels.format != "PNG" or not any(a < b for a, b in pixels.convert("RGB").getextrema()):
                raise RuntimeError("The renderer returned an empty material frame.")
            size = list(pixels.size)
        if any(api.materials.resolve(key).fingerprint != digest for key, digest in zip(asset_ids, revisions)):
            raise ValueError("The material changed while rendering. Render the saved revision again.")
        from ..assets.asset_database_service import _file_hash
        if any(_file_hash(item.source_path) != item.content_hash for item in textures):
            raise ValueError("An image map changed during rendering.")
        payload = image.read_bytes()
        output = root / ".tech_connector" / "material_previews"
        if not output.resolve().is_relative_to(root):
            raise ValueError("Choose a project-local preview directory.")
        output.mkdir(parents=True, exist_ok=True)
        target, digest = _store_preview(output, payload)
    return dict(image=str(target), image_sha256=digest, lighting=lighting, mesh=mesh, size=size,
                renderer=timing["renderer"], adapter=timing["adapters"][0],
                materials=revisions, verified=True, verification="native_capture_and_source_revision")
