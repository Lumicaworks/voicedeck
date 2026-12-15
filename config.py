import json
import os
from pathlib import Path
from typing import Any, Dict

APP_NAME = "VoiceDeck"
DEFAULT_API_PORT = 48920

def get_config_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home()))
    else:
        base = Path.home() / ".config"
    d = base / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_config_path() -> Path:
    return get_config_dir() / "config.json"


DEFAULT_CONFIG: Dict[str, Any] = {
    "input_device": None,
    "output_device": None,
    "monitor_device": None,
    "monitor_mic": False,
    "monitor_sfx": True,
    "sample_rate": 48000,
    "block_size": 512,
    "mic_gain": 1.0,
    "noise_gate_db": -60.0,
    "click_suppress": True,
    "censor_mute_mic": True,
    "beep_default_duration": 0.7,
    "beep_freq": 1000.0,
    "beep_volume": 0.25,
    "sfx_master_volume": 0.5,
    "monitor_volume": 0.35,
    "hold_beep_hotkey": "F13",
    "engine_hotkey": "F14",
    "clear_fx_hotkey": "F15",
    "stop_sfx_hotkey": "F16",
    "api_port": DEFAULT_API_PORT,
    "effects": {
        "reverb": {"enabled": False, "mix": 0.35, "decay": 0.65, "hotkey": "Ctrl+Alt+F1"},
        "echo": {"enabled": False, "mix": 0.35, "delay_ms": 220.0, "feedback": 0.4, "hotkey": "Ctrl+Alt+F2"},
        "radio": {"enabled": False, "drive": 2.2, "hotkey": "Ctrl+Alt+F3"},
        "phone": {"enabled": False, "hotkey": "Ctrl+Alt+F4"},
        "robot": {"enabled": False, "freq": 55.0, "mix": 0.75, "hotkey": "Ctrl+Alt+F5"},
        "low_voice": {"enabled": False, "hotkey": "Ctrl+Alt+F6"},
    },
    "sfx_hotkeys": {
        "beep": "Ctrl+Alt+F7",
        "pinpon": "Ctrl+Alt+F8",
        "bubu": "Ctrl+Alt+F9",
        "chime": "Ctrl+Alt+F10",
    },
    "custom_sfx": [],
}


def deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    result = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(result.get(k), dict):
            result[k] = deep_merge(result[k], v)
        else:
            result[k] = v
    return result


def load_config(path: Path | None = None) -> Dict[str, Any]:
    p = path or get_config_path()
    if not p.exists():
        return deep_merge(DEFAULT_CONFIG, {})
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        return deep_merge(DEFAULT_CONFIG, data)
    except Exception:
        return deep_merge(DEFAULT_CONFIG, {})


def save_config(cfg: Dict[str, Any], path: Path | None = None) -> None:
    p = path or get_config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
