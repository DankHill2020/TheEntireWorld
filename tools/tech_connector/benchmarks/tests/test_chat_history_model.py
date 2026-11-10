import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLineEdit, QListWidget

from tech_connector.ui.chat_history_model import (
    apply_history_metadata,
    filter_history_entries,
    load_history_metadata,
    load_chat_history_entry,
    save_history_metadata,
)
from tech_connector.ui.chat_renderer import render_thread


def test_legacy_chat_history_gets_grouped_searchable_summary(tmp_path: Path) -> None:
    path = tmp_path / "chat_20261109_101500_old_filename.json"
    path.write_text(
        json.dumps(
            [
                {"role": "user", "content": "Please improve the Blender export workflow"},
                {
                    "role": "assistant",
                    "content": "Updated the exporter and verified the local Ollama route.",
                    "metadata": {"provider": "ollama"},
                },
            ]
        ),
        encoding="utf-8",
    )

    entry = load_chat_history_entry(path, now=datetime(2026, 11, 9, 14, 0, 0))

    assert entry.title == "Please improve the Blender export workflow"
    assert entry.preview == "Updated the exporter and verified the local Ollama route"
    assert entry.group == "Today"
    assert entry.message_count == 2
    assert entry.route_label == "LOCAL"
    assert filter_history_entries([entry], "blender local") == [entry]
    assert filter_history_entries([entry], "unreal") == []


def test_envelope_history_and_invalid_file_remain_readable(tmp_path: Path) -> None:
    envelope = tmp_path / "chat_20261108_091500_envelope.json"
    envelope.write_text(
        json.dumps(
            {
                "messages": [
                    {"role": "user", "content": "Review the cloud repair"},
                    {
                        "role": "assistant",
                        "content": "The OpenAI route completed verification.",
                        "metadata": {"provider": "openai"},
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    broken = tmp_path / "chat_20251108_091500_broken.json"
    broken.write_text("not-json", encoding="utf-8")

    envelope_entry = load_chat_history_entry(
        envelope,
        now=datetime(2026, 11, 9, 14, 0, 0),
    )
    broken_entry = load_chat_history_entry(
        broken,
        now=datetime(2026, 11, 9, 14, 0, 0),
    )

    assert envelope_entry.group == "Yesterday"
    assert envelope_entry.route_label == "CLOUD"
    assert broken_entry.title == "Broken"
    assert broken_entry.preview == "Saved conversation"


def test_empty_thread_has_productive_local_first_start_state() -> None:
    owner = SimpleNamespace(
        chat_copy_blocks=[],
        chat_response_anchors=[],
        code_snippets=[],
    )

    rendered = render_thread(owner, "")

    assert "Start a conversation" in rendered
    assert "LOCAL and cloud models" in rendered
    assert "connect a creative application" in rendered


def test_chat_renderer_uses_qt_friendly_headers_and_codex_style_code_card() -> None:
    code_list = SimpleNamespace(addItem=lambda _value: None)
    owner = SimpleNamespace(
        chat_copy_blocks=[],
        chat_response_anchors=[],
        code_snippets=[],
        code_list=code_list,
    )
    transcript = (
        "ASSISTANT:\nHere is the implementation.\n\n"
        "```python\nfor name in ['Blender']:\n    print(name)\n```"
    )

    rendered = render_thread(owner, transcript)

    assert "<table class='assistant-head'" in rendered
    assert "<table class='code-card'" in rendered
    assert "action://open_snippet_0" in rendered
    assert "action://copy_snippet_0" in rendered
    assert "class='py-keyword'" in rendered
    assert "class='py-string'" in rendered
    assert "class='py-builtin'" in rendered


def test_asset_activity_is_not_misrepresented_as_an_assistant_response() -> None:
    owner = SimpleNamespace(
        chat_copy_blocks=[],
        chat_response_anchors=[],
        code_snippets=[],
    )

    rendered = render_thread(
        owner,
        "[Assets] Scanning project assets in the background...\n\n"
        "[Assets] Asset scan complete. 10 assets discovered.",
    )

    assert "class='status-kind'>Assets" in rendered
    assert "Scanning project assets" in rendered
    assert "class='assistant-card'" not in rendered


def test_history_list_groups_and_filters_saved_conversations(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import tech_connector.app.main_window_history_assets as history_assets

    app = QApplication.instance() or QApplication([])
    del app
    today = datetime.now()
    yesterday = today - timedelta(days=1)
    first = tmp_path / f"chat_{today:%Y%m%d}_101500_blender.json"
    second = tmp_path / f"chat_{yesterday:%Y%m%d}_091500_unreal.json"
    first.write_text(
        json.dumps([{"role": "user", "content": "Improve Blender export"}]),
        encoding="utf-8",
    )
    second.write_text(
        json.dumps([{"role": "user", "content": "Inspect Unreal assets"}]),
        encoding="utf-8",
    )
    monkeypatch.setattr(history_assets, "HISTORY_DIR", tmp_path)
    owner = SimpleNamespace(
        history=QListWidget(),
        chat_history_search=QLineEdit(),
        _chat_history_entry_cache={},
    )

    history_assets.MainWindowHistoryAssetsMixin.refresh_history(owner)
    labels = [owner.history.item(index).text() for index in range(owner.history.count())]
    assert labels[0] == "TODAY"
    assert any("Improve Blender export" in label for label in labels)
    assert "YESTERDAY" in labels

    owner.chat_history_search.setText("unreal")
    history_assets.MainWindowHistoryAssetsMixin.refresh_history(owner)
    filtered = [owner.history.item(index).text() for index in range(owner.history.count())]
    assert any("Inspect Unreal assets" in label for label in filtered)
    assert not any("Improve Blender export" in label for label in filtered)


def test_history_metadata_renames_and_pins_without_rewriting_chat(tmp_path: Path) -> None:
    path = tmp_path / "chat_20261109_101500_original.json"
    original = json.dumps([{"role": "user", "content": "Original prompt"}])
    path.write_text(original, encoding="utf-8")
    save_history_metadata(
        tmp_path,
        {path.name: {"title": "My Production Review", "pinned": True}},
    )

    entry = apply_history_metadata(
        load_chat_history_entry(path, now=datetime(2026, 11, 9, 14, 0, 0)),
        load_history_metadata(tmp_path)[path.name],
    )

    assert entry.title == "My Production Review"
    assert entry.group == "Pinned"
    assert entry.pinned is True
    assert path.read_text(encoding="utf-8") == original
