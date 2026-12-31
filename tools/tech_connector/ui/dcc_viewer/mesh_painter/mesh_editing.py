"""Apply modeling commands and update the mesh topology."""

from __future__ import annotations

from typing import Any
from PySide6.QtGui import QColor
from tech_connector.ui.dcc_viewer.mesh_painter.workers import MeshVertex3D


class MeshEditing:
    """Apply modeling commands and update the mesh topology."""

    def _canonical_mesh_topology(self):
        from collections import Counter
        from tech_connector.game_engine.authoring.tc_mesh_modeling_service import MeshTopology

        mesh = self.mesh
        vertices = [(vertex.x, vertex.y, vertex.z) for vertex in mesh.vertices]
        quad_faces = list(getattr(mesh, "quad_faces", []) or [])
        triangle_faces = list(getattr(mesh, "faces", []) or [])
        fallback_triangles = Counter()
        for face in quad_faces:
            fallback_triangles[tuple(sorted((face[0], face[1], face[2])))] += 1
            fallback_triangles[tuple(sorted((face[0], face[2], face[3])))] += 1
        unmatched_triangles = []
        unmatched_indices = []
        for index, face in enumerate(triangle_faces):
            key = tuple(sorted(face))
            if fallback_triangles[key] > 0:
                fallback_triangles[key] -= 1
            else:
                unmatched_triangles.append(tuple(face))
                unmatched_indices.append(index)
        polygons = [tuple(face) for face in quad_faces] + unmatched_triangles
        default_color = QColor(getattr(mesh, "proxy_fill_color", QColor(125, 145, 170, 255)))
        quad_colors = list(getattr(mesh, "quad_face_colors", []) or [])
        triangle_colors = list(getattr(mesh, "face_colors", []) or [])
        quad_proxies = list(getattr(mesh, "quad_proxy_indices", []) or [])
        triangle_proxies = list(getattr(mesh, "face_proxy_indices", []) or [])
        colors = [QColor(quad_colors[index]) if index < len(quad_colors) else QColor(default_color) for index in range(len(quad_faces))]
        colors.extend(QColor(triangle_colors[index]) if index < len(triangle_colors) else QColor(default_color) for index in unmatched_indices)
        proxies = [quad_proxies[index] if index < len(quad_proxies) else -1 for index in range(len(quad_faces))]
        proxies.extend(triangle_proxies[index] if index < len(triangle_proxies) else -1 for index in unmatched_indices)
        return MeshTopology.from_data(vertices, polygons), colors, proxies

    def _apply_mesh_edit_result(self, result, source_colors: list[QColor], source_proxies: list[int]) -> None:
        old_vertices = list(self.mesh.vertices)
        vertex_sources = {int(key): int(value) for key, value in dict(result.metadata.get("vertex_sources") or {}).items()}
        vertex_interpolation = dict(result.metadata.get("vertex_interpolation") or {})
        new_vertices = []
        for index, point in enumerate(result.topology.vertices):
            blend = vertex_interpolation.get(str(index))
            if isinstance(blend, dict):
                sources = [int(value) for value in blend.get("sources", ())]
                weights = [float(value) for value in blend.get("weights", ())]
                if sources and len(sources) == len(weights) and all(0 <= value < len(old_vertices) for value in sources):
                    u = sum(old_vertices[source].u * weight for source, weight in zip(sources, weights))
                    v = sum(old_vertices[source].v * weight for source, weight in zip(sources, weights))
                    new_vertices.append(MeshVertex3D(point[0], point[1], point[2], u, v))
                    continue
            source_index = vertex_sources.get(index, index)
            source = old_vertices[source_index] if 0 <= source_index < len(old_vertices) else None
            new_vertices.append(MeshVertex3D(point[0], point[1], point[2], source.u if source else 0.0, source.v if source else 0.0))

        face_sources = list(result.face_sources or range(len(result.topology.faces)))
        polygons = list(result.topology.faces)
        polygon_colors = [
            QColor(source_colors[source]) if 0 <= source < len(source_colors) else QColor(self.mesh.proxy_fill_color)
            for source in face_sources
        ]
        polygon_proxies = [source_proxies[source] if 0 <= source < len(source_proxies) else -1 for source in face_sources]
        self.mesh.vertices = new_vertices
        self.mesh.quad_faces = []
        self.mesh.quad_face_colors = []
        self.mesh.quad_proxy_indices = []
        self.mesh.faces = []
        self.mesh.face_colors = []
        self.mesh.face_proxy_indices = []
        for polygon_index, polygon in enumerate(polygons):
            color = polygon_colors[polygon_index]
            proxy = polygon_proxies[polygon_index]
            if len(polygon) == 4:
                self.mesh.quad_faces.append(tuple(polygon))
                self.mesh.quad_face_colors.append(QColor(color))
                self.mesh.quad_proxy_indices.append(proxy)
            for offset in range(1, len(polygon) - 1):
                self.mesh.faces.append((polygon[0], polygon[offset], polygon[offset + 1]))
                self.mesh.face_colors.append(QColor(color))
                self.mesh.face_proxy_indices.append(proxy)
        self.sync_gpu_viewport(full=True)
        self.refresh_scene_outliner()
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()

    def _execute_tc_modeling_command(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        if command == "modeling.restore_default_pose":
            self.push_viewer_undo_state("Restore default mesh pose")
            try:
                vertex_count = self.mesh.restore_default_pose()
            except Exception:
                self._viewer_undo_stack.pop()
                raise
            self.sync_gpu_viewport(full=True)
            if getattr(self, "canvas", None) is not None:
                self.canvas.update()
            return {
                "operation": command,
                "message": f"Restored the default shape for {vertex_count} vertices.",
                "vertex_count": vertex_count,
                "default_pose_revision": self.mesh.default_pose.revision,
            }
        if command == "modeling.update_default_pose":
            self.push_viewer_undo_state("Update default mesh pose")
            pose = self.mesh.update_default_pose()
            return {
                "operation": command,
                "message": f"Stored the current shape as default for {len(pose.positions)} vertices.",
                "vertex_count": len(pose.positions),
                "default_pose_revision": pose.revision,
            }

        from tech_connector.game_engine.authoring.tc_mesh_modeling_service import (
            bevel_edges,
            bridge_edge_loops,
            delete_faces,
            extrude_faces,
            merge_vertices,
            split_edge_loop,
            triangulate_faces,
        )

        topology, colors, proxies = self._canonical_mesh_topology()
        face_indices = set(int(value) for value in payload.get("face_indices", payload.get("faces", ())))
        vertex_indices = set(int(value) for value in payload.get("vertex_indices", payload.get("vertices", ())))
        if not face_indices:
            face_indices = set(self.selected_mesh_face_indices)
        if not vertex_indices:
            vertex_indices = set(self.selected_mesh_vertex_indices)
        if payload.get("all_faces"):
            face_indices = set(range(len(topology.faces)))
        if command == "modeling.extrude_faces":
            result = extrude_faces(topology, face_indices, distance=float(payload.get("distance", 0.1)))
        elif command == "modeling.delete_faces":
            if not face_indices:
                raise ValueError("Select at least one face before deleting.")
            result = delete_faces(topology, face_indices)
        elif command == "modeling.triangulate_faces":
            if not face_indices and not payload.get("all_faces"):
                raise ValueError("Select faces or request all_faces=True before triangulating.")
            result = triangulate_faces(topology, face_indices)
        elif command == "modeling.merge_vertices":
            result = merge_vertices(topology, vertex_indices, threshold=float(payload.get("threshold", 1.0e-5)))
        elif command == "modeling.bridge_edge_loops":
            result = bridge_edge_loops(topology, payload.get("first_loop", ()), payload.get("second_loop", ()))
        elif command == "modeling.split_edge_loop":
            edge = payload.get("edge") or (next(iter(self.selected_mesh_edges)) if len(self.selected_mesh_edges) == 1 else ())
            result = split_edge_loop(topology, edge, divisions=int(payload.get("divisions", 1)))
        elif command == "modeling.bevel_edges":
            edges = payload.get("edges") or self.selected_mesh_edges
            result = bevel_edges(topology, edges, width=float(payload.get("width", 0.1)))
        else:
            raise ValueError(f"No TC-native modeling executor is registered for {command}.")
        self.push_viewer_undo_state(result.operation)
        self._apply_mesh_edit_result(result, colors, proxies)
        self.selected_mesh_face_indices = set(result.affected_faces or result.created_faces)
        self.selected_mesh_vertex_indices = set(result.created_vertices)
        self.selected_mesh_edges = set()
        return {
            "operation": result.operation,
            "message": f"{result.operation.split('.')[-1].replace('_', ' ').title()} complete: {len(result.topology.vertices)} vertices, {len(result.topology.faces)} polygon faces.",
            "vertex_count": len(result.topology.vertices),
            "face_count": len(result.topology.faces),
            "created_vertices": list(result.created_vertices),
            "created_faces": list(result.created_faces),
            "affected_faces": list(result.affected_faces),
        }
