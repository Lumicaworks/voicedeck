import threading
import numpy as np


class RingDelayLine:
    """Block-based vectorized delay line (delay_samples >= block_size for zero-loop speed)."""

    def __init__(self, delay_samples: int, max_block: int = 2048):
        self.delay = max(1, int(delay_samples))
        self.size = self.delay + max_block + 64
        self.buf = np.zeros(self.size, dtype=np.float32)
        self.write_pos = 0

    def set_delay(self, delay_samples: int) -> None:
        new_delay = max(1, int(delay_samples))
        if new_delay == self.delay:
            return
        if new_delay + 2048 + 64 > self.size:
            self.size = new_delay + 2048 + 64
            self.buf = np.zeros(self.size, dtype=np.float32)
            self.write_pos = 0
        self.delay = new_delay

    def read_block(self, n: int) -> np.ndarray:
        start = (self.write_pos - self.delay) % self.size
        if start + n <= self.size:
            return self.buf[start : start + n].copy()
        first = self.size - start
        return np.concatenate((self.buf[start:], self.buf[: n - first]))

    def write_block(self, block: np.ndarray) -> None:
        n = len(block)
        if self.write_pos + n <= self.size:
            self.buf[self.write_pos : self.write_pos + n] = block
        else:
            first = self.size - self.write_pos
            self.buf[self.write_pos :] = block[:first]
            self.buf[: n - first] = block[first:]
        self.write_pos = (self.write_pos + n) % self.size


class FirBandpass:
    """Vectorized FIR bandpass filter with overlap state."""

    def __init__(self, sample_rate: int, low_hz: float, high_hz: float, num_taps: int = 65):
        self.num_taps = num_taps | 1
        n = np.arange(self.num_taps) - (self.num_taps - 1) / 2.0
        win = np.hamming(self.num_taps)

        def sinc_lp(fc: float) -> np.ndarray:
            fn = fc / sample_rate
            h = 2.0 * fn * np.sinc(2.0 * fn * n) * win
            s = np.sum(h)
            return h / s if s != 0 else h

        lp_high = sinc_lp(high_hz)
        lp_low = sinc_lp(low_hz)
        self.kernel = (lp_high - lp_low).astype(np.float32)
        self.state = np.zeros(self.num_taps - 1, dtype=np.float32)

    def process(self, x: np.ndarray) -> np.ndarray:
        padded = np.concatenate((self.state, x))
        y = np.convolve(padded, self.kernel, mode="valid").astype(np.float32)
        self.state = padded[-(self.num_taps - 1) :].copy()
        return y


class VoiceDSP:
    """Thread-safe real-time DSP processor for Discord microphone audio."""

    def __init__(self, sample_rate: int = 48000, block_size: int = 512):
        self.sample_rate = sample_rate
        self.block_size = block_size
        self._lock = threading.Lock()

        # Gain / gate / click suppressor
        self.mic_gain = 1.0
        self.noise_gate_thresh = 10 ** (-60.0 / 20.0)
        self.click_suppress = True
        self._gate_hold_blocks = 0
        self._gate_gain = 0.0
        self._declick_kernel = np.array([0.08, 0.20, 0.44, 0.20, 0.08], dtype=np.float32)

        # Effect flags & params
        self.reverb_enabled = False
        self.reverb_mix = 0.35
        self.reverb_decay = 0.65

        self.echo_enabled = False
        self.echo_mix = 0.35
        self.echo_delay_ms = 220.0
        self.echo_feedback = 0.40

        self.radio_enabled = False
        self.radio_drive = 2.2

        self.phone_enabled = False

        self.robot_enabled = False
        self.robot_freq = 55.0
        self.robot_mix = 0.75
        self._robot_phase = 0.0

        self.low_voice_enabled = False
        self._low_delay_buf = np.zeros(4096, dtype=np.float32)
        self._low_write = 0
        self._low_phase = 0.0

        # Reverb delay lines (all >= 1024 samples so block_size<=1024 works loop-free)
        comb_ms = [29.7, 37.1, 41.1, 43.7]
        self._comb_lines = [
            RingDelayLine(max(block_size, int(sample_rate * ms / 1000.0)), max_block=2048)
            for ms in comb_ms
        ]
        self._comb_lp_state = [0.0, 0.0, 0.0, 0.0]

        # Echo delay line
        self._echo_line = RingDelayLine(
            max(block_size, int(sample_rate * self.echo_delay_ms / 1000.0)),
            max_block=2048,
        )

        # Filters
        self._radio_bp = FirBandpass(sample_rate, 350.0, 2900.0, num_taps=65)
        self._phone_bp = FirBandpass(sample_rate, 420.0, 2100.0, num_taps=65)
        self._low_lp = FirBandpass(sample_rate, 60.0, 1400.0, num_taps=65)

        # Peak meters for UI
        self.input_level = 0.0
        self.output_level = 0.0

    def apply_config(self, cfg: dict) -> None:
        with self._lock:
            self.mic_gain = float(cfg.get("mic_gain", 1.0))
            gate_db = float(cfg.get("noise_gate_db", -60.0))
            self.noise_gate_thresh = 0.0 if gate_db <= -79.0 else 10.0 ** (gate_db / 20.0)
            self.click_suppress = bool(cfg.get("click_suppress", True))

            fx = cfg.get("effects", {})
            rv = fx.get("reverb", {})
            self.reverb_enabled = bool(rv.get("enabled", False))
            self.reverb_mix = float(rv.get("mix", 0.35))
            self.reverb_decay = float(rv.get("decay", 0.65))

            ec = fx.get("echo", {})
            self.echo_enabled = bool(ec.get("enabled", False))
            self.echo_mix = float(ec.get("mix", 0.35))
            self.echo_delay_ms = float(ec.get("delay_ms", 220.0))
            self.echo_feedback = float(ec.get("feedback", 0.40))
            self._echo_line.set_delay(max(self.block_size, int(self.sample_rate * self.echo_delay_ms / 1000.0)))

            rd = fx.get("radio", {})
            self.radio_enabled = bool(rd.get("enabled", False))
            self.radio_drive = float(rd.get("drive", 2.2))

            ph = fx.get("phone", {})
            self.phone_enabled = bool(ph.get("enabled", False))

            rb = fx.get("robot", {})
            self.robot_enabled = bool(rb.get("enabled", False))
            self.robot_freq = float(rb.get("freq", 55.0))
            self.robot_mix = float(rb.get("mix", 0.75))

            lv = fx.get("low_voice", {})
            self.low_voice_enabled = bool(lv.get("enabled", False))

    def process_block(self, mono_in: np.ndarray) -> np.ndarray:
        x = mono_in.astype(np.float32, copy=True)
        n = len(x)
        if n == 0:
            return x

        with self._lock:
            # Input gain + smooth noise gate with hold (cuts mouse clicks & keyboard taps)
            x *= self.mic_gain
            rms = float(np.sqrt(np.mean(x * x) + 1e-12))
            self.input_level = min(1.0, float(np.max(np.abs(x))))
            if self.noise_gate_thresh > 0.0:
                if rms >= self.noise_gate_thresh:
                    # Open gate and hold for ~220ms (~20 blocks at 512/48kHz)
                    self._gate_hold_blocks = max(1, int(0.22 * self.sample_rate / max(1, n)))
                    self._gate_gain = min(1.0, self._gate_gain + 0.5)
                elif self._gate_hold_blocks > 0:
                    self._gate_hold_blocks -= 1
                    self._gate_gain = max(0.0, self._gate_gain)
                else:
                    self._gate_gain = max(0.0, self._gate_gain - 0.25)
                if self._gate_gain <= 0.001:
                    x.fill(0.0)
                elif self._gate_gain < 0.999:
                    x *= self._gate_gain

            # Mouse click / transient spike suppressor (active while speaking)
            if self.click_suppress and np.any(x):
                diff = np.abs(np.diff(x, prepend=x[0]))
                med_diff = float(np.median(diff)) + 1e-6
                spike_thresh = max(0.025, med_diff * 6.0)
                spike_mask = diff > spike_thresh
                if np.any(spike_mask):
                    x *= np.where(spike_mask, 0.2, 1.0).astype(np.float32)
                x = np.convolve(x, self._declick_kernel, mode="same").astype(np.float32)

            # 1. Low voice (sub-octave + warm lowpass)
            if self.low_voice_enabled:
                t = np.arange(n, dtype=np.float32)
                sub_freq = 95.0
                phases = self._low_phase + 2.0 * np.pi * sub_freq * t / self.sample_rate
                self._low_phase = float((phases[-1] + 2.0 * np.pi * sub_freq / self.sample_rate) % (2.0 * np.pi))
                # Half-wave rectifier + lowpass + subtle ring mod gives thick deep voice texture
                warm = self._low_lp.process(x)
                sub = warm * (0.55 + 0.45 * np.cos(phases))
                x = 0.35 * warm + 0.75 * sub

            # 2. Robot (ring modulation)
            if self.robot_enabled:
                t = np.arange(n, dtype=np.float32)
                phases = self._robot_phase + 2.0 * np.pi * self.robot_freq * t / self.sample_rate
                self._robot_phase = float((phases[-1] + 2.0 * np.pi * self.robot_freq / self.sample_rate) % (2.0 * np.pi))
                carrier = np.sin(phases)
                mod = x * carrier * 1.45
                x = (1.0 - self.robot_mix) * x + self.robot_mix * mod

            # 3. Radio / Phone
            if self.radio_enabled:
                bp = self._radio_bp.process(x)
                x = np.tanh(bp * self.radio_drive) * 0.85
            elif self.phone_enabled:
                bp = self._phone_bp.process(x)
                x = np.tanh(bp * 1.4) * 0.9

            # 4. Echo
            if self.echo_enabled:
                delayed = self._echo_line.read_block(n)
                fb = min(0.85, max(0.0, self.echo_feedback))
                self._echo_line.write_block(np.clip(x + delayed * fb, -1.5, 1.5))
                x = x + delayed * self.echo_mix

            # 5. Reverb (4 parallel feedback combs)
            if self.reverb_enabled:
                wet = np.zeros(n, dtype=np.float32)
                decay = min(0.88, max(0.1, self.reverb_decay))
                for idx, line in enumerate(self._comb_lines):
                    d = line.read_block(n)
                    # Simple 1-pole damping approximation via block tail
                    d_damped = d * 0.88 + self._comb_lp_state[idx] * 0.12
                    self._comb_lp_state[idx] = float(d_damped[-1])
                    line.write_block(np.clip(x + d_damped * decay, -1.5, 1.5))
                    wet += d_damped
                wet *= 0.25
                mix = min(1.0, max(0.0, self.reverb_mix))
                x = (1.0 - mix * 0.5) * x + mix * wet

            # Soft limiter
            x = np.tanh(x).astype(np.float32)
            self.output_level = min(1.0, float(np.max(np.abs(x))))
            return x
