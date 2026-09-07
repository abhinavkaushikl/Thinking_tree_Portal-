"""
TranscriptionService — speech to text, locally.

Its own capability, and a deliberately small one: audio in, words out. It does
not interpret what was said and has no opinion about topics or courses.

Runs OpenAI's Whisper weights on this machine through CTranslate2, so there is
no API key, no per-request cost, no network call and no rate limit. The trade
is that the work happens on our own CPU — see `transcribe` for why that shapes
the implementation more than anything else here.
"""

import asyncio
import io

try:
    from faster_whisper import WhisperModel
    _WHISPER_AVAILABLE = True
except ImportError:
    WhisperModel = None
    _WHISPER_AVAILABLE = False

from utils.config_loader import load_config
from utils.logger import get_logger

logger = get_logger(__name__)


class TranscriptionError(RuntimeError):
    """Transcription failed. Carries a sentence, never a library trace."""


class AudioTooLargeError(ValueError):
    def __init__(self, size: int, limit: int) -> None:
        super().__init__(f"Audio is {size} bytes; the limit is {limit}.")
        self.size = size
        self.limit = limit


class EmptyAudioError(ValueError):
    """Nothing usable was recorded — a tap rather than a held press, or silence."""


class TranscriptionService:
    """Local Whisper.

    Deliberately not routed through LLMService. That service wraps ChatGroq and
    exists to manage a REMOTE budget — a semaphore around concurrent API calls,
    a response cache, a fallback chain for when a provider rate-limits us. None
    of those problems exist here. The constraint on this service is CPU cores,
    which is a different resource governed a different way.
    """

    def __init__(self) -> None:
        if not _WHISPER_AVAILABLE:
            raise RuntimeError("faster-whisper is not installed")
        settings = load_config().get("transcription") or {}
        self._model_size: str = settings.get("model", "base")
        self._max_bytes: int = int(settings.get("max_bytes", 8_000_000))
        self._compute_type: str = settings.get("compute_type", "int8")
        # None lets Whisper detect the language, which is what makes a topic
        # spoken in any language work. Pin it in config only if you know every
        # speaker shares one.
        self._language: str | None = settings.get("language") or None

        # Loading takes ~11s for `base` on an M2, so it happens once here at
        # startup rather than on the first reader's request.
        logger.info("Loading Whisper (%s, %s)…", self._model_size, self._compute_type)
        self._model = WhisperModel(
            self._model_size, device="cpu", compute_type=self._compute_type
        )

        # Whisper saturates several cores for the duration of a clip. Without a
        # gate, three simultaneous recordings would contend for the same cores
        # and all three would finish later than if they had simply queued.
        self._gate = asyncio.Semaphore(int(settings.get("max_concurrent", 2)))

        logger.info(
            "Transcription service initialized: model=%s, max=%.1fMB, language=%s",
            self._model_size,
            self._max_bytes / 1_000_000,
            self._language or "auto",
        )

    @property
    def max_bytes(self) -> int:
        return self._max_bytes

    def _run(self, audio: bytes) -> str:
        """The blocking part. Only ever called inside a worker thread."""
        segments, info = self._model.transcribe(
            io.BytesIO(audio),
            beam_size=1,  # greedy: a topic phrase does not need a beam search
            language=self._language,
            vad_filter=True,  # drops leading/trailing silence before decoding
        )
        # `segments` is a generator — the work happens as it is consumed, so it
        # must be drained here, inside the thread, and not handed back lazily.
        text = " ".join(s.text for s in segments).strip()
        logger.info(
            "Transcribed %d bytes (%s, p=%.2f) into %d characters",
            len(audio), info.language, info.language_probability, len(text),
        )
        return text

    async def transcribe(self, audio: bytes) -> str:
        """Turn a recorded clip into text.

        The decode is CPU-bound and synchronous, and it takes about a second.
        Run inline it would hold the event loop for that whole second — every
        other request the API is serving, every course generation in flight,
        stops dead while one person's microphone clip is decoded. So it goes to
        a worker thread, and the loop stays free.
        """
        if not audio:
            raise EmptyAudioError("No audio was recorded.")
        if len(audio) > self._max_bytes:
            raise AudioTooLargeError(len(audio), self._max_bytes)

        async with self._gate:
            try:
                text = await asyncio.to_thread(self._run, audio)
            except Exception as e:
                logger.exception("Transcription failed for %d bytes", len(audio))
                raise TranscriptionError("Could not understand the audio") from e

        if not text:
            # Whisper returns nothing for silence rather than failing. Not an
            # error worth logging loudly, but not an answer either.
            raise EmptyAudioError("Nothing was said.")

        return text
