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


class AudioRouter:
    """Real-time audio stream router: Mic -> DSP -> (+SFX) -> Virtual Mic & optional Monitor."""

    def __init__(self, dsp: VoiceDSP, sfx: SfxEngine):
        self.dsp = dsp
        self.sfx = sfx
        self.sample_rate = dsp.sample_rate
        self.block_size = dsp.block_size

        self.censor_mute_mic = True
        self.monitor_mic = False
        self.monitor_sfx = True

        self._duplex_stream = None
        self._monitor_stream = None
        self._monitor_queue: "queue.Queue[np.ndarray]" = queue.Queue(maxsize=16)
        self._running = False
        self._lock = threading.Lock()
        self.last_error: Optional[str] = None

    def apply_config(self, cfg: dict) -> None:
        self.censor_mute_mic = bool(cfg.get("censor_mute_mic", True))
        self.monitor_mic = bool(cfg.get("monitor_mic", False))
        self.monitor_sfx = bool(cfg.get("monitor_sfx", True))

    @property
    def is_running(self) -> bool:
        return self._running

    def start(self, input_idx: Optional[int], output_idx: Optional[int], monitor_idx: Optional[int] = None) -> None:
        if sd is None:
            raise RuntimeError("sounddevice がインストールされていません。")

        self.stop()
        self.last_error = None

        while not self._monitor_queue.empty():
            try:
                self._monitor_queue.get_nowait()
            except queue.Empty:
                break

        def duplex_cb(indata, outdata, frames, time_info, status):
            mono_in = indata[:, 0] if indata.ndim > 1 else indata
            processed_mic = self.dsp.process_block(mono_in)
            sfx_block, censor_active = self.sfx.render_block(frames)

            if censor_active and self.censor_mute_mic:
                mic_for_mix = np.zeros(frames, dtype=np.float32)
            else:
                mic_for_mix = processed_mic

            mixed = np.tanh(mic_for_mix + sfx_block).astype(np.float32)

            if outdata.ndim == 1:
                outdata[:] = mixed
            else:
                for ch in range(outdata.shape[1]):
                    outdata[:, ch] = mixed

            # Optional local monitor output
            if self._monitor_stream is not None and (self.monitor_mic or self.monitor_sfx):
                mon = np.zeros(frames, dtype=np.float32)
                if self.monitor_mic:
                    mon += mic_for_mix
                if self.monitor_sfx:
                    mon += sfx_block
                mon = np.tanh(mon).astype(np.float32)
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
            if len(block) < frames:
                padded = np.zeros(frames, dtype=np.float32)
                padded[: len(block)] = block
                block = padded
            elif len(block) > frames:
                block = block[:frames]
            if outdata.ndim == 1:
                outdata[:] = block
            else:
                for ch in range(outdata.shape[1]):
                    outdata[:, ch] = block

        try:
            with self._lock:
                self._duplex_stream = sd.Stream(
                    device=(input_idx, output_idx),
                    samplerate=self.sample_rate,
                    blocksize=self.block_size,
                    channels=(1, 2),
                    dtype="float32",
                    latency="low",
                    callback=duplex_cb,
                )
                if monitor_idx is not None and monitor_idx != output_idx:
                    self._monitor_stream = sd.OutputStream(
                        device=monitor_idx,
                        samplerate=self.sample_rate,
                        blocksize=self.block_size,
                        channels=2,
                        dtype="float32",
                        latency="low",
                        callback=monitor_cb,
                    )
                    self._monitor_stream.start()
                self._duplex_stream.start()
                self._running = True
        except Exception as exc:
            self.last_error = str(exc)
            self.stop()
            raise

    def stop(self) -> None:
        with self._lock:
            self._running = False
            for stream in (self._duplex_stream, self._monitor_stream):
                if stream is not None:
                    try:
                        stream.stop()
                        stream.close()
                    except Exception:
                        pass
            self._duplex_stream = None
            self._monitor_stream = None
