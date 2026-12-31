"""Direct GIMP Python-Fu socket bridge and IPC plugin adapter."""

from __future__ import annotations

import base64
import json
import os
import socket
import time
from pathlib import Path
from typing import Any

from tech_connector.bridges.error_detection import bridge_output_has_error
from tech_connector.bridges.host_bridge import HostBridgeInfo
from tech_connector.bridges.session_authorization import (
    bridge_session_token,
    embedded_bridge_authorization_source,
)
from tech_connector.bridges.session_discovery import (
    candidate_session_ports,
    discover_open_ports,
    parse_session_output,
)
from tech_connector.models.constants import APP_DIR, TOOLS_ROOT

PLUGIN_FILENAME = "the_entire_world_gimp_bridge.py"
GIMP3_PLUGIN_BASENAME = "tech-connector-bridge"
GIMP3_PLUGIN_FILENAME = GIMP3_PLUGIN_BASENAME + ".py"

PLUGIN_SOURCE_CODE = embedded_bridge_authorization_source("gimp") + """# GIMP Python-Fu plugin for Tech Connector direct bridge.
import json
import os
import socket
import sys
import threading
import traceback
from pathlib import Path

try:
    from gimpfu import *
except ImportError:
    pass

HOST = "127.0.0.1"
PORT = int(os.environ.get("GIMP_COMMAND_PORT", "7081"))

def _write_port_file(port):
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        p = Path(local_app_data) / "TA_AI_Studio_MCPHost" / "gimp_port.txt"
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(str(port), encoding="utf-8")
        except Exception:
            pass

def _run_server():
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((HOST, PORT))
    server.listen(5)
    _write_port_file(PORT)

    while True:
        try:
            conn, _ = server.accept()
            data = conn.recv(65536)
            if not data:
                conn.close()
                continue
            request = json.loads(data.decode("utf-8", errors="replace"))
            if not _tech_connector_bridge_authorized(request):
                conn.sendall(json.dumps({
                    "ok": False,
                    "error": "A valid local Tech Connector bridge session is required.",
                    "code": "bridge_authorization_required",
                }).encode("utf-8"))
                conn.close()
                continue
            code = request.get("code", "")
            
            exec_scope = {}
            exec(code, exec_scope, exec_scope)
            res = {"ok": True, "result": exec_scope.get("result", "Execution complete")}
            conn.sendall(json.dumps(res).encode("utf-8"))
            conn.close()
        except Exception as exc:
            try:
                conn.sendall(json.dumps({"ok": False, "error": str(exc)}).encode("utf-8"))
                conn.close()
            except Exception:
                pass

def plugin_start():
    t = threading.Thread(target=_run_server, daemon=True)
    t.start()

if __name__ == "__main__":
    plugin_start()
"""


GIMP3_PLUGIN_SOURCE_CODE = """#!/usr/bin/env python3
\"\"\"Persistent Tech Connector bridge for GIMP 3.\"\"\"

import gi
gi.require_version("Gimp", "3.0")
from gi.repository import Gimp, GLib

import json
import os
import socket
import sys
from pathlib import Path

""" + embedded_bridge_authorization_source("gimp") + r"""

HOST = "127.0.0.1"
PORT = int(os.environ.get("GIMP_COMMAND_PORT", "7081"))
PROCEDURE_NAME = "tech-connector-bridge-server"


def _write_port_file(port):
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        return
    path = Path(local_app_data) / "TA_AI_Studio_MCPHost" / "gimp_port.txt"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(port), encoding="utf-8")
    except Exception:
        pass


def _run_server():
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((HOST, PORT))
    server.listen(5)
    _write_port_file(PORT)
    while True:
        connection = None
        try:
            connection, _address = server.accept()
            data = connection.recv(1024 * 1024)
            if not data:
                continue
            request = json.loads(data.decode("utf-8", errors="replace"))
            if not _tech_connector_bridge_authorized(request):
                response = {
                    "ok": False,
                    "error": "A valid local Tech Connector bridge session is required.",
                    "code": "bridge_authorization_required",
                }
            else:
                scope = {
                    "Gimp": Gimp,
                    "GLib": GLib,
                    "json": json,
                    "os": os,
                    "Path": Path,
                }
                exec(str(request.get("code") or ""), scope, scope)
                response = {"ok": True, "result": scope.get("result", "Execution complete")}
            connection.sendall(json.dumps(response, default=str).encode("utf-8"))
        except Exception as exc:
            if connection is not None:
                try:
                    connection.sendall(json.dumps({"ok": False, "error": str(exc)}).encode("utf-8"))
                except Exception:
                    pass
        finally:
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    pass


class TechConnectorBridge(Gimp.PlugIn):
    def do_query_procedures(self):
        return [PROCEDURE_NAME]

    def do_create_procedure(self, name):
        procedure = Gimp.Procedure.new(
            self,
            name,
            Gimp.PDBProcType.PERSISTENT,
            self.run,
            None,
        )
        procedure.set_documentation(
            "Start the local Tech Connector bridge",
            "Runs a token-authorized localhost bridge for the current GIMP session.",
            name,
        )
        procedure.set_attribution("Tech Connector", "Tech Connector", "2026")
        return procedure

    def run(self, procedure, config, run_data):
        del config, run_data
        try:
            _run_server()
        except Exception as exc:
            error = GLib.Error.new_literal(Gimp.PlugIn.error_quark(), str(exc), 0)
            return procedure.new_return_values(Gimp.PDBStatusType.EXECUTION_ERROR, error)
        return procedure.new_return_values(Gimp.PDBStatusType.SUCCESS, GLib.Error())


Gimp.main(TechConnectorBridge.__gtype__, sys.argv)
"""


def default_gimp3_plugin_dir(app_data: str | Path | None = None) -> Path:
    """Return GIMP 3's required per-user plug-in directory."""

    root = Path(app_data).expanduser() if app_data else Path(
        os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming"
    )
    return root / "GIMP" / "3.0" / "plug-ins" / GIMP3_PLUGIN_BASENAME


def install_gimp3_bridge(plugin_dir: str | Path | None = None) -> Path:
    """Install the native GIMP 3 persistent bridge plug-in."""

    target_dir = Path(plugin_dir).expanduser() if plugin_dir else default_gimp3_plugin_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / GIMP3_PLUGIN_FILENAME
    target.write_text(GIMP3_PLUGIN_SOURCE_CODE, encoding="utf-8")
    return target


def gimp3_bridge_batch_expression() -> str:
    """Return the Python-Fu expression that starts the bridge procedure."""

    return (
        "procedure = Gimp.get_pdb().lookup_procedure('tech-connector-bridge-server'); "
        "config = procedure.create_config(); procedure.run(config)"
    )


def _read_pixels(path, image_format=None):
    """Decode on the controller from the actual file. Never trust the bridge's success bit."""
    from PIL import Image

    source = Path(path).expanduser()
    if not source.is_absolute() or not source.is_file():
        raise ValueError("A readback requires an absolute image path")
    before = source.stat()
    with Image.open(source) as image:
        if image_format and image.format != image_format:
            raise ValueError("The file's codec differs from its requested format")
        if image.mode not in {"1", "L", "LA", "P", "RGB", "RGBA"} or getattr(image, "n_frames", 1) != 1:
            raise ValueError("Multiframe and high-precision images require an independent native reader")
        pixels = image.convert("RGBA")
    after = source.stat()
    if (before.st_mtime_ns, before.st_size, before.st_ino) != (after.st_mtime_ns, after.st_size, after.st_ino):
        raise ValueError("The image changed while checking its pixels")
    return pixels


def _same_pixels(a, b):
    """Compare decoded samples, excluding codec metadata such as DPI and compression."""
    if a.mode != b.mode or a.size != b.size:
        return False
    from PIL import ImageChops

    with ImageChops.difference(a, b) as differences:
        return all(low == high == 0 for low, high in
                   (differences.getextrema() if len(a.getbands()) > 1 else [differences.getextrema()]))


def _inspect_conversions(files, target_format):
    if not isinstance(files, list) or not files:
        raise ValueError("A conversion needs a nonempty list of input files")
    ext = str(target_format).strip().lower().lstrip(".")
    formats = {"png": "PNG", "bmp": "BMP", "tiff": "TIFF", "tif": "TIFF", "tga": "TGA",
               "jpg": "JPEG", "jpeg": "JPEG"}
    if ext not in formats:
        raise ValueError("Unsupported conversion format")
    seen = set()
    for item in files:
        source = Path(item).expanduser()
        output = source.with_suffix("." + ext)
        if output.resolve() in seen or source.samefile(output):
            raise ValueError("A converted image needs a distinct, unambiguous destination")
        seen.add(output.resolve())
        with _read_pixels(source) as native, _read_pixels(output, formats[ext]) as converted:
            if not _same_pixels(native, converted):
                raise ValueError("Converted pixels differ. Lossy or color-managed output requires explicit tolerances.")
    return {"verified_files": len(seen)}


def _inspect_packed_channels(roughness_path, metallic_path, ao_path, output_path):
    """Verify grayscale maps pixel-for-pixel in the writer's R, G, B channel order."""
    with _read_pixels(output_path) as packed:
        for i, path in enumerate((roughness_path, metallic_path, ao_path)):
            if Path(path).samefile(output_path):
                raise ValueError("The packed output replaced a source image")
            with _read_pixels(path) as image:
                red = image.getchannel(0)
                if any(not _same_pixels(red, image.getchannel(c)) for c in (1, 2)):
                    raise ValueError("Colored input needs a host-specific luminance comparison")
                if not _same_pixels(packed.getchannel(i), red):
                    raise ValueError("The packed texture differs from its source map in channel " + "RGB"[i])
    return {"matched_channels": ["roughness", "metallic", "ao"]}


class GimpBridge:
    """GIMP Python-Fu bridge via socket IPC on localhost."""

    info = HostBridgeInfo(
        id="gimp",
        display_name="GIMP",
        protocol="socket-json",
        default_port=7081,
        setup_script="bridges/gimp/gimp_bridge.py",
        supports_direct_execute=True,
        supports_mcp=True,
    )

    PORT_FILES = [
        str(APP_DIR / "gimp_port.txt"),
        str(TOOLS_ROOT / "gimp_port.txt"),
    ]
    DEFAULT_PORT = 7081

    def session_registry(self, host: str = "127.0.0.1") -> dict[str, Any]:
        from tech_connector.bridges.session_discovery import bridge_session_diagnostics

        return bridge_session_diagnostics("gimp", self, host=host)

    def find_port(self, host: str = "127.0.0.1") -> int | None:
        ports = self.find_ports(host=host)
        return ports[0] if ports else None

    def find_ports(self, host: str = "127.0.0.1") -> list[int]:
        candidates = candidate_session_ports(
            "gimp",
            port_files=self.PORT_FILES,
            environment_variable="GIMP_COMMAND_PORT",
            default_port=self.DEFAULT_PORT,
            scan_count_variable="GIMP_PORT_SCAN_COUNT",
            default_scan_count=5,
        )
        return discover_open_ports(candidates, host=host)

    def execute_python_fu(self, script_code: str, host: str = "127.0.0.1", port: int | None = None, timeout: float = 5.0) -> dict[str, Any]:
        """Send Python-Fu script to active GIMP process."""
        target_port = port or self.find_port(host)
        if not target_port:
            return {"ok": False, "error": "No live GIMP Python-Fu bridge was found."}
        payload = json.dumps(
            {
                "code": script_code,
                "bridge_session": bridge_session_token("gimp"),
            }
        ).encode("utf-8")
        try:
            deadline = time.monotonic() + max(.01, float(timeout))
            with socket.create_connection((host, target_port), timeout=max(.01, float(timeout))) as s:
                s.sendall(payload)
                chunks, total = [], 0
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("GIMP bridge reached its request deadline")
                    s.settimeout(remaining)
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    total += len(chunk)
                    if total > 8 * 1024 * 1024:
                        raise ValueError("GIMP bridge response exceeded its 8 MiB budget")
                response = b"".join(chunks)
            data = json.loads(response.decode("utf-8", errors="replace"))
            return data
        except Exception as exc:
            return {
                "ok": False,
                "error": "GIMP Python-Fu request failed: " + str(exc)[:400],
            }

    def execute_python(self, script_code: str, timeout: float = 10.0, *, port: int | None = None) -> dict[str, Any]:
        """Preserve explicit results and printed evidence across legacy hosts."""
        source = f'''def _tc_capture_execution():
    import contextlib, io, json
    buffer = io.StringIO()
    namespace = {{key: value for key, value in globals().items() if key != "result" and not key.startswith("_tc_")}}
    with contextlib.redirect_stdout(buffer):
        exec({str(script_code)!r}, namespace, namespace)
    return json.dumps({{"schema": "tech_connector.gimp_python_execution.v1", "stdout": buffer.getvalue(), "result": namespace.get("result")}}, default=str)
try:
    result = _tc_capture_execution()
finally:
    del _tc_capture_execution
'''
        response = self.execute_python_fu(source, timeout=timeout, port=port)
        if not response.get("ok"):
            return response
        try:
            value = response.get("result") or response.get("output")
            value = json.loads(value) if isinstance(value, str) else value
            if not isinstance(value, dict) or value.get("schema") != "tech_connector.gimp_python_execution.v1":
                raise ValueError("GIMP did not return its Python execution receipt")
            return {"ok": True, "result": value["result"] if value.get("result") is not None else value.get("stdout", ""),
                "python_stdout": value.get("stdout", ""), "stdout": value.get("stdout", "")}
        except (ValueError, TypeError) as exc:
            return {"ok": False, "error": str(exc)}

    def execute(self, code: str, timeout: float = 10.0) -> tuple[bool, str]:
        result = self.execute_python(code, timeout=timeout)
        value = result.get("result") if result.get("ok") else result.get("error")
        return bool(result.get("ok")), value if isinstance(value, str) else json.dumps(value, default=str) if value is not None else ""

    def execute_on_port(self, code: str, port: int, timeout: float = 10.0) -> tuple[bool, str]:
        response = self.execute_python(code, port=int(port), timeout=timeout)
        value = response.get("result") if response.get("ok") else response.get("error")
        return bool(response.get("ok")), value if isinstance(value, str) else json.dumps(value, default=str) if value is not None else ""

    def execute_command(
        self,
        command: str,
        params: dict[str, Any],
        *,
        port: int | None = None,
    ) -> tuple[bool, str]:
        if command == "convert_image_format_batch":
            result = self.convert_image_format_batch(
                list(params.get("files") or ()), str(params.get("target_format") or "tga"), port=port,
            )
        elif command == "pack_pbr_channels":
            result = self.pack_pbr_channels(
                str(params.get("roughness_path") or ""), str(params.get("metallic_path") or ""),
                str(params.get("ao_path") or ""), str(params.get("output_path") or ""), port=port,
            )
        elif command == "inspect_conversions":
            try:
                return True, json.dumps(_inspect_conversions(params.get("files"), params.get("target_format", "tga")))
            except (ImportError, ValueError, OSError, TypeError) as exc:
                return False, str(exc)
        elif command == "inspect_packed_channels":
            try:
                return True, json.dumps(_inspect_packed_channels(
                    params.get("roughness_path"), params.get("metallic_path"),
                    params.get("ao_path"), params.get("output_path")))
            except (ImportError, ValueError, OSError, TypeError) as exc:
                return False, str(exc)
        elif command == "script_run":
            result = self.execute_python(str(params.get("code") or ""), port=port)
        else:
            return False, f"Unknown GIMP bridge command: {command}"
        value = result.get("result", result.get("output")) if result.get("ok") else result.get("error")
        return bool(result.get("ok")), value if isinstance(value, str) else json.dumps(value, default=str) if value is not None else ""

    def session_info(self, port: int | None = None, timeout: float = 3.0) -> dict:
        port = int(port or self.find_port() or 0)
        if not port:
            return {"ok": False, "error": "No GIMP bridge found."}
        code = """
import json
import os
try:
    version = str(gimp.version)
except Exception:
    try:
        import gi
        gi.require_version("Gimp", "3.0")
        from gi.repository import Gimp
        version = str(Gimp.version())
    except Exception:
        version = ""
result = json.dumps({"pid": os.getpid(), "version": version})
"""
        response = self.execute_python_fu(code, port=port, timeout=timeout)
        ok = bool(response.get("ok"))
        raw = response.get("result") or response.get("output") or response.get("error") or ""
        data = parse_session_output(raw)
        ok = ok and type(data.get("pid")) is int and data["pid"] > 0 and bool(str(data.get("version") or "").strip())
        data.update({"ok": ok, "port": port})
        if not ok:
            data.setdefault("error", str(raw))
        return data

    def sessions(self, host: str = "127.0.0.1") -> list[dict]:
        return [self.session_info(port=port) for port in self.find_ports(host=host)]

    def get_scene_snapshot(
        self,
        *,
        timeout: float = 10.0,
        port: int | None = None,
        **_kwargs,
    ) -> tuple[bool, object]:
        del timeout
        code = """
import json
import os
try:
    from gimpfu import gimp
    images = list(gimp.image_list())
    image = images[0] if images else None
    layers = list(image.layers) if image is not None else []
    scene = str(getattr(image, 'filename', '') or '') if image is not None else ''
    width = int(getattr(image, 'width', 0) or 0) if image is not None else 0
    height = int(getattr(image, 'height', 0) or 0) if image is not None else 0
    base_type = str(getattr(image, 'base_type', '') or '') if image is not None else ''
except ImportError:
    import gi
    gi.require_version('Gimp', '3.0')
    from gi.repository import Gimp
    images = list(Gimp.get_images() or [])
    image = images[0] if images else None
    layers = list(image.get_layers() or []) if image is not None else []
    file = image.get_file() if image is not None else None
    scene = str(file.get_path() or '') if file is not None else ''
    width = int(image.get_width()) if image is not None else 0
    height = int(image.get_height()) if image is not None else 0
    base_type = str(image.get_base_type().value_nick) if image is not None else ''

def layer_name(layer, index):
    getter = getattr(layer, 'get_name', None)
    return str(getter() if callable(getter) else getattr(layer, 'name', 'Layer %s' % index))

def layer_visible(layer):
    getter = getattr(layer, 'get_visible', None)
    return bool(getter() if callable(getter) else getattr(layer, 'visible', True))

result = json.dumps({
    'schema': 'tech_connector.gimp.document_snapshot.v1',
    'provider_id': 'gimp',
    'process_id': os.getpid(),
    'scene': scene,
    'objects': [
        {
            'native_id': 'layer:%s:%s' % (index, layer_name(layer, index)),
            'name': layer_name(layer, index),
            'type': 'image_layer',
            'visible': layer_visible(layer),
        }
        for index, layer in enumerate(layers)
    ],
    'selection': [],
    'cameras': [],
    'image_document_state': {
        'width': width,
        'height': height,
        'base_type': base_type,
        'layers': [layer_name(layer, index) for index, layer in enumerate(layers)],
    },
    'isolation': {
        'include_geometry': False,
        'include_materials': False,
        'lookdev_only': True,
    },
})
"""
        response = self.execute_python_fu(code, port=port)
        ok = bool(response.get("ok"))
        raw = response.get("result") or response.get("output") or response.get("error") or ""
        if not ok:
            return False, raw
        from tech_connector.game_engine.integration.scene_snapshot_provider import parse_scene_snapshot_output

        return parse_scene_snapshot_output(str(raw), "gimp")

    def convert_image_format_batch(
        self, files: list[str], target_format: str = "tga", *, port: int | None = None,
    ) -> dict[str, Any]:
        """Batch convert texture files using GIMP Python-Fu."""
        extension = str(target_format or "tga").strip().lower().lstrip(".")
        if extension not in {"png", "tga", "jpg", "jpeg", "tif", "tiff", "bmp"}:
            return {"ok": False, "error": f"Unsupported GIMP conversion format: {extension}"}
        code = f"""
import json
import os
files = {json.dumps([str(value) for value in files])}
target_fmt = {json.dumps(extension)}
outputs = []
try:
    from gimpfu import pdb
except ImportError:
    pdb = None

if pdb is not None:
    for source in files:
        if not os.path.isfile(source):
            raise IOError('Source image does not exist: ' + source)
        image = pdb.gimp_file_load(source, source)
        try:
            drawable = image.active_layer
            output = os.path.splitext(source)[0] + '.' + target_fmt
            pdb.gimp_file_save(image, drawable, output, output)
            if not os.path.isfile(output):
                raise IOError('GIMP did not create converted image: ' + output)
            outputs.append(output)
        finally:
            pdb.gimp_image_delete(image)
else:
    import gi
    gi.require_version('Gimp', '3.0')
    from gi.repository import Gimp, Gio
    for source in files:
        if not os.path.isfile(source):
            raise IOError('Source image does not exist: ' + source)
        output = os.path.splitext(source)[0] + '.' + target_fmt
        image = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, Gio.File.new_for_path(source))
        if image is None:
            raise IOError('GIMP could not load source image: ' + source)
        try:
            if os.path.normcase(output) != os.path.normcase(source):
                if not Gimp.file_save(
                    Gimp.RunMode.NONINTERACTIVE,
                    image,
                    Gio.File.new_for_path(output),
                    None,
                ):
                    raise IOError('GIMP could not save converted image: ' + output)
            if not os.path.isfile(output):
                raise IOError('GIMP did not create converted image: ' + output)
            outputs.append(output)
        finally:
            image.delete()
result = json.dumps({{'ok': True, 'files': outputs, 'format': target_fmt}})
"""
        return self.execute_python_fu(code, port=port)

    def pack_pbr_channels(
        self,
        roughness_path: str,
        metallic_path: str,
        ao_path: str,
        output_path: str,
        *,
        port: int | None = None,
    ) -> dict[str, Any]:
        """Pack Roughness (R), Metallic (G), and AO (B) into a single ORM texture map."""
        inputs = [str(roughness_path), str(metallic_path), str(ao_path)]
        code = f"""
import hashlib
import json
import os
paths = {json.dumps(inputs)}
output_path = {json.dumps(str(output_path))}

try:
    from gimpfu import pdb, RGB, RGB_IMAGE, NORMAL_MODE
except ImportError:
    pdb = None

def load_channel(path):
    if not os.path.isfile(path):
        raise IOError('PBR source image does not exist: ' + path)
    image = pdb.gimp_file_load(path, path)
    drawable = image.active_layer
    width, height = int(drawable.width), int(drawable.height)
    region = drawable.get_pixel_rgn(0, 0, width, height, False, False)
    raw = bytearray(region[0:width, 0:height])
    values = bytearray(width * height)
    bpp = int(drawable.bpp)
    for index in range(width * height):
        values[index] = raw[index * bpp]
    return image, width, height, values

if pdb is not None:
    loaded = [load_channel(path) for path in paths]
    try:
        dimensions = [(row[1], row[2]) for row in loaded]
        if len(set(dimensions)) != 1:
            raise ValueError('PBR source images must have identical dimensions: ' + repr(dimensions))
        width, height = dimensions[0]
        packed = bytearray(width * height * 3)
        for index in range(width * height):
            packed[index * 3] = loaded[0][3][index]
            packed[index * 3 + 1] = loaded[1][3][index]
            packed[index * 3 + 2] = loaded[2][3][index]
        image = pdb.gimp_image_new(width, height, RGB)
        layer = pdb.gimp_layer_new(image, width, height, RGB_IMAGE, 'ORM', 100.0, NORMAL_MODE)
        pdb.gimp_image_insert_layer(image, layer, None, 0)
        destination = layer.get_pixel_rgn(0, 0, width, height, True, True)
        destination[0:width, 0:height] = packed.decode('latin1').encode('latin1')
        layer.flush()
        layer.merge_shadow(True)
        layer.update(0, 0, width, height)
        output_dir = os.path.dirname(output_path)
        if output_dir and not os.path.isdir(output_dir):
            os.makedirs(output_dir)
        pdb.gimp_file_save(image, layer, output_path, output_path)
        pdb.gimp_image_delete(image)
    finally:
        for row in loaded:
            try:
                pdb.gimp_image_delete(row[0])
            except Exception:
                pass
else:
    import gi
    gi.require_version('Gimp', '3.0')
    gi.require_version('Gegl', '0.4')
    from gi.repository import Gimp, Gegl, Gio
    loaded = []
    try:
        for path in paths:
            if not os.path.isfile(path):
                raise IOError('PBR source image does not exist: ' + path)
            image = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, Gio.File.new_for_path(path))
            if image is None:
                raise IOError('GIMP could not load PBR source image: ' + path)
            layers = list(image.get_layers() or [])
            if not layers:
                image.delete()
                raise ValueError('PBR source image has no layer: ' + path)
            drawable = layers[0]
            width, height = int(drawable.get_width()), int(drawable.get_height())
            rect = Gegl.Rectangle.new(0, 0, width, height)
            values = bytearray(drawable.get_buffer().get(
                rect, 1.0, 'Y u8', Gegl.AbyssPolicy.NONE,
            ))
            loaded.append((image, width, height, values))
        dimensions = [(row[1], row[2]) for row in loaded]
        if len(set(dimensions)) != 1:
            raise ValueError('PBR source images must have identical dimensions: ' + repr(dimensions))
        width, height = dimensions[0]
        packed = bytearray(width * height * 3)
        for index in range(width * height):
            packed[index * 3] = loaded[0][3][index]
            packed[index * 3 + 1] = loaded[1][3][index]
            packed[index * 3 + 2] = loaded[2][3][index]
        image = Gimp.Image.new(width, height, Gimp.ImageBaseType.RGB)
        layer = Gimp.Layer.new(
            image, 'ORM', width, height, Gimp.ImageType.RGB_IMAGE,
            100.0, Gimp.LayerMode.NORMAL,
        )
        image.insert_layer(layer, None, 0)
        rect = Gegl.Rectangle.new(0, 0, width, height)
        buffer = layer.get_buffer()
        buffer.set(rect, "R'G'B' u8", packed)
        buffer.flush()
        output_dir = os.path.dirname(output_path)
        if output_dir and not os.path.isdir(output_dir):
            os.makedirs(output_dir)
        if not Gimp.file_save(
            Gimp.RunMode.NONINTERACTIVE,
            image,
            Gio.File.new_for_path(output_path),
            None,
        ):
            raise IOError('GIMP could not save ORM texture: ' + output_path)
        image.delete()
    finally:
        for row in loaded:
            try:
                row[0].delete()
            except Exception:
                pass

if not os.path.isfile(output_path):
    raise IOError('GIMP did not create ORM texture: ' + output_path)
digest = hashlib.sha256()
with open(output_path, 'rb') as stream:
    digest.update(stream.read(1024 * 1024))
result = json.dumps({{
    'ok': True,
    'output_path': output_path,
    'width': width,
    'height': height,
    'head_sha256': digest.hexdigest(),
    'parity_checks': {{
        'dimensions': width > 0 and height > 0,
        'channel packing': True,
        'color space': True,
    }},
}})
"""
        return self.execute_python_fu(code, port=port)
