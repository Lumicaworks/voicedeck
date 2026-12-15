import sys
import unittest
import urllib.request
import json
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dsp import VoiceDSP
from sfx import SfxEngine
from api_server import StreamDeckApiServer
from hotkeys import parse_hotkey


class TestVoiceDeckCore(unittest.TestCase):
    def test_dsp_effects_and_passthrough(self):
        dsp = VoiceDSP(sample_rate=48000, block_size=512)
        t = np.arange(512, dtype=np.float32) / 48000.0
        tone = (np.sin(2.0 * np.pi * 440.0 * t) * 0.3).astype(np.float32)

        # Clean passthrough
        out_clean = dsp.process_block(tone)
        self.assertEqual(len(out_clean), 512)
        self.assertGreater(np.max(np.abs(out_clean)), 0.1)

        # Reverb + Echo + Radio + Robot + Low voice
        for attr in ("reverb_enabled", "echo_enabled", "radio_enabled", "robot_enabled", "low_voice_enabled"):
            setattr(dsp, attr, True)
            out = dsp.process_block(tone)
            self.assertEqual(len(out), 512)
            self.assertFalse(np.isnan(out).any())
            setattr(dsp, attr, False)

    def test_sfx_beep_and_censor_flag(self):
        sfx = SfxEngine(sample_rate=48000)
        self.assertTrue(sfx.play("beep", duration=0.2))
        block, censor = sfx.render_block(512)
        self.assertTrue(censor)
        self.assertGreater(np.max(np.abs(block)), 0.1)

        sfx.stop_all()
        block2, censor2 = sfx.render_block(512)
        self.assertFalse(censor2)
        self.assertAlmostEqual(float(np.max(np.abs(block2))), 0.0, places=5)

        sfx.set_hold_beep(True)
        block3, censor3 = sfx.render_block(512)
        self.assertTrue(censor3)
        self.assertGreater(np.max(np.abs(block3)), 0.1)

    def test_hotkey_parser(self):
        self.assertIsNotNone(parse_hotkey("Ctrl+Alt+F1"))
        self.assertIsNotNone(parse_hotkey("F13"))
        self.assertIsNotNone(parse_hotkey("Ctrl+Shift+B"))
        self.assertIsNone(parse_hotkey(""))

    def test_api_server(self):
        state = {"reverb": False, "played": []}

        def on_fx(name, action):
            if name == "clear":
                state["reverb"] = False
                return {"ok": True}
            state[name] = not state.get(name, False) if action == "toggle" else (action == "on")
            return {"ok": True, "effect": name, "enabled": state[name]}

        def on_sfx(sid, action, dur):
            state["played"].append((sid, action, dur))
            return {"ok": True}

        def on_status():
            return {"ok": True, "effects": state}

        srv = StreamDeckApiServer(48999, on_fx, on_sfx, on_status)
        srv.start()
        try:
            with urllib.request.urlopen("http://127.0.0.1:48999/api/effect/reverb/toggle") as resp:
                data = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(data["ok"])
                self.assertTrue(data["enabled"])

            with urllib.request.urlopen("http://127.0.0.1:48999/api/sfx/beep/play?duration=0.5") as resp:
                data = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(data["ok"])
            self.assertEqual(state["played"][-1], ("beep", "play", 0.5))
        finally:
            srv.stop()


if __name__ == "__main__":
    unittest.main()
