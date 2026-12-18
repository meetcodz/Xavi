"""Local continuous Speech-to-Text + VAD + small-talk filter using faster-whisper."""

import os
import queue
import re
import threading
import time
import uuid
from datetime import datetime
from typing import Callable

import numpy as np

try:
    from faster_whisper import WhisperModel
except ImportError:
    WhisperModel = None


SAMPLE_RATE = 16000
SPEECH_RMS_THRESHOLD = 0.014
SILENCE_END_QUESTION = 0.85
SILENCE_END_STATEMENT = 1.25
INTERIM_INTERVAL_SECONDS = 0.85
MIN_SPEECH_SECONDS = 0.45
MAX_UTTERANCE_SECONDS = 20.0

_FILLER_PHRASES = {
    "yeah", "yes", "yep", "yup", "no", "nope", "ok", "okay", "k",
    "got it", "i see", "makes sense", "that makes sense", "sounds good",
    "cool", "nice", "great", "right", "alright", "all right", "sure",
    "uh huh", "uh-huh", "mm hmm", "hmm", "thank you", "thanks",
    "hello", "hi", "hey", "bye", "goodbye", "one second", "hold on",
}


def is_ignorable_utterance(text: str) -> bool:
    """Returns True for short acknowledgments/filler that shouldn't trigger an AI reply."""
    cleaned = text.strip()
    if not cleaned:
        return True
    if "?" in cleaned:
        return False
    normalized = re.sub(r"[^a-z0-9\s'-]", "", cleaned.lower()).strip()
    if normalized in _FILLER_PHRASES:
        return True
    words = normalized.split()
    if len(words) <= 2 and len(normalized) <= 14:
        return True
    return False


class SharedWhisperHolder:
    """Shares a single loaded WhisperModel across speaker and mic streams."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._model: "WhisperModel | None" = None

    def get(self, on_status: Callable[[str, str], None]) -> "WhisperModel":
        if WhisperModel is None:
            raise RuntimeError(
                "faster-whisper is not installed. Run: pip install -r backend/requirements.txt"
            )
        with self._lock:
            if self._model is None:
                model_name = os.getenv("WHISPER_MODEL", "base.en")
                device = os.getenv("WHISPER_DEVICE", "auto")
                compute_type = "int8" if device == "cpu" else "default"
                on_status(f"Loading local Whisper model ({model_name})...", "info")
                self._model = WhisperModel(model_name, device=device, compute_type=compute_type)
                on_status(f"Whisper ({model_name}) ready.", "info")
            return self._model


class LocalWhisperSTT:
    """Streams audio chunks through VAD + faster-whisper for live turns."""

    def __init__(
        self,
        audio_queue: "queue.Queue[np.ndarray]",
        speaker_label: str,
        model_holder: SharedWhisperHolder,
        on_transcript: Callable[[str, str, str, bool, str], None],
        on_turn_complete: Callable[[str, str], None],
        on_status: Callable[[str, str], None],
        on_level: Callable[[str, float], None] | None = None,
    ):
        self.audio_queue = audio_queue
        self.speaker_label = speaker_label
        self.model_holder = model_holder
        self.on_transcript = on_transcript
        self.on_turn_complete = on_turn_complete
        self.on_status = on_status
        self.on_level = on_level

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.initial_prompt: str = ""

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _transcribe_buffer(self, audio: np.ndarray, beam_size: int = 2) -> str:
        model = self.model_holder.get(self.on_status)
        kwargs = {
            "language": "en",
            "beam_size": beam_size,
            "vad_filter": True,
            "without_timestamps": True,
        }
        if self.initial_prompt:
            kwargs["initial_prompt"] = self.initial_prompt[:220]
        segments, _ = model.transcribe(audio, **kwargs)
        return " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()

    def _run(self) -> None:
        try:
            self.model_holder.get(self.on_status)
        except Exception as exc:
            self.on_status(f"STT init error: {exc}", "error")
            return

        utterance_chunks: list[np.ndarray] = []
        utterance_id = str(uuid.uuid4())
        in_speech = False
        last_speech_time = 0.0
        last_interim_time = 0.0
        last_level_time = 0.0
        speech_start_time = 0.0
        last_interim_text = ""

        while not self._stop_event.is_set():
            try:
                chunk = self.audio_queue.get(timeout=0.1)
            except queue.Empty:
                chunk = None

            now = time.monotonic()

            if chunk is not None:
                rms = float(np.sqrt(np.mean(np.square(chunk))))
                if self.on_level and (now - last_level_time) >= 0.2:
                    last_level_time = now
                    self.on_level(self.speaker_label, min(1.0, rms * 12.0))
                if rms >= SPEECH_RMS_THRESHOLD:
                    if not in_speech:
                        in_speech = True
                        speech_start_time = now
                        utterance_id = str(uuid.uuid4())
                        utterance_chunks = []
                        last_interim_text = ""
                    utterance_chunks.append(chunk)
                    last_speech_time = now
                elif in_speech:
                    utterance_chunks.append(chunk)

            if not in_speech:
                continue

            speech_duration = now - speech_start_time
            silence_duration = now - last_speech_time

            if (
                speech_duration >= MIN_SPEECH_SECONDS
                and (now - last_interim_time) >= INTERIM_INTERVAL_SECONDS
                and silence_duration < SILENCE_END_QUESTION
            ):
                last_interim_time = now
                audio = np.concatenate(utterance_chunks)
                text = self._transcribe_buffer(audio, beam_size=1)
                if text:
                    last_interim_text = text
                    ts = datetime.now().strftime("%H:%M:%S")
                    self.on_transcript(utterance_id, self.speaker_label, text, False, ts)

            required_silence = (
                SILENCE_END_QUESTION
                if last_interim_text.rstrip().endswith("?")
                else SILENCE_END_STATEMENT
            )
            if silence_duration >= required_silence or speech_duration >= MAX_UTTERANCE_SECONDS:
                audio = np.concatenate(utterance_chunks)
                in_speech = False
                utterance_chunks = []
                last_interim_text = ""

                if len(audio) >= int(SAMPLE_RATE * MIN_SPEECH_SECONDS):
                    text = self._transcribe_buffer(audio, beam_size=2)
                    if text:
                        ts = datetime.now().strftime("%H:%M:%S")
                        self.on_transcript(utterance_id, self.speaker_label, text, True, ts)
                        self.on_turn_complete(self.speaker_label, text)
