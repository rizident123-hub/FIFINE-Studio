import sys, os, json, threading, math, wave, struct
from pathlib import Path
import numpy as np
import sounddevice as sd
from PySide6.QtCore import Qt, QTimer, QStandardPaths
from PySide6.QtGui import QPainter, QColor, QPen, QLinearGradient
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QComboBox, QSlider, QGroupBox, QProgressBar, QMessageBox,
    QCheckBox, QTabWidget, QFormLayout, QSystemTrayIcon, QMenu
)

APP = "FIFINE Studio Ultimate 2"
SR = 48000
BLOCK = 480

def app_data_dir():
    p = Path(QStandardPaths.writableLocation(QStandardPaths.AppConfigLocation)) / "FIFINEStudio"
    p.mkdir(parents=True, exist_ok=True)
    return p

class SpectrumWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(115)
        self.bands = np.zeros(48, dtype=np.float32)

    def set_samples(self, samples):
        if len(samples) < 16:
            return
        win = np.hanning(len(samples))
        spec = np.abs(np.fft.rfft(samples * win))
        chunks = np.array_split(spec, 48)
        vals = np.array([np.sqrt(np.mean(c*c)) if len(c) else 0 for c in chunks])
        vals = np.log1p(vals * 35)
        vals = np.clip(vals / 3.2, 0, 1)
        self.bands = self.bands * 0.62 + vals.astype(np.float32) * 0.38
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#151c26"))
        w, h = self.width(), self.height()
        gap = 3
        bw = max(2, (w - gap * 49) / 48)
        for i, val in enumerate(self.bands):
            bh = max(3, val * (h - 14))
            x = 8 + i * (bw + gap)
            y = h - bh - 5
            grad = QLinearGradient(0, y, 0, h)
            grad.setColorAt(0, QColor("#69b5ff"))
            grad.setColorAt(1, QColor("#36c58a"))
            p.setBrush(grad)
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(int(x), int(y), int(bw), int(bh), 2, 2)

class AudioEngine:
    def __init__(self):
        self.stream = None
        self.lock = threading.Lock()
        self.params = dict(gate_db=-52.0, output_db=0.0, low_db=0.0, presence_db=1.0,
                           ratio=2.0, threshold_db=-18.0, gate_enabled=True,
                           compressor_enabled=True, denoise_enabled=False,
                           denoise_strength=0.7, profile="Natural / Stream")
        self.meter = 0.0
        self.latest = np.zeros(BLOCK, dtype=np.float32)
        self._prev_x = self._prev_y = self._lp = self._pres_lp = self._env = 0.0
        self._rnnoise = None
        self._rnnoise_error = None

    def update(self, **kwargs):
        with self.lock:
            self.params.update(kwargs)

    def _load_rnnoise(self):
        if self._rnnoise is not None or self._rnnoise_error:
            return
        try:
            # Optional backend. Install with: pip install pyrnnoise
            from pyrnnoise import RNNoise
            self._rnnoise = RNNoise(sample_rate=48000)
        except Exception as e:
            self._rnnoise_error = str(e)

    def start(self, in_id, out_id):
        self.stop()
        out_info = sd.query_devices(out_id)
        out_ch = 2 if out_info["max_output_channels"] >= 2 else 1
        self.stream = sd.Stream(device=(in_id, out_id), samplerate=SR, blocksize=BLOCK,
                                dtype="float32", channels=(1, out_ch),
                                callback=self.callback, latency="low")
        self.stream.start()

    def stop(self):
        if self.stream:
            try:
                self.stream.stop()
                self.stream.close()
            finally:
                self.stream = None

    def callback(self, indata, outdata, frames, time_info, status):
        x = indata[:, 0].astype(np.float32, copy=True)
        with self.lock:
            q = self.params.copy()

        if q["denoise_enabled"]:
            self._load_rnnoise()
            if self._rnnoise is not None:
                try:
                    # pyrnnoise API differs by release; fail safely to clean passthrough.
                    result = self._rnnoise.filter(x)
                    if isinstance(result, tuple):
                        result = result[-1]
                    result = np.asarray(result, dtype=np.float32).reshape(-1)
                    if len(result) == len(x):
                        x = x * (1.0 - q["denoise_strength"]) + result * q["denoise_strength"]
                except Exception:
                    pass

        # 80 Hz high-pass
        y = np.empty_like(x)
        px, py = self._prev_x, self._prev_y
        for i, s in enumerate(x):
            v = 0.9896 * (py + s - px)
            y[i] = v
            px, py = s, v
        self._prev_x, self._prev_y = px, py

        # Tone shaping
        lp = self._lp
        low = np.empty_like(y)
        for i, s in enumerate(y):
            lp += 0.055 * (s - lp)
            low[i] = lp
        self._lp = lp
        y += low * (10 ** (q["low_db"] / 20) - 1)

        plp = self._pres_lp
        high = np.empty_like(y)
        for i, s in enumerate(y):
            plp += 0.12 * (s - plp)
            high[i] = s - plp
        self._pres_lp = plp
        y += high * (10 ** (q["presence_db"] / 20) - 1)

        env = self._env
        for s in np.abs(y):
            env += (0.35 if s > env else 0.025) * (s - env)
        self._env = env
        level_db = 20 * np.log10(max(env, 1e-7))
        if q["gate_enabled"] and level_db < q["gate_db"]:
            y *= max(0.06, min(1.0, (level_db - (q["gate_db"] - 18)) / 18))

        if q["compressor_enabled"]:
            peak = max(float(np.max(np.abs(y))), 1e-7)
            peak_db = 20 * np.log10(peak)
            if peak_db > q["threshold_db"]:
                target = q["threshold_db"] + (peak_db - q["threshold_db"]) / max(q["ratio"], 1)
                y *= 10 ** ((target - peak_db) / 20)

        y *= 10 ** (q["output_db"] / 20)
        y = np.clip(np.tanh(y * 1.08) / np.tanh(1.08), -0.98, 0.98)
        with self.lock:
            self.meter = float(np.max(np.abs(y))) if len(y) else 0
            self.latest = y.copy()
        if outdata.shape[1] == 1:
            outdata[:, 0] = y
        else:
            outdata[:, 0] = y
            outdata[:, 1] = y

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.engine = AudioEngine()
        self.settings_path = app_data_dir() / "settings.json"
        self.setWindowTitle(APP)
        self.resize(1020, 790)
        self.setMinimumSize(850, 680)
        self.setStyleSheet("""
        QMainWindow,QWidget{background:#10151d;color:#e8edf5;font-family:Segoe UI;font-size:10pt}
        QGroupBox{border:1px solid #303d4e;border-radius:10px;margin-top:12px;padding:12px;font-weight:600}
        QGroupBox::title{subcontrol-origin:margin;left:12px;padding:0 6px;color:#8eb8ff}
        QComboBox{background:#202a38;border:1px solid #3b4859;border-radius:6px;padding:8px}
        QPushButton{background:#2868d7;border:0;border-radius:8px;padding:10px 16px;font-weight:700}
        QPushButton:hover{background:#3479ed}
        QPushButton:disabled{background:#394555;color:#8994a3}
        QSlider::groove:horizontal{height:6px;background:#303b4a;border-radius:3px}
        QSlider::handle:horizontal{background:#66a2ff;width:16px;margin:-5px 0;border-radius:8px}
        QProgressBar{background:#202936;border:1px solid #3b4859;border-radius:6px;height:16px;text-align:center}
        QProgressBar::chunk{background:#35c58a;border-radius:5px}
        QTabWidget::pane{border:1px solid #303d4e;border-radius:8px}
        QTabBar::tab{background:#1b2430;padding:10px 18px;border-top-left-radius:7px;border-top-right-radius:7px}
        QTabBar::tab:selected{background:#2868d7}
        """)
        self.build_ui()
        self.refresh_devices()
        self.load_settings()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_ui)
        self.timer.start(45)

    def build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        main = QVBoxLayout(root)
        top = QHBoxLayout()
        t = QVBoxLayout()
        title = QLabel("FIFINE STUDIO <span style='color:#69aaff'>ULTIMATE 2</span>")
        title.setTextFormat(Qt.RichText)
        title.setStyleSheet("font-size:25pt;font-weight:800")
        t.addWidget(title)
        t.addWidget(QLabel("Natural voice processing • AI denoise option • OBS routing"))
        top.addLayout(t); top.addStretch()
        self.status = QLabel("● STOPPED")
        self.status.setStyleSheet("color:#ff7979;font-weight:700")
        top.addWidget(self.status)
        main.addLayout(top)

        dev = QGroupBox("AUDIO ROUTING")
        d = QVBoxLayout(dev)
        r = QHBoxLayout()
        r.addWidget(QLabel("Microphone"))
        self.in_combo = QComboBox(); r.addWidget(self.in_combo, 1)
        r.addWidget(QLabel("Output"))
        self.out_combo = QComboBox(); r.addWidget(self.out_combo, 1)
        refresh = QPushButton("Refresh devices"); refresh.clicked.connect(self.refresh_devices); r.addWidget(refresh)
        d.addLayout(r); main.addWidget(dev)

        self.tabs = QTabWidget()
        self.tabs.addTab(self.make_voice_tab(), "Voice & Presets")
        self.tabs.addTab(self.make_cleanup_tab(), "AI & Cleanup")
        self.tabs.addTab(self.make_obs_tab(), "OBS & Startup")
        main.addWidget(self.tabs)

        meter_box = QGroupBox("LIVE OUTPUT ANALYZER")
        ml = QVBoxLayout(meter_box)
        self.meter = QProgressBar(); self.meter.setRange(0,100); self.meter.setFormat("Peak level  %p%")
        ml.addWidget(self.meter)
        self.spectrum = SpectrumWidget(); ml.addWidget(self.spectrum)
        main.addWidget(meter_box)

        buttons = QHBoxLayout()
        self.start_btn = QPushButton("▶  START PROCESSING"); self.start_btn.clicked.connect(self.start_audio)
        self.stop_btn = QPushButton("■  STOP"); self.stop_btn.setEnabled(False); self.stop_btn.clicked.connect(self.stop_audio)
        self.stop_btn.setStyleSheet("background:#394555")
        save = QPushButton("Save settings"); save.clicked.connect(self.save_settings)
        buttons.addWidget(self.start_btn); buttons.addWidget(self.stop_btn); buttons.addStretch(); buttons.addWidget(save)
        main.addLayout(buttons)

    def make_voice_tab(self):
        w = QWidget(); l = QVBoxLayout(w)
        prof = QGroupBox("ONE-CLICK VOICE PRESETS"); pl = QHBoxLayout(prof)
        self.profile_combo = QComboBox()
        self.profiles = {
            "Natural / Stream": dict(low_db=0, presence_db=1, output_db=0, gate_db=-52, ratio=2, threshold_db=-18),
            "Gaming / Discord": dict(low_db=0, presence_db=2, output_db=1, gate_db=-48, ratio=2.5, threshold_db=-19),
            "Broadcast / Stream": dict(low_db=1, presence_db=1, output_db=1, gate_db=-50, ratio=3, threshold_db=-20),
            "Soft / Conversation": dict(low_db=0, presence_db=0, output_db=0, gate_db=-56, ratio=1.8, threshold_db=-20),
        }
        self.profile_combo.addItems(self.profiles.keys())
        apply = QPushButton("Apply preset"); apply.clicked.connect(self.apply_preset)
        pl.addWidget(self.profile_combo, 1); pl.addWidget(apply); l.addWidget(prof)
        tone = QGroupBox("TONE & OUTPUT"); form = QVBoxLayout(tone)
        self.low_slider, self.low_value = self.slider(form, "Warmth / low end", -6, 6, 0, " dB", "low_db")
        self.pres_slider, self.pres_value = self.slider(form, "Presence / clarity", -6, 6, 1, " dB", "presence_db")
        self.out_slider, self.out_value = self.slider(form, "Output gain", -18, 12, 0, " dB", "output_db")
        l.addWidget(tone); l.addStretch()
        return w

    def make_cleanup_tab(self):
        w = QWidget(); l = QVBoxLayout(w)
        g = QGroupBox("AI NOISE REMOVAL (OPTIONAL RNNOISE BACKEND)"); gl = QVBoxLayout(g)
        self.ai_check = QCheckBox("Enable AI noise removal")
        self.ai_check.setToolTip("Requires optional pyrnnoise package. If unavailable, audio safely passes through without AI denoising.")
        self.ai_check.toggled.connect(lambda v: self.engine.update(denoise_enabled=v))
        gl.addWidget(self.ai_check)
        self.ai_strength, self.ai_strength_value = self.slider(gl, "Denoise mix", 0, 100, 70, "%", "denoise_strength", scale=0.01)
        self.ai_note = QLabel("AI denoising is optional. Install the extra package with install_ai_denoise.bat, then restart.")
        self.ai_note.setWordWrap(True); self.ai_note.setStyleSheet("color:#aab7c8")
        gl.addWidget(self.ai_note); l.addWidget(g)
        dyn = QGroupBox("VOICE CLEANUP"); dl = QVBoxLayout(dyn)
        self.gate_check = QCheckBox("Noise Gate — reduce room noise between phrases"); self.gate_check.setChecked(True)
        self.gate_check.toggled.connect(lambda v: self.engine.update(gate_enabled=v)); dl.addWidget(self.gate_check)
        self.gate_slider, self.gate_value = self.slider(dl, "Gate threshold", -65, -25, -52, " dB", "gate_db")
        self.comp_check = QCheckBox("Compressor — even out speaking volume"); self.comp_check.setChecked(True)
        self.comp_check.toggled.connect(lambda v: self.engine.update(compressor_enabled=v)); dl.addWidget(self.comp_check)
        self.ratio_slider, self.ratio_value = self.slider(dl, "Compression ratio", 1, 6, 2, ":1", "ratio")
        l.addWidget(dyn); l.addStretch()
        return w

    def make_obs_tab(self):
        w = QWidget(); l = QVBoxLayout(w)
        box = QGroupBox("OBS STUDIO ROUTING"); bl = QVBoxLayout(box)
        info = QLabel("For OBS, select CABLE Input (VB-Audio Virtual Cable) as this app's output. In OBS add an Audio Input Capture source and choose CABLE Output.")
        info.setWordWrap(True); bl.addWidget(info)
        link = QLabel('<a href="https://vb-audio.com/Cable/">Get VB-CABLE virtual audio cable</a>')
        link.setOpenExternalLinks(True); bl.addWidget(link)
        l.addWidget(box)
        startup = QGroupBox("WINDOWS STARTUP"); sl = QVBoxLayout(startup)
        self.startup_check = QCheckBox("Launch FIFINE Studio when I sign in to Windows")
        sl.addWidget(self.startup_check)
        add = QPushButton("Apply startup setting"); add.clicked.connect(self.set_startup)
        sl.addWidget(add)
        note = QLabel("Startup adds/removes a shortcut in your current user's Startup folder. Audio processing does not auto-start.")
        note.setWordWrap(True); note.setStyleSheet("color:#9aa8ba")
        sl.addWidget(note); l.addWidget(startup); l.addStretch()
        return w

    def slider(self, layout, name, mn, mx, val, suffix, param, scale=1):
        row = QHBoxLayout(); lab = QLabel(name); value = QLabel(f"{val*scale:g}{suffix}")
        value.setMinimumWidth(55); value.setAlignment(Qt.AlignRight)
        row.addWidget(lab); row.addStretch(); row.addWidget(value); layout.addLayout(row)
        s = QSlider(Qt.Horizontal); s.setRange(mn,mx); s.setValue(val)
        s.valueChanged.connect(lambda v, p=param, sc=scale, vv=value, su=suffix: (vv.setText(f"{v*sc:g}{su}"), self.engine.update(**{p:v*sc})))
        layout.addWidget(s)
        return s, value

    def apply_preset(self):
        name = self.profile_combo.currentText()
        p = self.profiles[name]
        self.engine.update(**p, profile=name)
        self.low_slider.setValue(int(p["low_db"]))
        self.pres_slider.setValue(int(p["presence_db"]))
        self.out_slider.setValue(int(p["output_db"]))
        self.gate_slider.setValue(int(p["gate_db"]))
        self.ratio_slider.setValue(int(p["ratio"]))

    def refresh_devices(self):
        self.in_combo.clear(); self.out_combo.clear()
        try:
            for i, d in enumerate(sd.query_devices()):
                if d["max_input_channels"] > 0: self.in_combo.addItem(f'{i}: {d["name"]}', i)
                if d["max_output_channels"] > 0: self.out_combo.addItem(f'{i}: {d["name"]}', i)
        except Exception as e:
            QMessageBox.critical(self, "Audio devices", str(e))

    def start_audio(self):
        if self.in_combo.count() == 0 or self.out_combo.count() == 0:
            QMessageBox.warning(self, "Devices", "Connect FIFINE AM8 and select an output device."); return
        try:
            self.engine.start(self.in_combo.currentData(), self.out_combo.currentData())
            self.status.setText("● LIVE"); self.status.setStyleSheet("color:#35c58a;font-weight:700")
            self.start_btn.setEnabled(False); self.stop_btn.setEnabled(True)
            self.in_combo.setEnabled(False); self.out_combo.setEnabled(False)
        except Exception as e:
            QMessageBox.critical(self, "Audio start failed", f"{e}\n\nTry setting Windows audio format to 48 kHz and close apps using the microphone.")

    def stop_audio(self):
        self.engine.stop()
        self.status.setText("● STOPPED"); self.status.setStyleSheet("color:#ff7979;font-weight:700")
        self.start_btn.setEnabled(True); self.stop_btn.setEnabled(False)
        self.in_combo.setEnabled(True); self.out_combo.setEnabled(True)

    def update_ui(self):
        self.meter.setValue(min(100, int(self.engine.meter * 100)))
        self.spectrum.set_samples(self.engine.latest)

    def set_startup(self):
        startup_dir = Path(os.environ.get("APPDATA", str(Path.home()))) / r"Microsoft\Windows\Start Menu\Programs\Startup"
        startup_dir.mkdir(parents=True, exist_ok=True)
        shortcut = startup_dir / "FIFINE Studio Ultimate 2.bat"
        if self.startup_check.isChecked():
            exe = Path(sys.executable)
            script = Path(sys.argv[0]).resolve()
            if getattr(sys, "frozen", False):
                command = f'"{exe}"'
            else:
                command = f'"{exe}" "{script}"'
            shortcut.write_text("@echo off\r\nstart \"\" " + command + "\r\n", encoding="utf-8")
            QMessageBox.information(self, "Startup", "Startup shortcut created for the current Windows user.")
        else:
            if shortcut.exists(): shortcut.unlink()
            QMessageBox.information(self, "Startup", "Startup shortcut removed if it existed.")

    def save_settings(self):
        data = {
            "profile": self.profile_combo.currentText(),
            "low_db": self.low_slider.value(), "presence_db": self.pres_slider.value(),
            "output_db": self.out_slider.value(), "gate_db": self.gate_slider.value(),
            "ratio": self.ratio_slider.value(), "ai_strength": self.ai_strength.value(),
            "gate_enabled": self.gate_check.isChecked(), "compressor_enabled": self.comp_check.isChecked(),
            "denoise_enabled": self.ai_check.isChecked()
        }
        self.settings_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        QMessageBox.information(self, "Settings", "Settings saved.")

    def load_settings(self):
        if not self.settings_path.exists(): return
        try:
            d = json.loads(self.settings_path.read_text(encoding="utf-8"))
            self.profile_combo.setCurrentText(d.get("profile", "Natural / Stream"))
            for key, slider in [("low_db",self.low_slider),("presence_db",self.pres_slider),("output_db",self.out_slider),("gate_db",self.gate_slider),("ratio",self.ratio_slider),("ai_strength",self.ai_strength)]:
                if key in d: slider.setValue(int(d[key]))
            self.gate_check.setChecked(d.get("gate_enabled", True))
            self.comp_check.setChecked(d.get("compressor_enabled", True))
            self.ai_check.setChecked(d.get("denoise_enabled", False))
        except Exception:
            pass

    def closeEvent(self, event):
        self.stop_audio()
        event.accept()

if __name__ == "__main__":
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())
