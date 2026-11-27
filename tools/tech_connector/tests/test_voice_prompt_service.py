from pathlib import Path
import wave

import pytest

from tech_connector.services import voice_prompt_service as voice


def _wav(path: Path, *, seconds: float = 0.1) -> Path:
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(16000)
        stream.writeframes(b"\0\0" * int(16000 * seconds))
    return path


def test_voice_prompt_uses_local_transcription_and_returns_editable_text(tmp_path, monkeypatch):
    source = _wav(tmp_path / "prompt.wav")
    monkeypatch.setattr(voice, "_local_backend", lambda: ("whisper_cli", "whisper"))
    monkeypatch.setattr(
        voice, "_transcribe_local",
        lambda path, backend, settings, language: ("Fix the selected function.", "small"),
    )
    result = voice.transcribe_voice_prompt(source, settings={"voice_transcription_backend": "auto"})
    assert result.text == "Fix the selected function."
    assert result.backend == "local"
    assert result.duration_seconds == pytest.approx(0.1)


def test_voice_prompt_fails_closed_without_local_or_explicit_cloud_key(tmp_path, monkeypatch):
    source = _wav(tmp_path / "prompt.wav")
    monkeypatch.setattr(voice, "_local_backend", lambda: None)
    monkeypatch.setattr(voice, "provider_api_key", lambda provider, settings: "")
    with pytest.raises(RuntimeError, match="No voice transcription backend"):
        voice.transcribe_voice_prompt(source, settings={"voice_transcription_backend": "auto"})


def test_voice_prompt_rejects_unsupported_or_empty_input(tmp_path):
    unsupported = tmp_path / "prompt.txt"
    unsupported.write_text("hello", encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported"):
        voice.transcribe_voice_prompt(unsupported)
    empty = tmp_path / "empty.wav"
    empty.touch()
    with pytest.raises(ValueError, match="empty"):
        voice.transcribe_voice_prompt(empty)


def test_voice_capability_contract_never_auto_sends(monkeypatch):
    monkeypatch.setattr(voice, "_local_backend", lambda: ("faster_whisper", "python"))
    monkeypatch.setattr(voice, "provider_api_key", lambda provider, settings: "key")
    capabilities = voice.voice_transcription_capabilities({"voice_transcription_backend": "auto"})
    assert capabilities["microphone_recording"] is True
    assert capabilities["audio_file_input"] is True
    assert capabilities["transcript_preview"] is True
    assert capabilities["auto_send"] is False
    assert capabilities["local_backend"] == "faster_whisper"
    assert capabilities["cloud_backend"] == "openai"
