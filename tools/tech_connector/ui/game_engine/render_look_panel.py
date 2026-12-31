"""Edit a level's rendering without replacing its sky, lights or materials."""

from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from tech_connector.game_engine.rendering.lighting_profile_service import (
    ENVIRONMENT_DEFAULTS, ENVIRONMENT_RANGES, RENDER_LOOK_KEYS, RENDER_LOOK_LABELS,
    WEATHER_LABELS, apply_render_look, resolve_lighting_settings,
)


_SHADING_ALIASES = {"stylized_pbr": "stylized", "toony": "toon", "cel": "toon", "flat": "unlit"}

# Mirror the native player's optional fields only for display. Untouched
# controls must never turn an inherited value into an explicit override.
_DEFAULTS = {
    **ENVIRONMENT_DEFAULTS,
    "environment_intensity": 1.0,
    "tone_mapper": "classic", "toon_bands": 4, "contact_occlusion": 0.0,
    "color_contrast": 1.04, "color_saturation": 1.05,
    "bloom_intensity": 0.14, "vignette_intensity": 0.07,
    "texture_filter": "linear", "palette_limit": 0, "dithering": "none", "pixel_sky": False,
}


class RenderLookPanel(QGroupBox):
    """Keep the level's explicit overrides separate from the values shown as defaults."""

    fields = RENDER_LOOK_KEYS | set(ENVIRONMENT_DEFAULTS) | {"indirect_intensity", "environment_intensity"}
    changed = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__("Level look", parent)
        self._loading = False
        root = QVBoxLayout(self)
        self.preset = QComboBox(self)
        self.preset.setAccessibleName("Render look")
        self.preset.setToolTip("Change shading and color without editing the level's materials or sky.")
        for name, label in RENDER_LOOK_LABELS.items():
            self.preset.addItem(label, name)
        self.preset.currentIndexChanged.connect(self._apply_preset)
        root.addWidget(self.preset)
        weather_row = QFormLayout()
        self.weather = QComboBox(self)
        self.weather.setObjectName("weather")
        self.weather.setAccessibleName("Weather")
        self.weather.setToolTip("Weather is independent of the sun preset. Tune look adjusts fog, rain and wind.")
        for value, title in WEATHER_LABELS.items():
            self.weather.addItem(title, value)
        self.weather.currentIndexChanged.connect(lambda _: self._edit("weather", self.weather.currentData()))
        weather_row.addRow("Weather", self.weather)
        root.addLayout(weather_row)

        self.summary = QLabel(self)
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)
        actions = QHBoxLayout()
        self.tune = QPushButton("Tune look", self)
        self.tune.setCheckable(True)
        self.revert = QPushButton("Revert look", self)
        self.revert.setToolTip("Restore the look from when you opened this level.")
        self.revert.clicked.connect(self._revert)
        actions.addWidget(self.tune)
        actions.addWidget(self.revert)
        root.addLayout(actions)

        details = QWidget(self)
        self.tune.toggled.connect(details.setVisible)
        details.hide()
        root.addWidget(details)
        form = QFormLayout(details)
        form.setContentsMargins(0, 4, 0, 0)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self._controls = {"weather": self.weather}

        def field(key, label, widget, hint):
            widget.setObjectName(key)
            widget.setAccessibleName(label)
            widget.setToolTip(hint)
            self._controls[key] = widget
            form.addRow(label, widget)

        def choice(key, label, items, hint):
            widget = QComboBox(details)
            for value, text in items:
                widget.addItem(text, value)
            widget.currentIndexChanged.connect(lambda _: self._edit(key, widget.currentData()))
            field(key, label, widget, hint)

        def number(key, label, minimum, maximum, hint):
            widget = QDoubleSpinBox(details)
            widget.setRange(minimum, maximum)
            widget.setDecimals(3)
            widget.setSingleStep(0.05)
            widget.setKeyboardTracking(False)
            widget.valueChanged.connect(lambda value: self._edit(key, value))
            field(key, label, widget, hint)

        def environment_number(key, label, hint, step, suffix=""):
            number(key, label, *ENVIRONMENT_RANGES[key], hint)
            widget = self._controls[key]
            widget.setSingleStep(step)
            widget.setSuffix(suffix)
            if key == "distance_fog":
                widget.setDecimals(4)

        environment_number("weather_intensity", "Weather strength",
                           "Controls visibility loss and the amount of rain or snow.", 0.05)
        environment_number("wind_speed", "Crosswind",
                           "Blows rain or snow along world X. Use a negative value to reverse it.", 0.5, " m/s")
        environment_number("distance_fog", "Distance fog",
                           "Density per metre. Start at 0.008 for distant haze. Weather adds its own mist.", 0.0025)
        choice("weather_shelter", "Roof shelter", (
            (False, "Open air"), (True, "Use overhead geometry"),
        ), "Keep nearby rain, snow and wetness out of covered areas. Uses a cached overhead depth map.")
        environment_number("initial_snow_cover", "Starting snow",
                           "Snow already on upward-facing surfaces, even when the weather is clear.", 0.05)
        environment_number("snow_accumulation_seconds", "Snow buildup",
                           "Time to full coverage in heavy snow. Zero follows current snowfall immediately.", 5, " s")
        environment_number("surface_wetness", "Wet surfaces",
                           "Darken and smooth upward surfaces even after rain has cleared.", 0.05)
        choice("sky_lighting", "Sky lighting", (
            (False, "Original probes"), (True, "Sky and probes"),
        ), "Use the sky for ambient light and glossy reflections outside reflection probes.")
        choice("screen_space_reflections", "Moving reflections", (
            (False, "Environment only"), (True, "Reflect visible objects"),
        ), "Trace glossy reflections in the current view. Off-screen objects fall back to the environment.")
        choice("screen_space_bounce", "Bounced light", (
            (False, "Use level lighting"), (True, "Sample visible surfaces"),
        ), "Transfer color from nearby lit surfaces. Replaces approximate object lights and uses extra GPU time.")
        environment_number("reflection_strength", "Reflections",
                           "Controls environment specular light independently of diffuse fill.", 0.05)
        choice("skybox_visible", "Panorama", (
            (True, "Show when assigned"), (False, "Lighting only"),
        ), "Choose a sky texture under Sky and sunlight. Local reflection probes stay in world space.")
        environment_number("skybox_rotation", "Panorama rotation",
                           "Turn the background and its reflections together around the vertical axis.", 5, "°")
        environment_number("environment_intensity", "Environment light",
                           "Set the brightness of the panorama and reflections outside local probes.", 0.1)
        choice("lighting_model", "Shading", (
            ("physically_based", "Physically based"), ("stylized", "Stylized"),
            ("toon", "Toon"), ("unlit", "Unlit"),
        ), "Unlit displays surface colors without scene lighting.")
        bands = QSpinBox(details)
        bands.setRange(2, 12)
        bands.setKeyboardTracking(False)
        bands.valueChanged.connect(lambda value: self._edit("toon_bands", value))
        field("toon_bands", "Toon bands", bands, "Fewer bands give sharper steps between light and shade.")
        number("indirect_intensity", "Fill light", 0, 4, "Brighten shaded surfaces without raising sunlight.")
        number("contact_occlusion", "Contact shadows", 0, 1, "Darken surfaces where objects meet.")
        choice("tone_mapper", "Tone curve", (
            ("classic", "Classic"), ("filmic", "Filmic"), ("linear", "Linear"),
        ), "Shape the transition from shadows to highlights.")
        number("color_saturation", "Saturation", 0, 2, "Set to zero for grayscale.")
        number("color_contrast", "Contrast", 0.25, 2, "Adjust separation between light and dark tones.")
        number("bloom_intensity", "Bloom", 0, 2, "Add glow around bright highlights.")
        number("vignette_intensity", "Vignette", 0, 1, "Darken the edges of the frame.")
        choice("pixel_sky", "Backdrop", (
            (False, "Scene sky"), (True, "Layered pixel sky"),
        ), "The pixel backdrop replaces the scene sky. Sky and horizon colors still tint it.")
        choice("texture_filter", "Textures", (
            ("linear", "Smooth"), ("nearest", "Sharp pixels"),
        ), "Sharp pixels preserve hard edges on small textures.")
        choice("palette_limit", "Palette", (
            (0, "Full color"), (32, "32 colors"), (256, "256 colors"),
        ), "Limit the rendered scene's colors without altering source textures.")
        choice("dithering", "Dithering", (
            ("none", "Off"), ("ordered", "Ordered"),
        ), "Use a repeating pixel pattern to smooth gradients in a limited palette.")
        self.backdrop_hint = QLabel("Pixel sky replaces the scene sky. Tint it with Zenith and Horizon below.")
        self.backdrop_hint.setWordWrap(True)
        form.addRow(self.backdrop_hint)
        self.reset = QPushButton("Reset tuning", details)
        self.reset.setToolTip("Undo changes made since selecting this look.")
        self.reset.clicked.connect(self._reset_tuning)
        form.addRow(self.reset)
        self.load_settings({})

    def load_settings(self, rendering: Mapping[str, Any]) -> None:
        self._profile = rendering.get("lighting_profile", "daylight")
        self._original = {key: rendering[key] for key in self.fields if key in rendering}
        self._settings = self._original.copy()
        self._managed = set(self._original)
        self._selected = self._settings.copy()
        self._refresh()

    def set_lighting_profile(self, profile: str) -> None:
        self._profile = profile
        self._refresh()

    def settings(self) -> dict[str, Any]:
        return self._settings.copy()

    def apply_to(self, rendering: Mapping[str, Any]) -> dict[str, Any]:
        # Also remove settings introduced by a previous preset, e.g. pixel resolution.
        other = {key: value for key, value in rendering.items() if key not in self._managed}
        return {**other, **self._settings}

    def _refresh(self) -> None:
        display, _ = resolve_lighting_settings({"lighting_profile": self._profile, **self._settings})
        self._grid = None
        if display.get("integer_scale") and display.get("output_width") and display.get("output_height"):
            self._grid = f"{display['output_width']} × {display['output_height']}"
        self._loading = True
        try:
            self.preset.setCurrentIndex(max(0, self.preset.findData(display.get("render_look", "classic"))))
            for key, widget in self._controls.items():
                value = display.get(key, _DEFAULTS.get(key))
                if key == "lighting_model":
                    value = _SHADING_ALIASES.get(value, value)
                if isinstance(widget, QComboBox):
                    widget.setCurrentIndex(max(0, widget.findData(value)))
                elif value is not None:
                    widget.setValue(float(value) if isinstance(widget, QDoubleSpinBox) else int(value))
            self._describe()
        finally:
            self._loading = False

    def _describe(self) -> None:
        shading = self._controls["lighting_model"]
        palette = self._controls["palette_limit"]
        self._controls["weather_intensity"].setEnabled(self.weather.currentData() != "clear")
        self._controls["wind_speed"].setEnabled(self.weather.currentData() in ("rain", "snow"))
        self._controls["skybox_visible"].setEnabled(not self._controls["pixel_sky"].currentData())
        for key in ("sky_lighting", "surface_wetness", "screen_space_reflections", "screen_space_bounce"):
            self._controls[key].setEnabled(shading.currentData() in ("physically_based", "stylized"))
        self._controls["toon_bands"].setEnabled(shading.currentData() == "toon")
        self._controls["indirect_intensity"].setEnabled(shading.currentData() != "unlit")
        self._controls["dithering"].setEnabled(bool(palette.currentData()))
        parts = [shading.currentText(), self._controls["tone_mapper"].currentText(), palette.currentText()]
        if self._grid:
            parts.append(self._grid)
        self.backdrop_hint.setVisible(bool(self._controls["pixel_sky"].currentData()))
        self.summary.setText(" · ".join(part for part in parts if part))
        self.revert.setEnabled(self._settings != self._original)
        self.reset.setEnabled(self._settings != self._selected)

    def _apply_preset(self) -> None:
        if self._loading:
            return
        settings = apply_render_look(self._settings, self.preset.currentData())
        self._settings = {key: settings[key] for key in self.fields if key in settings}
        self._managed.update(self._settings)
        self._selected = self._settings.copy()
        self._refresh()
        self.changed.emit()

    def _edit(self, key: str, value: Any) -> None:
        if self._loading:
            return
        self._settings[key] = value
        self._managed.add(key)
        self._describe()
        self.changed.emit()

    def _reset_tuning(self) -> None:
        self._settings = self._selected.copy()
        self._refresh()
        self.changed.emit()

    def _revert(self) -> None:
        self._settings = self._original.copy()
        self._selected = self._settings.copy()
        self._refresh()
        self.changed.emit()
