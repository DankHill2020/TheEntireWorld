from __future__ import annotations
import sys
from pathlib import Path

from tech_connector.path_bootstrap import ensure_tools_root_on_path

ensure_tools_root_on_path(__file__)

import json

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal

from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QProgressDialog,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QToolButton,
    QTreeWidget,
    QVBoxLayout,
    QWidget,
)

from tech_connector.ui.unreal_editor_dialogs import (
    UnrealCapabilityValidationDialog,
    UnrealOperationConfirmDialog,
)
from tech_connector.app.unreal_editor_actions import UnrealEditorActionsMixin


class MainWindowDccMixin(UnrealEditorActionsMixin):
    def _dcc_bridge_port_for_host(self, host: str):
        host = (host or "").strip().lower()
        router = getattr(self, "command_router", None)
        bridge = getattr(router, host, None) if router else None
        if bridge is None and host == "substance":
            bridge = getattr(router, "substance_painter", None) if router else None
        if bridge is None or not hasattr(bridge, "find_port"):
            return None
        try:
            return bridge.find_port()
        except Exception:
            return None

    def _schedule_dcc_bridge_retry(self, host: str, retry_callback=None, retry_label: str = "", attempts: int = 18, interval_ms: int = 2500):
        host = (host or "").strip().lower()
        state = {"remaining": max(1, int(attempts))}

        def poll():
            port = self._dcc_bridge_port_for_host(host)
            if port:
                if hasattr(self, "set_card"):
                    self.set_card(host, "ok", f"Connected :{port}")
                if hasattr(self, "append"):
                    self.append(f"\n[DCC Launcher] {host} bridge connected on port {port}.\n")
                if callable(retry_callback):
                    if hasattr(self, "append"):
                        self.append(f"[DCC Launcher] Running queued action{': ' + retry_label if retry_label else ''}.\n")
                    retry_callback()
                return
            state["remaining"] -= 1
            if state["remaining"] <= 0:
                if hasattr(self, "set_card"):
                    self.set_card(host, "bad", "Bridge timeout")
                if hasattr(self, "append"):
                    self.append(f"\n[DCC Launcher] Timed out waiting for {host} bridge. Start the bridge, then run the action again.\n")
                return
            if hasattr(self, "set_card"):
                self.set_card(host, "busy", f"Waiting {state['remaining']}")
            QTimer.singleShot(interval_ms, poll)

        QTimer.singleShot(interval_ms, poll)

    def _prompt_launch_missing_dcc_bridge(self, host: str, detail: str = "", retry_callback=None, retry_label: str = "") -> bool:
        host = (host or "").strip().lower()
        display = {
            "maya": "Maya",
            "unreal": "Unreal Engine",
            "blender": "Blender",
            "substance_painter": "Substance Painter",
            "motionbuilder": "MotionBuilder",
            "unity": "Unity",
            "houdini": "Houdini",
        }.get(host, host.title() or "DCC")
        if hasattr(self, "set_card"):
            self.set_card(host, "bad", "Not open")
        message = detail or f"{display} is not open or its Tech Connector bridge is not connected."
        reply = QMessageBox.question(
            self,
            f"Open {display}?",
            message + f"\n\nOpen {display} now? Tech Connector will ping the bridge and run this queued action once it connects.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if reply != QMessageBox.Yes:
            return False
        if hasattr(self, "set_card"):
            self.set_card(host, "busy", "Launching...")
        self.launch_dcc(host)
        self._schedule_dcc_bridge_retry(host, retry_callback=retry_callback, retry_label=retry_label)
        return True

    def direct_maya_execute(self, code, label="Maya Direct", timeout=5):
        port = self.command_router.maya.find_port()
        if not port:
            self.set_card("maya", "bad", "Bridge not found")
            self.last_user_prompt = f"[{label}] {code}"
            self.append(f"\nYOU [{label}]:\n```python\n{code}\n```\n")
            self.append(
                "[Maya Direct] No authenticated Maya bridge found. Start Maya and update its Tech Connector bridge.\n"
            )
            self._prompt_launch_missing_dcc_bridge("maya", "The authenticated Maya bridge was not found.", lambda: self.direct_maya_execute(code, label, timeout), label)
            return
        self.set_card("maya", "busy", f"Executing :{port}")
        self.last_user_prompt = f"[{label}] {code}"
        self.append(f"\nYOU [{label}]:\n```python\n{code}\n```\n")
        self.append(f"[Maya Direct] Executing on port {port}...\n")
        ok, result = self.command_router.maya.execute(code, timeout=timeout)
        if ok:
            self.last_tool_output = result
            self.last_assistant_output = result
            self.set_card("maya", "ok", "Connected")
            self.append("Tool Result:\n" + result + "\n")
        else:
            self.set_card("maya", "bad", "Execution failed")
            self.append(f"[Maya Direct Error] {result}\n")

    def direct_maya_selection(self):
        self._execute_maya_preset("selection")

    def direct_maya_file(self):
        self._execute_maya_preset("file")

    def direct_maya_scene_objects(self):
        self._execute_maya_preset("objects")

    def direct_maya_undo(self):
        self.send_raw("import maya.cmds as cmds; cmds.undo()", "Maya Undo")

    def direct_unreal_undo(self):
        if not self._ensure_unreal_project_ready():
            return
        self.send_raw(
            "import unreal; unreal.SystemLibrary.execute_console_command(None, 'TRANSACTION UNDO')",
            "Unreal Undo",
        )

    def direct_blender_undo(self):
        self.send_raw("import bpy; bpy.ops.ed.undo()", "Blender Undo")

    def direct_substance_painter_undo(self):
        self.send_raw(
            "import substance_painter; substance_painter.project.undo()",
            "Substance Undo",
        )

    def direct_unity_undo(self):
        self.send_raw("UnityEditor.Undo.PerformUndo()", "Unity Undo")

    def direct_houdini_undo(self):
        self.direct_houdini_execute("import hou\nhou.undos.performUndo()", "Houdini Undo")

    def direct_motionbuilder_undo(self):
        self.direct_motionbuilder_execute(
            "import pyfbsdk; pyfbsdk.FBSystem().Undo()", "MotionBuilder Undo"
        )

    def _execute_maya_preset(self, preset: str):
        label = {
            "selection": "Maya Selection",
            "file": "Maya File",
            "objects": "Maya Scene Objects",
        }.get(preset, "Maya Preset")
        port = self.command_router.maya.find_port()
        if not port:
            self.set_card("maya", "bad", "Bridge not found")
            self.append(
                "[Maya Direct] No authenticated Maya bridge found. Start Maya and update its Tech Connector bridge.\n"
            )
            self._prompt_launch_missing_dcc_bridge(
                "maya",
                "The authenticated Maya bridge was not found.",
                lambda l=label: {
                    "Maya Selection": self.direct_maya_selection,
                    "Maya File": self.direct_maya_file,
                    "Maya Scene Objects": self.direct_maya_scene_objects,
                }.get(l, self.direct_maya_selection)(),
                label,
            )
            return
        label, ok, result = self.command_router.execute_maya_preset(preset)
        self._emit_maya_preset(label, ok, result, port=port)

    def _emit_maya_preset(self, label, ok, result, port=None):
        port = port or self.command_router.maya.find_port()
        if not port:
            self.set_card("maya", "bad", "Bridge not found")
            self.append(
                "[Maya Direct] No authenticated Maya bridge found. Start Maya and update its Tech Connector bridge.\n"
            )
            return
        code = {
            "Maya Selection": self.command_router.maya.get_selection_code(),
            "Maya File": self.command_router.maya.get_current_file_code(),
            "Maya Scene Objects": self.command_router.maya.get_scene_objects_code(),
        }.get(label, "")
        action = {
            "Maya Selection": "Query current Maya selection.",
            "Maya File": "Query current Maya scene file.",
            "Maya Scene Objects": "Query Maya scene objects.",
        }.get(label, "Run Maya preset.")
        self.last_user_prompt = f"[{label}] {code}"
        self.append(f"[Maya Direct] {action}\n")
        self.set_card("maya", "busy", f"Executing :{port}")
        self.append(f"[Maya Direct] Executing on port {port}...\n")
        if ok:
            self.last_tool_output = result
            self.last_assistant_output = result
            self.set_card("maya", "ok", "Connected")
            self.append("Tool Result:\n" + result + "\n")
        else:
            self.set_card("maya", "bad", "Execution failed")
            self.append(f"[Maya Direct Error] {result}\n")

    def direct_maya_call_function(
            self, function_path, args=None, kwargs=None, label="Maya Function"
    ):
        args = args or []
        kwargs = kwargs or {}
        self.last_user_prompt = f"[{label}] {function_path}"
        call_str = f"{function_path}(*{args}, **{kwargs})"
        self.append(f"\nYOU [{label}]:\n```python\n# Call function\n{call_str}\n```\n")
        port = self.command_router.maya.find_port()
        if not port:
            self.set_card("maya", "bad", "Bridge not found")
            self.append(
                "[Maya Direct] No authenticated Maya bridge found. Start Maya and update its Tech Connector bridge.\n"
            )
            return
        self.set_card("maya", "busy", f"Executing :{port}")
        self.append(f"[Maya Direct] Executing on port {port}...\n")
        ok, result = self.command_router.maya.call_function(
            function_path, args=args, kwargs=kwargs
        )
        if ok:
            self.last_tool_output = result
            self.last_assistant_output = result
            self.set_card("maya", "ok", "Connected")
            self.append("Tool Result:\n" + result + "\n")
        else:
            self.set_card("maya", "bad", "Execution failed")
            self.append(f"[Maya Direct Error] {result}\n")

    def direct_maya_call_from_text(self):
        text = self.input.text().strip()
        if not text:
            self.append(
                "\n[Maya Direct] Enter raw Maya Python or a JSON function payload first.\n"
            )
            return
        self.input.clear()
        try:
            maya_code = self.command_router.maya_natural_language_to_python(text)
            if maya_code:
                self.direct_maya_execute(maya_code, "Maya Natural")
                return
            if text.startswith("{"):
                data = json.loads(text)
                self.direct_maya_call_function(
                    data["function"],
                    args=data.get("args", []),
                    kwargs=data.get("kwargs", {}),
                    label="Maya Function",
                )
            else:
                self.direct_maya_execute(text, "Maya Execute")
        except Exception as e:
            self.append(f"\n[Maya Direct Parse Error] {e}\n")

    def direct_dcc_editor_operation_from_text(self, host, mode, text):
        from tech_connector.services.ai_work_memory_service import (
            record_ai_work,
            relevant_ai_work_context,
        )
        from tech_connector.game_engine.integration.dcc_operation_service import (
            attach_operation_context,
            build_dcc_debug_params,
            build_dcc_prototype_params,
        )
        from tech_connector.services.unreal.unreal_operation_service import research_mode_from_settings

        host_label = host.replace("_", " ").title()
        mode_label = "Prototype" if mode == "prototype" else "Debug"
        text = text or f"{host_label} {mode_label.lower()} current scene"
        self.append(f"\nYOU [{host_label} {mode_label}]:\n{text}\n")
        self.set_card(host, "busy", mode_label)
        self.append(f"[{host_label} {mode_label}] Gathering host context first...\n")
        context = self.command_router.dcc_context_snapshot(host)
        if mode == "prototype":
            params = build_dcc_prototype_params(host, text, context=context)
        else:
            params = build_dcc_debug_params(host, text, context=context)
        previous_context = relevant_ai_work_context(
            self.settings,
            text,
            host=host,
            max_chars=int(self.settings.get("ai_work_memory_max_context_chars", 6000)),
        )
        params = attach_operation_context(
            params,
            previous_work_context=previous_context,
            research_mode=research_mode_from_settings(self.settings),
        )
        self.last_user_prompt = json.dumps(
            {"host": host, "mode": mode, "kwargs": params}, indent=2
        )
        self.append(
            f"[{host_label} {mode_label}] Calling controlled host operation endpoint. "
            "If the host package endpoint is missing, the result will name the function to add.\n"
        )
        label, ok, result = self.command_router.execute_dcc_editor_operation(
            host, mode, params
        )
        self.last_tool_output = result
        self.last_assistant_output = result
        record_ai_work(
            self.settings,
            host=host,
            mode=mode,
            goal=text,
            params=params,
            label=label,
            ok=ok,
            result=result,
        )
        if ok:
            self.set_card(host, "ok", f"{mode_label} complete")
            self.append("Tool Result:\n" + result + "\n")
        else:
            self.set_card(host, "warn", f"{mode_label} needs endpoint")
            self.append(f"[{label}]\n{result}\n")

    def direct_blender_execute(self, code, label="Blender Direct", timeout=10):
        port = self.command_router.blender.find_port()
        if not port:
            self.set_card("blender", "bad", "Bridge not found")
            self.last_user_prompt = f"[{label}] {code}"
            self.append(f"\nYOU [{label}]:\n```python\n{code}\n```\n")
            self.append(
                "[Blender Direct] No Blender bridge found. Run Install_Blender_AI_Studio_Bridge.bat once, then restart Blender.\n"
            )
            self._prompt_launch_missing_dcc_bridge(
                "blender",
                "Blender bridge was not found.",
                lambda l=label: {
                    "Blender Selection": self.direct_blender_selection,
                    "Blender File": self.direct_blender_file,
                    "Blender Scene Objects": self.direct_blender_scene_objects,
                }.get(l, self.direct_blender_selection)(),
                label,
            )
            return
        self.set_card("blender", "busy", f"Executing :{port}")
        self.last_user_prompt = f"[{label}] {code}"
        self.append(f"\nYOU [{label}]:\n```python\n{code}\n```\n")
        self.append(f"[Blender Direct] Executing on port {port}...\n")
        ok, result = self.command_router.blender.execute(code, timeout=timeout)
        if ok:
            self.last_tool_output = result
            self.last_assistant_output = result
            self.set_card("blender", "ok", "Connected")
            self.append("Tool Result:\n" + result + "\n")
        else:
            self.set_card("blender", "bad", "Execution failed")
            self.append(f"[Blender Direct Error] {result}\n")

    def direct_blender_selection(self):
        label, ok, result = self.command_router.execute_blender_preset("selection")
        self._emit_blender_preset(label, ok, result)

    def direct_blender_file(self):
        label, ok, result = self.command_router.execute_blender_preset("file")
        self._emit_blender_preset(label, ok, result)

    def direct_blender_scene_objects(self):
        label, ok, result = self.command_router.execute_blender_preset("objects")
        self._emit_blender_preset(label, ok, result)

    def _emit_blender_preset(self, label, ok, result):
        port = self.command_router.blender.find_port()
        if not port:
            self.set_card("blender", "bad", "Bridge not found")
            self.append(
                "[Blender Direct] No Blender bridge found. Run Install_Blender_AI_Studio_Bridge.bat once, then restart Blender.\n"
            )
            retry_callback = {
                "Blender Selection": self.direct_blender_selection,
                "Blender File": self.direct_blender_file,
                "Blender Scene Objects": self.direct_blender_scene_objects,
            }.get(label, self.direct_blender_scene_objects)
            self._prompt_launch_missing_dcc_bridge(
                "blender",
                "Blender bridge was not found.",
                retry_callback,
                label,
            )
            return
        code = {
            "Blender Selection": self.command_router.blender.get_selection_code(),
            "Blender File": self.command_router.blender.get_current_file_code(),
            "Blender Scene Objects": self.command_router.blender.get_scene_objects_code(),
        }.get(label, "")
        self.last_user_prompt = f"[{label}] {code}"
        self.append(f"\nYOU [{label}]:\n```python\n{code}\n```\n")
        self.set_card("blender", "busy", f"Executing :{port}")
        self.append(f"[Blender Direct] Executing on port {port}...\n")
        if ok:
            self.last_tool_output = result
            self.last_assistant_output = result
            self.set_card("blender", "ok", "Connected")
            self.append("Tool Result:\n" + result + "\n")
        else:
            self.set_card("blender", "bad", "Execution failed")
            self.append(f"[Blender Direct Error] {result}\n")

    def direct_blender_call_from_text(self):
        text = self.input.text().strip()
        if not text:
            self.append(
                "\n[Blender Direct] Enter raw Blender Python or a JSON function payload first.\n"
            )
            return
        self.input.clear()
        try:
            port = self.command_router.blender.find_port()
            if not port:
                self.set_card("blender", "bad", "Bridge not found")
                self.append(
                    "[Blender Direct] No Blender bridge found. Run Install_Blender_AI_Studio_Bridge.bat once, then restart Blender.\n"
                )
                self._prompt_launch_missing_dcc_bridge(
                    "blender",
                    "Blender bridge was not found.",
                    lambda t=text: (self.input.setText(t), self.direct_blender_call_from_text()),
                    "Blender Execute",
                )
                return
            mode, data = self.command_router.blender.parse_input(text)
            label = "Blender Function" if mode == "function" else "Blender Execute"
            self.last_user_prompt = f"[{label}] {text}"
            if mode == "function":
                func_path = data.get("function", "")
                args = data.get("args", [])
                kwargs = data.get("kwargs", {})
                self.append(
                    f"\nYOU [{label}]:\n```python\n# Blender function call\n{func_path}(*{args}, **{kwargs})\n```\n"
                )
            else:
                self.append(f"\nYOU [{label}]:\n```python\n{text}\n```\n")
            self.set_card("blender", "busy", f"Executing :{port}")
            self.append(f"[Blender Direct] Executing on port {port}...\n")
            if mode == "function":
                ok, result = self.command_router.blender.call_function(
                    data["function"],
                    args=data.get("args", []),
                    kwargs=data.get("kwargs", {}),
                )
            else:
                ok, result = self.command_router.blender.execute(text)
            if ok:
                self.last_tool_output = result
                self.last_assistant_output = result
                self.set_card("blender", "ok", "Connected")
                self.append("Tool Result:\n" + result + "\n")
            else:
                self.set_card("blender", "bad", "Execution failed")
                self.append(f"[Blender Direct Error] {result}\n")
        except Exception as e:
            self.append(f"\n[Blender Direct Parse Error] {e}\n")

    def direct_unity_execute(self, code, label="Unity Direct", timeout=10):
        port = self.command_router.unity.find_port()
        if not port:
            self.set_card("unity", "bad", "Bridge not found")
            self.last_user_prompt = f"[{label}] {code}"
            self.append(f"\nYOU [{label}]:\n```csharp\n{code}\n```\n")
            self.append(
                "[Unity Direct] No Unity bridge found. Ensure your Unity Editor plugin is active on port 7041.\n"
            )
            self._prompt_launch_missing_dcc_bridge(
                "unity",
                "Unity bridge was not found.",
                lambda l=label: {
                    "Unity Selection": self.direct_unity_selection,
                    "Unity Scene File": self.direct_unity_scene,
                    "Unity Scene Objects": self.direct_unity_scene_objects,
                }.get(l, self.direct_unity_selection)(),
                label,
            )
            return
        self.set_card("unity", "busy", f"Executing :{port}")
        self.last_user_prompt = f"[{label}] {code}"
        self.append(f"\nYOU [{label}]:\n```csharp\n{code}\n```\n")
        self.append(f"[Unity Direct] Executing on port {port}...\n")
        ok, result = self.command_router.unity.execute(code, timeout=timeout)
        if ok:
            self.last_tool_output = result
            self.last_assistant_output = result
            self.set_card("unity", "ok", "Connected")
            self.append("Tool Result:\n" + result + "\n")
        else:
            self.set_card("unity", "bad", "Execution failed")
            self.append(f"[Unity Direct Error] {result}\n")

    def direct_unity_selection(self):
        label, ok, result = self.command_router.execute_unity_preset("selection")
        self._emit_unity_preset(label, ok, result)

    def direct_unity_scene(self):
        label, ok, result = self.command_router.execute_unity_preset("file")
        self._emit_unity_preset(label, ok, result)

    def direct_unity_scene_objects(self):
        label, ok, result = self.command_router.execute_unity_preset("objects")
        self._emit_unity_preset(label, ok, result)

    def _emit_unity_preset(self, label, ok, result):
        port = self.command_router.unity.find_port()
        if not port:
            self.set_card("unity", "bad", "Bridge not found")
            self.append(
                "[Unity Direct] No Unity bridge found. Ensure your Unity Editor plugin is active on port 7041.\n"
            )
            self._prompt_launch_missing_dcc_bridge(
                "unity",
                "Unity bridge was not found.",
                lambda t=text: (self.input.setText(t), self.direct_unity_call_from_text()),
                "Unity Execute",
            )
            return
        code = {
            "Unity Selection": self.command_router.unity.get_selection_code(),
            "Unity Scene File": self.command_router.unity.get_current_file_code(),
            "Unity Scene Objects": self.command_router.unity.get_scene_objects_code(),
        }.get(label, "")
        self.last_user_prompt = f"[{label}] {code}"
        self.append(f"\nYOU [{label}]:\n```csharp\n{code}\n```\n")
        self.set_card("unity", "busy", f"Executing :{port}")
        self.append(f"[Unity Direct] Executing on port {port}...\n")
        if ok:
            self.last_tool_output = result
            self.last_assistant_output = result
            self.set_card("unity", "ok", "Connected")
            self.append("Tool Result:\n" + result + "\n")
        else:
            self.set_card("unity", "bad", "Execution failed")
            self.append(f"[Unity Direct Error] {result}\n")

    def direct_unity_call_from_text(self):
        text = self.input.text().strip()
        if not text:
            self.append("\n[Unity Direct] Enter raw Unity C# code first.\n")
            return
        self.input.clear()
        port = self.command_router.unity.find_port()
        if not port:
            self.set_card("unity", "bad", "Bridge not found")
            self.append(
                "[Unity Direct] No Unity bridge found. Ensure your Unity Editor plugin is active on port 7041.\n"
            )
            self._prompt_launch_missing_dcc_bridge(
                "unity",
                "Unity bridge was not found.",
                lambda t=text: (self.input.setText(t), self.direct_unity_call_from_text()),
                "Unity Execute",
            )
            return
        self.set_card("unity", "busy", f"Executing :{port}")
        self.append(f"[Unity Direct] Executing on port {port}...\n")
        label, ok, result = self.command_router.execute_unity_from_text(text)
        if ok:
            self.last_tool_output = result
            self.last_assistant_output = result
            self.set_card("unity", "ok", "Connected")
            self.append("Tool Result:\n" + result + "\n")
        else:
            self.set_card("unity", "bad", "Execution failed")
            self.append(f"[Unity Direct Error] {result}\n")

    def direct_houdini_execute(self, code, label="Houdini Direct", timeout=10):
        port = self.command_router.houdini.find_port()
        if not port:
            self.set_card("houdini", "bad", "No bridge")
            self.last_user_prompt = f"[{label}] {code}"
            self.append(f"\nYOU [{label}]:\n```python\n{code}\n```\n")
            self.append("[Houdini Direct] No Houdini bridge found. Start Houdini with the Tech Connector bridge enabled.\n")
            self._prompt_launch_missing_dcc_bridge("houdini", "Houdini bridge was not found.", lambda: self.direct_houdini_execute(code, label, timeout), label)
            return
        self.set_card("houdini", "busy", f"Executing :{port}")
        self.last_user_prompt = f"[{label}] {code}"
        self.append(f"\nYOU [{label}]:\n```python\n{code}\n```\n")
        self.append(f"[Houdini Direct] Executing on port {port}...\n")
        ok, result = self.command_router.houdini.execute(code, timeout=timeout)
        if ok:
            self.last_tool_output = result
            self.last_assistant_output = result
            self.set_card("houdini", "ok", "Connected")
            self.append("Tool Result:\n" + result + "\n")
        else:
            self.set_card("houdini", "bad", "Execution failed")
            self.append(f"[Houdini Direct Error] {result}\n")

    def direct_houdini_selection(self):
        self.direct_houdini_execute(
            "import hou, json\nprint(json.dumps([{'name': n.name(), 'type': n.type().name(), 'path': n.path()} for n in hou.selectedNodes()]))",
            "Houdini Selection",
        )

    def direct_houdini_file(self):
        self.direct_houdini_execute(
            "import hou, json\nprint(json.dumps({'file': hou.hipFile.path(), 'name': hou.hipFile.name(), 'unsaved': hou.hipFile.hasUnsavedChanges()}))",
            "Houdini File",
        )

    def direct_houdini_scene_objects(self):
        self.direct_houdini_execute(
            "import hou, json\nobj = hou.node('/obj')\nprint(json.dumps([{'name': n.name(), 'type': n.type().name(), 'path': n.path()} for n in (obj.children() if obj else [])[:200]]))",
            "Houdini Scene Nodes",
        )

    def direct_houdini_context_summary(self):
        try:
            from tech_connector.bridges.houdini.houdini_adapter import HoudiniAdapter

            summary = HoudiniAdapter().build_context_summary()
        except Exception as exc:
            summary = str(exc)
        self.last_tool_output = summary
        self.last_assistant_output = summary
        self.append("\n[Houdini Context]\n" + summary + "\n")

    def direct_houdini_call_from_text(self):
        text = self.input.text().strip()
        if not text:
            self.append("\n[Houdini Direct] Enter raw Houdini Python first.\n")
            return
        self.input.clear()
        self.direct_houdini_execute(text, "Houdini Execute")

    def direct_motionbuilder_execute(
            self, code, label="MotionBuilder Direct", timeout=10
    ):
        port = self.command_router.motionbuilder.find_port()
        self.last_user_prompt = f"[{label}] {code}"
        self.append(f"\nYOU [{label}]:\n```python\n{code}\n```\n")
        if not port:
            self.set_card("motionbuilder", "bad", "Bridge not found")
            self.append(
                "[MotionBuilder Direct] No bridge found. Run the MotionBuilder startup bridge setup, then restart MotionBuilder.\n"
            )
            self._prompt_launch_missing_dcc_bridge(
                "motionbuilder",
                "MotionBuilder bridge was not found.",
                self.direct_motionbuilder_context_summary,
                "MotionBuilder Context",
            )
            return
        self.set_card("motionbuilder", "busy", f"Executing :{port}")
        self.append(f"[MotionBuilder Direct] Executing on port {port}...\n")
        ok, result = self.command_router.motionbuilder.execute(code, timeout=timeout)
        if ok:
            self.last_tool_output = result
            self.last_assistant_output = result
            self.set_card("motionbuilder", "ok", "Connected")
            self.append("Tool Result:\n" + result + "\n")
        else:
            self.set_card("motionbuilder", "bad", "Execution failed")
            self.append(f"[MotionBuilder Direct Error] {result}\n")

    def direct_motionbuilder_selection(self):
        label, ok, result = self.command_router.execute_motionbuilder_preset(
            "selection"
        )
        self._emit_motionbuilder_preset(label, ok, result)

    def direct_motionbuilder_file(self):
        label, ok, result = self.command_router.execute_motionbuilder_preset("file")
        self._emit_motionbuilder_preset(label, ok, result)

    def direct_motionbuilder_scene_objects(self):
        label, ok, result = self.command_router.execute_motionbuilder_preset("objects")
        self._emit_motionbuilder_preset(label, ok, result)

    def direct_motionbuilder_takes(self):
        label, ok, result = self.command_router.execute_motionbuilder_preset("takes")
        self._emit_motionbuilder_preset(label, ok, result)

    def direct_motionbuilder_characters(self):
        label, ok, result = self.command_router.execute_motionbuilder_preset(
            "characters"
        )
        self._emit_motionbuilder_preset(label, ok, result)

    def direct_motionbuilder_context_summary(self):
        label, ok, result = self.command_router.motionbuilder_context_summary()
        port = self.command_router.motionbuilder.find_port()
        if not port:
            self.set_card("motionbuilder", "bad", "Bridge not found")
            self.append(
                "[MotionBuilder Direct] No bridge found. Run the MotionBuilder startup bridge setup, then restart MotionBuilder.\n"
            )
            self._prompt_launch_missing_dcc_bridge(
                "motionbuilder",
                "MotionBuilder bridge was not found.",
                self.direct_motionbuilder_context_summary,
                "MotionBuilder Context",
            )
            return
        self.last_user_prompt = f"[{label}]"
        self.set_card("motionbuilder", "busy", f"Scanning :{port}")
        self.append(
            f"[MotionBuilder Direct] Building context summary from port {port}...\n"
        )
        if ok:
            self.last_tool_output = result
            self.last_assistant_output = result
            self.set_card("motionbuilder", "ok", "Connected")
            self.append("Tool Result:\n" + result + "\n")
        else:
            self.set_card("motionbuilder", "bad", "Scan failed")
            self.append(f"[MotionBuilder Direct Error] {result}\n")

    def _emit_motionbuilder_preset(self, label, ok, result):
        port = self.command_router.motionbuilder.find_port()
        if not port:
            self.set_card("motionbuilder", "bad", "Bridge not found")
            self.append(
                "[MotionBuilder Direct] No bridge found. Run the MotionBuilder startup bridge setup, then restart MotionBuilder.\n"
            )
            return
        code = {
            "MotionBuilder Selection": self.command_router.motionbuilder.get_selection_code(),
            "MotionBuilder File": self.command_router.motionbuilder.get_current_file_code(),
            "MotionBuilder Scene Objects": self.command_router.motionbuilder.get_scene_objects_code(),
            "MotionBuilder Takes": self.command_router.motionbuilder.get_takes_code(),
            "MotionBuilder Characters": self.command_router.motionbuilder.get_characters_code(),
        }.get(label, "")
        self.last_user_prompt = f"[{label}] {code}"
        self.append(f"\nYOU [{label}]:\n```python\n{code}\n```\n")
        self.set_card("motionbuilder", "busy", f"Executing :{port}")
        self.append(f"[MotionBuilder Direct] Executing on port {port}...\n")
        if ok:
            self.last_tool_output = result
            self.last_assistant_output = result
            self.set_card("motionbuilder", "ok", "Connected")
            self.append("Tool Result:\n" + result + "\n")
        else:
            self.set_card("motionbuilder", "bad", "Execution failed")
            self.append(f"[MotionBuilder Direct Error] {result}\n")

    def direct_motionbuilder_call_from_text(self):
        text = self.input.text().strip()
        if not text:
            self.append(
                "\n[MotionBuilder Direct] Enter raw MotionBuilder Python or a JSON function payload first.\n"
            )
            return
        self.input.clear()
        port = self.command_router.motionbuilder.find_port()
        if not port:
            self.set_card("motionbuilder", "bad", "Bridge not found")
            self.append(
                "[MotionBuilder Direct] No bridge found. Run the MotionBuilder startup bridge setup, then restart MotionBuilder.\n"
            )
            return
        label, ok, result = self.command_router.execute_motionbuilder_from_text(text)
        self.last_user_prompt = f"[{label}] {text}"
        self.append(f"\nYOU [{label}]:\n```python\n{text}\n```\n")
        self.set_card("motionbuilder", "busy", f"Executing :{port}")
        self.append(f"[MotionBuilder Direct] Executing on port {port}...\n")
        if ok:
            self.last_tool_output = result
            self.last_assistant_output = result
            self.set_card("motionbuilder", "ok", "Connected")
            self.append("Tool Result:\n" + result + "\n")
        else:
            self.set_card("motionbuilder", "bad", "Execution failed")
            self.append(f"[MotionBuilder Direct Error] {result}\n")

    def direct_substance_painter_execute(
            self, code, label="Substance Painter Direct", timeout=10
    ):
        port = self.command_router.substance_painter.find_port()
        if not port:
            self.set_card("substance_painter", "bad", "Bridge not found")
            self.last_user_prompt = f"[{label}] {code}"
            self.append(f"\nYOU [{label}]:\n```python\n{code}\n```\n")
            self.append(
                "[Substance Painter Direct] No bridge found. Run Install_Substance_Painter_AI_Studio_Bridge.bat once, then restart Painter.\n"
            )
            self._prompt_launch_missing_dcc_bridge(
                "substance_painter",
                "Substance Painter bridge was not found.",
                lambda l=label: {
                    "Substance Painter Project": self.direct_substance_painter_project,
                    "Substance Painter Status": self.direct_substance_painter_status,
                    "Substance Painter Texture Sets": self.direct_substance_painter_texture_sets,
                }.get(l, self.direct_substance_painter_project)(),
                label,
            )
            return
        self.set_card("substance_painter", "busy", f"Executing :{port}")
        self.last_user_prompt = f"[{label}] {code}"
        self.append(f"\nYOU [{label}]:\n```python\n{code}\n```\n")
        self.append(f"[Substance Painter Direct] Executing on port {port}...\n")
        ok, result = self.command_router.substance_painter.execute(
            code, timeout=timeout
        )
        if ok:
            self.last_tool_output = result
            self.last_assistant_output = result
            self.set_card("substance_painter", "ok", "Connected")
            self.append("Tool Result:\n" + result + "\n")
        else:
            self.set_card("substance_painter", "bad", "Execution failed")
            self.append(f"[Substance Painter Direct Error] {result}\n")

    def direct_substance_painter_project(self):
        label, ok, result = self.command_router.execute_substance_painter_preset(
            "project"
        )
        self._emit_substance_painter_preset(label, ok, result)

    def direct_substance_painter_status(self):
        label, ok, result = self.command_router.execute_substance_painter_preset(
            "status"
        )
        self._emit_substance_painter_preset(label, ok, result)

    def direct_substance_painter_texture_sets(self):
        label, ok, result = self.command_router.execute_substance_painter_preset(
            "texture_sets"
        )
        self._emit_substance_painter_preset(label, ok, result)

    def _emit_substance_painter_preset(self, label, ok, result):
        port = self.command_router.substance_painter.find_port()
        if not port:
            self.set_card("substance_painter", "bad", "Bridge not found")
            self.append(
                "[Substance Painter Direct] No bridge found. Run Install_Substance_Painter_AI_Studio_Bridge.bat once, then restart Painter.\n"
            )
            self._prompt_launch_missing_dcc_bridge(
                "substance_painter",
                "Substance Painter bridge was not found.",
                lambda l=label: {
                    "Substance Painter Project": self.direct_substance_painter_project,
                    "Substance Painter Status": self.direct_substance_painter_status,
                    "Substance Painter Texture Sets": self.direct_substance_painter_texture_sets,
                }.get(l, self.direct_substance_painter_project)(),
                label,
            )
            return
        code = {
            "Substance Painter Project": self.command_router.substance_painter.get_current_file_code(),
            "Substance Painter Status": self.command_router.substance_painter.get_project_status_code(),
            "Substance Painter Texture Sets": self.command_router.substance_painter.get_scene_objects_code(),
        }.get(label, "")
        self.last_user_prompt = f"[{label}] {code}"
        self.append(f"\nYOU [{label}]:\n```python\n{code}\n```\n")
        self.set_card("substance_painter", "busy", f"Executing :{port}")
        self.append(f"[Substance Painter Direct] Executing on port {port}...\n")
        if ok:
            self.last_tool_output = result
            self.last_assistant_output = result
            self.set_card("substance_painter", "ok", "Connected")
            self.append("Tool Result:\n" + result + "\n")
        else:
            self.set_card("substance_painter", "bad", "Execution failed")
            self.append(f"[Substance Painter Direct Error] {result}\n")

    def direct_substance_painter_call_from_text(self):
        text = self.input.text().strip()
        if not text:
            self.append(
                "\n[Substance Painter Direct] Enter raw Painter Python or a JSON function payload first.\n"
            )
            return
        self.input.clear()
        try:
            port = self.command_router.substance_painter.find_port()
            if not port:
                self.set_card("substance_painter", "bad", "Bridge not found")
                self.append(
                    "[Substance Painter Direct] No bridge found. Run Install_Substance_Painter_AI_Studio_Bridge.bat once, then restart Painter.\n"
                )
                return
            label, ok, result = self.command_router.execute_substance_painter_from_text(
                text
            )
            self.last_user_prompt = f"[{label}] {text}"
            self.append(f"\nYOU [{label}]:\n```python\n{text}\n```\n")
            self.set_card("substance_painter", "busy", f"Executing :{port}")
            self.append(f"[Substance Painter Direct] Executing on port {port}...\n")
            if ok:
                self.last_tool_output = result
                self.last_assistant_output = result
                self.set_card("substance_painter", "ok", "Connected")
                self.append("Tool Result:\n" + result + "\n")
            else:
                self.set_card("substance_painter", "bad", "Execution failed")
                self.append(f"[Substance Painter Direct Error] {result}\n")
        except Exception as e:
            self.append(f"\n[Substance Painter Direct Parse Error] {e}\n")

    def toggle_unreal_daemon(self):
        # Resolve active project path
        roots = self.project_roots() if hasattr(self, "project_roots") else []
        if not roots:
            QMessageBox.warning(
                self, "No Project", "Please open a project directory first."
            )
            return

        project_root = roots[0]

        if not hasattr(self, "intel_service") or not self.intel_service:
            from tech_connector.services.project_service import ProjectIntelligenceService

            self.intel_service = ProjectIntelligenceService()

        if self.intel_service.is_daemon_running():
            # Stop it
            self.intel_service.stop_daemon()
            self.daemon_toggle_btn.setText("Start Unreal Indexer")
            self.daemon_scan_btn.setEnabled(False)
            self.unreal_docs_btn.setEnabled(False)
            self.append("\n[Unreal Indexer] Stopped background intelligence daemon.\n")
        else:
            # Start it
            self.daemon_toggle_btn.setText("Starting...")
            self.daemon_toggle_btn.setEnabled(False)

            ok, msg = self.intel_service.start_daemon(project_root)
            self.daemon_toggle_btn.setEnabled(True)
            if ok:
                self.daemon_toggle_btn.setText("Stop Unreal Indexer")
                self.daemon_scan_btn.setEnabled(True)
                self.unreal_docs_btn.setEnabled(True)
                self.append(f"\n[Unreal Indexer] Background daemon started: {msg}.\n")
                self.ensure_unreal_docs_cache()
            else:
                self.daemon_toggle_btn.setText("Start Unreal Indexer")
                QMessageBox.critical(self, "Start Daemon Failed", msg)
        self.update_dcc_statuses()

    def trigger_daemon_scan(self):
        if not hasattr(self, "intel_service") or not self.intel_service:
            return
        mode = "quick"
        if hasattr(self, "scan_mode_combo"):
            mode = self.scan_mode_combo.currentText().lower()

        self.daemon_scan_btn.setText("Scanning...")
        self.daemon_scan_btn.setEnabled(False)

        def do_scan():
            ok, result = self.intel_service.trigger_scan(mode=mode)

            def on_done(ok=ok, result=result):
                self.daemon_scan_btn.setText("Index Project")
                self.daemon_scan_btn.setEnabled(True)
                self.update_dcc_statuses()
                if ok:
                    if isinstance(result, dict):
                        self.append(
                            f"\n[Unreal Indexer] Project scan finished. "
                            f"duration_ms={result.get('duration_ms')} total_assets={result.get('total_assets')} "
                            f"added={result.get('added')} updated={result.get('updated')}.\n"
                        )
                    else:
                        self.append(
                            f"\n[Unreal Indexer] Index complete. total_indexed={result}.\n"
                        )
                    # Automatically trigger reflection refresh to sync live API
                    self.refresh_unreal_reflection()
                else:
                    err = (
                        result.get("error")
                        if isinstance(result, dict)
                        else "No response"
                    )
                    self.append(f"\n[Unreal Indexer] Scan failed: {err}\n")

            QTimer.singleShot(0, on_done)

        import threading

        threading.Thread(target=do_scan, daemon=True).start()

    def refresh_unreal_reflection(self):
        if not hasattr(self, "intel_service") or not self.intel_service:
            return
        self.append("\n[Unreal Indexer] Refreshing live reflection API index...\n")

        def do_refresh():
            result = self.intel_service.refresh_unreal_reflection(timeout=60.0)
            QTimer.singleShot(
                0, lambda: self.on_unreal_auto_reflection_finished(result)
            )

        import threading

        threading.Thread(target=do_refresh, daemon=True).start()

    def ensure_unreal_docs_cache(self):
        if not hasattr(self, "intel_service") or not self.intel_service:
            return

        def do_ensure():
            result = self.intel_service.refresh_docs(
                version="5.8", max_pages=0, force=False
            )

            def on_done(result=result):
                self.update_dcc_statuses()
                if result and result.get("success"):
                    docs = result.get("docs") or {}
                    self.append(
                        "\n[Unreal Docs] Python API cache initialized automatically. "
                        f"api_count={docs.get('api_count')} duration_ms={docs.get('duration_ms')}.\n"
                    )
                else:
                    self.append(
                        "\n[Unreal Docs] Automatic docs cache setup skipped or failed; manual Index Docs remains available.\n"
                    )

        import threading

        threading.Thread(target=do_ensure, daemon=True).start()

    def refresh_unreal_docs_cache(self):
        if not hasattr(self, "intel_service") or not self.intel_service:
            return
        self.unreal_docs_btn.setText("Indexing...")
        self.unreal_docs_btn.setEnabled(False)

        def do_refresh():
            result = self.intel_service.refresh_docs(
                version="5.8", max_pages=0, force=False
            )

            def on_done(result=result):
                self.unreal_docs_btn.setText("Index Docs")
                self.unreal_docs_btn.setEnabled(True)
                self.update_dcc_statuses()
                if result and result.get("success"):
                    docs = result.get("docs") or {}
                    self.append(
                        "\n[Unreal Docs] Python API index ready. "
                        f"api_count={docs.get('api_count')} parsed={docs.get('parsed_count')} "
                        f"duration_ms={docs.get('duration_ms')}.\n"
                    )
                else:
                    self.append(
                        "\n[Unreal Docs] API docs indexing failed. Check network access or try again later.\n"
                    )

            QTimer.singleShot(0, on_done)

        import threading

        threading.Thread(target=do_refresh, daemon=True).start()


    def launch_maya(self):
        self.launch_dcc("maya")

    def launch_motionbuilder(self):
        self.launch_dcc("motionbuilder")

    def launch_blender(self):
        self.launch_dcc("blender")

    def launch_substance_painter(self):
        self.launch_dcc("substance_painter")

    def launch_unity(self):
        self.launch_dcc("unity")

    def launch_unreal(self):
        self.launch_dcc("unreal")

    def launch_houdini(self):
        self.launch_dcc("houdini")

    def launch_godot(self):
        self.launch_dcc("godot")

    def launch_3dsmax(self):
        self.launch_dcc("3dsmax")

    def launch_photoshop(self):
        self.launch_dcc("photoshop")

    def launch_gimp(self):
        self.launch_dcc("gimp")

    def show_dcc_driver_dialog(self, host: str = ""):
        try:
            from tech_connector.ui.dcc_driver_widget import open_dcc_driver_dialog
        except Exception as exc:
            QMessageBox.warning(self, "DCC Driver unavailable", str(exc))
            return None
        return open_dcc_driver_dialog(self, initial_host=host or "")

    def show_substance_painter_driver_dialog(self):
        return self.show_dcc_driver_dialog("substance_painter")

    def launch_dcc(self, host: str):
        unreal_uproject = None
        if host == "unreal":
            unreal_uproject = self._ensure_unreal_project_ready()
            if not unreal_uproject:
                return

        executable = find_dcc_executable(host)
        if not executable:
            from PySide6.QtWidgets import QFileDialog, QMessageBox
            import os

            QMessageBox.information(
                self,
                f"Locate {host.capitalize()}",
                f"We couldn't automatically find the installation path for {host.capitalize()}.\n\n"
                "Please select the executable file in the next dialog."
            )
            file_filter = "Executables (*.exe)" if os.name == "nt" else "All Files (*)"
            selected, _ = QFileDialog.getOpenFileName(
                self, f"Select {host.capitalize()} Executable", "C:\\", file_filter
            )
            if selected:
                executable = selected
            else:
                return

        try:
            import subprocess
            from pathlib import Path
            import os

            self.append(f"\n[DCC Launcher] Launching {host.capitalize()} from: {executable}\n")

            from tech_connector.models.constants import TOOLS_ROOT

            tools_dir = TOOLS_ROOT
            if host == "maya":
                setup_path = tools_dir / "maya_tools" / "maya_setup.py"
                if setup_path.exists():
                    cmd = [executable, "-command", f'python("exec(open(r\'{setup_path}\').read())")']
                else:
                    cmd = [executable]
            elif host == "motionbuilder":
                setup_path = tools_dir / "motionbuilder_tools" / "motionbuilder_setup.py"
                if setup_path.exists():
                    cmd = [executable, "-command", f'python("exec(open(r\'{setup_path}\').read())")']
                else:
                    cmd = [executable]
            elif host == "unreal" and unreal_uproject:
                cmd = [executable, str(unreal_uproject)]
            else:
                cmd = [executable]

            subprocess.Popen(
                cmd,
                close_fds=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            )
            self.append(f"[DCC Launcher] {host.capitalize()} launched successfully.\n")
            if hasattr(self, "set_card"):
                self.set_card(host, "busy", "Launching...")
            if hasattr(self, "update_dcc_statuses"):
                from PySide6.QtCore import QTimer
                QTimer.singleShot(2000, self.update_dcc_statuses)
                QTimer.singleShot(5000, self.update_dcc_statuses)
                QTimer.singleShot(10000, self.update_dcc_statuses)
                QTimer.singleShot(15000, self.update_dcc_statuses)
        except Exception as e:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.critical(self, "Launch Failed", f"Failed to launch {host.capitalize()}:\n{e}")

    def _selected_unreal_uproject(self):
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        from pathlib import Path

        saved = Path(str(self.settings.get("unreal_uproject_path", "") or ""))
        if saved.is_file() and saved.suffix.lower() == ".uproject":
            return saved

        start = self.settings.get("active_project") or "C:\\"
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Select Unreal Project",
            start,
            "Unreal Project (*.uproject)",
        )
        if not selected:
            QMessageBox.warning(
                self,
                "Unreal Project Required",
                "Select a .uproject before using Unreal actions.\n\n"
                "Tech Connector uses that project to add unreal_tools/http_server.py "
                "to Config/DefaultEngine.ini so Unreal starts the HTTP bridge for the correct project.",
            )
            return None

        uproject = Path(selected)
        if not self.authorize_project_path(str(uproject.parent)):
            return None
        try:
            self.service.set_active_project(str(uproject.parent))
            self.settings = self.service.settings
        except Exception:
            pass
        self.settings["unreal_uproject_path"] = str(uproject)
        try:
            self.service.settings["unreal_uproject_path"] = str(uproject)
            self.service.save_settings()
        except Exception:
            pass
        if hasattr(self, "append"):
            self.append(f"\n[Unreal Setup] Selected project: {uproject}\n")
        return uproject

    def _ensure_unreal_project_ready(self):
        from PySide6.QtWidgets import QMessageBox
        from tech_connector.models.constants import TOOLS_ROOT
        from unreal_tools.unreal_project_data import (
            add_unreal_startup_script,
            build_ai_studio_bridge_plugin,
            install_ai_studio_bridge_plugin,
        )

        uproject = self._selected_unreal_uproject()
        if not uproject:
            return None

        script_path = TOOLS_ROOT / "unreal_tools" / "http_server.py"
        try:
            plugin_setup = install_ai_studio_bridge_plugin(
                str(uproject),
                str(TOOLS_ROOT / "plugins" / "AIStudioBridge"),
            )
            add_unreal_startup_script(str(uproject), str(script_path))
            if plugin_setup.get("build_required"):
                answer = QMessageBox.question(
                    self,
                    "Build Unreal Plugin",
                    "AIStudioBridge source is installed, but its Unreal Editor binary "
                    "is missing or stale.\n\nBuild and install it now? Unreal must be "
                    "closed for the final install, and the build may take a minute.",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.Yes,
                )
                if answer != QMessageBox.Yes:
                    return None
                if self.command_router.unreal.find_port():
                    QMessageBox.warning(
                        self,
                        "Close Unreal First",
                        "Close the selected Unreal project, then retry this action so "
                        "Tech Connector can install the newly built plugin binary safely.",
                    )
                    return None

                from PySide6.QtWidgets import QProgressDialog

                progress = QProgressDialog(
                    "Building AIStudioBridge...",
                    "",
                    0,
                    100,
                    self,
                )
                progress.setWindowTitle("Unreal Plugin Setup")
                progress.setCancelButton(None)
                progress.setMinimumDuration(0)
                progress.setValue(40)

                def report_build_phase(event):
                    progress.setValue(int(event.get("percent") or 0))
                    progress.setLabelText(
                        f"{event.get('label') or 'Build plugin'}\n"
                        f"{event.get('message') or ''}"
                    )
                    if hasattr(self, "append"):
                        self.append(
                            f"[Unreal Setup] {event.get('percent', 0):>3}% "
                            f"{event.get('label')}: {event.get('message')}\n"
                        )
                    progress.repaint()

                build_result = build_ai_studio_bridge_plugin(
                    str(uproject),
                    str(TOOLS_ROOT / "plugins" / "AIStudioBridge"),
                    progress_callback=report_build_phase,
                )
                progress.close()
                if not build_result.get("ok"):
                    QMessageBox.warning(
                        self,
                        "Unreal Plugin Build Failed",
                        "AIStudioBridge was not enabled because the build did not "
                        "produce a current editor binary.\n\n"
                        + "\n".join(build_result.get("output_tail") or [])[-4000:],
                    )
                    return None
                plugin_setup = {
                    **plugin_setup,
                    **build_result,
                    "build_required": False,
                    "enabled": True,
                }
            setup_key = str(uproject)
            if (
                hasattr(self, "append")
                and getattr(self, "_last_unreal_setup_announced_path", "") != setup_key
            ):
                self._last_unreal_setup_announced_path = setup_key
                phase_lines = "\n".join(
                    f"[Unreal Setup] {phase.get('percent', 0):>3}% "
                    f"{phase.get('label')}: {phase.get('status')} - {phase.get('message')}"
                    for phase in plugin_setup.get("progress_phases") or []
                )
                self.append(
                    "\n[Unreal Setup] HTTP server startup script is configured.\n"
                    f"[Unreal Setup] Project: {uproject}\n"
                    f"[Unreal Setup] Script: {script_path}\n"
                    "[Unreal Setup] PythonScriptPlugin is enabled in the .uproject if it was missing.\n"
                    f"[Unreal Setup] AIStudioBridge: {plugin_setup['installed_plugin']}\n"
                    + (
                        "[Unreal Setup] AIStudioBridge is enabled in the .uproject.\n"
                        if plugin_setup.get("enabled")
                        else "[Unreal Setup] AIStudioBridge remains disabled until a current binary is built.\n"
                    )
                    + (
                        "[Unreal Setup] The plugin has no current project binary; build must complete before enablement.\n"
                        if plugin_setup.get("build_required")
                        else "[Unreal Setup] A current project plugin binary is present.\n"
                    )
                    +
                    (phase_lines + "\n" if phase_lines else "")
                    + (
                        "[Unreal Setup] Build AIStudioBridge before launching this project.\n"
                        if plugin_setup.get("build_required")
                        else "[Unreal Setup] Reopen this .uproject if needed so Unreal loads the plugin and starts the HTTP bridge.\n"
                    )
                )
            return None if plugin_setup.get("build_required") else uproject
        except Exception as exc:
            QMessageBox.warning(
                self,
                "Unreal HTTP Setup Failed",
                "Tech Connector could not configure the Unreal HTTP server startup script.\n\n"
                "Expected setup:\n"
                f"- Project: {uproject}\n"
                f"- Script: {script_path}\n"
                "- Project plugin: PythonScriptPlugin enabled\n"
                "- Project plugin: AIStudioBridge installed and enabled\n"
                "- Target config: Config/DefaultEngine.ini\n\n"
                f"{exc}",
            )
            if hasattr(self, "append"):
                self.append(f"\n[Unreal Setup] HTTP server setup failed: {exc}\n")
            return None


def find_dcc_executable(host: str) -> str | None:
    import glob
    import os
    # Search paths for Windows
    paths_dict = {
        "maya": [
            r"C:\Program Files\Autodesk\Maya*\bin\maya.exe",
        ],
        "unreal": [
            r"C:\Program Files\Epic Games\UE_*\Engine\Binaries\Win64\UnrealEditor.exe",
            r"C:\Program Files\Epic Games\UE_*\Engine\Binaries\Win64\UE4Editor.exe",
        ],
        "blender": [
            r"C:\Program Files\Blender Foundation\Blender *\blender.exe",
            r"C:\Program Files\Blender Foundation\Blender*\blender.exe",
        ],
        "substance_painter": [
            r"C:\Program Files\Adobe\Adobe Substance 3D Painter\Adobe Substance 3D Painter.exe",
            r"C:\Program Files\Allegorithmic\Substance Painter\Substance Painter.exe",
        ],
        "motionbuilder": [
            r"C:\Program Files\Autodesk\MotionBuilder*\bin\x64\motionbuilder.exe",
            r"C:\Program Files\Autodesk\MotionBuilder*\bin\motionbuilder.exe",
        ],
        "unity": [
            r"C:\Program Files\Unity\Hub\Editor\*\Editor\Unity.exe",
        ],
        "houdini": [
            r"C:\Program Files\Side Effects Software\Houdini *\bin\houdinifx.exe",
            r"C:\Program Files\Side Effects Software\Houdini *\bin\houdini.exe",
        ],
        "3dsmax": [
            r"C:\Program Files\Autodesk\3ds Max *\3dsmax.exe",
        ],
        "photoshop": [
            r"C:\Program Files\Adobe\Adobe Photoshop *\Photoshop.exe",
        ],
        "gimp": [
            r"C:\Program Files\GIMP *\bin\gimp-*.exe",
        ],
        "godot": [
            r"C:\Program Files\Godot\Godot*.exe",
            r"C:\Program Files\Godot Engine\Godot*.exe",
        ],
    }

    candidates = paths_dict.get(host, [])
    for pattern in candidates:
        matches = glob.glob(pattern)
        if matches:
            matches.sort(reverse=True)
            return matches[0]
    return None
