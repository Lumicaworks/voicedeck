import threading
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import numpy as np


def _linear_resample(samples: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    if src_rate == dst_rate or len(samples) == 0:
        return samples.astype(np.float32)
    duration = len(samples) / float(src_rate)
    new_len = max(1, int(round(duration * dst_rate)))
    x_old = np.linspace(0.0, 1.0, len(samples), endpoint=False)
    x_new = np.linspace(0.0, 1.0, new_len, endpoint=False)
    return np.interp(x_new, x_old, samples).astype(np.float32)


def load_audio_file_mono(path: str, target_rate: int = 48000) -> np.ndarray:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Audio file not found: {path}")

    ext = p.suffix.lower()
    if ext == ".wav":
        with wave.open(str(p), "rb") as wf:
            ch = wf.getnchannels()
            sw = wf.getsampwidth()
            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
        if sw == 1:
            arr = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
        elif sw == 2:
            arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        elif sw == 4:
            arr = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
        else:
            raise ValueError(f"Unsupported WAV sample width: {sw}")
        if ch > 1:
            arr = arr.reshape(-1, ch).mean(axis=1)
        return _linear_resample(arr, sr, target_rate)

    try:
        import miniaudio  # type: ignore

        decoded = miniaudio.decode_file(str(p), output_format=miniaudio.SampleFormat.FLOAT32, nchannels=1, sample_rate=target_rate)
        return np.array(decoded.samples, dtype=np.float32)
    except ImportError as exc:
        raise RuntimeError("MP3/M4A等の読み込みには miniaudio が必要です (WAVはそのまま読めます)") from exc


def generate_beep(sample_rate: int = 48000, duration: float = 0.7, freq: float = 1000.0) -> np.ndarray:
    n = max(1, int(sample_rate * duration))
    t = np.arange(n, dtype=np.float32) / sample_rate
    wave_data = np.sin(2.0 * np.pi * freq * t)
    fade = min(int(sample_rate * 0.008), n // 4)
    if fade > 0:
        env = np.ones(n, dtype=np.float32)
        env[:fade] = np.linspace(0.0, 1.0, fade)
        env[-fade:] = np.linspace(1.0, 0.0, fade)
        wave_data *= env
    return (wave_data * 0.75).astype(np.float32)


def generate_pinpon(sample_rate: int = 48000) -> np.ndarray:
    def tone(freq: float, dur: float) -> np.ndarray:
        n = int(sample_rate * dur)
        t = np.arange(n, dtype=np.float32) / sample_rate
        env = np.exp(-t * 5.0)
        fade = min(int(sample_rate * 0.005), n // 4)
        if fade > 0:
            env[:fade] *= np.linspace(0.0, 1.0, fade)
        sig = np.sin(2.0 * np.pi * freq * t) + 0.25 * np.sin(4.0 * np.pi * freq * t)
        return (sig * env * 0.55).astype(np.float32)

    p1 = tone(784.0, 0.26)
    p2 = tone(659.25, 0.55)
    return np.concatenate((p1, p2))


def generate_bubu(sample_rate: int = 48000) -> np.ndarray:
    def buzz(dur: float) -> np.ndarray:
        n = int(sample_rate * dur)
        t = np.arange(n, dtype=np.float32) / sample_rate
        saw = 2.0 * ((t * 145.0) % 1.0) - 1.0
        env = np.ones(n, dtype=np.float32)
        fade = min(int(sample_rate * 0.01), n // 4)
        if fade > 0:
            env[:fade] = np.linspace(0.0, 1.0, fade)
            env[-fade:] = np.linspace(1.0, 0.0, fade)
        return (np.tanh(saw * 1.4) * env * 0.45).astype(np.float32)

    gap = np.zeros(int(sample_rate * 0.06), dtype=np.float32)
    b = buzz(0.18)
    return np.concatenate((b, gap, buzz(0.30)))


def generate_chime(sample_rate: int = 48000) -> np.ndarray:
    n = int(sample_rate * 1.3)
    t = np.arange(n, dtype=np.float32) / sample_rate
    env = np.exp(-t * 3.5)
    fade = min(int(sample_rate * 0.004), n // 4)
    if fade > 0:
        env[:fade] *= np.linspace(0.0, 1.0, fade)
    sig = (
        np.sin(2.0 * np.pi * 1567.98 * t) * 0.65
        + np.sin(2.0 * np.pi * 3135.96 * t) * 0.25
        + np.sin(2.0 * np.pi * 4703.94 * t) * 0.10
    )
    return (sig * env * 0.6).astype(np.float32)


@dataclass
class SfxItem:
    sfx_id: str
    name: str
    samples: np.ndarray
    volume: float = 1.0
    is_censor: bool = False
    file_path: Optional[str] = None


class _ActiveClip:
    def __init__(self, samples: np.ndarray, volume: float, is_censor: bool):
        self.samples = samples
        self.volume = volume
        self.is_censor = is_censor
        self.pos = 0


class SfxEngine:
    """Thread-safe sample player + continuous hold-beep generator."""

    def __init__(self, sample_rate: int = 48000):
        self.sample_rate = sample_rate
        self._lock = threading.Lock()
        self.items: Dict[str, SfxItem] = {}
        self.active_clips: List[_ActiveClip] = []

        # Hold beep state
        self.hold_beep_active = False
        self.beep_freq = 1000.0
        self.beep_volume = 0.65
        self.sfx_master_volume = 1.0
        self.beep_default_duration = 0.7
        self._beep_phase = 0.0

        self._init_builtins()

    def _init_builtins(self) -> None:
        self.items["beep"] = SfxItem(
            sfx_id="beep",
            name="放送禁止 ピー音",
            samples=generate_beep(self.sample_rate, self.beep_default_duration, self.beep_freq),
            volume=self.beep_volume,
            is_censor=True,
        )
        self.items["pinpon"] = SfxItem(
            sfx_id="pinpon",
            name="ピンポーン",
            samples=generate_pinpon(self.sample_rate),
            volume=0.85,
        )
        self.items["bubu"] = SfxItem(
            sfx_id="bubu",
            name="ブブー",
            samples=generate_bubu(self.sample_rate),
            volume=0.80,
        )
        self.items["chime"] = SfxItem(
            sfx_id="chime",
            name="チーン",
            samples=generate_chime(self.sample_rate),
            volume=0.85,
        )

    def apply_config(self, cfg: dict) -> None:
        with self._lock:
            self.beep_freq = float(cfg.get("beep_freq", 1000.0))
            self.beep_volume = float(cfg.get("beep_volume", 0.65))
            self.sfx_master_volume = float(cfg.get("sfx_master_volume", 1.0))
            self.beep_default_duration = float(cfg.get("beep_default_duration", 0.7))
            self.items["beep"].samples = generate_beep(
                self.sample_rate, self.beep_default_duration, self.beep_freq
            )
            self.items["beep"].volume = self.beep_volume

            # Reload custom SFX entries
            for k in list(self.items.keys()):
                if k.startswith("custom_"):
                    del self.items[k]
            for entry in cfg.get("custom_sfx", []):
                cid = entry.get("id")
                path = entry.get("path")
                if not cid or not path:
                    continue
                try:
                    samples = load_audio_file_mono(path, self.sample_rate)
                    self.items[cid] = SfxItem(
                        sfx_id=cid,
                        name=entry.get("name", Path(path).stem),
                        samples=samples,
                        volume=float(entry.get("volume", 1.0)),
                        is_censor=bool(entry.get("is_censor", False)),
                        file_path=path,
                    )
                except Exception:
                    pass

    def play(self, sfx_id: str, duration: Optional[float] = None) -> bool:
        with self._lock:
            if sfx_id == "beep" and duration is not None:
                samples = generate_beep(self.sample_rate, max(0.1, float(duration)), self.beep_freq)
                self.active_clips.append(_ActiveClip(samples, self.beep_volume, True))
                return True
            item = self.items.get(sfx_id)
            if not item:
                return False
            self.active_clips.append(_ActiveClip(item.samples, item.volume, item.is_censor))
            return True

    def set_hold_beep(self, active: bool) -> None:
        with self._lock:
            self.hold_beep_active = bool(active)

    def stop_all(self) -> None:
        with self._lock:
            self.active_clips.clear()
            self.hold_beep_active = False

    def render_block(self, n: int) -> Tuple[np.ndarray, bool]:
        """Returns (sfx_mono_block, is_censor_active)."""
        out = np.zeros(n, dtype=np.float32)
        censor_active = False

        with self._lock:
            if self.hold_beep_active:
                censor_active = True
                t = np.arange(n, dtype=np.float32)
                phases = self._beep_phase + 2.0 * np.pi * self.beep_freq * t / self.sample_rate
                self._beep_phase = float((phases[-1] + 2.0 * np.pi * self.beep_freq / self.sample_rate) % (2.0 * np.pi))
                out += np.sin(phases) * self.beep_volume

            remaining: List[_ActiveClip] = []
            for clip in self.active_clips:
                avail = len(clip.samples) - clip.pos
                if avail <= 0:
                    continue
                take = min(n, avail)
                gain = clip.volume if clip.is_censor else (clip.volume * self.sfx_master_volume)
                out[:take] += clip.samples[clip.pos : clip.pos + take] * gain
                clip.pos += take
                if clip.is_censor:
                    censor_active = True
                if clip.pos < len(clip.samples):
                    remaining.append(clip)
            self.active_clips = remaining

        return np.clip(out, -1.0, 1.0), censor_active
