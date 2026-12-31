"""Apply approved Live Link transform updates to explicitly enabled editor sessions."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from threading import RLock
from typing import Any

from tech_connector.bridges.session_discovery import parse_session_output
from tech_connector.bridges.session_preferences import preferred_session_port

logger = logging.getLogger(__name__)


@dataclass
class TransformEnvelope:
    """3D Transform and Component payload exchanged across Live Link bridges."""

    object_name: str
    position: tuple[float, float, float] = (0.0, 0.0, 0.0)
    rotation: tuple[float, float, float] = (0.0, 0.0, 0.0)  # Euler angles in degrees
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0)
    camera_fov: float | None = None
    focal_length_mm: float | None = None
    light_intensity: float | None = None
    light_color_hex: str | None = None
    extra_attributes: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "object_name": self.object_name,
            "position": list(self.position),
            "rotation": list(self.rotation),
            "scale": list(self.scale),
            "camera_fov": self.camera_fov,
            "focal_length_mm": self.focal_length_mm,
            "light_intensity": self.light_intensity,
            "light_color_hex": self.light_color_hex,
            "extra_attributes": self.extra_attributes,
        }


# Run the same read-only identity query on connection and immediately before
# each write. A reopened project on a reused port must not inherit the link.
_SCENE_QUERIES = {
    "maya": """import maya.cmds as cmds
scene = [cmds.file(q=True, sceneName=True) or ""]""",
    "blender": """import bpy
scene = [bpy.data.filepath or "", bpy.context.scene.name]""",
    "houdini": """import hou
scene = [hou.hipFile.path()]""",
    "motionbuilder": """from pyfbsdk import FBApplication, FBSystem, FBModel, FBVector3d
scene = [str(FBApplication().FBXFileName or "")]""",
    "unreal": """import unreal
scene = [unreal.Paths.get_project_file_path(), unreal.EditorLevelLibrary.get_editor_world().get_path_name()]""",
}

# Keep the original coordinate conventions. Each adapter must read back the
# values from the edited object. A transport acknowledgement is insufficient.
_TRANSFORMS = {
    "maya": """
matches = [path for path in (cmds.ls(name, long=True, objectsOnly=True) or [])
           if name in (path, path.rsplit("|", 1)[-1])]
if len(matches) != 1:
    raise ValueError("Expected one matching Maya object")
channels = [matches[0] + "." + attr for attr in ("translate", "rotate", "scale")]
if not all(cmds.getAttr(path, settable=True) for path in channels):
    raise ValueError("The Maya transform is locked or driven")
for path, values in zip(channels, (position, rotation, scale)):
    cmds.setAttr(path, *values, type="double3")
observed = [cmds.getAttr(path)[0] for path in channels]
""",
    "blender": """
import math
obj = bpy.context.scene.objects.get(name)
if obj is None:
    raise ValueError("Object missing from active Blender scene")
if obj.rotation_mode in ("QUATERNION", "AXIS_ANGLE"):
    raise ValueError("Live Link requires an Euler rotation mode")
obj.location = position
obj.rotation_euler = tuple(map(math.radians, rotation))
obj.scale = scale
observed = [list(obj.location), list(map(math.degrees, obj.rotation_euler)), list(obj.scale)]
""",
    "houdini": """
path = name if name.startswith("/obj/") else "/obj/" + name
if any(part in ("", ".", "..") for part in path[5:].split("/")):
    raise ValueError("Expected a node under /obj")
node = hou.node(path)
if node is None:
    raise ValueError("Houdini object not found")
channels = [node.parmTuple(attr) for attr in ("t", "r", "s")]
if not all(channels):
    raise ValueError("Houdini node has no complete transform")
for channel, values in zip(channels, (position, rotation, scale)):
    channel.set(values)
observed = [channel.eval() for channel in channels]
""",
    "motionbuilder": """
models = [m for m in FBSystem().Scene.Components
          if isinstance(m, FBModel) and name in (m.Name, m.LongName)]
if len(models) != 1:
    raise ValueError("Expected one matching MotionBuilder model")
model = models[0]
model.Translation = FBVector3d(*position)
model.Rotation = FBVector3d(*rotation)
model.Scaling = FBVector3d(*scale)
observed = [[v[i] for i in range(3)] for v in (model.Translation, model.Rotation, model.Scaling)]
""",
    "unreal": """
actors = [a for a in unreal.EditorLevelLibrary.get_all_level_actors()
          if name in (a.get_actor_label(), a.get_path_name())]
if len(actors) != 1:
    raise ValueError("Expected one matching level actor")
actor = actors[0]
actor.set_actor_location(unreal.Vector(*position), False, False)
actor.set_actor_rotation(unreal.Rotator(roll=rotation[0], pitch=rotation[1], yaw=rotation[2]), False)
actor.set_actor_scale3d(unreal.Vector(*scale))
t, r, s = actor.get_actor_location(), actor.get_actor_rotation(), actor.get_actor_scale3d()
observed = [[t.x, t.y, t.z], [r.roll, r.pitch, r.yaw], [s.x, s.y, s.z]]
""",
}


def _host_name(name: str) -> str:
    key = name.lower().strip()
    return "unreal" if key == "ue5" else key


def _vector(values) -> tuple[float, float, float]:
    if not isinstance(values, (tuple, list)) or len(values) != 3:
        raise ValueError("Each transform vector needs exactly three numbers.")
    if any(isinstance(value, bool) for value in values):
        raise ValueError("Transform values must be numbers.")
    x, y, z = map(float, values)
    if not all(map(math.isfinite, (x, y, z))):
        raise ValueError("Transform values must be finite.")
    return x, y, z


def _verify_transform(result: dict, expected: tuple) -> None:
    observed = result.get("observed")
    if not isinstance(observed, list) or len(observed) != 3:
        raise ValueError("The editor returned no transform readback.")
    for index, (vector, requested) in enumerate(zip(observed, expected)):
        for actual, wanted in zip(_vector(vector), requested):
            if index == 1:
                # Editor Euler angles may wrap around the ±180 degree boundary.
                actual = math.remainder(actual - wanted, 360)
                wanted = 0.0
            if not math.isclose(actual, wanted, rel_tol=1e-6, abs_tol=1e-4):
                raise ValueError("The editor transform did not match the requested values.")


@dataclass
class _EditorLink:
    host: str
    port: int
    bridge: Any
    identity: dict = field(default_factory=dict)

    def run_python(self, source: str) -> dict:
        if self.host == "unreal":
            reply = self.bridge.execute_python(source, timeout=5, reset_globals=True)
            if reply.get("ok") is not True or reply.get("python_ok") is False:
                raise RuntimeError(reply.get("error") or "Unreal rejected the transform request.")
            return parse_session_output(reply.get("data"))
        ok, response = self.bridge.execute_on_port(source, port=self.port, timeout=5)
        if not ok:
            raise RuntimeError(response)
        return parse_session_output(response)

    def inspect_session(self) -> None:
        if self.host == "unity":
            info = self.bridge.session_info(port=self.port)
            if info.get("ok") is not True or info.get("active_port") != self.port:
                raise RuntimeError(info.get("error") or "Unexpected Unity session.")
            if not info.get("process_id") or not info.get("scene_handle") or "scene" not in info:
                raise RuntimeError("Reload the Unity editor bridge to enable Live Link.")
            self.identity = {
                "expected_process_id": info["process_id"],
                "expected_scene_handle": info["scene_handle"],
                "source_path": info["scene"],
            }
            return
        info = self.run_python(self._probe() + "\nprint(json.dumps(identity))")
        if not info.get("pid") or not isinstance(info.get("scene"), list) or not info["scene"]:
            raise RuntimeError("The editor did not identify the active scene.")
        self.identity = {"pid": info["pid"], "scene": info["scene"]}

    def _probe(self) -> str:
        return (
            "import json, os\n" + _SCENE_QUERIES[self.host]
            + "\nidentity = {'pid': os.getpid(), 'scene': scene}\n"
        )

    def apply(self, name: str, vectors: tuple) -> None:
        position, rotation, scale = vectors
        if self.host == "unity":
            ok, raw = self.bridge.execute_command(
                "scene.live_link_transform",
                {**self.identity, "gameobject_name": name, "position": position,
                 "rotation": rotation, "scale": scale},
                port=self.port, timeout=5,
            )
            if not ok:
                raise RuntimeError(raw)
            result = parse_session_output(raw)
            if (result.get("verified") is not True or result.get("name") != name
                    or result.get("scene_handle") != self.identity["expected_scene_handle"]):
                raise RuntimeError("Unity did not confirm the requested transform.")
            return

        source = (
            self._probe()
            + f"if identity != {self.identity!r}:\n"
            + "    raise RuntimeError('The editor or scene changed. Reconnect Live Link.')\n"
            + f"name = {name!r}\nposition, rotation, scale = {vectors!r}\n"
            + _TRANSFORMS[self.host]
            + "\nprint(json.dumps({'name': name, 'observed': observed}))"
        )
        result = self.run_python(source)
        if result.get("name") != name:
            raise RuntimeError("The editor did not confirm the requested object.")
        _verify_transform(result, vectors)


def _connect(host: str, preferred: int | None) -> _EditorLink:
    from tech_connector.game_engine.integration.dcc_host_qualification_service import bridge_for_host

    if host != "unity" and host not in _SCENE_QUERIES:
        raise ValueError(f"Unsupported Live Link host {host!r}.")
    bridge = bridge_for_host(host)
    ports = bridge.find_ports()
    if preferred:
        if preferred not in ports:
            raise ConnectionError("The chosen editor session is unavailable.")
        port = preferred
    elif len(ports) == 1:
        port = ports[0]
    elif not ports:
        raise ConnectionError("No active editor bridge.")
    else:
        raise RuntimeError("Choose an editor session before starting Live Link.")
    if host == "unreal":
        bridge = type(bridge)(forced_port=port)
    link = _EditorLink(host, port, bridge)
    link.inspect_session()
    return link


class LiveLinkTransformService:
    """Bind each enabled target to one editor and scene until explicitly disconnected."""

    _instance: "LiveLinkTransformService" | None = None

    @classmethod
    def get_instance(cls) -> "LiveLinkTransformService":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self):
        self.active_targets: set[str] = set()
        self._links: dict[str, _EditorLink] = {}
        self._lock = RLock()

    def enable_target(self, app_name: str, enabled: bool = True):
        app_key = _host_name(app_name)
        with self._lock:
            if enabled:
                self.active_targets.add(app_key)
            else:
                self.active_targets.discard(app_key)
                self._links.pop(app_key, None)

    def broadcast_transform(self, envelope: TransformEnvelope, source_app: str = "studio"):
        """Send once per target and surface partial failures without replaying successful edits."""
        name = str(envelope.object_name) if isinstance(envelope.object_name, str) else ""
        if not name.strip() or "\0" in name:
            raise ValueError("Live Link needs an object name.")
        vectors = tuple(_vector(v) for v in (envelope.position, envelope.rotation, envelope.scale))
        with self._lock:
            targets = sorted(self.active_targets - {_host_name(source_app)})
            if not targets:
                raise RuntimeError("Enable a destination editor for Live Link first.")
            errors, applied = {}, []
            for host in targets:
                try:
                    preferred = preferred_session_port(host)
                    link = self._links.get(host)
                    if link is None:
                        link = self._links[host] = _connect(host, preferred)
                    elif preferred and preferred != link.port:
                        raise RuntimeError("The preferred editor changed. Reconnect Live Link.")
                    link.apply(name, vectors)
                except Exception as exc:
                    # Isolate host-specific errors, including those raised by plug-ins.
                    errors[host] = str(exc) or type(exc).__name__
                    logger.debug("Live Link transform failed for %s: %s", host, errors[host])
                else:
                    applied.append(host)
        return {"applied": applied, "errors": errors}


transform_livelink = LiveLinkTransformService.get_instance()
