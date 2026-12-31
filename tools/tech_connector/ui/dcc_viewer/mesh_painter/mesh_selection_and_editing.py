"""Select and edit faces, edges and vertices in the viewport."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
from tech_connector.ui.dcc_viewer.component_picker import (
    ComponentScreenIndex,
    edges_in_rectangle,
    faces_in_rectangle,
    nearest_edge,
    nearest_vertex_index,
    unique_polygon_edges,
    update_selection,
    vertices_in_rectangle,
)
from tech_connector.ui.dcc_viewer.mesh_painter.workers import _ProjectedMeshRaycaster
from tech_connector.ui.dcc_viewer.mesh_painter.geometry import (
    MayaViewportCamera,
    _vec_dot,
    _vec_sub,
)


class MeshSelectionAndEditing:
    """Select and edit faces, edges and vertices in the viewport."""

    @staticmethod
    def _parse_component_index_text(text: str) -> set[int]:
        result: set[int] = set()
        for raw_token in str(text or "").replace(" ", "").split(","):
            token = raw_token.strip()
            if not token:
                continue
            if "-" in token:
                first_text, last_text = token.split("-", 1)
                first, last = int(first_text), int(last_text)
                result.update(range(min(first, last), max(first, last) + 1))
            else:
                result.add(int(token))
        return result

    def prompt_mesh_face_selection(self) -> None:
        current = ",".join(str(value) for value in sorted(self.selected_mesh_face_indices))
        text, ok = QInputDialog.getText(self, "Select Faces", "Face indices (commas and ranges):", text=current)
        if not ok:
            return
        try:
            selected = self._parse_component_index_text(text)
            face_count = len(self._canonical_mesh_topology()[0].faces)
            if selected and max(selected) >= face_count:
                raise IndexError(f"Face index must be below {face_count}.")
            self.selected_mesh_face_indices = selected
            self._resolved_shaded_status = f"Selected {len(selected)} mesh face(s)."
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Face Selection Failed", str(exc))

    def _project_mesh_component_data(self):
        camera = getattr(self, "viewport_camera", MayaViewportCamera())
        width = float(max(1, self.canvas.width()))
        height = float(max(1, self.canvas.height()))
        cache_key = (
            id(self.mesh), id(self.mesh.vertices), id(self.mesh.faces),
            id(getattr(self.mesh, "quad_faces", None)), len(self.mesh.vertices), len(self.mesh.faces),
            len(getattr(self.mesh, "quad_faces", ()) or ()), int(getattr(self, "_paint_geometry_revision", 0)),
            int(width), int(height), tuple(camera.eye), tuple(camera.target), tuple(camera.up),
            float(camera.fov_degrees), str(getattr(self, "viewer_coord_space", "")),
        )
        cached = getattr(self, "_component_projection_cache", None)
        if cache_key == getattr(self, "_component_projection_cache_key", None) and cached is not None:
            return cached
        topology, _colors, _proxies = self._canonical_mesh_topology()
        forward = camera.view_axes()[0]
        raycast_vertices: list[tuple[float, ...]] = []
        projected_vertices: list[tuple[float, float, float]] = []
        for vertex in topology.vertices:
            display_point = self.shared_local_to_display_local(tuple(vertex))
            screen_x, screen_y, projected_depth = camera.project_world_to_screen(display_point, width, height)
            raw_depth = _vec_dot(_vec_sub(display_point, camera.eye), forward)
            raycast_vertices.append((screen_x, screen_y, projected_depth, *display_point, 0.0, 0.0))
            projected_vertices.append((screen_x, screen_y, raw_depth))
        result = (topology, raycast_vertices, projected_vertices, camera)
        triangles: list[tuple[int, int, int]] = []
        triangle_to_face: list[int] = []
        for face_index, face in enumerate(topology.faces):
            for offset in range(1, len(face) - 1):
                triangles.append((int(face[0]), int(face[offset]), int(face[offset + 1])))
                triangle_to_face.append(face_index)
        self._component_face_raycaster = _ProjectedMeshRaycaster(raycast_vertices, triangles)
        self._component_triangle_to_face = triangle_to_face
        self._component_screen_index = ComponentScreenIndex(
            projected_vertices,
            unique_polygon_edges(topology.faces),
            near_clip=camera.near_clip,
        )
        self._component_projection_cache_key = cache_key
        self._component_projection_cache = result
        return result

    def _component_selection_for_mode(self, mode: str) -> set:
        if mode != "Vertex":
            self.selected_mesh_vertex_indices.clear()
        if mode != "Edge":
            self.selected_mesh_edges.clear()
        if mode != "Face":
            self.selected_mesh_face_indices.clear()
        if mode == "Vertex":
            return self.selected_mesh_vertex_indices
        if mode == "Edge":
            return self.selected_mesh_edges
        return self.selected_mesh_face_indices

    def select_mesh_component_at_viewport_position(self, position: QPointF, mode: str, modifiers: Any = Qt.NoModifier) -> Any:
        """Select a visible mesh vertex, edge, or polygon from a viewport click."""
        topology, raycast_vertices, projected_vertices, camera = self._project_mesh_component_data()

        selected_component: Any = None
        if mode == "Vertex":
            index = getattr(self, "_component_screen_index", None)
            selected_component = index.nearest_vertex(position.x(), position.y()) if index is not None else nearest_vertex_index(
                projected_vertices, position.x(), position.y(), near_clip=camera.near_clip,
            )
        elif mode == "Edge":
            index = getattr(self, "_component_screen_index", None)
            selected_component = index.nearest_edge(position.x(), position.y()) if index is not None else nearest_edge(
                projected_vertices,
                unique_polygon_edges(topology.faces),
                position.x(),
                position.y(),
                near_clip=camera.near_clip,
            )
        else:
            raycaster = getattr(self, "_component_face_raycaster", None)
            triangle_to_face = getattr(self, "_component_triangle_to_face", ())
            triangle_index = raycaster.face_indices_at(
                [(position.x(), position.y())], tolerance=0.02,
            )[0] if raycaster is not None else None
            if triangle_index is not None:
                selected_component = triangle_to_face[triangle_index]

        selection = self._component_selection_for_mode(mode)
        update_selection(
            selection,
            () if selected_component is None else (selected_component,),
            shift=bool(modifiers & Qt.ShiftModifier),
            control=bool(modifiers & Qt.ControlModifier),
        )

        component_name = mode.casefold()
        self._resolved_shaded_status = f"Selected {len(selection)} mesh {component_name}{'' if len(selection) == 1 else 's'}."
        self.update_viewport_status()
        self.canvas.update()
        return selected_component

    def select_mesh_components_in_viewport_rectangle(
        self, start: QPointF, end: QPointF, mode: str, modifiers: Any = Qt.NoModifier,
    ) -> set:
        topology, _raycast_vertices, projected_vertices, camera = self._project_mesh_component_data()
        bounds = (start.x(), start.y(), end.x(), end.y())
        if mode == "Vertex":
            hits = vertices_in_rectangle(projected_vertices, *bounds, near_clip=camera.near_clip)
        elif mode == "Edge":
            hits = edges_in_rectangle(
                projected_vertices, unique_polygon_edges(topology.faces), *bounds, near_clip=camera.near_clip,
            )
        else:
            hits = faces_in_rectangle(
                projected_vertices, topology.faces, *bounds, near_clip=camera.near_clip,
            )
        selection = self._component_selection_for_mode(mode)
        update_selection(
            selection,
            hits,
            shift=bool(modifiers & Qt.ShiftModifier),
            control=bool(modifiers & Qt.ControlModifier),
        )
        self._resolved_shaded_status = f"Marquee selected {len(selection)} mesh {mode.casefold()}{'' if len(selection) == 1 else 's'}."
        self.update_viewport_status()
        self.canvas.update()
        return set(selection)

    def clear_mesh_component_selection(self) -> None:
        self.selected_mesh_vertex_indices.clear()
        self.selected_mesh_edges.clear()
        self.selected_mesh_face_indices.clear()
        self._resolved_shaded_status = "Mesh component selection cleared."
        self.update_viewport_status()
        self.canvas.update()

    def select_all_mesh_components(self, mode: str) -> set:
        topology, _colors, _proxies = self._canonical_mesh_topology()
        selection = self._component_selection_for_mode(mode)
        if mode == "Vertex":
            selection.update(range(len(topology.vertices)))
        elif mode == "Edge":
            selection.update(unique_polygon_edges(topology.faces))
        else:
            selection.update(range(len(topology.faces)))
        self._resolved_shaded_status = f"Selected all {len(selection)} mesh {mode.casefold()} components."
        self.update_viewport_status()
        self.canvas.update()
        return set(selection)

    def grow_mesh_component_selection(self) -> set:
        """Expand the active polygon-component selection by one adjacency step."""
        mode = str(getattr(self, "viewport_mode", "Selection") or "Selection")
        if mode not in {"Vertex", "Edge", "Face"}:
            return set()
        topology, _colors, _proxies = self._canonical_mesh_topology()
        all_edges = set(unique_polygon_edges(topology.faces))
        selection = self._component_selection_for_mode(mode)
        if mode == "Vertex":
            adjacent = {
                other
                for first, second in all_edges
                for vertex, other in ((first, second), (second, first))
                if vertex in selection
            }
        elif mode == "Edge":
            vertices = {vertex for edge in selection for vertex in edge}
            adjacent = {edge for edge in all_edges if vertices.intersection(edge)}
        else:
            selected_edges = {
                edge
                for index in selection
                for edge in unique_polygon_edges((topology.faces[index],))
            }
            adjacent = {
                index
                for index, face in enumerate(topology.faces)
                if selected_edges.intersection(unique_polygon_edges((face,)))
            }
        selection.update(adjacent)
        self._resolved_shaded_status = f"Grew {mode.casefold()} selection to {len(selection)} component(s)."
        self.update_viewport_status()
        self.canvas.update()
        return set(selection)

    def shrink_mesh_component_selection(self) -> set:
        """Remove the one-ring boundary from the active component selection."""
        mode = str(getattr(self, "viewport_mode", "Selection") or "Selection")
        if mode not in {"Vertex", "Edge", "Face"}:
            return set()
        topology, _colors, _proxies = self._canonical_mesh_topology()
        all_edges = set(unique_polygon_edges(topology.faces))
        selection = self._component_selection_for_mode(mode)
        if mode == "Vertex":
            boundary = {
                selected
                for first, second in all_edges
                for selected, other in ((first, second), (second, first))
                if selected in selection and other not in selection
            }
        elif mode == "Edge":
            selected_vertices = {vertex for edge in selection for vertex in edge}
            boundary_vertices = {
                vertex
                for edge in all_edges - set(selection)
                for vertex in edge
                if vertex in selected_vertices
            }
            boundary = {edge for edge in selection if boundary_vertices.intersection(edge)}
        else:
            edge_faces: dict[tuple[int, int], set[int]] = {}
            for index, face in enumerate(topology.faces):
                for edge in unique_polygon_edges((face,)):
                    edge_faces.setdefault(edge, set()).add(index)
            boundary = {
                index
                for index in selection
                if any(neighbors - selection for edge, neighbors in edge_faces.items() if index in neighbors)
            }
        selection.difference_update(boundary)
        self._resolved_shaded_status = f"Shrank {mode.casefold()} selection to {len(selection)} component(s)."
        self.update_viewport_status()
        self.canvas.update()
        return set(selection)

    def prompt_mesh_vertex_selection(self) -> None:
        current = ",".join(str(value) for value in sorted(self.selected_mesh_vertex_indices))
        text, ok = QInputDialog.getText(self, "Select Vertices", "Vertex indices (commas and ranges):", text=current)
        if not ok:
            return
        try:
            selected = self._parse_component_index_text(text)
            if selected and max(selected) >= len(self.mesh.vertices):
                raise IndexError(f"Vertex index must be below {len(self.mesh.vertices)}.")
            self.selected_mesh_vertex_indices = selected
            self._resolved_shaded_status = f"Selected {len(selected)} mesh vertex/vertices."
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Vertex Selection Failed", str(exc))

    def prompt_mesh_edge_selection(self) -> None:
        current = ", ".join(f"{first}-{second}" for first, second in sorted(self.selected_mesh_edges))
        text, ok = QInputDialog.getText(
            self,
            "Select Edges",
            "Vertex pairs (for example 0-1, 4-5):",
            text=current,
        )
        if not ok:
            return
        try:
            selected: set[tuple[int, int]] = set()
            for token in str(text).replace(";", ",").split(","):
                token = token.strip()
                if not token:
                    continue
                values = token.split("-")
                if len(values) != 2:
                    raise ValueError(f"Invalid edge pair: {token}")
                edge = tuple(sorted((int(values[0]), int(values[1]))))
                if edge[0] == edge[1] or edge[0] < 0 or edge[1] >= len(self.mesh.vertices):
                    raise IndexError(f"Invalid mesh edge: {token}")
                selected.add(edge)
            self.selected_mesh_edges = selected
            self._resolved_shaded_status = f"Selected {len(selected)} mesh edge(s)."
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Edge Selection Failed", str(exc))

    def prompt_split_selected_edge_loop(self) -> None:
        if len(self.selected_mesh_edges) != 1:
            QMessageBox.warning(self, "Insert Edge Loop", "Select exactly one seed edge first.")
            return
        divisions, ok = QInputDialog.getInt(self, "Insert Edge Loop", "Cuts:", 1, 1, 64, 1)
        if ok:
            self.run_modeling_command_from_ui(
                "modeling.split_edge_loop",
                {"edge": list(next(iter(self.selected_mesh_edges))), "divisions": int(divisions)},
            )

    def prompt_bevel_selected_edges(self) -> None:
        if not self.selected_mesh_edges:
            QMessageBox.warning(self, "Bevel Edges", "Select one or more edges first.")
            return
        width, ok = QInputDialog.getDouble(self, "Bevel Edges", "Width:", 0.1, 0.000001, 100000.0, 5)
        if ok:
            self.run_modeling_command_from_ui(
                "modeling.bevel_edges",
                {"edges": [list(edge) for edge in sorted(self.selected_mesh_edges)], "width": float(width)},
            )

    def prompt_bridge_selected_edge_loops(self) -> None:
        """Bridge two closed, equally sized loops from the current edge selection."""
        remaining = {tuple(sorted(edge)) for edge in self.selected_mesh_edges}
        components: list[set[tuple[int, int]]] = []
        while remaining:
            component = {remaining.pop()}
            vertices = set(next(iter(component)))
            changed = True
            while changed:
                changed = False
                for edge in list(remaining):
                    if vertices.intersection(edge):
                        remaining.remove(edge)
                        component.add(edge)
                        vertices.update(edge)
                        changed = True
            components.append(component)
        if len(components) != 2:
            QMessageBox.warning(self, "Bridge Edge Loops", "Select exactly two separate closed edge loops.")
            return

        def ordered_loop(edges: set[tuple[int, int]]) -> list[int]:
            graph: dict[int, list[int]] = {}
            for first, second in edges:
                graph.setdefault(first, []).append(second)
                graph.setdefault(second, []).append(first)
            if len(graph) < 3 or any(len(neighbors) != 2 for neighbors in graph.values()):
                raise ValueError("Each bridge selection must be one closed, non-branching edge loop.")
            start = min(graph)
            ordered = [start]
            previous = None
            current = start
            while True:
                candidates = sorted(value for value in graph[current] if value != previous)
                following = candidates[0]
                if following == start:
                    break
                if following in ordered:
                    raise ValueError("The selected edge loop crosses or branches.")
                ordered.append(following)
                previous, current = current, following
            if len(ordered) != len(graph):
                raise ValueError("The selected edges do not form one complete loop.")
            return ordered

        try:
            loops = [ordered_loop(component) for component in components]
            if len(loops[0]) != len(loops[1]):
                raise ValueError("Bridge loops must contain the same number of vertices.")
            self.run_modeling_command_from_ui(
                "modeling.bridge_edge_loops",
                {"first_loop": loops[0], "second_loop": loops[1]},
            )
        except Exception as exc:
            QMessageBox.warning(self, "Bridge Edge Loops", str(exc))

    def prompt_generate_mesh_lods(self) -> None:
        native_model = getattr(self, "_native_scene_model", None)
        source_path = str(getattr(native_model, "source_path", "") or "")
        if not source_path or not Path(source_path).is_file():
            QMessageBox.warning(
                self,
                "Generate Mesh LODs",
                "Import a saved FBX, glTF, USD, Alembic, OBJ, or STL scene before generating LODs.",
            )
            return
        output_dir = QFileDialog.getExistingDirectory(
            self,
            "Mesh LOD Output Folder",
            str(Path(source_path).parent / (Path(source_path).stem + "_LODs")),
            options=QFileDialog.DontUseNativeDialog,
        )
        if not output_dir:
            return
        try:
            result = self.execute_adaptive_scene_command(
                "engine.generate_mesh_lods",
                {"source_path": source_path, "output_dir": output_dir, "force_local": True},
            )
            self._resolved_shaded_status = str(result.get("message") or "Generating mesh LODs.")
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Generate Mesh LODs", str(exc))

    def prompt_compile_runtime_geometry(self, kind: str) -> None:
        is_point = str(kind) == "point"
        suffix = ".tcsurfels" if is_point else ".tcvmesh"
        title = "Compile Point Runtime Proxy" if is_point else "Compile Virtualized Hard Surface"
        path, _filter = QFileDialog.getSaveFileName(
            self,
            title,
            str(Path.home() / f"{getattr(self.mesh, 'name', 'mesh')}{suffix}"),
            f"Tech Connector Runtime Geometry (*{suffix})",
            options=QFileDialog.DontUseNativeDialog,
        )
        if not path:
            return
        command = "engine.compile_point_runtime_proxy" if is_point else "engine.compile_virtualized_hard_surface"
        try:
            result = self.execute_adaptive_scene_command(command, {"output_path": path, "force_local": True})
            self._resolved_shaded_status = str(result.get("message") or f"Compiling {kind} runtime geometry.")
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, title, str(exc))

    def prompt_extrude_selected_faces(self, *, all_faces: bool = False) -> None:
        distance, ok = QInputDialog.getDouble(self, "Extrude Faces", "Distance:", 0.1, -100000.0, 100000.0, 4)
        if ok:
            self.run_modeling_command_from_ui(
                "modeling.extrude_faces",
                {"distance": float(distance), "all_faces": bool(all_faces)},
            )

    def run_modeling_command_from_ui(self, command: str, payload: dict[str, Any] | None = None) -> None:
        try:
            result = self.execute_adaptive_scene_command(command, dict(payload or {}))
            self._resolved_shaded_status = str(result.get("message") or f"Executed {command}.")
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Modeling Command Failed", str(exc))
