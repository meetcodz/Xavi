"""Windows WASAPI loopback + optional microphone capture with anti-aliased 16kHz resampling."""

import queue
import threading
from typing import Callable

import numpy as np

from logger import setup_logger

logger = setup_logger("xavi.audio")

try:
    import pyaudiowpatch as pyaudio
except ImportError:
    pyaudio = None

try:
    import soxr
except ImportError:
    soxr = None


TARGET_SAMPLE_RATE = 16000
_PORTAUDIO_LOCK = threading.Lock()


def resample_to_16k_mono(data: np.ndarray, src_rate: int, channels: int) -> np.ndarray:
    """Converts interleaved float32 PCM to anti-aliased 16kHz mono float32."""
    if len(data) == 0:
        return np.array([], dtype=np.float32)
    if channels > 1:
        usable = (len(data) // channels) * channels
        data = data[:usable].reshape(-1, channels).mean(axis=1)
    data = data.astype(np.float32, copy=False)
    if src_rate == TARGET_SAMPLE_RATE:
        return data
    if soxr is not None:
        return soxr.resample(data, src_rate, TARGET_SAMPLE_RATE, quality="MQ").astype(
            np.float32, copy=False
        )
    # Fallback only if soxr isn't installed
    duration = len(data) / float(src_rate)
    target_len = int(duration * TARGET_SAMPLE_RATE)
    if target_len <= 0:
        return np.array([], dtype=np.float32)
    x_old = np.linspace(0, duration, num=len(data), endpoint=False)
    x_new = np.linspace(0, duration, num=target_len, endpoint=False)
    return np.interp(x_new, x_old, data).astype(np.float32)


def drain_queue(q: "queue.Queue[np.ndarray]") -> None:
    while True:
        try:
            q.get_nowait()
        except queue.Empty:
            break


def _put_bounded(q: "queue.Queue[np.ndarray]", chunk: np.ndarray) -> None:
    """Drops oldest chunk instead of letting memory grow unbounded under CPU pressure."""
    try:
        q.put_nowait(chunk)
    except queue.Full:
        try:
            q.get_nowait()
        except queue.Empty:
            pass
        try:
            q.put_nowait(chunk)
        except queue.Full:
            pass


def list_audio_devices() -> tuple[list[dict], list[dict]]:
    """Lists WASAPI loopback and mic devices safely in ONE locked PyAudio session."""
    if pyaudio is None:
        return ([], [])
    loopback: list[dict] = []
    mics: list[dict] = []
    with _PORTAUDIO_LOCK:
        p = pyaudio.PyAudio()
        try:
            for dev in p.get_loopback_device_info_generator():
                loopback.append({"index": int(dev["index"]), "name": str(dev["name"])})
        except Exception as exc:
            logger.warning("Failed to enumerate loopback devices: %s", exc)
        try:
            wasapi_idx = p.get_host_api_info_by_type(pyaudio.paWASAPI)["index"]
            for i in range(p.get_device_count()):
                dev = p.get_device_info_by_index(i)
                if (
                    int(dev.get("hostApi", -1)) == wasapi_idx
                    and int(dev.get("maxInputChannels", 0)) > 0
                    and not dev.get("isLoopbackDevice", False)
                ):
                    mics.append({"index": int(dev["index"]), "name": str(dev["name"])})
        except Exception as exc:
            logger.warning("Failed to enumerate mic devices: %s", exc)
        finally:
            p.terminate()
    return (loopback, mics)


def list_loopback_devices() -> list[dict]:
    return list_audio_devices()[0]


def list_mic_devices() -> list[dict]:
    return list_audio_devices()[1]


class _BaseAudioCapture:
    def __init__(
        self,
        audio_queue: "queue.Queue[np.ndarray]",
        loopback: bool,
        device_index: int | None = None,
        on_status: Callable[[str, str], None] | None = None,
    ):
        self.audio_queue = audio_queue
        self.loopback = loopback
        self.device_index = device_index
        self.on_status = on_status
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if pyaudio is None:
            raise RuntimeError(
                "pyaudiowpatch is not installed. Run: pip install -r backend/requirements.txt"
            )
        if self._thread and self._thread.is_alive():
            return
        drain_queue(self.audio_queue)
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None
        drain_queue(self.audio_queue)

    def _select_device(self, p: "pyaudio.PyAudio") -> dict:
        if self.device_index is not None:
            return p.get_device_info_by_index(self.device_index)
        wasapi_info = p.get_host_api_info_by_type(pyaudio.paWASAPI)
        if self.loopback:
            default_speakers = p.get_device_info_by_index(wasapi_info["defaultOutputDevice"])
            if not default_speakers.get("isLoopbackDevice", False):
                for dev in p.get_loopback_device_info_generator():
                    if default_speakers["name"] in dev["name"]:
                        return dev
                raise RuntimeError("No WASAPI loopback device found for default speakers.")
            return default_speakers
        return p.get_device_info_by_index(wasapi_info["defaultInputDevice"])

    def _run(self) -> None:
        label = "speaker loopback" if self.loopback else "microphone"
        p = None
        stream = None
        try:
            with _PORTAUDIO_LOCK:
                p = pyaudio.PyAudio()
                device = self._select_device(p)
                src_rate = int(device["defaultSampleRate"])
                channels = max(1, int(device["maxInputChannels"]))
                chunk_frames = int(src_rate * 0.1)

                def callback(in_data, frame_count, time_info, status):
                    if self._stop_event.is_set():
                        return (None, pyaudio.paComplete)
                    pcm = np.frombuffer(in_data, dtype=np.float32)
                    mono_16k = resample_to_16k_mono(pcm, src_rate, channels)
                    if len(mono_16k) > 0:
                        _put_bounded(self.audio_queue, mono_16k)
                    return (None, pyaudio.paContinue)

                stream = p.open(
                    format=pyaudio.paFloat32,
                    channels=channels,
                    rate=src_rate,
                    frames_per_buffer=chunk_frames,
                    input=True,
                    input_device_index=device["index"],
                    stream_callback=callback,
                )
                stream.start_stream()

            while not self._stop_event.is_set() and stream.is_active():
                self._stop_event.wait(0.1)

            if not self._stop_event.is_set() and self.on_status:
                self.on_status(f"{label.capitalize()} disconnected.", "error")
        except Exception as exc:
            logger.exception("Audio capture error (%s): %s", label, exc)
            if self.on_status:
                self.on_status(f"Audio error ({label}): {exc}", "error")
        finally:
            with _PORTAUDIO_LOCK:
                if stream is not None:
                    try:
                        stream.stop_stream()
                        stream.close()
                    except Exception:
                        pass
                if p is not None:
                    p.terminate()


class WasapiLoopbackCapture(_BaseAudioCapture):
    def __init__(
        self,
        audio_queue: "queue.Queue[np.ndarray]",
        device_index: int | None = None,
        on_status: Callable[[str, str], None] | None = None,
    ):
        super().__init__(audio_queue, loopback=True, device_index=device_index, on_status=on_status)


class MicCapture(_BaseAudioCapture):
    def __init__(
        self,
        audio_queue: "queue.Queue[np.ndarray]",
        device_index: int | None = None,
        on_status: Callable[[str, str], None] | None = None,
    ):
        super().__init__(audio_queue, loopback=False, device_index=device_index, on_status=on_status)
