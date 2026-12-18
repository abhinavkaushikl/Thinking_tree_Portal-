"""Groq Whisper speech-to-text for spoken topic searches.

Audio is held in memory for the request and sent to Groq for transcription.
It is not written to an application file or database.
"""

import asyncio
import os
from pathlib import PurePath

from dotenv import load_dotenv
from groq import AsyncGroq

from utils.config_loader import load_config
from utils.logger import get_logger

load_dotenv()
logger = get_logger(__name__)


class TranscriptionError(RuntimeError):
    """Transcription failed. Carries a sentence, never a library trace."""


class AudioTooLargeError(ValueError):
    def __init__(self, size: int, limit: int) -> None:
        super().__init__(f"Audio is {size} bytes; the limit is {limit}.")
        self.size = size
        self.limit = limit


class EmptyAudioError(ValueError):
    """Nothing usable was recorded."""


class TranscriptionService:
    """Transcribe in-memory audio with Groq's Whisper Large v3 API."""

    def __init__(self) -> None:
        api_key = os.getenv("GROQ_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("GROQ_API_KEY is not configured")

        settings = load_config().get("transcription") or {}
        self._model: str = settings.get("model", "whisper-large-v3")
        self._max_bytes: int = int(settings.get("max_bytes", 8_000_000))
        self._max_concurrent: int = int(settings.get("max_concurrent", 2))
        self._client = AsyncGroq(api_key=api_key)
        self._gate = asyncio.Semaphore(self._max_concurrent)
        logger.info(
            "Groq transcription initialized: model=%s, max=%.1fMB, max_concurrent=%d",
            self._model,
            self._max_bytes / 1_000_000,
            self._max_concurrent,
        )

    @property
    def max_bytes(self) -> int:
        return self._max_bytes

    async def transcribe(self, audio: bytes, filename: str = "speech.webm") -> str:
        """Send audio bytes directly to Groq; never persist the recording."""
        if not audio:
            raise EmptyAudioError("No audio was recorded.")
        if len(audio) > self._max_bytes:
            raise AudioTooLargeError(len(audio), self._max_bytes)

        safe_filename = PurePath(filename).name or "speech.webm"
        try:
            async with self._gate:
                transcription = await self._client.audio.transcriptions.create(
                    file=(safe_filename, audio),
                    model=self._model,
                    temperature=0,
                    response_format="verbose_json",
                )
        except Exception as e:
            logger.exception("Groq transcription failed for %d bytes", len(audio))
            raise TranscriptionError("Could not understand the audio") from e

        text = transcription.text.strip()
        if not text:
            raise EmptyAudioError("Nothing was said.")
        logger.info("Transcribed %d bytes into %d characters", len(audio), len(text))
        return text
