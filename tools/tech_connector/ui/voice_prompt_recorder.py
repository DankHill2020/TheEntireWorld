"""Qt microphone recorder for voice prompt input."""

from __future__ import annotations

from pathlib import Path
import tempfile
import uuid
import wave

from PySide6.QtCore import QFile, QIODevice, QObject
from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices


class VoicePromptRecorder(QObject):
    """Record bounded mono PCM and finalize it as a standard WAV file."""

    def __init__(self, parent=None, *, sample_rate: int = 16000) -> None:
        super().__init__(parent)
        self.sample_rate = int(sample_rate)
        self._audio = None
        self._raw_file = None
        self._raw_path: Path | None = None

    @property
    def recording(self) -> bool:
        return self._audio is not None

    def start(self) -> None:
        if self.recording:
            return
        device = QMediaDevices.defaultAudioInput()
        if device.isNull():
            raise RuntimeError("No microphone input device is available.")
        audio_format = QAudioFormat()
        audio_format.setSampleRate(self.sample_rate)
        audio_format.setChannelCount(1)
        audio_format.setSampleFormat(QAudioFormat.Int16)
        if not device.isFormatSupported(audio_format):
            preferred = device.preferredFormat()
            audio_format.setSampleRate(preferred.sampleRate())
            if not device.isFormatSupported(audio_format):
                audio_format.setChannelCount(preferred.channelCount())
            if not device.isFormatSupported(audio_format):
                raise RuntimeError("The microphone does not provide a supported 16-bit PCM recording format.")
        raw_path = Path(tempfile.gettempdir()) / "tech_connector" / "voice" / f"prompt-{uuid.uuid4().hex}.raw"
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_file = QFile(str(raw_path))
        if not raw_file.open(QIODevice.WriteOnly | QIODevice.Truncate):
            raise RuntimeError("Could not open the temporary voice recording file.")
        audio = QAudioSource(device, audio_format, self)
        audio.start(raw_file)
        self._format = audio_format
        self._raw_path = raw_path
        self._raw_file = raw_file
        self._audio = audio

    def stop(self) -> Path:
        if not self.recording or self._raw_file is None or self._raw_path is None:
            raise RuntimeError("Voice recording is not active.")
        self._audio.stop()
        self._raw_file.close()
        raw_path = self._raw_path
        audio_format = self._format
        self._audio.deleteLater()
        self._audio = None
        self._raw_file = None
        self._raw_path = None
        if not raw_path.is_file() or raw_path.stat().st_size == 0:
            raise RuntimeError("The microphone did not capture any audio.")
        output = raw_path.with_name("prompt.wav")
        with wave.open(str(output), "wb") as stream:
            stream.setnchannels(max(1, audio_format.channelCount()))
            stream.setsampwidth(2)
            stream.setframerate(max(8000, audio_format.sampleRate()))
            stream.writeframes(raw_path.read_bytes())
        raw_path.unlink(missing_ok=True)
        return output

    def cancel(self) -> None:
        if self._audio is not None:
            self._audio.stop()
            self._audio.deleteLater()
        if self._raw_file is not None:
            self._raw_file.close()
        if self._raw_path is not None:
            self._raw_path.unlink(missing_ok=True)
        self._audio = self._raw_file = self._raw_path = None


__all__ = ["VoicePromptRecorder"]
