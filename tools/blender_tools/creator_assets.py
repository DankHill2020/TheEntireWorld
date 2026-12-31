"""Editable Blender assets built from explicit sources in the current scene."""
from __future__ import annotations

import math
from array import array
from collections import OrderedDict
from hashlib import sha256


# At most eight 256x256 RGBA samples. Store source pixels, never the generated
# mesh or the writer's reported counts. A new Blender process cannot reuse them.
_RELIEF_SOURCES = OrderedDict()


def _sample_live_image(image, nx, ny):
    width, height = image.size
    pixels = array("f")
    buffer = image.pixels
    for j in range(ny):
        row = round(j * (height - 1) / (ny - 1)) * width
        for i in range(nx):
            k = 4 * (row + round(i * (width - 1) / (nx - 1)))
            pixels.extend(buffer[k:k + 4])
    return pixels


def _relief_identity(image, nx, ny, pixels=None):
    live = pixels if pixels is not None else _sample_live_image(image, nx, ny)
    return (image.session_uid, image.source, tuple(image.size), image.is_dirty,
            image.colorspace_settings.name, image.filepath, sha256(live).digest())


def _image_shader_matches(material, image):
    if not material or not material.use_nodes:
        return False

    def upstream(node, socket, output):
        if not node or node.mute:
            return None
        links = node.inputs[socket].links
        if len(links) != 1 or not links[0].is_valid or links[0].from_socket.name != output:
            return None
        return links[0].from_node

    outputs = [n for n in material.node_tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output]
    shader = upstream(outputs[0], "Surface", "BSDF") if len(outputs) == 1 else None
    tex = upstream(shader, "Base Color", "Color") if shader and shader.type == "BSDF_PRINCIPLED" else None
    return bool(tex and not tex.mute and tex.type == "TEX_IMAGE" and tex.image == image
                and not tex.inputs["Vector"].links)


def inspect_image_relief(image_name, object_name, resolution=64, depth=0.2, alpha_threshold=0.0,
                         solid_thickness=0.0) -> dict:
    """Reconstruct the expected surface from the pre-write image and inspect all live mesh loops."""
    import bpy
    source = _RELIEF_SOURCES.get((image_name, object_name))
    image = bpy.data.images.get(image_name)
    obj = bpy.context.scene.objects.get(object_name)
    if not source or not image or not obj or obj.type != "MESH":
        raise ValueError("Image source snapshot or relief target is missing")
    identity, raw = source
    w, h = image.size
    nx, ny = (max(2, round(resolution * s / max(w, h))) for s in (w, h))
    if identity != _relief_identity(image, nx, ny) or len(raw) != 16 * nx * ny:
        raise ValueError("Image changed since relief authoring")
    rgba = memoryview(raw).cast("f")
    quads = []
    for row in range(ny - 1):
        for col in range(nx - 1):
            v = row * nx + col
            quad = (v, v + 1, v + 1 + nx, v + nx)
            if min(rgba[4 * i + 3] for i in quad) >= alpha_threshold:
                quads.append(quad)
    indices = sorted({i for quad in quads for i in quad})
    mesh = obj.data
    if not quads or len(mesh.vertices) != len(indices) or len(mesh.polygons) != len(quads):
        raise ValueError("Relief topology differs from the image mask")
    uv = [(i % nx / (nx - 1), i // nx / (ny - 1)) for i in indices]

    def close(a, b):
        return len(a) == len(b) and all(math.isclose(x, y, abs_tol=1e-6, rel_tol=1e-6) for x, y in zip(a, b))

    errors = 0
    for vertex, i, (u, v) in zip(mesh.vertices, indices, uv):
        z = depth * sum(c * rgba[4 * i + j] for j, c in enumerate((.2126, .7152, .0722)))
        errors += not close(vertex.co, ((u - .5) * w / max(w, h), (v - .5) * h / max(w, h), z))
    for face, quad in zip(mesh.polygons, quads):
        errors += tuple(indices[i] for i in face.vertices) != quad or face.material_index != 0
    layer = mesh.uv_layers.active
    if not layer or not layer.active_render or len(mesh.loops) != 4 * len(quads):
        raise ValueError("The image UV layer is missing or inactive")
    for loop in mesh.loops:
        errors += not close(layer.data[loop.index].uv, uv[loop.vertex_index])
    material = obj.material_slots[0].material if len(obj.material_slots) == 1 else None
    modifiers = obj.modifiers
    thickness = not modifiers if solid_thickness == 0 else (
        len(modifiers) == 1 and modifiers[0].type == "SOLIDIFY" and modifiers[0].show_viewport
        and modifiers[0].show_render and math.isclose(modifiers[0].thickness, solid_thickness, rel_tol=1e-6))
    return {"surface_errors": errors, "image_connected": _image_shader_matches(material, image),
            "thickness_matches": thickness}


def _new_name(bpy, name):
    if not name or len(name.encode("utf8")) > 55 or bpy.data.objects.get(name):
        raise ValueError("Choose an unused object name of at most 55 UTF-8 bytes")


def image_to_relief(image_name, object_name, resolution=64, depth=0.2, alpha_threshold=0.0, solid_thickness=0.0):
    """Build a UV-mapped XY relief from an already loaded image's linear luminance."""
    import bpy
    image = bpy.data.images.get(image_name)
    if not image or min(image.size) < 2:
        raise ValueError("Load a still image with at least two pixels on each axis")
    if image.source != "FILE" and image.source != "GENERATED":
        raise ValueError("Choose a single still image")
    _new_name(bpy, object_name)
    if type(resolution) is not int or not 2 <= resolution <= 256:
        raise ValueError("Choose a grid resolution of 2–256")
    if not 0 <= alpha_threshold <= 1 or not all(math.isfinite(x) and x >= 0 for x in (depth, solid_thickness)):
        raise ValueError("Choose an alpha threshold between zero and one and nonnegative dimensions")
    width, height = image.size
    nx, ny = [max(2,round(resolution * s/max(width,height))) for s in (width,height)]
    if image.is_dirty or image.source == "GENERATED":
        # Blender image copies can lose unsaved paint. Sample the live buffer directly.
        pixels = _sample_live_image(image, nx, ny)
        identity = _relief_identity(image, nx, ny, pixels)
    else:
        identity = _relief_identity(image, nx, ny)
        sample = image.copy()
        try:
            sample.scale(nx, ny)
            pixels = array("f", [0]) * (4*nx*ny)
            sample.pixels.foreach_get(pixels)
        finally:
            bpy.data.images.remove(sample)
    verts, faces, uv = [], [], []
    for j in range(ny):
        for i in range(nx):
            u, v = i/(nx-1), j/(ny-1)
            k = 4*(j*nx+i)
            luma = .2126*pixels[k]+.7152*pixels[k+1]+.0722*pixels[k+2]
            verts.append(((u-.5)*width/max(width,height), (v-.5)*height/max(width,height), depth*luma))
            uv.append((u,v))
            if i and j:
                end = j*nx+i
                quad = (end-nx-1,end-nx,end,end-1)
                if all(pixels[4*v+3] >= alpha_threshold for v in quad):
                    faces.append(quad)
    if not faces:
        raise ValueError("The alpha mask contains no faces at this resolution")
    if alpha_threshold:
        used = sorted({v for quad in faces for v in quad})
        remap = {old:new for new,old in enumerate(used)}
        faces = [tuple(remap[v] for v in quad) for quad in faces]
        verts = [verts[i] for i in used]
        uv = [uv[i] for i in used]
    key = (image_name, object_name)
    _RELIEF_SOURCES[key] = (identity, pixels.tobytes())
    _RELIEF_SOURCES.move_to_end(key)
    while len(_RELIEF_SOURCES) > 8:
        _RELIEF_SOURCES.popitem(last=False)
    mesh = bpy.data.meshes.new(object_name)
    obj = mat = None
    try:
        mesh.from_pydata(verts, [], faces)
        mesh.update()
        layer = mesh.uv_layers.new()
        for loop in mesh.loops:
            layer.data[loop.index].uv = uv[loop.vertex_index]
        mat = bpy.data.materials.new(object_name+" image")
        mat.use_nodes = True
        tex = mat.node_tree.nodes.new("ShaderNodeTexImage")
        tex.image = image
        shader = mat.node_tree.nodes.get("Principled BSDF")
        mat.node_tree.links.new(tex.outputs["Color"], shader.inputs["Base Color"])
        mesh.materials.append(mat)
        obj = bpy.data.objects.new(object_name, mesh)
        bpy.context.collection.objects.link(obj)
        if solid_thickness:
            solid = obj.modifiers.new("Image thickness", "SOLIDIFY")
            solid.thickness = solid_thickness
        return {"ok":True,"object":obj.name,"vertices":len(mesh.vertices),"faces":len(mesh.polygons),
                "image":image.name,"height_range":[min(p[2] for p in verts),max(p[2] for p in verts)]}
    except Exception:
        if obj: bpy.data.objects.remove(obj,do_unlink=True)
        bpy.data.meshes.remove(mesh)
        if mat: bpy.data.materials.remove(mat)
        raise


def rig_mesh_chain(mesh_name, rig_name, bone_count=4):
    """Fit a connected deform chain along a mesh's longest local axis and bind smooth weights."""
    import bpy
    from mathutils import Vector
    mesh = bpy.context.scene.objects.get(mesh_name)
    _new_name(bpy, rig_name)
    if not mesh or mesh.type != "MESH" or mesh.mode != "OBJECT" or bpy.context.mode != "OBJECT":
        raise ValueError("Choose a mesh in Object Mode")
    if mesh.library or mesh.data.users != 1 or mesh.find_armature() or not 2 <= bone_count <= 32:
        raise ValueError("Choose an editable single-user unrigged mesh and 2–32 bones")
    vertices = mesh.data.vertices
    if not 2 <= len(vertices) <= 500000:
        raise ValueError("Supported mesh size is 2–500,000 vertices")
    lo = Vector([min(v.co[i] for v in vertices) for i in range(3)])
    hi = Vector([max(v.co[i] for v in vertices) for i in range(3)])
    axis = max(range(3), key=lambda i:hi[i]-lo[i])
    span = hi[axis]-lo[axis]
    if span < 1.e-6: raise ValueError("The mesh has zero length")
    names = [f"Chain_{i+1:02}" for i in range(bone_count)]
    if any(mesh.vertex_groups.get(n) for n in names):
        raise ValueError("Existing vertex groups already use the chain bone names")
    active, selected = bpy.context.view_layer.objects.active, list(bpy.context.selected_objects)
    if mesh.parent_type != "OBJECT" or mesh.constraints or abs(mesh.matrix_world.determinant()) < 1.e-10:
        raise ValueError("The chain needs an invertible mesh transform without constraints or bone parenting")
    old_parent = mesh.parent
    parent_inverse = mesh.matrix_parent_inverse.copy()
    world = mesh.matrix_world.copy()
    arm = bpy.data.armatures.new(rig_name)
    rig = bpy.data.objects.new(rig_name, arm)
    groups, mod = [], None
    try:
        bpy.context.collection.objects.link(rig)
        rig.parent = old_parent
        rig.matrix_world = world
        for obj in selected: obj.select_set(False)
        rig.select_set(True)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        previous = None
        for i,name in enumerate(names):
            head = (lo+hi)*.5
            head[axis] = lo[axis]+span*i/bone_count
            tail = head.copy()
            tail[axis] = lo[axis]+span*(i+1)/bone_count
            bone = arm.edit_bones.new(name)
            bone.head, bone.tail = head, tail
            if previous:
                bone.parent, bone.use_connect = previous, True
            previous = bone
        bpy.ops.object.mode_set(mode="OBJECT")
        for name in names: groups.append(mesh.vertex_groups.new(name=name))
        for v in vertices:
            t = max(0,min(bone_count-1,(v.co[axis]-lo[axis])*bone_count/span-.5))
            left = int(t)
            groups[left].add([v.index],1-(t-left),"REPLACE")
            if t > left: groups[left+1].add([v.index],t-left,"REPLACE")
        mod = mesh.modifiers.new(rig_name,"ARMATURE")
        mod.object = rig
        mesh.parent = rig
        # Keep local animation channels and the bind pose as the rig becomes the parent.
        mesh.matrix_parent_inverse = world.inverted() @ old_parent.matrix_world @ parent_inverse if old_parent else world.inverted()
        return {"ok":True,"mesh":mesh.name,"rig":rig.name,"bones":names,"weighted_vertices":len(vertices)}
    except Exception:
        mesh.parent = old_parent
        mesh.matrix_parent_inverse = parent_inverse
        if rig.mode != "OBJECT": bpy.ops.object.mode_set(mode="OBJECT")
        if mod: mesh.modifiers.remove(mod)
        for group in reversed(groups): mesh.vertex_groups.remove(group)
        bpy.data.objects.remove(rig,do_unlink=True)
        bpy.data.armatures.remove(arm)
        raise
    finally:
        for obj in bpy.context.selected_objects: obj.select_set(False)
        for obj in selected: obj.select_set(True)
        bpy.context.view_layer.objects.active = active


def animate_from_movie_track(clip_name, track_name, object_name, units_per_frame_width=1.0):
    """Create an editable XZ translation action from a real tracked marker in a Blender Movie Clip."""
    import bpy
    clip = bpy.data.movieclips.get(clip_name)
    if not clip:
        raise ValueError("Choose a loaded tracked clip")
    track = clip.tracking.objects[0].tracks.get(track_name)
    if not track or not math.isfinite(units_per_frame_width) or units_per_frame_width <= 0:
        raise ValueError("Choose a tracked marker and a positive motion scale")
    samples = [(m.frame,m.co.copy()) for m in track.markers if not m.mute]
    if len(samples)<2 or any(b[0]!=a[0]+1 for a,b in zip(samples,samples[1:])):
        raise ValueError("Track at least two consecutive frames and resolve tracking gaps first")
    width,height = clip.size
    return _key_marker_motion(object_name, track.name, samples, clip.fps, width, height, units_per_frame_width)


def apply_marker_motion(object_name, source, track, fps, image_size, units_per_frame_width=1.0):
    """Apply marker measurements decoded by Tech Connector before contacting Blender."""
    from mathutils import Vector
    samples = [(p["frame"],Vector((p["x"],p["y"]))) for p in track]
    if len(samples)<2 or any(b[0]!=a[0]+1 for a,b in zip(samples,samples[1:])):
        raise ValueError("Marker animation needs a continuous track of at least two samples")
    return _key_marker_motion(object_name,source,samples,fps,*image_size,units_per_frame_width)


def _key_marker_motion(object_name, label, samples, source_fps, width, height, units_per_frame_width):
    import bpy
    from mathutils import Vector
    obj = bpy.context.scene.objects.get(object_name)
    if not obj or obj.library or obj.parent or obj.constraints or obj.animation_data:
        raise ValueError("Choose an unparented editable object without existing animation or constraints")
    if min(width,height,source_fps)<=0 or not math.isfinite(units_per_frame_width) or units_per_frame_width <= 0:
        raise ValueError("Invalid clip dimensions, frame rate or motion scale")
    scene = bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base
    origin = obj.location.copy()
    first,ref = samples[0]
    action = None
    try:
        for source_frame,co in samples:
            frame = scene.frame_start + (source_frame-first)*fps/source_fps
            delta = co-ref
            obj.location = origin+Vector((delta.x,0,delta.y*height/width))*units_per_frame_width
            if not obj.keyframe_insert(data_path="location",frame=frame):
                raise RuntimeError("Blender rejected the location key")
            action = obj.animation_data.action
        action.name = f"{obj.name} - {label}"
        return {"ok":True,"action":action.name,"samples":len(samples),"first_source_frame":first,
                "last_source_frame":samples[-1][0],"source_fps":source_fps,"scene_fps":fps}
    except Exception:
        obj.animation_data_clear()
        if action and action.users==0: bpy.data.actions.remove(action)
        raise
    finally:
        obj.location = origin
        scene.frame_set(scene.frame_current,subframe=scene.frame_subframe)


def create_tracked_clip(video_path, clip_name, tracks, image_size, fps, source_stamp):
    """Create a new native tracked clip after all requested landmarks have been measured."""
    from pathlib import Path
    import bpy
    source = Path(video_path).stat()
    if [source.st_size,source.st_mtime_ns] != source_stamp:
        raise ValueError("Source video changed during tracking. Rerun with the current clip.")
    if not 1 <= len(clip_name.encode("utf8")) <= 55 or bpy.data.movieclips.get(clip_name):
        raise ValueError("Choose an unused clip name")
    clip = bpy.data.movieclips.load(video_path,check_existing=False)
    try:
        if tuple(clip.size)!=tuple(image_size) or abs(clip.fps-fps)>.05:
            raise ValueError("Blender and the video decoder disagree on clip dimensions or frame rate")
        clip.name = clip_name
        native = clip.tracking.objects[0].tracks
        counts = {}
        for name,samples in tracks.items():
            if len(samples)<2: raise ValueError("A track needs at least two frames")
            track = native.new(name=name,frame=samples[0]["frame"])
            for sample in samples:
                frame = sample["frame"]
                marker = track.markers.find_frame(frame,exact=True) or track.markers.insert_frame(frame)
                marker.co = (sample["x"],sample["y"])
            counts[name] = len(track.markers)
            if counts[name] != len(samples): raise RuntimeError(f"Incomplete track {name}")
        clip.use_fake_user = True
        return {"ok":True,"clip":clip.name,"fps":clip.fps,"tracks":counts}
    except Exception:
        bpy.data.movieclips.remove(clip)
        raise


def animate_chain_from_movie_tracks(clip_name, track_names, rig_name, bone_names, plane="XY"):
    """Retarget in-plane changes of direction from movie tracks to a neutral connected FK chain."""
    import bpy
    from mathutils import Quaternion, Vector

    clip = bpy.data.movieclips.get(clip_name)
    rig = bpy.context.scene.objects.get(rig_name)
    normals = {"XY": (0,0,1), "XZ": (0,-1,0), "YZ": (1,0,0)}
    if not clip or not rig or rig.type != "ARMATURE" or rig.library or rig.animation_data:
        raise ValueError("Choose a loaded clip and an editable armature without existing animation")
    if plane not in normals or not 1 <= len(bone_names) <= 32 or len(track_names) != len(bone_names)+1:
        raise ValueError("Specify a rig-local plane and one more joint track than bones")
    if len(set(track_names)) != len(track_names) or len(set(bone_names)) != len(bone_names):
        raise ValueError("Choose distinct ordered tracks and bones")
    normal = Vector(normals[plane])
    bones = [rig.pose.bones.get(name) for name in bone_names]
    for i,bone in enumerate(bones):
        if not bone or (i and (bone.parent != bones[i-1] or not bone.bone.use_connect)):
            raise ValueError("Choose a contiguous FK chain in parent-to-child order")
        if bone.constraints or any(bone.lock_rotation) or bone.lock_rotation_w or not bone.bone.use_inherit_rotation:
            raise ValueError(f"Bone {bone.name} has constrained rotation")
        basis = bone.matrix_basis
        if any(abs(basis[r][c]-int(r==c))>1.e-5 for r in range(4) for c in range(4)):
            raise ValueError(f"Start {bone.name} in its neutral pose")
        direction = (bone.bone.tail_local-bone.bone.head_local).normalized()
        if abs(direction.dot(normal))>.01:
            raise ValueError(f"Choose the rig plane containing bone {bone.name}")
    # Solve against the rest frames, including any bone roll. Undo each parent's
    # contribution so a common turn of the whole limb is applied only once.
    axes = [b.bone.matrix_local.to_quaternion().inverted() @ normal for b in bones]
    tracks = []
    for name in track_names:
        track = clip.tracking.objects[0].tracks.get(name)
        if not track: raise ValueError(f"Missing marker track {name}")
        tracks.append({m.frame: m.co.copy() for m in track.markers if not m.mute})
    frames = sorted(tracks[0])
    if (not 2 <= len(frames) <= 7200 or frames[-1]-frames[0]+1 != len(frames)
            or any(t.keys()!=tracks[0].keys() for t in tracks[1:])):
        raise ValueError("All tracks must cover the same consecutive, unmuted frames")
    width,height = clip.size
    if min(width,height,clip.fps)<=0: raise ValueError("The footage has no readable dimensions or frame rate")
    angles = []
    for frame in frames:
        row = []
        for i in range(len(bones)):
            delta = tracks[i+1][frame]-tracks[i][frame]
            x,y = delta.x*width,delta.y*height
            if math.hypot(x,y)<1: raise ValueError(f"Tracks overlap at frame {frame} on {bones[i].name}")
            row.append(math.atan2(y,x))
        angles.append(row)

    scene = bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base
    original_modes = [b.rotation_mode for b in bones]
    last = [None]*len(bones)
    action = None
    try:
        for source_frame,row in zip(frames,angles):
            parent_turn = 0.0
            dest = scene.frame_start + (source_frame-frames[0])*fps/clip.fps
            for i,bone in enumerate(bones):
                turn = row[i]-angles[0][i]
                rotation = Quaternion(axes[i],turn-parent_turn)
                if last[i] is not None: rotation.make_compatible(last[i])
                bone.rotation_mode = "QUATERNION"
                bone.rotation_quaternion = rotation
                if not bone.keyframe_insert(data_path="rotation_quaternion",frame=dest,group=bone.name):
                    raise RuntimeError(f"Could not key {bone.name}")
                action = rig.animation_data.action
                last[i],parent_turn = rotation,turn
        action.name = f"{rig.name} - {clip.name} FK"
        return {"ok":True,"action":action.name,"bones":list(bone_names),"samples":len(frames),
                "first_source_frame":frames[0],"last_source_frame":frames[-1],"plane":plane}
    except Exception:
        rig.animation_data_clear()
        if action and action.users==0: bpy.data.actions.remove(action)
        for bone,mode in zip(bones,original_modes):
            bone.rotation_quaternion = Quaternion()
            bone.rotation_mode = mode
        raise
    finally:
        scene.frame_set(scene.frame_current,subframe=scene.frame_subframe)


def inspect_mesh_chain(mesh_name: str, rig_name: str, bone_count: int = 4) -> dict:
    """Inspect the deform graph, bind geometry and each vertex's chain membership."""
    import bpy

    objects = bpy.context.scene.objects
    mesh, rig = objects.get(mesh_name), objects.get(rig_name)
    if not mesh or mesh.type != "MESH" or not rig or rig.type != "ARMATURE" or mesh.parent != rig:
        raise ValueError("The requested mesh is not parented to the requested armature")
    vertices = mesh.data.vertices
    bones = rig.data.bones
    if not vertices or not 1 <= bone_count <= 128 or len(bones) != bone_count:
        raise ValueError("Expected the reviewed bone count and nonempty geometry")
    modifiers = [m for m in mesh.modifiers if m.type == "ARMATURE"]
    connected = (len(modifiers) == 1 and modifiers[0].object == rig and modifiers[0].use_vertex_groups
                 and modifiers[0].show_viewport and modifiers[0].show_render)
    bounds = [(min(v.co[i] for v in vertices), max(v.co[i] for v in vertices)) for i in range(3)]
    axis = max(range(3), key=lambda i: bounds[i][1] - bounds[i][0])
    step = (bounds[axis][1] - bounds[axis][0]) / bone_count
    if step <= 0:
        raise ValueError("Cannot measure the chain span")
    indices, parent = {}, None
    for i in range(bone_count):
        name = f"Chain_{i + 1:02}"
        bone, group = bones.get(name), mesh.vertex_groups.get(name)
        if not bone or not group or not bone.use_deform or bone.parent != parent or (i and not bone.use_connect):
            raise ValueError("Broken chain link or vertex group: " + name)
        for point, offset in ((bone.head_local, i), (bone.tail_local, i + 1)):
            for j, (low, high) in enumerate(bounds):
                expected = low + step * offset if j == axis else (low + high) / 2
                connected &= math.isclose(point[j], expected, abs_tol=1e-5, rel_tol=1e-6)
        indices[group.index] = i
        parent = bone
    invalid = 0
    for v in vertices:
        # A linear two-bone blend must keep the vertex's center of mass on its projected span.
        sample = min(bone_count - 1, max(0, (v.co[axis] - bounds[axis][0]) / step - .5))
        weights = [(indices[g.group], g.weight) for g in v.groups if g.group in indices]
        if (not math.isclose(sum(w for _, w in weights), 1, abs_tol=1e-5)
                or any(w < 0 or (w > 1e-5 and abs(i - sample) > 1) for i, w in weights)
                or not math.isclose(sum(i * w for i, w in weights), sample, abs_tol=1e-5)):
            invalid += 1
    return {"bone_count": len(bones), "bind_matches": connected, "invalid_vertices": invalid}


def _marker_curves(obj, path, count, frames):
    from blender_tools.animation import active_action_curves

    curves = [c for c in active_action_curves(obj) if c.data_path == path]
    if len(curves) != count or sorted(c.array_index for c in curves) != list(range(count)):
        raise ValueError("Missing or ambiguous animation channels")
    for curve in curves:
        points = curve.keyframe_points
        if (curve.mute or len(points) != len(frames) or
                any(abs(point.co[0] - frame) > 1e-3 for point, frame in zip(points, frames))):
            raise ValueError("The active action is missing required frame samples")
    return sorted(curves, key=lambda c: c.array_index)


def _marker_samples(clip, names, scene):
    if not clip or min(*clip.size, clip.fps) <= 0:
        raise ValueError("Missing video dimensions or timing")
    tracks = []
    for name in names:
        track = clip.tracking.objects[0].tracks.get(name)
        if not track:
            raise ValueError("A source track is missing")
        tracks.append({m.frame: m.co for m in track.markers if not m.mute})
    source = sorted(tracks[0])
    if (len(source) < 2 or source[-1] - source[0] + 1 != len(source)
            or any(t.keys() != tracks[0].keys() for t in tracks)):
        raise ValueError("Marker tracks are discontinuous")
    ratio = scene.render.fps / scene.render.fps_base / clip.fps
    return tracks, source, [scene.frame_start + (f - source[0]) * ratio for f in source]


def inspect_marker_motion(clip_name: str, track_name: str, object_name: str,
                          units_per_frame_width: float = 1.0) -> dict:
    """Evaluate actual keyed local displacement against all unmuted marker samples."""
    import bpy

    clip = bpy.data.movieclips.get(clip_name)
    tracks, source, frames = _marker_samples(clip, [track_name], bpy.context.scene)
    return _inspect_location_keys(object_name, frames, [tracks[0][t] for t in source], clip.size, units_per_frame_width)


def _inspect_location_keys(object_name, frames, markers, image_size, units):
    import bpy

    obj = bpy.context.scene.objects.get(object_name)
    if not obj or obj.parent or obj.constraints or not math.isfinite(units) or units <= 0:
        raise ValueError("Expected a free translation target and positive motion scale")
    curves = _marker_curves(obj, "location", 3, frames)
    origin = [c.evaluate(frames[0]) for c in curves]
    bad = 0
    for frame, co in zip(frames, markers):
        expected = [(co[0] - markers[0][0]) * units, 0,
                    (co[1] - markers[0][1]) * units * image_size[1] / image_size[0]]
        if any(not math.isclose(c.evaluate(frame) - start, v, abs_tol=1e-4)
               for c, start, v in zip(curves, origin, expected)):
            bad += 1
    return {"motion_mismatches": bad, "sample_count": len(frames)}


def inspect_video_motion(object_name, track, fps, image_size, units_per_frame_width):
    """Check native F-curves against a freshly decoded source, without changing the current frame."""
    import bpy

    scene = bpy.context.scene
    if (len(track) < 2 or min(fps, *image_size) <= 0 or
            any(b["frame"] != a["frame"] + 1 for a, b in zip(track, track[1:]))):
        raise ValueError("Incomplete video timing")
    ratio = scene.render.fps / scene.render.fps_base / fps
    frames = [scene.frame_start + i * ratio for i in range(len(track))]
    coords = [(p["x"], p["y"]) for p in track]
    return _inspect_location_keys(object_name, frames, coords, image_size, units_per_frame_width)


def inspect_tracked_clip(video_path, clip_name, tracks, image_size, fps, source_stamp):
    """Compare the live clip's source and every named marker against independent decoding."""
    import bpy
    from pathlib import Path

    source = Path(video_path).stat()
    clip = bpy.data.movieclips.get(clip_name)
    if (not tracks or not clip or not clip.use_fake_user or tuple(clip.size) != tuple(image_size)
            or not math.isclose(clip.fps, fps, abs_tol=.05)
            or not Path(video_path).samefile(bpy.path.abspath(clip.filepath))
            or [source.st_size, source.st_mtime_ns] != source_stamp):
        raise ValueError("Movie Clip source or format differs from the measured video")
    native = clip.tracking.objects[0].tracks
    if len(native) != len(tracks):
        raise ValueError("Unexpected set of tracked landmarks")
    mismatches = 0
    for name, expected in tracks.items():
        actual = native.get(name)
        if not actual or len(expected) < 2 or len(actual.markers) != len(expected):
            raise ValueError("Missing or incomplete track " + name)
        for sample, marker in zip(expected, actual.markers):
            if (marker.mute or marker.frame != sample["frame"]
                    or not math.isclose(marker.co[0], sample["x"], abs_tol=1e-6)
                    or not math.isclose(marker.co[1], sample["y"], abs_tol=1e-6)):
                mismatches += 1
    return {"marker_mismatches": mismatches, "track_count": len(tracks)}


def inspect_tracked_chain(clip_name: str, track_names: list, rig_name: str, bone_names: list,
                          plane: str = "XY") -> dict:
    """Compare frame-by-frame FK rotation in rig space, including each parent's contribution."""
    import bpy
    from mathutils import Quaternion, Vector

    scene = bpy.context.scene
    rig = scene.objects.get(rig_name)
    clip = bpy.data.movieclips.get(clip_name)
    if not rig or rig.type != "ARMATURE" or not bone_names or len(track_names) != len(bone_names) + 1:
        raise ValueError("Expected a contiguous armature chain and one more track than bones")
    normal = Vector({"XY": (0, 0, 1), "XZ": (0, -1, 0), "YZ": (1, 0, 0)}[plane])
    tracks, source, frames = _marker_samples(clip, track_names, scene)
    accumulated = [Quaternion((1, 0, 0, 0)) for _ in frames]
    parent, bad = None, 0
    for i, name in enumerate(bone_names):
        bone = rig.pose.bones.get(name)
        if (not bone or bone.constraints or bone.rotation_mode != "QUATERNION"
                or (parent and (bone.parent != parent or not bone.bone.use_connect))):
            raise ValueError("Expected the exact connected FK chain")
        basis = bone.bone.matrix_local.to_quaternion()
        curves = _marker_curves(rig, bone.path_from_id("rotation_quaternion"), 4, frames)
        reference = None
        for j, (time, frame) in enumerate(zip(source, frames)):
            delta = tracks[i + 1][time] - tracks[i][time]
            x, y = delta.x * clip.size[0], delta.y * clip.size[1]
            if math.hypot(x, y) < 1:
                raise ValueError("Coincident markers")
            angle = math.atan2(y, x)
            if reference is None:
                reference = angle
            rotation = Quaternion(tuple(c.evaluate(frame) for c in curves))
            accumulated[j] = accumulated[j] @ (basis @ rotation @ basis.inverted())
            expected = Quaternion(normal, angle - reference)
            if (not math.isclose(rotation.magnitude, 1, abs_tol=1e-5)
                    or not math.isclose(abs(accumulated[j].normalized().dot(expected)), 1, abs_tol=1e-6)):
                bad += 1
        parent = bone
    return {"motion_mismatches": bad, "sample_count": len(frames)}
