"""Adjust grids, perspective guides and framing overlays."""

from __future__ import annotations

from PySide6.QtCore import QPointF


class CompositionGuides:
    """Adjust grids, perspective guides and framing overlays."""

    def _toggle_grid(self, checked: bool):
        self.view.set_grid_enabled(checked)
        self.grid_toggle_btn.setText("Grid on" if checked else "Grid off")

    def _change_grid_size(self, size: int):
        self.view.set_grid_size(size)

    def _change_perspective_mode(self, mode: str):
        self.view.set_perspective_mode(mode)

    def _toggle_perspective_guides(self, checked: bool):
        self.view.show_perspective_guides = checked
        self.view.viewport().update()

    def _change_ray_density(self, density: int):
        self.view.perspective_ray_density = density
        self.view.viewport().update()

    def _change_guide_opacity(self, value: int):
        """Set guide line opacity from the 5–100 slider (maps to 0.05–1.0)."""
        self.view.guide_opacity = value / 100.0
        self.view.viewport().update()
        self.view.show_hud_toast(f"💡 Guide Opacity: {value}%")

    def _change_vp_isolate(self, vp: str):
        """Isolate / solo one VP's guide rays, or show All."""
        self.view.isolated_vp = vp
        self.view.viewport().update()
        if vp == "All":
            self.view.show_hud_toast("🔍 Showing All VP Guide Lines")
        else:
            self.view.show_hud_toast(f"🔍 Isolated: {vp} rays only — other VPs hidden")

    def _toggle_golden_overlay(self, checked: bool):
        self.view.show_golden_ratio_overlay = checked
        if checked:
            pix_rect = self.view.pixmap_item.boundingRect()
            w = pix_rect.width() if not pix_rect.isEmpty() else 1280.0
            h = pix_rect.height() if not pix_rect.isEmpty() else 720.0

            # Default focal point to active VP or golden section
            if "VP5" in self.view.vp_handles and self.view.perspective_mode in ("5-Point Perspective (Fisheye Lens)", "6-Point Perspective (360° Spherical)"):
                self.view.golden_overlay_pos = QPointF(self.view.vp_handles["VP5"].scenePos())
            elif "VP1" in self.view.vp_handles and self.view.perspective_mode != "Off":
                self.view.golden_overlay_pos = QPointF(self.view.vp_handles["VP1"].scenePos())
            else:
                self.view.golden_overlay_pos = QPointF(w * 0.382, h * 0.382)

            self.view.golden_overlay_rot = 0.0
            self.view.show_hud_toast("✨ Composition Guide Active — Drag focal target or click to reposition")
        self.view.viewport().update()

    def _snap_golden_focal_to_vp(self):
        v = self.view
        if "VP5" in v.vp_handles and v.perspective_mode in ("5-Point Perspective (Fisheye Lens)", "6-Point Perspective (360° Spherical)"):
            v.golden_overlay_pos = QPointF(v.vp_handles["VP5"].scenePos())
            v.show_hud_toast("🎯 Composition Focal Point snapped to VP5")
        elif "VP1" in v.vp_handles and v.perspective_mode != "Off":
            v.golden_overlay_pos = QPointF(v.vp_handles["VP1"].scenePos())
            v.show_hud_toast("🎯 Composition Focal Point snapped to VP1")
        else:
            pix_rect = v.pixmap_item.boundingRect()
            w = pix_rect.width() if not pix_rect.isEmpty() else 1280.0
            h = pix_rect.height() if not pix_rect.isEmpty() else 720.0
            v.golden_overlay_pos = QPointF(w * 0.382, h * 0.382)
        v.viewport().update()

    def _toggle_value_check(self, checked: bool):
        self.view.value_check_mode = checked
        status = "ON (Monochrome Contrast Preview)" if checked else "OFF"
        self.view.show_hud_toast(f"🌗 Value Check Mode: {status}")
        self.update_composited_view()

    def _toggle_false_color(self, checked: bool):
        self.view.false_color_mode = checked
        status = "ON (ARRI/RED False Color Exposure Map)" if checked else "OFF"
        self.view.show_hud_toast(f"🎨 False Color Exposure: {status}")
        self.update_composited_view()



    def _apply_vp_preset(self, preset: str):
        """Snap VPs to a named artistic perspective preset."""
        if preset.startswith("—"):
            return
        v = self.view
        pix_rect = v.pixmap_item.boundingRect()
        w = pix_rect.width() if not pix_rect.isEmpty() else 1280.0
        h = pix_rect.height() if not pix_rect.isEmpty() else 720.0
        phi = 1.61803398875

        # â”€â”€ 1-Point Presets â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        if preset == "1P · Eye Level (Classic)":
            v.set_perspective_mode("1-Point Perspective")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(w * 0.5, h * 0.5)

        elif preset == "1P · Worm's Eye (Low Angle Hero)":
            v.set_perspective_mode("1-Point Perspective")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(w * 0.5, h * 0.85)

        elif preset == "1P · Bird's Eye (God Shot)":
            v.set_perspective_mode("1-Point Perspective")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(w * 0.5, h * 0.15)

        elif preset == "1P · Golden Ratio Centered":
            v.set_perspective_mode("1-Point Perspective")
            # VP on the golden ratio Y line (0.382 from top) and X centre
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(w * (1.0 / phi), h * (1.0 - 1.0 / phi))

        # â”€â”€ 2-Point Presets â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        elif preset == "2P · Street Level Drama":
            v.set_perspective_mode("2-Point Perspective")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(-w * 0.3, h * 0.55)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * 1.3, h * 0.55)

        elif preset == "2P · Golden Ratio Horizon":
            v.set_perspective_mode("2-Point Perspective")
            hor_y = h * (1.0 - 1.0 / phi)          # golden-ratio Y â‰ˆ 0.382*h
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(-w * (phi - 1.0), hor_y)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * phi, hor_y)

        elif preset == "2P · Wide Angle Sweep":
            v.set_perspective_mode("2-Point Perspective")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(-w * 0.6, h * 0.5)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * 1.6, h * 0.5)

        elif preset == "2P · Compressed Space":
            v.set_perspective_mode("2-Point Perspective")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(w * 0.05, h * 0.5)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * 0.95, h * 0.5)

        # â”€â”€ 3-Point Presets â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        elif preset == "3P · Looking Up (Hero)":
            v.set_perspective_mode("3-Point Perspective")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(-w * 0.3, h * 0.65)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * 1.3, h * 0.65)
            if "VP3" in v.vp_handles: v.vp_handles["VP3"].setPos(w * 0.5, -h * 0.8)  # zenith above frame

        elif preset == "3P · Looking Down (Surveillance)":
            v.set_perspective_mode("3-Point Perspective")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(-w * 0.3, h * 0.35)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * 1.3, h * 0.35)
            if "VP3" in v.vp_handles: v.vp_handles["VP3"].setPos(w * 0.5, h * 1.8)   # nadir below frame

        elif preset == "3P · Dutch Angle":
            v.set_perspective_mode("3-Point Perspective")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(-w * 0.15, h * 0.7)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * 1.2, h * 0.3)
            if "VP3" in v.vp_handles: v.vp_handles["VP3"].setPos(w * 0.6, -h * 0.5)

        # â”€â”€ 4-Point Presets â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        elif preset == "4P · Balanced Fisheye":
            v.set_perspective_mode("4-Point Perspective (Curvilinear)")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(w * 0.05, h * 0.5)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * 0.95, h * 0.5)
            if "VP3" in v.vp_handles: v.vp_handles["VP3"].setPos(w * 0.5, h * 0.05)
            if "VP4" in v.vp_handles: v.vp_handles["VP4"].setPos(w * 0.5, h * 0.95)

        elif preset == "4P · Golden Zenith / Nadir":
            v.set_perspective_mode("4-Point Perspective (Curvilinear)")
            gx = w * (1.0 - 1.0 / phi)
            gy = h * (1.0 - 1.0 / phi)
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(w * 0.05, h * 0.5)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * 0.95, h * 0.5)
            if "VP3" in v.vp_handles: v.vp_handles["VP3"].setPos(gx, h * (1.0 / phi) - h)  # above canvas
            if "VP4" in v.vp_handles: v.vp_handles["VP4"].setPos(gx, h * (1.0 / phi) + h)  # below canvas

        # â”€â”€ 5-Point Presets â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        elif preset == "5P · Wide Fisheye Panorama":
            v.set_perspective_mode("5-Point Perspective (Fisheye Lens)")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(w * 0.05, h * 0.5)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * 0.95, h * 0.5)
            if "VP3" in v.vp_handles: v.vp_handles["VP3"].setPos(w * 0.5, h * 0.05)
            if "VP4" in v.vp_handles: v.vp_handles["VP4"].setPos(w * 0.5, h * 0.95)
            if "VP5" in v.vp_handles: v.vp_handles["VP5"].setPos(w * 0.5, h * 0.5)

        # â”€â”€ 6-Point Preset â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        elif preset == "6P · 360° Equirectangular":
            v.set_perspective_mode("6-Point Perspective (360° Spherical)")
            if "VP1" in v.vp_handles: v.vp_handles["VP1"].setPos(w * 0.05, h * 0.5)
            if "VP2" in v.vp_handles: v.vp_handles["VP2"].setPos(w * 0.95, h * 0.5)
            if "VP3" in v.vp_handles: v.vp_handles["VP3"].setPos(w * 0.5, h * 0.05)
            if "VP4" in v.vp_handles: v.vp_handles["VP4"].setPos(w * 0.5, h * 0.95)
            if "VP5" in v.vp_handles: v.vp_handles["VP5"].setPos(w * 0.5, h * 0.5)
            if "VP6" in v.vp_handles: v.vp_handles["VP6"].setPos(w * 0.52, h * 0.52)

        # Sync combo to correct perspective mode
        mode_map = {
            "1P": "1-Point Perspective",
            "2P": "2-Point Perspective",
            "3P": "3-Point Perspective",
            "4P": "4-Point Perspective (Curvilinear)",
            "5P": "5-Point Perspective (Fisheye Lens)",
            "6P": "6-Point Perspective (360° Spherical)",
        }
        key = preset[:2]
        if key in mode_map and hasattr(self, "perspective_combo"):
            self.perspective_combo.blockSignals(True)
            self.perspective_combo.setCurrentText(mode_map[key])
            self.perspective_combo.blockSignals(False)

        v.show_hud_toast(f"🎬 Shot Preset: {preset}")
        v.viewport().update()
