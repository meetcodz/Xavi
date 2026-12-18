"""Windows WASAPI loopback + optional microphone capture (16kHz mono float32)."""

import queue
import threading
import numpy as np

try:
    import pyaudiowpatch as pyaudio
except ImportError:
    pyaudio = None


TARGET_SAMPLE_RATE = 16000


def _resample_to_16k_mono(data: np.ndarray, src_rate: int, channels: int) -> np.ndarray:
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    if src_rate == TARGET_SAMPLE_RATE:
        return data.astype(np.float32)
    duration = len(data) / float(src_rate)
    target_len = int(duration * TARGET_SAMPLE_RATE)
    if target_len <= 0:
        return np.array([], dtype=np.float32)
    x_old = np.linspace(0, duration, num=len(data), endpoint=False)
    x_new = np.linspace(0, duration, num=target_len, endpoint=False)
    return np.interp(x_new, x_old, data).astype(np.float32)


class _BaseAudioCapture:
    def __init__(self, audio_queue: "queue.Queue[np.ndarray]", loopback: bool):
        self.audio_queue = audio_queue
        self.loopback = loopback
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if pyaudio is None:
            raise RuntimeError(
                "pyaudiowpatch is not installed. Run: pip install -r backend/requirements.txt"
            )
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

    def _select_device(self, p: "pyaudio.PyAudio") -> dict:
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
        p = pyaudio.PyAudio()
        stream = None
        try:
            device = self._select_device(p)
            src_rate = int(device["defaultSampleRate"])
            channels = max(1, int(device["maxInputChannels"]))
            chunk_frames = int(src_rate * 0.1)

            def callback(in_data, frame_count, time_info, status):
                if self._stop_event.is_set():
                    return (None, pyaudio.paComplete)
                pcm = np.frombuffer(in_data, dtype=np.float32)
                mono_16k = _resample_to_16k_mono(pcm, src_rate, channels)
                if len(mono_16k) > 0:
                    self.audio_queue.put(mono_16k)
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
        finally:
            if stream is not None:
                stream.stop_stream()
                stream.close()
            p.terminate()


class WasapiLoopbackCapture(_BaseAudioCapture):
    """Captures default Windows speaker output (the other person)."""

    def __init__(self, audio_queue: "queue.Queue[np.ndarray]"):
        super().__init__(audio_queue, loopback=True)


class MicCapture(_BaseAudioCapture):
    """Captures default Windows microphone input (your own voice)."""

    def __init__(self, audio_queue: "queue.Queue[np.ndarray]"):
        super().__init__(audio_queue, loopback=False)
