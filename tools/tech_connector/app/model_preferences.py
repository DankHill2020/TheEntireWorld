"""Manage model choices, provider credentials and knowledge preferences."""

from __future__ import annotations

import os

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QInputDialog, QMessageBox

from tech_connector.services.model_provider_service import (
    PROVIDERS,
    credential_requirement_for_model,
    provider_setup_notes,
    provider_setup_url,
)
from tech_connector.services.ollama_service import as_mcphost_model
from tech_connector.ui.chat_worker_dialogs import CredentialsPromptDialog


class ModelPreferencesMixin:
    def add_model_option(self, label, model, seen_models):
        model = (model or "").strip()
        if not model or model in seen_models:
            return
        seen_models.add(model)
        self.model_box.addItem(f"{label} - {model}", model)

    def refresh_model_options_for_provider(
        self,
        provider_id=None,
        *,
        selected_model=None,
    ):
        """Rebuild the model dropdown with only one provider category."""
        from tech_connector.services.model_provider_service import (
            models_for_provider,
            provider_for_model,
        )

        provider_box = getattr(self, "model_provider_box", None)
        provider_id = str(
            provider_id
            or (provider_box.currentData() if provider_box is not None else "")
            or "ollama"
        )
        selected_model = str(
            selected_model or self.settings.get("model") or ""
        ).strip()
        if selected_model and provider_for_model(selected_model) != provider_id:
            selected_model = ""

        self.model_box.blockSignals(True)
        self.model_box.clear()
        self._seen_models = set()
        if provider_id == "ollama":
            for label, model in getattr(self, "_local_model_options", []):
                self.add_model_option(label, model, self._seen_models)
            for model in getattr(self, "_installed_ollama_models", []):
                self.add_model_option("Installed", model, self._seen_models)
        else:
            provider = PROVIDERS[provider_id]
            for model in models_for_provider(
                provider_id,
                self.settings.get("provider_model_catalog") or {},
            ):
                self.add_model_option(provider.display_name, model, self._seen_models)

        index = self.model_box.findData(selected_model)
        self.model_box.setCurrentIndex(index if index >= 0 else 0)
        self.model_box.blockSignals(False)

    def on_model_provider_changed(self):
        """Filter models and persist the newly selected provider category."""
        provider_id = self.model_provider_box.currentData() or "ollama"
        self.settings["model_provider_category"] = provider_id
        self.refresh_model_options_for_provider(provider_id)
        self.on_model_changed()

    def selected_mcphost_model(self):
        model = self.model_box.currentData()
        if isinstance(model, str) and model.strip():
            return model.strip()

        text = self.model_box.currentText().strip()
        if " - ollama:" in text:
            return text.rsplit(" - ", 1)[-1].strip()
        if " - " in text:
            return text.rsplit(" - ", 1)[-1].strip()
        return text

    def on_model_changed(self):
        model = self.selected_mcphost_model()
        if not model:
            return

        from tech_connector.services.model_provider_service import (
            credential_requirement_for_model,
            provider_for_model,
            should_use_local_runtime,
        )

        info = credential_requirement_for_model(model, self.settings)
        if info["required"]:
            provider_id = provider_for_model(model)
            dialog = CredentialsPromptDialog(self, model, provider_id)
            if dialog.exec():
                key = dialog.api_key
                if key:
                    self.settings[f"{provider_id}_api_key"] = key
                if key and provider_id in {"google", "gemini"}:
                    self.settings["gemini_api_key"] = key
                    self.settings["google_api_key"] = key
                    os.environ["GOOGLE_API_KEY"] = key
                    os.environ["GEMINI_API_KEY"] = key
                elif key and provider_id == "openai":
                    os.environ["OPENAI_API_KEY"] = key
                elif key and provider_id == "anthropic":
                    os.environ["ANTHROPIC_API_KEY"] = key
                elif key and provider_id == "x":
                    self.settings["xai_api_key"] = key
                    os.environ["XAI_API_KEY"] = key

                self.service.save_settings(self.settings)
                self.append(
                    f"\n[Settings] Connected {provider_id.upper()} and activated model {model}.\n"
                )
            else:
                self.model_box.blockSignals(True)
                idx = self.model_box.findData(self.last_selected_model)
                if idx >= 0:
                    self.model_box.setCurrentIndex(idx)
                else:
                    self.model_box.setEditText(self.last_selected_model)
                self.model_box.blockSignals(False)
                return

        # Save to settings
        self.settings["model"] = model
        if provider_for_model(model) != "ollama":
            self.settings["cloud_provider_model"] = model
            self.settings["cloud_model_unavailable"] = False
        self.last_selected_model = model
        self.service.save_settings(self.settings)

        # Warm the newly selected model in the background immediately
        import threading

        from tech_connector.services.ollama_service import warm_ollama_model

        if provider_for_model(model) == "ollama" and should_use_local_runtime(
                model, self.settings
        ):
            t = threading.Thread(
                target=warm_ollama_model, args=(model, "24h"), daemon=True
            )
            t.start()
        self.update_model_requirement_label()
        self.update_active_response_model_label(model)

    def on_fallback_models_changed(self, state):
        enabled = bool(state)
        self.settings["use_fallback_models"] = enabled
        self.service.save_settings()
        self.mcphost_manager.set_use_fallback_models(enabled)
        self.mcphost_manager.stop_all()
        mode = "fallback" if enabled else "primary"
        self.append(
            f"\n[Router] Using {mode} routed models. Routed MCPHost sessions will restart on next prompt.\n"
        )

    def on_live_sources_changed(self, state):
        enabled = bool(state)
        self.service.set_live_sources_enabled(enabled)
        self.settings = self.service.settings
        self.append(
            "\n[Source Mode] "
            + (
                "Live web/GitHub sourcing enabled for normal chat prompts. Review sources before ingesting code.\n"
                if enabled
                else "Local-only mode enabled. Normal chat prompts will avoid live web/GitHub sourcing.\n"
            )
        )

    def lock_ai_knowledge_snapshot(self):
        from tech_connector.services.ai_work_memory_service import lock_current_knowledge

        name, ok = QInputDialog.getText(self, "Lock Knowledge", "Snapshot name:")
        if not ok:
            return
        note, note_ok = QInputDialog.getMultiLineText(
            self,
            "Lock Knowledge",
            "Optional note about why this state is good:",
            "",
        )
        if not note_ok:
            note = ""
        try:
            path = lock_current_knowledge(
                self.settings, name.strip() or "Knowledge Lock", note
            )
            self.append(f"\n[AI Knowledge] Locked current work knowledge:\n{path}\n")
        except Exception as e:
            QMessageBox.critical(self, "Lock Knowledge Failed", str(e))

    def show_ai_knowledge_summary(self):
        from tech_connector.services.ai_work_memory_service import knowledge_status_summary

        QMessageBox.information(
            self, "AI Knowledge", knowledge_status_summary(self.settings)
        )

    def on_model_source_mode_changed(self, index):
        mode = self.model_source_mode_box.currentData() or "auto_with_local_fallback"
        self.service.set_model_source_mode(mode)
        self.settings = self.service.settings
        self.mcphost_manager.settings = self.settings
        label = self.model_source_mode_box.currentText()
        self.update_model_requirement_label()
        self.update_active_response_model_label()
        self.append(
            f"\n[Model Provider] Source mode set to {label}. Routed sessions will restart on next prompt.\n"
        )

    def on_show_reasoning_summary_changed(self, state):
        enabled = bool(state)
        self.settings["show_reasoning_summary"] = enabled
        self.service.save_settings(self.settings)
        self.append(
            f"\n[Settings] Reasoning summary display {'enabled' if enabled else 'disabled'}.\n"
        )

    def on_simple_chat_responses_changed(self, state):
        enabled = bool(state)
        self.settings["simple_chat_responses"] = enabled
        self.service.save_settings(self.settings)
        self.append(
            "\n[Settings] "
            + (
                "Simple chat responses enabled. Tech Connector will keep deterministic reports short.\n"
                if enabled
                else "Rich chat responses enabled. Tech Connector will include clearer plans, status, and next steps.\n"
            )
        )

    def on_unreal_cpp_bridge_changed(self, state):
        enabled = bool(state)
        self.settings["allow_unreal_cpp_bridge"] = enabled
        self.service.save_settings(self.settings)
        if hasattr(self, "unreal_cpp_bridge_checkbox"):
            self.unreal_cpp_bridge_checkbox.blockSignals(True)
            self.unreal_cpp_bridge_checkbox.setChecked(enabled)
            self.unreal_cpp_bridge_checkbox.blockSignals(False)
        self.append(
            "\n[Unreal Capability] "
            + (
                "C++ bridge planning enabled. Tech Connector may recommend reflected C++ plugin functions when Python is incomplete.\n"
                if enabled
                else "C++ bridge planning disabled. Unreal operations will stay Python/editor-API first and report C++ needs as unavailable.\n"
            )
        )

    def unreal_cpp_bridge_enabled(self):
        return bool(self.settings.get("allow_unreal_cpp_bridge", False))

    def update_model_requirement_label(self):
        if not hasattr(self, "model_requirement_label") or not hasattr(
                self, "model_box"
        ):
            return
        info = credential_requirement_for_model(
            self.selected_mcphost_model(), self.settings
        )
        if info["required"]:
            text = f"Action required: {info['status']} {info['action']}"
            style = "color: #ffe0a3; background-color: #33280d; border: 1px solid #80621d; padding: 5px;"
        else:
            text = info["status"]
            style = "color: #b9dcff; background-color: #000711; border: 1px solid #1e9bff; padding: 5px;"
        self.model_requirement_label.setText(text)
        self.model_requirement_label.setStyleSheet(style)

    def show_model_provider_setup(self, provider_id="openai"):
        provider = PROVIDERS.get(provider_id)
        if not provider:
            QMessageBox.warning(
                self, "Model Provider", f"Unknown provider: {provider_id}"
            )
            return

        QMessageBox.information(
            self,
            f"{provider.display_name} Setup",
            provider_setup_notes(provider_id),
        )

    def open_model_provider_setup(self, provider_id):
        url = provider_setup_url(provider_id)
        if not url:
            self.show_model_provider_setup(provider_id)
            return
        QDesktopServices.openUrl(QUrl(url))
        self.append(
            f"\n[Model Provider] Opened official setup page for {PROVIDERS[provider_id].display_name}: {url}\n"
        )

    def show_customization_panel_dialog(self, active_tab: int = 0):
        from tech_connector.ui.customization_panel import CustomizationPanel
        dialog = CustomizationPanel(self, active_tab=active_tab)
        dialog.exec()

    def show_customization_panel_models(self):
        self.show_customization_panel_dialog(active_tab=0)

    def show_customization_panel_cloud(self):
        self.show_customization_panel_dialog(active_tab=1)

    def show_customization_panel_services(self):
        self.show_customization_panel_dialog(active_tab=2)

    def show_customization_panel_ext(self):
        self.show_customization_panel_dialog(active_tab=3)

    def _on_dynamic_models_loaded(self, models):
        from tech_connector.models.constants import DEFAULT_MODEL

        selected_model = self.settings.get("model", DEFAULT_MODEL)
        self._installed_ollama_models = [as_mcphost_model(model) for model in models]
        if (
            hasattr(self, "model_provider_box")
            and self.model_provider_box.currentData() == "ollama"
        ):
            self.refresh_model_options_for_provider(
                "ollama",
                selected_model=selected_model,
            )

    def _on_provider_models_loaded(self, provider_id, models):
        """Persist and display a refreshed cloud-provider model catalog.

        :param provider_id: Tech Connector provider identifier.
        :param models: Raw provider model identifiers.
        """

        provider_id = str(provider_id or "").strip()
        values = [str(item).strip() for item in list(models or []) if str(item).strip()]
        if not provider_id or not values:
            return
        catalog = dict(self.settings.get("provider_model_catalog") or {})
        catalog[provider_id] = values
        self.settings["provider_model_catalog"] = catalog
        try:
            self.service.settings["provider_model_catalog"] = catalog
            self.service.save_settings()
        except Exception:
            pass
        if (
            hasattr(self, "model_provider_box")
            and self.model_provider_box.currentData() == provider_id
        ):
            self.refresh_model_options_for_provider(
                provider_id,
                selected_model=self.settings.get("model"),
            )
        self.append(
            f"\n[Model Catalog] Loaded {len(values)} current {provider_id} model(s).\n"
        )
