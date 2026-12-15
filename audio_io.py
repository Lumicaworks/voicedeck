import queue
import threading
from typing import Any, Dict, List, Optional

import numpy as np

try:
    import sounddevice as sd  # type: ignore
except ImportError:
    sd = None  # type: ignore

from dsp import VoiceDSP
from sfx import SfxEngine


def list_audio_devices() -> Dict[str, List[Dict[str, Any]]]:
    if sd is None:
        return {"inputs": [], "outputs": []}

    devices = sd.query_devices()
    hostapis = sd.query_hostapis()
    inputs: List[Dict[str, Any]] = []
    outputs: List[Dict[str, Any]] = []

    for idx, dev in enumerate(devices):
        api_name = ""
        api_idx = dev.get("hostapi", 0)
        if 0 <= api_idx < len(hostapis):
            api_name = hostapis[api_idx].get("name", "")
        entry = {
            "index": idx,
            "name": f"{dev['name']} ({api_name})" if api_name else dev["name"],
            "raw_name": dev["name"],
            "hostapi": api_name,
            "max_input_channels": dev["max_input_channels"],
            "max_output_channels": dev["max_output_channels"],
            "default_samplerate": dev.get("default_samplerate", 48000),
        }
        if dev["max_input_channels"] > 0:
            inputs.append(entry)
        if dev["max_output_channels"] > 0:
            outputs.append(entry)

    return {"inputs": inputs, "outputs": outputs}


def find_vb_cable_output(outputs: List[Dict[str, Any]]) -> Optional[int]:
    for dev in outputs:
        low = dev["raw_name"].lower()
        if "cable input" in low or "vb-audio" in low or "voicemeeter" in low:
            return dev["index"]
    return None


def _resample_1d(arr: np.ndarray, target_len: int) -> np.ndarray:
    if len(arr) == target_len or len(arr) == 0:
        return arr.astype(np.float32, copy=False)
    x_old = np.linspace(0.0, 1.0, len(arr), endpoint=False)
    x_new = np.linspace(0.0, 1.0, target_len, endpoint=False)
    return np.interp(x_new, x_old, arr).astype(np.float32)


class AudioRouter:
    """Real-time audio stream router using separate InputStream & OutputStream (avoids PaErrorCode -9993)."""

    def __init__(self, dsp: VoiceDSP, sfx: SfxEngine):
        self.dsp = dsp
        self.sfx = sfx
        self.sample_rate = dsp.sample_rate
        self.block_size = dsp.block_size

        self.censor_mute_mic = True
        self.monitor_mic = False
        self.monitor_sfx = True
        self.monitor_volume = 0.35

        self._in_stream = None
        self._out_stream = None
        self._monitor_stream = None
        self._mic_queue: "queue.Queue[np.ndarray]" = queue.Queue(maxsize=12)
        self._monitor_queue: "queue.Queue[np.ndarray]" = queue.Queue(maxsize=12)
        self._running = False
        self._lock = threading.Lock()
        self.last_error: Optional[str] = None

    def apply_config(self, cfg: dict) -> None:
        self.censor_mute_mic = bool(cfg.get("censor_mute_mic", True))
        self.monitor_mic = bool(cfg.get("monitor_mic", False))
        self.monitor_sfx = bool(cfg.get("monitor_sfx", True))
        self.monitor_volume = float(cfg.get("monitor_volume", 0.35))

    @property
    def is_running(self) -> bool:
        return self._running

    @staticmethod
    def _clear_queue(q: "queue.Queue[np.ndarray]") -> None:
        while not q.empty():
            try:
                q.get_nowait()
            except queue.Empty:
                break

    def _open_input_stream(self, input_idx: int, callback):
        dev = sd.query_devices(input_idx)
        ch = min(2, max(1, int(dev.get("max_input_channels", 1))))
        preferred_rates = [self.sample_rate, int(dev.get("default_samplerate", 48000)), 44100, 48000]
        seen = []
        for sr in preferred_rates:
            if sr > 0 and sr not in seen:
                seen.append(sr)
        last_exc = None
        for sr in seen:
            for block in (self.block_size, 0):
                try:
                    stream = sd.InputStream(
                        device=input_idx,
                        samplerate=sr,
                        blocksize=block,
                        channels=1 if ch >= 1 else ch,
                        dtype="float32",
                        latency="low",
                        callback=callback,
                    )
                    return stream, sr
                except Exception as exc:
                    last_exc = exc
        raise last_exc or RuntimeError("Failed to open input stream")

    def _open_output_stream(self, output_idx: int, callback):
        dev = sd.query_devices(output_idx)
        max_ch = max(1, int(dev.get("max_output_channels", 2)))
        ch = 2 if max_ch >= 2 else 1
        preferred_rates = [self.sample_rate, int(dev.get("default_samplerate", 48000)), 44100, 48000]
        seen = []
        for sr in preferred_rates:
            if sr > 0 and sr not in seen:
                seen.append(sr)
        last_exc = None
        for sr in seen:
            for block in (self.block_size, 0):
                try:
                    stream = sd.OutputStream(
                        device=output_idx,
                        samplerate=sr,
                        blocksize=block,
                        channels=ch,
                        dtype="float32",
                        latency="low",
                        callback=callback,
                    )
                    return stream, sr
                except Exception as exc:
                    last_exc = exc
        raise last_exc or RuntimeError("Failed to open output stream")

    def start(self, input_idx: Optional[int], output_idx: Optional[int], monitor_idx: Optional[int] = None) -> None:
        if sd is None:
            raise RuntimeError("sounddevice がインストールされていません。")
        if input_idx is None or output_idx is None:
            raise ValueError("入力・出力デバイスを指定してください。")

        self.stop()
        self.last_error = None
        self._clear_queue(self._mic_queue)
        self._clear_queue(self._monitor_queue)

        in_rate_holder = [self.sample_rate]
        out_rate_holder = [self.sample_rate]

        def in_cb(indata, frames, time_info, status):
            mono_in = indata[:, 0] if indata.ndim > 1 else indata
            if in_rate_holder[0] != self.sample_rate:
                target_len = max(1, int(round(len(mono_in) * self.sample_rate / in_rate_holder[0])))
                mono_in = _resample_1d(mono_in, target_len)
            processed = self.dsp.process_block(mono_in)
            try:
                self._mic_queue.put_nowait(processed)
            except queue.Full:
                try:
                    self._mic_queue.get_nowait()
                    self._mic_queue.put_nowait(processed)
                except Exception:
                    pass

        def out_cb(outdata, frames, time_info, status):
            try:
                mic_block = self._mic_queue.get_nowait()
            except queue.Empty:
                mic_block = np.zeros(frames, dtype=np.float32)

            if len(mic_block) != frames:
                mic_block = _resample_1d(mic_block, frames)

            sfx_frames = frames
            if out_rate_holder[0] != self.sample_rate:
                sfx_frames = max(1, int(round(frames * self.sample_rate / out_rate_holder[0])))

            sfx_block, censor_active = self.sfx.render_block(sfx_frames)
            if len(sfx_block) != frames:
                sfx_block = _resample_1d(sfx_block, frames)

            if censor_active and self.censor_mute_mic:
                mic_for_mix = np.zeros(frames, dtype=np.float32)
            else:
                mic_for_mix = mic_block

            mixed = np.tanh(mic_for_mix + sfx_block).astype(np.float32)
            if outdata.ndim == 1:
                outdata[:] = mixed
            else:
                for ch in range(outdata.shape[1]):
                    outdata[:, ch] = mixed

            if self._monitor_stream is not None and (self.monitor_mic or self.monitor_sfx):
                mon = np.zeros(frames, dtype=np.float32)
                if self.monitor_mic:
                    mon += mic_for_mix
                if self.monitor_sfx:
                    mon += sfx_block
                mon = np.tanh(mon * self.monitor_volume).astype(np.float32)
                try:
                    self._monitor_queue.put_nowait(mon)
                except queue.Full:
                    pass

        def monitor_cb(outdata, frames, time_info, status):
            try:
                block = self._monitor_queue.get_nowait()
            except queue.Empty:
                outdata.fill(0.0)
                return
            if len(block) != frames:
                block = _resample_1d(block, frames)
            if outdata.ndim == 1:
                outdata[:] = block
            else:
                for ch in range(outdata.shape[1]):
                    outdata[:, ch] = block

        try:
            with self._lock:
                self._in_stream, in_sr = self._open_input_stream(input_idx, in_cb)
                in_rate_holder[0] = in_sr

                self._out_stream, out_sr = self._open_output_stream(output_idx, out_cb)
                out_rate_holder[0] = out_sr

                if monitor_idx is not None and monitor_idx != output_idx:
                    self._monitor_stream, _ = self._open_output_stream(monitor_idx, monitor_cb)
                    self._monitor_stream.start()

                self._in_stream.start()
                self._out_stream.start()
                self._running = True
        except Exception as exc:
            self.last_error = str(exc)
            self.stop()
            raise

    def stop(self) -> None:
        with self._lock:
            self._running = False
            for stream in (self._in_stream, self._out_stream, self._monitor_stream):
                if stream is not None:
                    try:
                        stream.stop()
                        stream.close()
                    except Exception:
                        pass
            self._in_stream = None
            self._out_stream = None
            self._monitor_stream = None
