from types import SimpleNamespace

import pytest

from services import transcription_service
from services.transcription_service import (
    AudioTooLargeError,
    EmptyAudioError,
    TranscriptionError,
    TranscriptionService,
)


class TranscriptionSpy:
    def __init__(self, text: str = "  neural networks  ", error: Exception | None = None):
        self.text = text
        self.error = error
        self.calls: list[dict] = []
        self.audio = SimpleNamespace(transcriptions=self)

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return SimpleNamespace(text=self.text)


def build_service(monkeypatch, spy: TranscriptionSpy) -> TranscriptionService:
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(transcription_service, "AsyncGroq", lambda **_: spy)
    return TranscriptionService()


async def test_sends_in_memory_audio_to_groq_with_requested_options(monkeypatch):
    spy = TranscriptionSpy()
    service = build_service(monkeypatch, spy)

    text = await service.transcribe(b"audio bytes", "speech.webm")

    assert text == "neural networks"
    assert spy.calls == [
        {
            "file": ("speech.webm", b"audio bytes"),
            "model": "whisper-large-v3",
            "temperature": 0,
            "response_format": "verbose_json",
        }
    ]


async def test_rejects_empty_or_oversized_audio_before_calling_groq(monkeypatch):
    spy = TranscriptionSpy()
    service = build_service(monkeypatch, spy)

    with pytest.raises(EmptyAudioError):
        await service.transcribe(b"")
    with pytest.raises(AudioTooLargeError):
        await service.transcribe(b"x" * (service.max_bytes + 1))

    assert spy.calls == []


async def test_converts_provider_errors_to_transcription_error(monkeypatch):
    spy = TranscriptionSpy(error=RuntimeError("provider unavailable"))
    service = build_service(monkeypatch, spy)

    with pytest.raises(TranscriptionError):
        await service.transcribe(b"audio bytes")
