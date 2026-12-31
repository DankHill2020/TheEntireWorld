"""Import, export, transfer and refine skin weights."""

import traceback

from maya_tools.Rigging.mocap.hik_ui_bindings import MAYA_HOST, QtWidgets, cmds

if MAYA_HOST:
    from maya_tools.Rigging import skinning_utils
else:
    from tech_connector.services.dcc.tc_hik_ui_host import skinning_utils


class HIKSkinningMixin:
    def _build_skinning_tab(self):
        """Move all skinning tools into a dedicated, scrollable tab."""
        scroll_area = QtWidgets.QScrollArea()
        scroll_area.setWidgetResizable(True)
        skin_container = QtWidgets.QWidget()
        self.skinning_layout = QtWidgets.QVBoxLayout(skin_container)
        self.skinning_layout.setContentsMargins(10, 10, 10, 10)

        self.rig_layout.removeWidget(self.skin_group)
        self.skin_group.setParent(skin_container)
        self.skinning_layout.addWidget(self.skin_group)
        self.skinning_layout.addStretch()

        scroll_area.setWidget(skin_container)
        self.tabs.addTab(scroll_area, "Skinning")

    def export_skin_weights(self):
        if MAYA_HOST:
            self._reload_rig_stack()
        meshes = cmds.ls(selection=True) or []
        if not meshes:
            self._notify_operation(
                "Export Skin Weights",
                "Select one or more skinned meshes to export.",
                "warning",
            )
            return
        export_dir = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Export Skin Weights", "C:/temp/weights"
        )
        if export_dir:
            return skinning_utils.export_skin_weights(meshes, export_dir)

    def import_skin_weights(self):
        self._reload_rig_stack()
        meshes = cmds.ls(selection=True) or []
        if not meshes:
            self._notify_operation(
                "Import Skin Weights",
                "Select one or more meshes to receive the saved skin weights.",
                "warning",
            )
            return None
        import_dir = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Import Skin Weights", "C:/temp/weights"
        )
        if not import_dir:
            return None
        if self.host_mode == "tech_connector":
            # The graph uses native IDs. Maya's rename dialog and topology
            # override do not apply to its v1 skin snapshots.
            try:
                imported = skinning_utils.import_skin_weights(meshes, import_dir)
            except (OSError, KeyError, ValueError) as exc:
                self._notify_operation("Skin Import Failed", str(exc), "error")
                return None
            if imported:
                self._notify_operation(
                    "Skin Import Complete",
                    "Imported {} skin weight file{}.".format(len(imported), "" if len(imported) == 1 else "s"),
                    "success",
                )
            else:
                self._notify_operation(
                    "Import Skin Weights", "No saved skins matched the selected meshes.", "warning"
                )
            return imported
        result = skinning_utils.import_skin_weights(
            meshes,
            import_dir,
            missing_influence_resolver=self._confirm_skin_influence_renames,
            allow_topology_mismatch=(
                self.allow_skin_topology_mismatch_checkbox.isChecked()
            ),
        )
        if self.host_mode == "maya" and isinstance(result, dict):
            imported = list(result.get("imported_meshes") or [])
            influence_reports = list(result.get("influence_reports") or [])
            failure_reports = list(result.get("failure_reports") or [])
            preserved_count = sum(
                len(report.get("preserved_influences") or [])
                for report in influence_reports
            )
            added_count = sum(
                len(report.get("added_influences") or [])
                for report in influence_reports
            )
            mapped_count = sum(
                len(report.get("mapped_influences") or [])
                for report in influence_reports
            )
            renamed_count = sum(
                len(report.get("renamed_influences") or [])
                for report in influence_reports
            ) + sum(
                len(report.get("renamed_influences") or [])
                for report in failure_reports
            )
            topology_overrides = [
                report.get("topology_mismatch_override")
                for report in influence_reports
                if report.get("topology_mismatch_override")
            ]
            overridden_mesh_count = len(topology_overrides)
            initialized_extra_vertex_count = sum(
                len(report.get("initialized_extra_vertices") or [])
                for report in topology_overrides
            )
            summary = (
                "Imported skin weights for {0} mesh(es).\r\n"
                "Existing bind influences preserved: {1}.\r\n"
                "Missing imported influences added: {2}.\r\n"
                "Saved influence names remapped: {3}.\r\n"
                "Confirmed scene joint renames: {4}.\r\n"
                "Topology overrides: {5}; extra target vertices initialized: {6}."
            ).format(
                len(imported), preserved_count, added_count,
                mapped_count, renamed_count,
                overridden_mesh_count, initialized_extra_vertex_count,
            )
            empty_twists = [
                "{} has {} twist joints with zero source weight. {}".format(
                    report["mesh"], len(report["empty_source_twists"]),
                    ", ".join(report["empty_source_twists"])
                )
                for report in influence_reports if report.get("empty_source_twists")
            ]
            if empty_twists:
                summary = "\r\n".join(empty_twists + [summary])
            if failure_reports:
                details = []
                for report in failure_reports:
                    if report.get("reason") != "missing_influences":
                        details.append(
                            "{}: {}".format(
                                report.get("mesh", "Unknown mesh"),
                                report.get("message", "Import failed."),
                            )
                        )
                        continue
                    details.append(
                        "{} was skipped; these required influences were not "
                        "found:".format(report.get("mesh", "Unknown mesh"))
                    )
                    renamed = report.get("renamed_influences") or []
                    if renamed:
                        details.append(
                            "  Confirmed suggested renames were applied. Resolve "
                            "the remaining influences below, then import again."
                        )
                    suggestions = report.get("similar_influences") or {}
                    for influence in report.get("missing_influences") or []:
                        matches = suggestions.get(influence) or []
                        match_text = (
                            " Possible match{}: {}".format(
                                "es" if len(matches) != 1 else "",
                                ", ".join(matches),
                            )
                            if matches else " No similar scene joint was found."
                        )
                        details.append("  - {}.{}".format(influence, match_text))
                message = "{}\r\nSkipped meshes: {}.\r\n{}".format(
                    summary,
                    len(failure_reports),
                    "\r\n".join(details),
                )
                title = (
                    "Skin Import Partially Complete"
                    if imported else "Skin Import Failed"
                )
                severity = "warning" if imported else "error"
                self._notify_operation(title, message, severity)
            else:
                message = (
                    "{}\r\nReverse-foot joints were left unchanged; they snap after T-pose."
                ).format(summary)
                self._notify_operation(
                    "Skin Import Complete", message, "warning" if empty_twists else "success"
                )
        return result

    def _confirm_skin_influence_renames(
            self, mesh, proposals, unresolved, ambiguous):
        """Ask before applying safe, formatting-only influence renames."""
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle("Rename Suggested Skin Influences?")
        dialog.setModal(True)
        dialog.resize(650, 480)

        layout = QtWidgets.QVBoxLayout(dialog)
        heading = QtWidgets.QLabel(
            "The skin-weight map for '{}' has high-confidence joint-name "
            "matches. Review them before Maya renames any scene joints."
            .format(mesh)
        )
        heading.setWordWrap(True)
        layout.addWidget(heading)

        lines = ["Current scene joint  →  Required weight-map name"]
        for saved_name, scene_joint in proposals.items():
            lines.append(
                "{}  →  {}".format(
                    skinning_utils._influence_node_name(scene_joint),
                    skinning_utils._influence_leaf_name(saved_name),
                )
            )
        if unresolved:
            lines.append("")
            lines.append("No safe automatic match:")
            lines.extend(
                "  - {}".format(skinning_utils._influence_leaf_name(name))
                for name in unresolved
            )
        if ambiguous:
            lines.append("")
            lines.append("Ambiguous matches (will not be renamed):")
            for saved_name, matches in ambiguous.items():
                lines.append(
                    "  - {}: {}".format(
                        skinning_utils._influence_leaf_name(saved_name),
                        ", ".join(
                            skinning_utils._influence_node_name(match)
                            for match in matches
                        ),
                    )
                )

        mapping_view = QtWidgets.QPlainTextEdit(dialog)
        mapping_view.setReadOnly(True)
        mapping_view.setPlainText("\r\n".join(lines))
        mapping_view.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        layout.addWidget(mapping_view, 1)

        warning = QtWidgets.QLabel(
            "Only the listed high-confidence matches will be renamed. "
            "Left/right sides are never crossed. If unresolved items remain, "
            "the mesh import will stay skipped until they are fixed and the "
            "import is run again."
        )
        warning.setWordWrap(True)
        layout.addWidget(warning)

        buttons = QtWidgets.QDialogButtonBox(dialog)
        rename_button = buttons.addButton(
            "Rename Suggested Joints",
            QtWidgets.QDialogButtonBox.AcceptRole,
        )
        rename_button.setDefault(True)
        buttons.addButton(QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        result = dialog.exec() if hasattr(dialog, "exec") else dialog.exec_()
        return result == QtWidgets.QDialog.Accepted

    def auto_hammer_weight_spikes(self):
        """Repair isolated whole-mesh weight outliers without softening valid gradients."""
        self._reload_rig_stack()
        try:
            result = skinning_utils.smooth_skin_weights_spatial_from_selection(
                radius=self.spatial_smooth_radius.value(),
                iterations=self.spatial_smooth_iterations.value(),
                strength=self.spatial_smooth_strength.value(),
                max_influences=self.spatial_smooth_max_influences.value(),
                normal_angle=self.spatial_smooth_normal_angle.value(),
                max_neighbors=self.spatial_smooth_max_neighbors.value(),
                cross_region_share=self.spatial_smooth_cross_region.value(),
                entire_mesh=True,
                automatic_radius=True,
                artifact_only=True,
            )
        except Exception as exc:
            traceback.print_exc()
            self._notify_operation(
                "Surface-Spatial Skin Smoothing",
                "Failed to smooth skin weights:\r\n{}".format(exc),
                "error",
            )
            return

        if result.get("cancelled") and not result.get("iterations"):
            cmds.warning("Surface-spatial skin smoothing was cancelled before weights were changed.")
            return
        if not result.get("changedVertices") or result.get("maxDelta", 0.0) <= 1.0e-6:
            self._notify_operation(
                "Surface-Spatial Skin Smoothing",
                (
                    "No isolated weight spikes were found among {inspectedVertices} vertices.\r\n\r\n"
                    "Coherent gradients and boundary vertices are intentionally preserved."
                ).format(**result),
                "warning",
            )
            return
        self._notify_operation(
            "Surface-Spatial Skin Smoothing",
            (
                "Hammered {changedVertices} detected weight spikes on {mesh}.\r\n"
                "Detected from weights: {weightArtifactVertices}; posed deformation: {deformationArtifactVertices}.\r\n"
                "Inspected {inspectedVertices} vertices without changing coherent gradients.\r\n"
                "Completed {iterations} iteration(s) with radius {radius:g}.\r\n"
                "Largest weight change: {maxDelta:.4f}."
                "{radius_note}"
            ).format(
                radius_note=(
                    "\r\nAutomatic surface radius: {radius:g}.".format(**result)
                    if result.get("automaticRadius") else (
                        "\r\nRadius auto-expanded from {requestedRadius:g} to {radius:g} with a blending margin.".format(**result)
                        if result.get("autoExpandedRadius") else ""
                    )
                ),
                **result
            ),
            "success",
        )

    def smooth_skin_weights_spatially(self):
        """Smooth a selected mesh, or restrict diffusion to selected vertices."""
        self._reload_rig_stack()
        try:
            result = skinning_utils.smooth_skin_weights_spatial_from_selection(
                radius=self.spatial_smooth_radius.value(),
                iterations=self.spatial_smooth_iterations.value(),
                strength=self.spatial_smooth_strength.value(),
                max_influences=self.spatial_smooth_max_influences.value(),
                normal_angle=self.spatial_smooth_normal_angle.value(),
                max_neighbors=self.spatial_smooth_max_neighbors.value(),
                cross_region_share=self.spatial_smooth_cross_region.value(),
                entire_mesh=False,
                automatic_radius=True,
                artifact_only=False,
            )
        except Exception as exc:
            traceback.print_exc()
            self._notify_operation(
                "Smooth Skin Weights",
                "Failed to smooth skin weights:\r\n{}".format(exc),
                "error",
            )
            return

        if result.get("cancelled") and not result.get("iterations"):
            cmds.warning("Skin-weight smoothing was cancelled before weights were changed.")
            return
        if not result.get("changedVertices") or result.get("maxDelta", 0.0) <= 1.0e-6:
            self._notify_operation(
                "Smooth Skin Weights",
                "No skin weights changed on the requested vertices.",
                "warning",
            )
            return
        self._notify_operation(
            "Smooth Skin Weights",
            (
                "Smoothed {changedVertices} of {vertices} requested vertices on {mesh}.\r\n"
                "Completed {iterations} iteration(s) with automatic radius {radius:g}.\r\n"
                "Largest weight change: {maxDelta:.4f}."
            ).format(**result),
            "success",
        )

    def activate_spatial_skin_smooth_brush(self):
        self._reload_rig_stack()
        try:
            result = skinning_utils.activate_surface_spatial_smooth_brush(
                radius=self.spatial_smooth_radius.value(),
                iterations=max(1, min(4, self.spatial_smooth_iterations.value())),
                strength=self.spatial_smooth_strength.value(),
                max_influences=self.spatial_smooth_max_influences.value(),
                normal_angle=self.spatial_smooth_normal_angle.value(),
                max_neighbors=self.spatial_smooth_max_neighbors.value(),
                cross_region_share=self.spatial_smooth_cross_region.value(),
            )
            cmds.warning("Surface Spatial Smooth Brush active on {}. Press Q or Exit Brush when done.".format(
                result.get("mesh")))
        except Exception as exc:
            traceback.print_exc()
            self._notify_operation(
                "Surface Smooth Brush",
                "Could not activate the brush:\r\n{}".format(exc),
                "error",
            )

    def deactivate_spatial_skin_smooth_brush(self):
        if MAYA_HOST:
            skinning_utils.deactivate_surface_spatial_smooth_brush()

    def transfer_skin_weights_from_selection(self):
        selection = cmds.ls(selection=True) or []
        if len(selection) < 2:
            self._notify_operation(
                "Transfer Skin Weights",
                "Select one or more skinned source meshes, then select the target mesh last.",
                "warning",
            )
            return

        result = skinning_utils.transfer_skin_weights_from_selection()
        if not result:
            self._notify_operation(
                "Transfer Skin Weights",
                "Skin weight transfer failed. Check the Script Editor for details.",
                "warning",
            )
            return

        self._notify_operation(
            "Transfer Skin Weights",
            (
                f"Transferred skin weights to '{selection[-1]}'.\r\n"
                f"Created skinCluster: {result.get('skinCluster')}"
            ),
            "success",
        )
