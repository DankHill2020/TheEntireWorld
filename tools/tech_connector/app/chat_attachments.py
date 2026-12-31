"""Attach files and images to the next chat message."""

from __future__ import annotations

from pathlib import Path
import time
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QPixmap
from PySide6.QtWidgets import QFileDialog, QLabel, QMessageBox


class ChatAttachments:
    """Attach files and images to the next chat message."""

    def _attachment_context_for_prompt(self) -> str:
        """Return compact text context for attached files.

        This lets the user attach files to a chat request and ask for issue
        scanning/review without forcing the UI to display raw attachment paths.
        """
        paths = list(getattr(self, "attached_files", []) or [])
        if not paths:
            return ""
        parts = ["Attached files:"]
        for raw in paths[:8]:
            try:
                p = Path(raw)
                parts.append(f"\n---\nFile: {p}")
                if p.exists() and p.is_file() and p.suffix.lower() in {
                    ".py", ".txt", ".md", ".json", ".yaml", ".yml", ".ini", ".cfg", ".bat", ".ps1", ".mel", ".cpp", ".h", ".hpp", ".cs"
                }:
                    content = p.read_text(encoding="utf-8", errors="replace")
                    if len(content) > 12000:
                        content = content[:12000] + "\n... [truncated attachment] ..."
                    parts.append("```text\n" + content + "\n```")
                else:
                    parts.append("(binary or unsupported text preview)")
            except Exception as exc:
                parts.append(f"\n---\nFile: {raw}\nCould not read: {exc}")
        return "\n".join(parts).strip()

    def update_attachment_strip(self):
        """Refresh the compact image/file attachment strip under the chat view."""
        strip = getattr(self, "attachment_strip", None)
        layout = getattr(self, "attachment_strip_layout", None)
        if not strip or not layout:
            if hasattr(self, "image_label"):
                count = len(getattr(self, "attached_images", []) or [])
                self.image_label.setText(f"Images: {count}" if count else "")
                self.image_label.setVisible(bool(count))
            return

        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()

        has_any = False

        for img_path in list(getattr(self, "attached_images", []) or [])[:12]:
            try:
                label = QLabel()
                pix = QPixmap(str(img_path))
                if not pix.isNull():
                    label.setPixmap(pix.scaled(74, 54, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                else:
                    label.setText(Path(img_path).name)
                label.setToolTip(str(img_path))
                label.setStyleSheet("border:1px solid #1e9bff; border-radius:6px; padding:3px; background:#000711;")
                layout.addWidget(label)
                has_any = True
            except Exception:
                pass

        for file_path in list(getattr(self, "attached_files", []) or [])[:12]:
            try:
                chip = QLabel("File: " + Path(file_path).name)
                chip.setToolTip(str(file_path))
                chip.setStyleSheet("border:1px solid #12324a; border-radius:8px; padding:5px 8px; color:#b9dcff; background:#000711;")
                layout.addWidget(chip)
                has_any = True
            except Exception:
                pass

        layout.addStretch(1)
        strip.setVisible(has_any)

    def attach_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Attach files to chat",
            "",
            "Code/Text Files (*.py *.txt *.md *.json *.yaml *.yml *.ini *.cfg *.bat *.ps1 *.mel *.cpp *.h *.hpp *.cs);;All Files (*.*)",
        )
        if not paths:
            return
        if not hasattr(self, "attached_files"):
            self.attached_files = []
        for path in paths:
            if path not in self.attached_files:
                self.attached_files.append(path)
        self.update_attachment_strip()
        if hasattr(self, "set_live_process"):
            self.set_live_process(f"Attached {len(paths)} file(s)")

    def attach_images(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Attach images to chat",
            "",
            "Images (*.png *.jpg *.jpeg *.webp *.bmp *.gif);;All Files (*.*)",
        )
        if not paths:
            return
        if not hasattr(self, "attached_images"):
            self.attached_images = []
        for path in paths:
            if path not in self.attached_images:
                self.attached_images.append(path)
        self.update_attachment_strip()
        if hasattr(self, "set_live_process"):
            self.set_live_process(f"Attached {len(paths)} image(s)")

    def paste_image_from_clipboard(self):
        clipboard = QGuiApplication.clipboard()
        pix = clipboard.pixmap()
        if pix.isNull():
            QMessageBox.information(self, "No image", "The clipboard does not contain an image.")
            return
        try:
            from tech_connector.models.constants import IMAGE_DIR
            IMAGE_DIR.mkdir(parents=True, exist_ok=True)
            path = IMAGE_DIR / f"clipboard_{int(time.time())}.png"
        except Exception:
            path = Path.cwd() / f"clipboard_{int(time.time())}.png"
        pix.save(str(path), "PNG")
        if not hasattr(self, "attached_images"):
            self.attached_images = []
        self.attached_images.append(str(path))
        self.update_attachment_strip()
        if hasattr(self, "set_live_process"):
            self.set_live_process("Pasted clipboard image")
