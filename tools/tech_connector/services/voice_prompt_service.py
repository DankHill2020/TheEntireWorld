"""Voice-to-text input for the unified Tech Connector prompt composer."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
import uuid
import wave
from typing import Any, Mapping

from tech_connector.services.model_provider_service import provider_api_key


SUPPORTED_AUDIO_EXTENSIONS = frozenset({".wav", ".mp3", ".m4a", ".ogg", ".flac", ".webm"})
MAX_AUDIO_BYTES = 25 * 1024 * 1024
MAX_AUDIO_SECONDS = 15 * 60.0


@dataclass(frozen=True)
class VoiceTranscriptionResult:
    text: str
    backend: str
    model: str
    source_path: str
    duration_seconds: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def voice_transcription_capabilities(settings: Mapping[str, Any] | None = None) -> dict[str, Any]:
    values = dict(settings or {})
    local = _local_backend()
    cloud_key = provider_api_key("openai", values)
    return {
        "microphone_recording": True,
        "audio_file_input": True,
        "transcript_preview": True,
        "auto_send": False,
        "local_backend": local[0] if local else "",
        "cloud_backend": "openai" if cloud_key else "",
        "configured_backend": str(values.get("voice_transcription_backend") or "auto").strip().casefold(),
        "supported_extensions": sorted(SUPPORTED_AUDIO_EXTENSIONS),
        "maximum_audio_bytes": MAX_AUDIO_BYTES,
        "maximum_audio_seconds": MAX_AUDIO_SECONDS,
    }


def transcribe_voice_prompt(
    audio_path: str | Path,
    *,
    settings: Mapping[str, Any] | None = None,
    language: str | None = None,
) -> VoiceTranscriptionResult:
    """Transcribe bounded audio without submitting the resulting prompt."""

    source, duration = _validate_audio(audio_path)
    values = dict(settings or {})
    policy = str(values.get("voice_transcription_backend") or "auto").strip().casefold()
    if policy not in {"auto", "local", "openai"}:
        raise ValueError("Voice transcription backend must be auto, local, or openai.")

    local = _local_backend()
    local_error: Exception | None = None
    if policy in {"auto", "local"} and local:
        try:
            text, model = _transcribe_local(source, local, values, language)
            return VoiceTranscriptionResult(text, "local", model, str(source), duration)
        except RuntimeError as exc:
            local_error = exc
            if policy == "local":
                raise
    if policy == "local":
        raise RuntimeError(
            "Local voice transcription is not installed. Install faster-whisper or a Whisper CLI, "
            "or choose the OpenAI transcription backend."
        )

    api_key = provider_api_key("openai", values)
    if policy in {"auto", "openai"} and api_key:
        text, model = _transcribe_openai(source, api_key, values, language)
        return VoiceTranscriptionResult(text, "openai", model, str(source), duration)
    if local_error is not None:
        raise RuntimeError(
            f"Local transcription failed and no cloud transcription key is configured: {local_error}"
        ) from local_error
    raise RuntimeError(
        "No voice transcription backend is available. Install a local Whisper backend or configure "
        "an OpenAI API key for transcription. Account-only model login does not expose an audio upload key."
    )


def _validate_audio(audio_path: str | Path) -> tuple[Path, float | None]:
    source = Path(audio_path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Voice recording does not exist: {source}")
    if source.suffix.casefold() not in SUPPORTED_AUDIO_EXTENSIONS:
        raise ValueError(f"Unsupported voice recording format: {source.suffix or '<none>'}")
    size = source.stat().st_size
    if size <= 0:
        raise ValueError("Voice recording is empty.")
    if size > MAX_AUDIO_BYTES:
        raise ValueError("Voice recording exceeds the 25 MB transcription limit.")
    duration = None
    if source.suffix.casefold() == ".wav":
        try:
            with wave.open(str(source), "rb") as stream:
                rate = stream.getframerate()
                duration = stream.getnframes() / float(rate) if rate > 0 else None
        except (OSError, wave.Error) as exc:
            raise ValueError(f"Voice recording is not a readable WAV file: {exc}") from exc
        if duration is not None and duration > MAX_AUDIO_SECONDS:
            raise ValueError("Voice recording exceeds the 15 minute prompt limit.")
    return source, duration


def _local_backend() -> tuple[str, str] | None:
    try:
        import faster_whisper  # noqa: F401
        return "faster_whisper", "python"
    except ImportError:
        pass
    for name in ("whisper", "whisper-cli"):
        executable = shutil.which(name)
        if executable:
            return "whisper_cli", executable
    if os.name == "nt":
        powershell = shutil.which("powershell.exe") or shutil.which("powershell")
        if powershell:
            return "windows_speech", powershell
    return None


def _transcribe_local(
    source: Path,
    backend: tuple[str, str],
    settings: Mapping[str, Any],
    language: str | None,
) -> tuple[str, str]:
    model = str(settings.get("local_voice_model") or "small").strip() or "small"
    if backend[0] == "faster_whisper":
        from faster_whisper import WhisperModel

        device = str(settings.get("local_voice_device") or "auto")
        compute_type = str(settings.get("local_voice_compute_type") or "default")
        recognizer = WhisperModel(model, device=device, compute_type=compute_type)
        segments, _info = recognizer.transcribe(
            str(source), language=str(language or "").strip() or None,
            vad_filter=True, beam_size=5,
        )
        text = " ".join(str(segment.text or "").strip() for segment in segments).strip()
    elif backend[0] == "windows_speech":
        if source.suffix.casefold() != ".wav":
            raise RuntimeError("Windows local dictation accepts WAV recordings; use Whisper or cloud transcription for this format.")
        culture = str(language or settings.get("voice_language") or "").strip()
        escaped_culture = culture.replace("'", "''")
        escaped_source = str(source).replace("'", "''")
        culture_line = (
            f"$culture=[System.Globalization.CultureInfo]::GetCultureInfo('{escaped_culture}');"
            if culture else "$culture=[System.Globalization.CultureInfo]::CurrentCulture;"
        )
        script = (
            "$ErrorActionPreference='Stop';"
            "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
            "Add-Type -AssemblyName System.Speech;"
            + culture_line +
            "$r=New-Object System.Speech.Recognition.SpeechRecognitionEngine($culture);"
            "$r.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar));"
            f"$r.SetInputToWaveFile('{escaped_source}');"
            "$parts=New-Object System.Collections.Generic.List[string];"
            "while($true){$x=$r.Recognize();if($null -eq $x){break};if($x.Text){$parts.Add($x.Text)}};"
            "$r.Dispose();[Console]::Write(($parts -join ' '));"
        )
        completed = subprocess.run(
            [backend[1], "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=MAX_AUDIO_SECONDS * 2, check=False,
        )
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "Windows speech recognition failed.").strip()
            raise RuntimeError(detail[-1200:])
        text = completed.stdout.strip()
        model = f"windows-dictation:{culture or 'system'}"
    else:
        output = Path(tempfile.mkdtemp(prefix="tc_voice_transcript_"))
        try:
            command = [backend[1], str(source), "--model", model, "--output_format", "txt", "--output_dir", str(output)]
            if language:
                command.extend(["--language", str(language)])
            completed = subprocess.run(command, capture_output=True, text=True, timeout=MAX_AUDIO_SECONDS * 2, check=False)
            candidates = sorted(output.glob("*.txt"))
            if completed.returncode != 0 or not candidates:
                detail = (completed.stderr or completed.stdout or "Local Whisper did not produce a transcript.").strip()
                raise RuntimeError(detail[-1200:])
            text = candidates[0].read_text(encoding="utf-8", errors="replace").strip()
        finally:
            shutil.rmtree(output, ignore_errors=True)
    if not text:
        raise RuntimeError("No speech was detected in the recording.")
    return text, model


def _transcribe_openai(
    source: Path,
    api_key: str,
    settings: Mapping[str, Any],
    language: str | None,
) -> tuple[str, str]:
    model = str(settings.get("openai_transcription_model") or "whisper-1").strip() or "whisper-1"
    boundary = "----TechConnectorVoice" + uuid.uuid4().hex
    body = bytearray()

    def field(name: str, value: str) -> None:
        body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())

    field("model", model)
    field("response_format", "json")
    if language:
        field("language", str(language))
    body.extend(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{source.name}\"\r\n"
        "Content-Type: application/octet-stream\r\n\r\n".encode()
    )
    body.extend(source.read_bytes())
    body.extend(f"\r\n--{boundary}--\r\n".encode())
    request = urllib.request.Request(
        "https://api.openai.com/v1/audio/transcriptions",
        data=bytes(body), method="POST",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Cloud transcription failed ({exc.code}): {detail[-1200:]}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"Cloud transcription could not connect: {exc}") from exc
    text = str(payload.get("text") or "").strip()
    if not text:
        raise RuntimeError("No speech was detected in the recording.")
    return text, model


__all__ = [
    "MAX_AUDIO_BYTES", "MAX_AUDIO_SECONDS", "SUPPORTED_AUDIO_EXTENSIONS",
    "VoiceTranscriptionResult", "transcribe_voice_prompt", "voice_transcription_capabilities",
]
