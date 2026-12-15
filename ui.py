import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
import uuid
import webbrowser
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from api_server import StreamDeckApiServer
from audio_io import AudioRouter, find_vb_cable_output, list_audio_devices
from config import load_config, save_config
from dsp import VoiceDSP
from hotkeys import HoldKeyWatcher, WindowsHotkeyManager
from sfx import SfxEngine, load_audio_file_mono


BG_DARK = "#1e1f22"
BG_PANEL = "#2b2d31"
BG_CARD = "#313338"
BG_INPUT = "#1a1b1e"
FG_TEXT = "#f2f3f5"
FG_MUTED = "#b5bac1"
ACCENT = "#5865f2"
ACCENT_HOVER = "#4752c4"
GREEN = "#23a55a"
RED = "#da373c"
ORANGE = "#f0b232"

EFFECT_META = [
    ("reverb", "リバーブ（空間・お風呂）"),
    ("echo", "エコー（やまびこ）"),
    ("radio", "ラジオ・トランシーバー"),
    ("phone", "電話ボイス"),
    ("robot", "ロボット声"),
    ("low_voice", "低音ボイス"),
]


class VoiceDeckApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("VoiceDeck - Discord 音声エフェクト & サンプラー")
        self.root.geometry("1040x740")
        self.root.minsize(920, 640)
        self.root.configure(bg=BG_DARK)

        self.cfg = load_config()
        self.dsp = VoiceDSP(
            sample_rate=int(self.cfg.get("sample_rate", 48000)),
            block_size=int(self.cfg.get("block_size", 512)),
        )
        self.sfx = SfxEngine(sample_rate=int(self.cfg.get("sample_rate", 48000)))
        self.router = AudioRouter(self.dsp, self.sfx)
        self.hotkeys = WindowsHotkeyManager()
        self.hold_watcher = HoldKeyWatcher(self._on_hold_hotkey_change)

        self.dsp.apply_config(self.cfg)
        self.sfx.apply_config(self.cfg)
        self.router.apply_config(self.cfg)

        self.devices: Dict[str, List[Dict[str, Any]]] = {"inputs": [], "outputs": []}
        self.effect_buttons: Dict[str, tk.Button] = {}
        self.effect_hotkey_labels: Dict[str, tk.Label] = {}
        self.sfx_frame_container: Optional[tk.Frame] = None
        self.status_var = tk.StringVar(value="停止中 — デバイスを選んで「音声エンジン開始」を押してください")

        self._build_styles()
        self._build_ui()
        self._refresh_devices()
        self._rebuild_sfx_list()
        self._register_hotkeys()
        self._start_api_server()
        self._poll_meters()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_styles(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TCombobox", fieldbackground=BG_INPUT, background=BG_CARD, foreground=FG_TEXT)

    def _build_ui(self) -> None:
        # Top header & Audio routing
        top = tk.Frame(self.root, bg=BG_PANEL, padx=14, pady=12)
        top.pack(fill="x", padx=10, pady=(10, 6))

        title_row = tk.Frame(top, bg=BG_PANEL)
        title_row.pack(fill="x", pady=(0, 8))
        tk.Label(
            title_row,
            text="🎙️ VoiceDeck",
            font=("Yu Gothic UI", 15, "bold"),
            bg=BG_PANEL,
            fg=FG_TEXT,
        ).pack(side="left")

        tk.Button(
            title_row,
            text="URL",
            font=("Yu Gothic UI", 8, "bold"),
            bg="#3b3d44",
            fg="#93c5fd",
            relief="flat",
            padx=8,
            pady=6,
            cursor="hand2",
            command=lambda: self._copy_api_url("/api/engine/toggle"),
        ).pack(side="right", padx=(6, 0))

        eng_hk = self.cfg.get("engine_hotkey", "F14")
        self.engine_hk_btn = tk.Button(
            title_row,
            text=eng_hk or "キー未設定",
            font=("Consolas", 8),
            bg=BG_INPUT,
            fg=FG_MUTED,
            relief="flat",
            padx=8,
            pady=6,
            cursor="hand2",
            command=lambda: self._edit_global_hotkey("engine_hotkey", "音声エンジン開始/停止", self.engine_hk_btn),
        )
        self.engine_hk_btn.pack(side="right", padx=(6, 0))

        self.engine_btn = tk.Button(
            title_row,
            text="▶ 音声エンジン開始",
            font=("Yu Gothic UI", 10, "bold"),
            bg=GREEN,
            fg="white",
            activebackground="#1d8a4b",
            relief="flat",
            padx=16,
            pady=6,
            cursor="hand2",
            command=self._toggle_engine,
        )
        self.engine_btn.pack(side="right")

        tk.Button(
            title_row,
            text="🔄 デバイス再読込",
            font=("Yu Gothic UI", 9),
            bg=BG_CARD,
            fg=FG_TEXT,
            relief="flat",
            padx=10,
            pady=6,
            cursor="hand2",
            command=self._refresh_devices,
        ).pack(side="right", padx=(0, 8))

        # Device selectors
        dev_grid = tk.Frame(top, bg=BG_PANEL)
        dev_grid.pack(fill="x")
        dev_grid.columnconfigure(1, weight=1)
        dev_grid.columnconfigure(3, weight=1)
        dev_grid.columnconfigure(5, weight=1)

        tk.Label(dev_grid, text="マイク入力:", bg=BG_PANEL, fg=FG_MUTED, font=("Yu Gothic UI", 9)).grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.in_var = tk.StringVar()
        self.in_combo = ttk.Combobox(dev_grid, textvariable=self.in_var, state="readonly")
        self.in_combo.grid(row=0, column=1, sticky="ew", padx=(0, 12))

        tk.Label(dev_grid, text="Discordへ送る出力(仮想マイク):", bg=BG_PANEL, fg=FG_MUTED, font=("Yu Gothic UI", 9)).grid(row=0, column=2, sticky="w", padx=(0, 6))
        self.out_var = tk.StringVar()
        self.out_combo = ttk.Combobox(dev_grid, textvariable=self.out_var, state="readonly")
        self.out_combo.grid(row=0, column=3, sticky="ew", padx=(0, 12))

        tk.Label(dev_grid, text="自分用モニター(任意):", bg=BG_PANEL, fg=FG_MUTED, font=("Yu Gothic UI", 9)).grid(row=0, column=4, sticky="w", padx=(0, 6))
        self.mon_var = tk.StringVar()
        self.mon_combo = ttk.Combobox(dev_grid, textvariable=self.mon_var, state="readonly")
        self.mon_combo.grid(row=0, column=5, sticky="ew")

        # Options + Meters
        opt_row = tk.Frame(top, bg=BG_PANEL)
        opt_row.pack(fill="x", pady=(10, 0))

        self.censor_mute_var = tk.BooleanVar(value=bool(self.cfg.get("censor_mute_mic", True)))
        self.click_suppress_var = tk.BooleanVar(value=bool(self.cfg.get("click_suppress", True)))
        self.mon_sfx_var = tk.BooleanVar(value=bool(self.cfg.get("monitor_sfx", True)))
        self.mon_mic_var = tk.BooleanVar(value=bool(self.cfg.get("monitor_mic", False)))

        for var, label in [
            (self.censor_mute_var, "ピー音中は自分の声をミュート"),
            (self.click_suppress_var, "クリック音抑制"),
            (self.mon_sfx_var, "効果音を自分にも返す"),
            (self.mon_mic_var, "加工した自分の声も返す"),
        ]:
            tk.Checkbutton(
                opt_row,
                text=label,
                variable=var,
                bg=BG_PANEL,
                fg=FG_TEXT,
                selectcolor=BG_INPUT,
                activebackground=BG_PANEL,
                activeforeground=FG_TEXT,
                font=("Yu Gothic UI", 9),
                command=self._save_routing_options,
            ).pack(side="left", padx=(0, 14))

        self.vb_hint_btn = tk.Button(
            opt_row,
            text="💡 VB-Cable (仮想マイク) を入手",
            font=("Yu Gothic UI", 9),
            bg="#3b3d44",
            fg="#93c5fd",
            relief="flat",
            padx=8,
            pady=3,
            cursor="hand2",
            command=lambda: webbrowser.open("https://vb-audio.com/Cable/"),
        )
        self.vb_hint_btn.pack(side="right")

        meter_row = tk.Frame(top, bg=BG_PANEL)
        meter_row.pack(fill="x", pady=(8, 0))
        tk.Label(meter_row, text="入力:", bg=BG_PANEL, fg=FG_MUTED, font=("Yu Gothic UI", 8)).pack(side="left")
        self.in_meter = tk.Canvas(meter_row, width=160, height=10, bg=BG_INPUT, highlightthickness=0)
        self.in_meter.pack(side="left", padx=(4, 14))
        tk.Label(meter_row, text="出力:", bg=BG_PANEL, fg=FG_MUTED, font=("Yu Gothic UI", 8)).pack(side="left")
        self.out_meter = tk.Canvas(meter_row, width=160, height=10, bg=BG_INPUT, highlightthickness=0)
        self.out_meter.pack(side="left", padx=(4, 14))
        tk.Label(meter_row, textvariable=self.status_var, bg=BG_PANEL, fg=FG_MUTED, font=("Yu Gothic UI", 9)).pack(side="left")

        # Main 2-column area
        body = tk.Frame(self.root, bg=BG_DARK)
        body.pack(fill="both", expand=True, padx=10, pady=4)
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        # Left: Voice Effects
        fx_panel = tk.Frame(body, bg=BG_PANEL, padx=12, pady=12)
        fx_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 5))

        fx_head = tk.Frame(fx_panel, bg=BG_PANEL)
        fx_head.pack(fill="x", pady=(0, 8))
        tk.Label(fx_head, text="🎛️ 音声エフェクト（通話の声に適用）", font=("Yu Gothic UI", 11, "bold"), bg=BG_PANEL, fg=FG_TEXT).pack(side="left")
        clear_hk = self.cfg.get("clear_fx_hotkey", "F15")
        self.clear_fx_hk_btn = tk.Button(
            fx_head,
            text=clear_hk or "キー未設定",
            font=("Consolas", 8),
            bg=BG_INPUT,
            fg=FG_MUTED,
            relief="flat",
            padx=8,
            pady=4,
            cursor="hand2",
            command=lambda: self._edit_global_hotkey("clear_fx_hotkey", "全エフェクトOFF", self.clear_fx_hk_btn),
        )
        self.clear_fx_hk_btn.pack(side="right", padx=(4, 0))

        tk.Button(
            fx_head,
            text="全部OFF",
            font=("Yu Gothic UI", 9),
            bg=BG_CARD,
            fg=FG_TEXT,
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
            command=self._clear_all_effects,
        ).pack(side="right")

        # Mic Gain & Noise Gate sliders
        gain_row = tk.Frame(fx_panel, bg=BG_CARD, padx=10, pady=8)
        gain_row.pack(fill="x", pady=(0, 8))
        tk.Label(gain_row, text="マイク音量", bg=BG_CARD, fg=FG_TEXT, font=("Yu Gothic UI", 9)).grid(row=0, column=0, sticky="w")
        self.gain_var = tk.DoubleVar(value=float(self.cfg.get("mic_gain", 1.0)))
        tk.Scale(
            gain_row,
            from_=0.2,
            to=2.5,
            resolution=0.05,
            orient="horizontal",
            variable=self.gain_var,
            bg=BG_CARD,
            fg=FG_TEXT,
            highlightthickness=0,
            troughcolor=BG_INPUT,
            length=135,
            command=lambda _v: self._on_gain_change(),
        ).grid(row=0, column=1, padx=(6, 12))

        tk.Label(gain_row, text="ノイズゲート(dB)", bg=BG_CARD, fg=FG_TEXT, font=("Yu Gothic UI", 9)).grid(row=0, column=2, sticky="w")
        self.gate_var = tk.DoubleVar(value=float(self.cfg.get("noise_gate_db", -60.0)))
        tk.Scale(
            gain_row,
            from_=-70.0,
            to=-15.0,
            resolution=1.0,
            orient="horizontal",
            variable=self.gate_var,
            bg=BG_CARD,
            fg=FG_TEXT,
            highlightthickness=0,
            troughcolor=BG_INPUT,
            length=135,
            command=lambda _v: self._on_gain_change(),
        ).grid(row=0, column=3, padx=(6, 0))

        for eff_key, eff_label in EFFECT_META:
            row = tk.Frame(fx_panel, bg=BG_CARD, padx=10, pady=8)
            row.pack(fill="x", pady=4)

            enabled = bool(self.cfg["effects"][eff_key].get("enabled", False))
            btn = tk.Button(
                row,
                text=f"{eff_label}  [{'ON' if enabled else 'OFF'}]",
                font=("Yu Gothic UI", 10, "bold"),
                bg=ACCENT if enabled else "#3f4147",
                fg="white",
                relief="flat",
                anchor="w",
                padx=12,
                pady=6,
                cursor="hand2",
                command=lambda k=eff_key: self._toggle_effect(k),
            )
            btn.pack(side="left", fill="x", expand=True)
            self.effect_buttons[eff_key] = btn

            hk = self.cfg["effects"][eff_key].get("hotkey", "")
            hk_btn = tk.Button(
                row,
                text=hk or "キー未設定",
                font=("Consolas", 8),
                bg=BG_INPUT,
                fg=FG_MUTED,
                relief="flat",
                padx=8,
                pady=5,
                cursor="hand2",
                command=lambda k=eff_key: self._edit_effect_hotkey(k),
            )
            hk_btn.pack(side="left", padx=(6, 4))
            self.effect_hotkey_labels[eff_key] = hk_btn

            tk.Button(
                row,
                text="URL",
                font=("Yu Gothic UI", 8, "bold"),
                bg="#3b3d44",
                fg="#93c5fd",
                relief="flat",
                padx=8,
                pady=5,
                cursor="hand2",
                command=lambda k=eff_key: self._copy_api_url(f"/api/effect/{k}/toggle"),
            ).pack(side="left")

        # Reverb & Echo fine tuning
        tune_frame = tk.Frame(fx_panel, bg=BG_CARD, padx=10, pady=8)
        tune_frame.pack(fill="x", pady=(8, 0))
        tk.Label(tune_frame, text="リバーブ深さ", bg=BG_CARD, fg=FG_MUTED, font=("Yu Gothic UI", 9)).grid(row=0, column=0, sticky="w")
        self.reverb_mix_var = tk.DoubleVar(value=float(self.cfg["effects"]["reverb"].get("mix", 0.35)))
        tk.Scale(
            tune_frame,
            from_=0.05,
            to=0.95,
            resolution=0.05,
            orient="horizontal",
            variable=self.reverb_mix_var,
            bg=BG_CARD,
            fg=FG_TEXT,
            highlightthickness=0,
            troughcolor=BG_INPUT,
            length=150,
            command=lambda _v: self._on_fx_param_change(),
        ).grid(row=0, column=1, padx=(8, 16))

        tk.Label(tune_frame, text="エコー量", bg=BG_CARD, fg=FG_MUTED, font=("Yu Gothic UI", 9)).grid(row=0, column=2, sticky="w")
        self.echo_mix_var = tk.DoubleVar(value=float(self.cfg["effects"]["echo"].get("mix", 0.35)))
        tk.Scale(
            tune_frame,
            from_=0.05,
            to=0.90,
            resolution=0.05,
            orient="horizontal",
            variable=self.echo_mix_var,
            bg=BG_CARD,
            fg=FG_TEXT,
            highlightthickness=0,
            troughcolor=BG_INPUT,
            length=150,
            command=lambda _v: self._on_fx_param_change(),
        ).grid(row=0, column=3, padx=(8, 0))

        # Right: SFX Soundboard
        sfx_panel = tk.Frame(body, bg=BG_PANEL, padx=12, pady=12)
        sfx_panel.grid(row=0, column=1, sticky="nsew", padx=(5, 0))

        sfx_head = tk.Frame(sfx_panel, bg=BG_PANEL)
        sfx_head.pack(fill="x", pady=(0, 8))
        tk.Label(sfx_head, text="🔊 効果音サンプラー（通話にポン出し）", font=("Yu Gothic UI", 11, "bold"), bg=BG_PANEL, fg=FG_TEXT).pack(side="left")
        tk.Button(
            sfx_head,
            text="＋ 音声追加",
            font=("Yu Gothic UI", 9, "bold"),
            bg=ACCENT,
            fg="white",
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
            command=self._add_custom_sfx,
        ).pack(side="right")
        stop_hk = self.cfg.get("stop_sfx_hotkey", "F16")
        self.stop_sfx_hk_btn = tk.Button(
            sfx_head,
            text=stop_hk or "キー未設定",
            font=("Consolas", 8),
            bg=BG_INPUT,
            fg=FG_MUTED,
            relief="flat",
            padx=8,
            pady=4,
            cursor="hand2",
            command=lambda: self._edit_global_hotkey("stop_sfx_hotkey", "効果音全停止", self.stop_sfx_hk_btn),
        )
        self.stop_sfx_hk_btn.pack(side="right", padx=(0, 6))

        tk.Button(
            sfx_head,
            text="■ 全停止",
            font=("Yu Gothic UI", 9),
            bg=RED,
            fg="white",
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
            command=self.sfx.stop_all,
        ).pack(side="right", padx=(0, 4))

        # Hold Beep prominent button + Hold Hotkey + Toggle URL
        hold_frame = tk.Frame(sfx_panel, bg=BG_CARD, padx=10, pady=10)
        hold_frame.pack(fill="x", pady=(0, 8))
        self.hold_beep_btn = tk.Button(
            hold_frame,
            text="🚨 放送禁止 ピー音（押している間だけ鳴る）",
            font=("Yu Gothic UI", 11, "bold"),
            bg="#b91c1c",
            fg="white",
            activebackground="#ef4444",
            relief="flat",
            pady=12,
            cursor="hand2",
        )
        self.hold_beep_btn.pack(side="left", fill="x", expand=True)
        self.hold_beep_btn.bind("<ButtonPress-1>", lambda _e: self._set_hold_beep(True))
        self.hold_beep_btn.bind("<ButtonRelease-1>", lambda _e: self._set_hold_beep(False))

        hold_hk = self.cfg.get("hold_beep_hotkey", "F13")
        self.hold_hk_btn = tk.Button(
            hold_frame,
            text=hold_hk or "ホールドキー",
            font=("Consolas", 9),
            bg=BG_INPUT,
            fg=FG_MUTED,
            relief="flat",
            padx=9,
            pady=12,
            cursor="hand2",
            command=self._edit_hold_beep_hotkey,
        )
        self.hold_hk_btn.pack(side="left", padx=(6, 4))

        tk.Button(
            hold_frame,
            text="URL",
            font=("Yu Gothic UI", 8, "bold"),
            bg="#3b3d44",
            fg="#93c5fd",
            relief="flat",
            padx=8,
            pady=12,
            cursor="hand2",
            command=lambda: self._copy_api_url("/api/sfx/beep/hold_toggle"),
        ).pack(side="left")

        # Beep, SFX & Monitor volume sliders
        sfx_vol_frame = tk.Frame(sfx_panel, bg=BG_CARD, padx=10, pady=6)
        sfx_vol_frame.pack(fill="x", pady=(0, 8))

        tk.Label(sfx_vol_frame, text="ピー音", bg=BG_CARD, fg=FG_MUTED, font=("Yu Gothic UI", 9)).grid(row=0, column=0, sticky="w")
        self.beep_vol_var = tk.DoubleVar(value=float(self.cfg.get("beep_volume", 0.25)))
        tk.Scale(
            sfx_vol_frame,
            from_=0.01,
            to=1.00,
            resolution=0.01,
            orient="horizontal",
            variable=self.beep_vol_var,
            bg=BG_CARD,
            fg=FG_TEXT,
            highlightthickness=0,
            troughcolor=BG_INPUT,
            length=100,
            command=lambda _v: self._on_sfx_vol_change(),
        ).grid(row=0, column=1, padx=(4, 10))

        tk.Label(sfx_vol_frame, text="他効果音", bg=BG_CARD, fg=FG_MUTED, font=("Yu Gothic UI", 9)).grid(row=0, column=2, sticky="w")
        self.sfx_vol_var = tk.DoubleVar(value=float(self.cfg.get("sfx_master_volume", 0.5)))
        tk.Scale(
            sfx_vol_frame,
            from_=0.01,
            to=1.20,
            resolution=0.01,
            orient="horizontal",
            variable=self.sfx_vol_var,
            bg=BG_CARD,
            fg=FG_TEXT,
            highlightthickness=0,
            troughcolor=BG_INPUT,
            length=100,
            command=lambda _v: self._on_sfx_vol_change(),
        ).grid(row=0, column=3, padx=(4, 10))

        tk.Label(sfx_vol_frame, text="モニター", bg=BG_CARD, fg=FG_MUTED, font=("Yu Gothic UI", 9)).grid(row=0, column=4, sticky="w")
        self.mon_vol_var = tk.DoubleVar(value=float(self.cfg.get("monitor_volume", 0.35)))
        tk.Scale(
            sfx_vol_frame,
            from_=0.01,
            to=1.00,
            resolution=0.01,
            orient="horizontal",
            variable=self.mon_vol_var,
            bg=BG_CARD,
            fg=FG_TEXT,
            highlightthickness=0,
            troughcolor=BG_INPUT,
            length=100,
            command=lambda _v: self._on_sfx_vol_change(),
        ).grid(row=0, column=5, padx=(4, 0))

        # Scrollable SFX list
        canvas_wrap = tk.Frame(sfx_panel, bg=BG_PANEL)
        canvas_wrap.pack(fill="both", expand=True)
        self.sfx_canvas = tk.Canvas(canvas_wrap, bg=BG_PANEL, highlightthickness=0)
        scrollbar = ttk.Scrollbar(canvas_wrap, orient="vertical", command=self.sfx_canvas.yview)
        self.sfx_frame_container = tk.Frame(self.sfx_canvas, bg=BG_PANEL)
        self.sfx_frame_container.bind(
            "<Configure>",
            lambda _e: self.sfx_canvas.configure(scrollregion=self.sfx_canvas.bbox("all")),
        )
        self.sfx_canvas.create_window((0, 0), window=self.sfx_frame_container, anchor="nw")
        self.sfx_canvas.configure(yscrollcommand=scrollbar.set)
        self.sfx_canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        # Bottom Stream Deck info bar
        port = int(self.cfg.get("api_port", 48920))
        bottom = tk.Frame(self.root, bg=BG_PANEL, padx=12, pady=8)
        bottom.pack(fill="x", padx=10, pady=(4, 10))
        tk.Label(
            bottom,
            text=f"Stream Deck連携: ローカルAPI (http://127.0.0.1:{port}) 稼働中 ｜ 各項目の「URL」をコピーしてStream Deckの「Webサイト(バックグラウンドで開く)」に貼るか、右横のホットキーを設定してください",
            font=("Yu Gothic UI", 9),
            bg=BG_PANEL,
            fg=FG_MUTED,
        ).pack(side="left")

    def _refresh_devices(self) -> None:
        self.devices = list_audio_devices()
        in_names = [f"[{d['index']}] {d['name']}" for d in self.devices["inputs"]]
        out_names = [f"[{d['index']}] {d['name']}" for d in self.devices["outputs"]]

        self.in_combo["values"] = in_names
        self.out_combo["values"] = out_names
        self.mon_combo["values"] = ["(使わない)"] + out_names

        if in_names:
            saved_in = self.cfg.get("input_device")
            picked = next((n for n in in_names if saved_in and saved_in in n), in_names[0])
            self.in_var.set(picked)

        if out_names:
            saved_out = self.cfg.get("output_device")
            picked = next((n for n in out_names if saved_out and saved_out in n), None)
            if not picked:
                vb_idx = find_vb_cable_output(self.devices["outputs"])
                if vb_idx is not None:
                    picked = next((n for n in out_names if n.startswith(f"[{vb_idx}]")), out_names[0])
                else:
                    picked = out_names[0]
            self.out_var.set(picked)

        saved_mon = self.cfg.get("monitor_device")
        picked_mon = next((n for n in out_names if saved_mon and saved_mon in n), "(使わない)")
        self.mon_var.set(picked_mon)

        has_vb = find_vb_cable_output(self.devices["outputs"]) is not None
        if has_vb:
            self.vb_hint_btn.configure(text="✅ 仮想オーディオ検出済み", fg="#86efac")
        else:
            self.vb_hint_btn.configure(text="💡 VB-Cable (仮想マイク) を入手", fg="#93c5fd")

    def _parse_combo_index(self, val: str) -> Optional[int]:
        if not val or not val.startswith("["):
            return None
        try:
            return int(val[1 : val.index("]")])
        except Exception:
            return None

    def _toggle_engine(self) -> None:
        if self.router.is_running:
            self.router.stop()
            self.engine_btn.configure(text="▶ 音声エンジン開始", bg=GREEN)
            self.status_var.set("停止中")
            return

        in_idx = self._parse_combo_index(self.in_var.get())
        out_idx = self._parse_combo_index(self.out_var.get())
        mon_idx = self._parse_combo_index(self.mon_var.get())

        if in_idx is None or out_idx is None:
            messagebox.showerror("デバイス未選択", "マイク入力とDiscord出力を選択してください。")
            return

        self.cfg["input_device"] = self.in_var.get()
        self.cfg["output_device"] = self.out_var.get()
        self.cfg["monitor_device"] = self.mon_var.get()
        save_config(self.cfg)

        try:
            self.router.start(in_idx, out_idx, mon_idx)
            self.engine_btn.configure(text="■ 音声エンジン停止", bg=RED)
            self.status_var.set("稼働中 — Discordの入力デバイスに選択した出力を指定してください")
        except Exception as exc:
            messagebox.showerror("オーディオ開始エラー", f"ストリームを開始できませんでした:\n{exc}")
            self.status_var.set("エラー")

    def _save_routing_options(self) -> None:
        self.cfg["censor_mute_mic"] = bool(self.censor_mute_var.get())
        self.cfg["click_suppress"] = bool(self.click_suppress_var.get())
        self.cfg["monitor_sfx"] = bool(self.mon_sfx_var.get())
        self.cfg["monitor_mic"] = bool(self.mon_mic_var.get())
        self.dsp.apply_config(self.cfg)
        self.router.apply_config(self.cfg)
        save_config(self.cfg)

    def _on_gain_change(self) -> None:
        self.cfg["mic_gain"] = float(self.gain_var.get())
        self.cfg["noise_gate_db"] = float(self.gate_var.get())
        self.dsp.apply_config(self.cfg)
        save_config(self.cfg)

    def _on_fx_param_change(self) -> None:
        self.cfg["effects"]["reverb"]["mix"] = float(self.reverb_mix_var.get())
        self.cfg["effects"]["echo"]["mix"] = float(self.echo_mix_var.get())
        self.dsp.apply_config(self.cfg)
        save_config(self.cfg)

    def _on_sfx_vol_change(self) -> None:
        self.cfg["beep_volume"] = float(self.beep_vol_var.get())
        self.cfg["sfx_master_volume"] = float(self.sfx_vol_var.get())
        self.cfg["monitor_volume"] = float(self.mon_vol_var.get())
        self.sfx.apply_config(self.cfg)
        self.router.apply_config(self.cfg)
        save_config(self.cfg)

    def _set_effect_state(self, eff_key: str, mode: str) -> bool:
        cur = bool(self.cfg["effects"][eff_key].get("enabled", False))
        new_val = (not cur) if mode == "toggle" else (mode == "on")
        self.cfg["effects"][eff_key]["enabled"] = new_val
        self.dsp.apply_config(self.cfg)
        save_config(self.cfg)
        self._refresh_effect_ui()
        return new_val

    def _toggle_effect(self, eff_key: str) -> None:
        self._set_effect_state(eff_key, "toggle")

    def _clear_all_effects(self) -> None:
        for k in self.cfg["effects"]:
            self.cfg["effects"][k]["enabled"] = False
        self.dsp.apply_config(self.cfg)
        save_config(self.cfg)
        self._refresh_effect_ui()

    def _refresh_effect_ui(self) -> None:
        for eff_key, eff_label in EFFECT_META:
            enabled = bool(self.cfg["effects"][eff_key].get("enabled", False))
            btn = self.effect_buttons.get(eff_key)
            if btn:
                btn.configure(
                    text=f"{eff_label}  [{'ON' if enabled else 'OFF'}]",
                    bg=ACCENT if enabled else "#3f4147",
                )

    def _set_hold_beep(self, active: bool) -> None:
        self.sfx.set_hold_beep(active)
        self.hold_beep_btn.configure(bg="#ef4444" if active else "#b91c1c")

    def _on_hold_hotkey_change(self, active: bool) -> None:
        self.sfx.set_hold_beep(active)
        self.root.after(0, lambda: self.hold_beep_btn.configure(bg="#ef4444" if active else "#b91c1c"))

    def _edit_hold_beep_hotkey(self) -> None:
        cur = self.cfg.get("hold_beep_hotkey", "F13")
        new_hk = simpledialog.askstring(
            "長押しピー音ホットキー設定",
            "押している間だけピー音を鳴らすキーを入力してください (例: F13, Ctrl+Alt+B):\n空欄で解除",
            initialvalue=cur,
            parent=self.root,
        )
        if new_hk is None:
            return
        self.cfg["hold_beep_hotkey"] = new_hk.strip()
        save_config(self.cfg)
        self.hold_hk_btn.configure(text=new_hk.strip() or "ホールドキー")
        self._register_hotkeys()

    def _rebuild_sfx_list(self) -> None:
        if not self.sfx_frame_container:
            return
        for w in self.sfx_frame_container.winfo_children():
            w.destroy()

        builtins = [
            ("beep", "🚨 ピー音 (ワンショット 0.7s)"),
            ("pinpon", "🔔 ピンポーン (正解)"),
            ("bubu", "❌ ブブー (不正解)"),
            ("chime", "🛎️ チーン (ベル)"),
        ]

        for sfx_id, label in builtins:
            hk = self.cfg.get("sfx_hotkeys", {}).get(sfx_id, "")
            self._add_sfx_row(sfx_id, label, hk, is_custom=False)

        for entry in self.cfg.get("custom_sfx", []):
            cid = entry["id"]
            cname = f"🎵 {entry.get('name', '効果音')}"
            hk = entry.get("hotkey", "")
            self._add_sfx_row(cid, cname, hk, is_custom=True)

    def _add_sfx_row(self, sfx_id: str, label: str, hotkey: str, is_custom: bool) -> None:
        row = tk.Frame(self.sfx_frame_container, bg=BG_CARD, padx=10, pady=7)
        row.pack(fill="x", pady=3, padx=(0, 6))

        tk.Button(
            row,
            text=label,
            font=("Yu Gothic UI", 10, "bold"),
            bg="#3f4147",
            fg=FG_TEXT,
            activebackground=ACCENT,
            relief="flat",
            anchor="w",
            padx=10,
            pady=5,
            cursor="hand2",
            command=lambda sid=sfx_id: self.sfx.play(sid),
        ).pack(side="left", fill="x", expand=True)

        tk.Button(
            row,
            text=hotkey or "キー未設定",
            font=("Consolas", 8),
            bg=BG_INPUT,
            fg=FG_MUTED,
            relief="flat",
            padx=7,
            pady=5,
            cursor="hand2",
            command=lambda sid=sfx_id, custom=is_custom: self._edit_sfx_hotkey(sid, custom),
        ).pack(side="left", padx=(6, 4))

        tk.Button(
            row,
            text="URL",
            font=("Yu Gothic UI", 8, "bold"),
            bg="#3b3d44",
            fg="#93c5fd",
            relief="flat",
            padx=8,
            pady=5,
            cursor="hand2",
            command=lambda sid=sfx_id: self._copy_api_url(f"/api/sfx/{sid}/play"),
        ).pack(side="left")

        if is_custom:
            tk.Button(
                row,
                text="削除",
                font=("Yu Gothic UI", 8),
                bg=RED,
                fg="white",
                relief="flat",
                padx=6,
                pady=5,
                cursor="hand2",
                command=lambda sid=sfx_id: self._delete_custom_sfx(sid),
            ).pack(side="left", padx=(4, 0))

    def _add_custom_sfx(self) -> None:
        path = filedialog.askopenfilename(
            title="効果音ファイルを選択",
            filetypes=[("音声ファイル", "*.wav *.mp3 *.ogg *.flac"), ("すべて", "*.*")],
        )
        if not path:
            return
        try:
            load_audio_file_mono(path, int(self.cfg.get("sample_rate", 48000)))
        except Exception as exc:
            messagebox.showerror("読み込みエラー", f"音声ファイルを読み込めませんでした:\n{exc}")
            return

        name = simpledialog.askstring("効果音の名前", "ボタンに表示する名前を入力してください:", initialvalue=Path(path).stem, parent=self.root)
        if not name:
            name = Path(path).stem

        cid = f"custom_{uuid.uuid4().hex[:8]}"
        self.cfg.setdefault("custom_sfx", []).append(
            {
                "id": cid,
                "name": name.strip(),
                "path": path,
                "volume": 1.0,
                "is_censor": False,
                "hotkey": "",
            }
        )
        save_config(self.cfg)
        self.sfx.apply_config(self.cfg)
        self._rebuild_sfx_list()
        self._register_hotkeys()

    def _delete_custom_sfx(self, sfx_id: str) -> None:
        self.cfg["custom_sfx"] = [e for e in self.cfg.get("custom_sfx", []) if e.get("id") != sfx_id]
        save_config(self.cfg)
        self.sfx.apply_config(self.cfg)
        self._rebuild_sfx_list()
        self._register_hotkeys()

    def _edit_effect_hotkey(self, eff_key: str) -> None:
        cur = self.cfg["effects"][eff_key].get("hotkey", "")
        new_hk = simpledialog.askstring(
            "ホットキー設定",
            "割り当てるキーを入力してください (例: Ctrl+Alt+F1, F13, Ctrl+Shift+R):\n空欄で解除",
            initialvalue=cur,
            parent=self.root,
        )
        if new_hk is None:
            return
        self.cfg["effects"][eff_key]["hotkey"] = new_hk.strip()
        save_config(self.cfg)
        self.effect_hotkey_labels[eff_key].configure(text=new_hk.strip() or "キー未設定")
        self._register_hotkeys()

    def _edit_sfx_hotkey(self, sfx_id: str, is_custom: bool) -> None:
        if is_custom:
            entry = next((e for e in self.cfg.get("custom_sfx", []) if e.get("id") == sfx_id), None)
            cur = entry.get("hotkey", "") if entry else ""
        else:
            cur = self.cfg.get("sfx_hotkeys", {}).get(sfx_id, "")

        new_hk = simpledialog.askstring(
            "ホットキー設定",
            "割り当てるキーを入力してください (例: Ctrl+Alt+F7, F14):\n空欄で解除",
            initialvalue=cur,
            parent=self.root,
        )
        if new_hk is None:
            return
        if is_custom:
            for e in self.cfg.get("custom_sfx", []):
                if e.get("id") == sfx_id:
                    e["hotkey"] = new_hk.strip()
        else:
            self.cfg.setdefault("sfx_hotkeys", {})[sfx_id] = new_hk.strip()
        save_config(self.cfg)
        self._rebuild_sfx_list()
        self._register_hotkeys()

    def _edit_global_hotkey(self, cfg_key: str, label: str, btn_widget: tk.Button) -> None:
        cur = self.cfg.get(cfg_key, "")
        new_hk = simpledialog.askstring(
            "ホットキー設定",
            f"「{label}」に割り当てるキーを入力してください (例: F14, Ctrl+Alt+F1):\n空欄で解除",
            initialvalue=cur,
            parent=self.root,
        )
        if new_hk is None:
            return
        self.cfg[cfg_key] = new_hk.strip()
        save_config(self.cfg)
        btn_widget.configure(text=new_hk.strip() or "キー未設定")
        self._register_hotkeys()

    def _copy_api_url(self, path: str) -> None:
        port = int(self.cfg.get("api_port", 48920))
        url = f"http://127.0.0.1:{port}{path}"
        self.root.clipboard_clear()
        self.root.clipboard_append(url)
        self.status_var.set(f"コピーしました: {url}")

    def _register_hotkeys(self) -> None:
        bindings: Dict[str, Any] = {}
        for eff_key, _ in EFFECT_META:
            hk = self.cfg["effects"][eff_key].get("hotkey", "").strip()
            if hk:
                bindings[f"fx:{eff_key}"] = (
                    hk,
                    lambda k=eff_key: self.root.after(0, lambda: self._toggle_effect(k)),
                )

        for sfx_id, hk in self.cfg.get("sfx_hotkeys", {}).items():
            if hk.strip():
                bindings[f"sfx:{sfx_id}"] = (
                    hk.strip(),
                    lambda sid=sfx_id: self.sfx.play(sid),
                )

        for entry in self.cfg.get("custom_sfx", []):
            hk = entry.get("hotkey", "").strip()
            sid = entry.get("id")
            if hk and sid:
                bindings[f"sfx:{sid}"] = (hk, lambda s=sid: self.sfx.play(s))

        eng_hk = self.cfg.get("engine_hotkey", "F14").strip()
        if eng_hk:
            bindings["sys:engine"] = (eng_hk, lambda: self.root.after(0, self._toggle_engine))

        clr_hk = self.cfg.get("clear_fx_hotkey", "F15").strip()
        if clr_hk:
            bindings["sys:clear_fx"] = (clr_hk, lambda: self.root.after(0, self._clear_all_effects))

        stp_hk = self.cfg.get("stop_sfx_hotkey", "F16").strip()
        if stp_hk:
            bindings["sys:stop_sfx"] = (stp_hk, lambda: self.sfx.stop_all())

        failed = self.hotkeys.set_bindings(bindings)
        hold_hk = self.cfg.get("hold_beep_hotkey", "F13").strip()
        if hold_hk:
            self.hold_watcher.start(hold_hk)
        else:
            self.hold_watcher.stop()
        if failed:
            self.status_var.set(f"一部ホットキー登録不可: {', '.join(failed.values())}")

    def _start_api_server(self) -> None:
        port = int(self.cfg.get("api_port", 48920))

        def handle_effect(name: str, action: str) -> Dict[str, Any]:
            if name == "clear":
                self.root.after(0, self._clear_all_effects)
                return {"ok": True, "cleared": True}
            if name not in self.cfg["effects"]:
                return {"ok": False, "error": f"unknown effect: {name}"}
            cur = bool(self.cfg["effects"][name].get("enabled", False))
            new_val = (not cur) if action == "toggle" else (action == "on")
            self.root.after(0, lambda: self._set_effect_state(name, action))
            return {"ok": True, "effect": name, "enabled": new_val}

        def handle_sfx(sfx_id: str, action: str, duration: Optional[float]) -> Dict[str, Any]:
            if sfx_id == "all" and action == "stop":
                self.sfx.stop_all()
                return {"ok": True, "stopped": True}
            if sfx_id == "beep":
                if action == "start":
                    self.sfx.set_hold_beep(True)
                    return {"ok": True, "sfx": "beep", "hold": True}
                if action == "stop":
                    self.sfx.set_hold_beep(False)
                    return {"ok": True, "sfx": "beep", "hold": False}
                if action == "hold_toggle":
                    new_state = not self.sfx.hold_beep_active
                    self.sfx.set_hold_beep(new_state)
                    return {"ok": True, "sfx": "beep", "hold": new_state}
            if action == "play":
                ok = self.sfx.play(sfx_id, duration=duration)
                return {"ok": ok, "sfx": sfx_id}
            return {"ok": False, "error": "invalid sfx action"}

        def handle_status() -> Dict[str, Any]:
            return {
                "ok": True,
                "running": self.router.is_running,
                "effects": {k: bool(v.get("enabled", False)) for k, v in self.cfg["effects"].items()},
                "sfx": list(self.sfx.items.keys()),
            }

        def handle_engine(action: str) -> Dict[str, Any]:
            if action == "toggle":
                self.root.after(0, self._toggle_engine)
                return {"ok": True, "action": "toggle", "was_running": self.router.is_running}
            if action == "start":
                if not self.router.is_running:
                    self.root.after(0, self._toggle_engine)
                return {"ok": True, "action": "start"}
            if action == "stop":
                if self.router.is_running:
                    self.root.after(0, self._toggle_engine)
                return {"ok": True, "action": "stop"}
            return {"ok": False, "error": "invalid engine action"}

        self.api = StreamDeckApiServer(port, handle_effect, handle_sfx, handle_status, on_engine_action=handle_engine)
        try:
            self.api.start()
        except Exception as exc:
            self.status_var.set(f"API起動エラー(ポート{port}): {exc}")

    def _poll_meters(self) -> None:
        self._draw_meter(self.in_meter, self.dsp.input_level)
        self._draw_meter(self.out_meter, self.dsp.output_level)
        self.root.after(50, self._poll_meters)

    @staticmethod
    def _draw_meter(canvas: tk.Canvas, level: float) -> None:
        canvas.delete("all")
        w = 160
        fill_w = int(min(1.0, max(0.0, level)) * w)
        color = GREEN if level < 0.75 else (ORANGE if level < 0.92 else RED)
        if fill_w > 0:
            canvas.create_rectangle(0, 0, fill_w, 10, fill=color, outline="")

    def _on_close(self) -> None:
        try:
            self.hold_watcher.stop()
        except Exception:
            pass
        try:
            self.hotkeys.stop()
        except Exception:
            pass
        try:
            self.api.stop()
        except Exception:
            pass
        try:
            self.router.stop()
        except Exception:
            pass
        self.root.destroy()


def run_app() -> None:
    root = tk.Tk()
    VoiceDeckApp(root)
    root.mainloop()
