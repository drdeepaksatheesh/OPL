# app/ecg_einthoven_vector_panel.py
# OpenPhysiologyLab — Einthoven Law & Mean Electrical Axis teaching panel
# Teaching/research prototype; not diagnostic.

from pathlib import Path
import csv
import math

import numpy as np
from scipy.signal import butter, filtfilt, iirnotch, find_peaks

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFileDialog,
    QFrame, QSplitter, QDoubleSpinBox, QComboBox
)
import pyqtgraph as pg

from app.theme import BLACK_OPAL, get_plot_palette


def _rms(x):
    x = np.asarray(x, dtype=float)
    return float(np.sqrt(np.mean(x * x))) if x.size else float("nan")


def _safe_filter(x, fs):
    x = np.asarray(x, dtype=float)
    if x.size < max(50, int(fs)):
        return x - np.nanmedian(x)

    x = x - np.nanmedian(x)

    try:
        b, a = iirnotch(50.0 / (fs / 2.0), 30.0)
        x = filtfilt(b, a, x)
    except Exception:
        pass

    try:
        b, a = butter(
            4,
            [0.5 / (fs / 2.0), 40.0 / (fs / 2.0)],
            btype="band",
        )
        x = filtfilt(b, a, x)
    except Exception:
        pass

    return x


class ECGEinthovenVectorPanel(QWidget):
    """
    OPL teaching workflow:
      1. Show simultaneous Lead I, II, III.
      2. Verify Einthoven: II ≈ I + III.
      3. Build an average QRS complex.
      4. Measure net R-S in I and III.
      5. Predict/check net R-S in II.
      6. Construct the recording-level mean QRS electrical axis (MEA).
      7. Animate either the average QRS vector or every accepted QRS beat.

    The gold MEA arrow is intentionally fixed during animation because it is
    the recording-level mean. Individual beat vector loops may vary around it.

    Raw CSV is never modified.
    """

    def __init__(self, parent=None):
        super().__init__(parent)

        self.c = BLACK_OPAL
        self.plot_palette = get_plot_palette("dark")

        self.t = np.array([])
        self.lead_i = np.array([])
        self.lead_ii = np.array([])
        self.lead_iii = np.array([])
        self.fs = 500.0
        self.source_path = None

        self.r_peaks = np.array([], dtype=int)
        self.avg_time = np.array([])
        self.avg_i = np.array([])
        self.avg_ii = np.array([])
        self.avg_iii = np.array([])
        self.avg_vx = np.array([])
        self.avg_vy = np.array([])

        self.beat_vectors = []
        self.beat_vector_scale = 1.0

        self.mea_angle = None
        self.net_i = None
        self.net_ii = None
        self.net_iii = None
        self.pred_ii = None

        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self._animation_tick)
        self.anim_mode = "idle"
        self.anim_index = 0
        self.anim_beat_index = 0
        self.anim_trail_item = None
        self.anim_arrow_item = None
        self.anim_tip_item = None

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        title_row = QHBoxLayout()
        title = QLabel("Einthoven Law & Mean Electrical Axis")
        title.setStyleSheet(
            f"font-size: 18px; font-weight: 700; color: {self.c['gold']};"
        )
        title_row.addWidget(title)

        title_row.addStretch(1)

        self.load_btn = QPushButton("Load OPL raw.csv…")
        self.load_btn.setObjectName("primaryButton")
        self.load_btn.clicked.connect(self.load_csv_dialog)
        title_row.addWidget(self.load_btn)

        self.animate_avg_btn = QPushButton("Animate average QRS")
        self.animate_avg_btn.clicked.connect(self.animate_average_qrs)
        title_row.addWidget(self.animate_avg_btn)

        self.animate_all_btn = QPushButton("Animate recording (all beats)")
        self.animate_all_btn.setObjectName("primaryButton")
        self.animate_all_btn.clicked.connect(self.animate_all_beats)
        title_row.addWidget(self.animate_all_btn)

        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop_animation)
        title_row.addWidget(self.stop_btn)

        root.addLayout(title_row)

        self.note = QLabel(
            "Teaching path: Lead I + Lead III predicts Lead II → measure net R−S in Leads I and III → "
            "check measured Lead II → construct MEA. During recording animation, each accepted QRS "
            "gets its own OPL-accent colour and remains plotted. The gold MEA arrow stays fixed."
        )
        self.note.setWordWrap(True)
        self.note.setStyleSheet(f"color: {self.c['text_secondary']};")
        root.addWidget(self.note)

        controls = QHBoxLayout()

        controls.addWidget(QLabel("View start (s)"))
        self.start_spin = QDoubleSpinBox()
        self.start_spin.setRange(0.0, 36000.0)
        self.start_spin.setDecimals(1)
        self.start_spin.setSingleStep(1.0)
        self.start_spin.setValue(0.0)
        self.start_spin.valueChanged.connect(self.refresh_time_plots)
        controls.addWidget(self.start_spin)

        controls.addWidget(QLabel("Window (s)"))
        self.window_spin = QDoubleSpinBox()
        self.window_spin.setRange(2.0, 60.0)
        self.window_spin.setDecimals(1)
        self.window_spin.setValue(10.0)
        self.window_spin.valueChanged.connect(self.refresh_time_plots)
        controls.addWidget(self.window_spin)

        controls.addWidget(QLabel("Animation speed"))
        self.speed_box = QComboBox()
        self.speed_box.addItems(["0.5×", "1×", "2×", "4×"])
        self.speed_box.setCurrentText("2×")
        controls.addWidget(self.speed_box)

        controls.addStretch(1)

        self.animation_status = QLabel("Animation: idle")
        self.animation_status.setStyleSheet(
            f"color: {self.c['cyan']}; font-weight: 600;"
        )
        controls.addWidget(self.animation_status)

        root.addLayout(controls)

        metric_frame = QFrame()
        metric_frame.setObjectName("contentFrame")
        metric_layout = QHBoxLayout(metric_frame)
        metric_layout.setContentsMargins(10, 7, 10, 7)

        self.file_label = QLabel("No recording loaded")
        self.einthoven_label = QLabel("Einthoven: --")
        self.rs_label = QLabel("R−S construction: --")
        self.mea_label = QLabel("MEA: --")

        for w in [self.file_label, self.einthoven_label, self.rs_label, self.mea_label]:
            w.setWordWrap(True)
            metric_layout.addWidget(w, 1)

        self.einthoven_label.setStyleSheet(f"color: {self.c['emerald']};")
        self.rs_label.setStyleSheet(f"color: {self.c['text']};")
        self.mea_label.setStyleSheet(
            f"color: {self.c['gold']}; font-weight: 700;"
        )

        root.addWidget(metric_frame)

        splitter = QSplitter(Qt.Horizontal)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(3)

        self.plot_i = self._make_ecg_plot("Lead I")
        self.plot_ii = self._make_ecg_plot("Lead II")
        self.plot_iii = self._make_ecg_plot("Lead III")
        self.plot_law = self._make_ecg_plot("Measured Lead II vs Lead I + Lead III")

        left_layout.addWidget(self.plot_i)
        left_layout.addWidget(self.plot_ii)
        left_layout.addWidget(self.plot_iii)
        left_layout.addWidget(self.plot_law)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(4, 0, 0, 0)

        vector_title = QLabel("Hexaxial reference system")
        vector_title.setStyleSheet(
            f"font-weight: 700; color: {self.c['gold']};"
        )
        right_layout.addWidget(vector_title)

        self.vector_plot = pg.PlotWidget()
        self._style_plot(self.vector_plot)
        self.vector_plot.setAspectLocked(True)
        self.vector_plot.setXRange(-1.25, 1.25)
        self.vector_plot.setYRange(-1.25, 1.25)
        self.vector_plot.setLabel(
            "bottom",
            "Patient's left (+Lead I)  ←→  patient's right",
        )
        self.vector_plot.setLabel(
            "left",
            "Superior  ←→  Inferior (+90°)",
        )
        # ECG page convention: inferior (+60/+90/+120) is drawn downward.
        self.vector_plot.getViewBox().invertY(True)
        right_layout.addWidget(self.vector_plot, 1)

        self.vector_explain = QLabel(
            "Gold arrow = recording-level MEA (fixed). "
            "Moving arrow = instantaneous vector at the current moment of QRS. "
            "Each completed beat loop remains visible in a different OPL-accent shade, "
            "so beat-to-beat variation can be seen around the fixed MEA."
        )
        self.vector_explain.setWordWrap(True)
        self.vector_explain.setStyleSheet(f"color: {self.c['text_secondary']};")
        right_layout.addWidget(self.vector_explain)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)

        root.addWidget(splitter, 1)

        self._draw_hexaxis()
        self._draw_mea_arrow()

    def _style_plot(self, p):
        p.setBackground(self.plot_palette["background"])
        p.showGrid(x=True, y=True, alpha=0.18)

        axis_color = self.c["text_secondary"]
        for axis_name in ("left", "bottom", "right", "top"):
            axis = p.getAxis(axis_name)
            axis.setPen(pg.mkPen(axis_color))
            axis.setTextPen(pg.mkPen(axis_color))

    def _make_ecg_plot(self, label):
        p = pg.PlotWidget()
        self._style_plot(p)
        p.setLabel("left", label)
        p.setLabel("bottom", "Time", units="s")
        p.setMinimumHeight(115)
        return p

    def _draw_hexaxis(self):
        self.vector_plot.clear()

        lead_axes = [
            ("I 0°", 0.0),
            ("aVL −30°", -30.0),
            ("II +60°", 60.0),
            ("aVF +90°", 90.0),
            ("III +120°", 120.0),
            ("aVR −150°", -150.0),
        ]

        axis_pen = pg.mkPen(self.c["text_muted"], width=1)

        for _, angle_deg in lead_axes:
            a = math.radians(angle_deg)
            x = math.cos(a)
            y = math.sin(a)
            self.vector_plot.plot([-x, x], [-y, y], pen=axis_pen)

        for text, angle_deg in lead_axes:
            a = math.radians(angle_deg)
            x = 1.08 * math.cos(a)
            y = 1.08 * math.sin(a)
            item = pg.TextItem(
                text,
                color=self.c["text_secondary"],
                anchor=(0.5, 0.5),
            )
            item.setPos(x, y)
            self.vector_plot.addItem(item)

    def _draw_mea_arrow(self):
        if self.mea_angle is None:
            return

        a = math.radians(self.mea_angle)
        mx = 0.92 * math.cos(a)
        my = 0.92 * math.sin(a)

        self.vector_plot.plot(
            [0, mx],
            [0, my],
            pen=pg.mkPen(self.c["gold"], width=5),
        )
        self.vector_plot.addItem(
            pg.ScatterPlotItem(
                [mx],
                [my],
                size=12,
                brush=pg.mkBrush(self.c["gold"]),
                pen=pg.mkPen(self.c["gold"]),
            )
        )

        label = pg.TextItem(
            f"MEA {self.mea_angle:+.1f}°",
            color=self.c["gold"],
            anchor=(0.5, 1.2),
        )
        label.setPos(mx, my)
        self.vector_plot.addItem(label)

    def _beat_color(self, index, total):
        """
        Create distinct beat colours by cycling through OPL accent colours and
        varying lightness. This stays visually within the Black Opal palette.
        """
        bases = [
            self.c["emerald"],
            self.c["cyan"],
            self.c["magenta"],
            self.c["violet"],
            self.c["blue"],
            self.c["gold"],
        ]

        base = QColor(bases[index % len(bases)])
        group = index // len(bases)

        # Lightness variation gives many distinct shades without leaving the
        # OPL accent family.
        factors = [82, 96, 110, 124, 138, 152]
        factor = factors[group % len(factors)]
        return base.lighter(factor)

    def _animation_interval_ms(self):
        speed = self.speed_box.currentText()
        return {
            "0.5×": 45,
            "1×": 30,
            "2×": 18,
            "4×": 10,
        }.get(speed, 18)

    def load_csv_dialog(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Load OPL three-channel raw.csv",
            "",
            "CSV files (*.csv);;All files (*)",
        )
        if path:
            self.load_csv(path)

    def load_csv(self, path):
        self.stop_animation()

        path = Path(path)

        sample = []
        time_us = []
        sample_time = []
        ch1 = []
        ch2 = []
        ch3 = []

        with path.open("r", newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)

            required = {"ch1", "ch2", "ch3"}
            if not required.issubset(set(reader.fieldnames or [])):
                raise ValueError(
                    "This file does not contain simultaneous ch1, ch2 and ch3."
                )

            for row in reader:
                try:
                    if (
                        row.get("ch1", "") == ""
                        or row.get("ch2", "") == ""
                        or row.get("ch3", "") == ""
                    ):
                        continue

                    sample.append(int(float(row.get("sample", len(sample)))))
                    time_us.append(float(row.get("time_us", "nan")))
                    sample_time.append(float(row.get("sample_time_s", "nan")))
                    ch1.append(float(row["ch1"]))
                    ch2.append(float(row["ch2"]))
                    ch3.append(float(row["ch3"]))
                except Exception:
                    continue

        if len(ch1) < 100:
            raise ValueError("Not enough valid three-channel samples.")

        sample = np.asarray(sample, dtype=float)
        time_us = np.asarray(time_us, dtype=float)
        sample_time = np.asarray(sample_time, dtype=float)

        if np.isfinite(sample_time).sum() > len(sample_time) * 0.9:
            t = sample_time - sample_time[0]
        elif np.isfinite(time_us).sum() > len(time_us) * 0.9:
            t = (time_us - time_us[0]) / 1e6
        else:
            t = (sample - sample[0]) / 500.0

        dt = np.diff(t)
        good_dt = dt[(dt > 0) & np.isfinite(dt)]
        self.fs = (
            1.0 / float(np.median(good_dt))
            if good_dt.size
            else 500.0
        )

        self.t = t

        # Keep the empirically validated displayed lead relationship used by
        # the current OPL Einthoven workflow. raw.csv remains untouched.
        self.lead_i = _safe_filter(np.asarray(ch1), self.fs)
        self.lead_ii = _safe_filter(np.asarray(ch2), self.fs)
        self.lead_iii = _safe_filter(np.asarray(ch3), self.fs)
        self.source_path = path

        self.start_spin.setMaximum(max(0.0, float(t[-1]) - 0.5))
        self.start_spin.setValue(0.0)

        self._compute_einthoven()
        self._build_average_qrs()
        self._build_beat_vectors()
        self._compute_rs_and_mea()
        self.refresh_time_plots()
        self.refresh_vector_plot()

        self.animation_status.setText(
            f"Animation: ready | {len(self.beat_vectors)} accepted QRS beats"
        )

    def _compute_einthoven(self):
        pred = self.lead_i + self.lead_iii
        residual = self.lead_ii - pred

        try:
            corr = float(np.corrcoef(self.lead_ii, pred)[0, 1])
            slope, intercept = np.polyfit(pred, self.lead_ii, 1)
            fit = slope * pred + intercept
            ss_tot = np.sum(
                (self.lead_ii - np.mean(self.lead_ii)) ** 2
            )
            ss_res = np.sum((self.lead_ii - fit) ** 2)
            r2 = (
                float(1.0 - ss_res / ss_tot)
                if ss_tot > 0
                else float("nan")
            )
        except Exception:
            corr, slope, r2 = (
                float("nan"),
                float("nan"),
                float("nan"),
            )

        resid_pct = (
            100.0
            * _rms(residual)
            / max(_rms(self.lead_ii), 1e-12)
        )

        self.file_label.setText(
            f"{self.source_path.name if self.source_path else ''}\n"
            f"{len(self.t)} samples | {self.fs:.3f} Hz"
        )

        self.einthoven_label.setText(
            f"Einthoven\n"
            f"r={corr:.5f} | slope={slope:.3f}\n"
            f"R²={r2:.5f} | residual={resid_pct:.2f}% of Lead II RMS"
        )

    def _detect_r_peaks(self):
        source = self.lead_ii
        candidates = []

        for polarity in (1.0, -1.0):
            y = polarity * source
            prom = max(20.0, float(np.std(y)) * 1.6)

            pks, _ = find_peaks(
                y,
                distance=max(1, int(0.45 * self.fs)),
                prominence=prom,
            )

            pks = pks[
                (pks > int(0.35 * self.fs))
                & (
                    pks
                    < len(source) - int(0.45 * self.fs)
                )
            ]

            candidates.append((len(pks), pks))

        candidates.sort(
            key=lambda item: item[0],
            reverse=True,
        )
        self.r_peaks = np.asarray(
            candidates[0][1],
            dtype=int,
        )

    def _build_average_qrs(self):
        self._detect_r_peaks()

        pre = int(round(0.25 * self.fs))
        post = int(round(0.40 * self.fs))
        n = pre + post + 1

        beats_i = []
        beats_ii = []
        beats_iii = []

        for p in self.r_peaks:
            a = p - pre
            b = p + post + 1

            if a < 0 or b > len(self.lead_i):
                continue

            beats_i.append(self.lead_i[a:b])
            beats_ii.append(self.lead_ii[a:b])
            beats_iii.append(self.lead_iii[a:b])

        if not beats_i:
            self.avg_time = np.array([])
            return

        self.avg_i = np.mean(
            np.vstack(beats_i),
            axis=0,
        )
        self.avg_ii = np.mean(
            np.vstack(beats_ii),
            axis=0,
        )
        self.avg_iii = np.mean(
            np.vstack(beats_iii),
            axis=0,
        )
        self.avg_time = (
            np.arange(n) - pre
        ) / self.fs

        baseline_mask = (
            (self.avg_time >= -0.20)
            & (self.avg_time <= -0.12)
        )

        if np.any(baseline_mask):
            self.avg_i = (
                self.avg_i
                - float(
                    np.median(
                        self.avg_i[baseline_mask]
                    )
                )
            )
            self.avg_ii = (
                self.avg_ii
                - float(
                    np.median(
                        self.avg_ii[baseline_mask]
                    )
                )
            )
            self.avg_iii = (
                self.avg_iii
                - float(
                    np.median(
                        self.avg_iii[baseline_mask]
                    )
                )
            )

        self.avg_vx = (
            2.0
            / 3.0
            * (
                self.avg_i
                + 0.5 * self.avg_ii
                - 0.5 * self.avg_iii
            )
        )
        self.avg_vy = (
            self.avg_ii + self.avg_iii
        ) / math.sqrt(3.0)

    def _build_beat_vectors(self):
        self.beat_vectors = []

        pre_base_0 = int(round(0.20 * self.fs))
        pre_base_1 = int(round(0.12 * self.fs))
        qrs_pre = int(round(0.08 * self.fs))
        qrs_post = int(round(0.12 * self.fs))

        all_magnitudes = []

        for p in self.r_peaks:
            base_a = p - pre_base_0
            base_b = p - pre_base_1
            q_a = p - qrs_pre
            q_b = p + qrs_post + 1

            if (
                base_a < 0
                or base_b <= base_a
                or q_a < 0
                or q_b > len(self.lead_i)
            ):
                continue

            bi = float(
                np.median(
                    self.lead_i[base_a:base_b]
                )
            )
            bii = float(
                np.median(
                    self.lead_ii[base_a:base_b]
                )
            )
            biii = float(
                np.median(
                    self.lead_iii[base_a:base_b]
                )
            )

            li = self.lead_i[q_a:q_b] - bi
            lii = self.lead_ii[q_a:q_b] - bii
            liii = self.lead_iii[q_a:q_b] - biii

            vx = (
                2.0
                / 3.0
                * (
                    li
                    + 0.5 * lii
                    - 0.5 * liii
                )
            )
            vy = (
                lii + liii
            ) / math.sqrt(3.0)

            mag = np.sqrt(vx * vx + vy * vy)
            all_magnitudes.append(mag)

            self.beat_vectors.append(
                {
                    "r_index": int(p),
                    "r_time": float(self.t[p]),
                    "vx": vx,
                    "vy": vy,
                }
            )

        if all_magnitudes:
            merged = np.concatenate(all_magnitudes)
            scale = float(
                np.percentile(merged, 99)
            )
            if np.isfinite(scale) and scale > 0:
                self.beat_vector_scale = scale
            else:
                self.beat_vector_scale = 1.0
        else:
            self.beat_vector_scale = 1.0

    def _net_rs(self, beat):
        if self.avg_time.size == 0:
            return (
                float("nan"),
                float("nan"),
                float("nan"),
            )

        r_mask = (
            (self.avg_time >= -0.05)
            & (self.avg_time <= 0.07)
        )

        if not np.any(r_mask):
            return (
                float("nan"),
                float("nan"),
                float("nan"),
            )

        r_indices = np.where(r_mask)[0]
        local_r = r_indices[
            int(
                np.argmax(
                    beat[r_mask]
                )
            )
        ]
        r_amp = float(beat[local_r])

        s_end_time = min(
            0.14,
            float(self.avg_time[-1]),
        )
        s_mask = (
            (np.arange(len(beat)) >= local_r)
            & (self.avg_time <= s_end_time)
        )

        s_amp = (
            float(
                np.min(
                    beat[s_mask]
                )
            )
            if np.any(s_mask)
            else 0.0
        )

        net = r_amp + min(0.0, s_amp)
        return net, r_amp, s_amp

    def _compute_rs_and_mea(self):
        if self.avg_time.size == 0:
            self.rs_label.setText(
                "R−S construction: no average QRS available"
            )
            self.mea_label.setText(
                "MEA: unavailable"
            )
            return

        ni, _, _ = self._net_rs(self.avg_i)
        nii, _, _ = self._net_rs(self.avg_ii)
        niii, _, _ = self._net_rs(self.avg_iii)

        self.net_i = ni
        self.net_ii = nii
        self.net_iii = niii
        self.pred_ii = ni + niii

        residual = nii - self.pred_ii

        self.rs_label.setText(
            "Average QRS net R−S\n"
            f"I = {ni:+.1f} | III = {niii:+.1f}\n"
            f"I + III = {self.pred_ii:+.1f} | measured II = {nii:+.1f}\n"
            f"check residual = {residual:+.1f} ADC"
        )

        # Standard frontal-plane construction from the measured projections:
        # I = x
        # III = -0.5*x + sqrt(3)/2*y
        # where +y is inferior (+90°).
        x = ni
        y = (
            niii + 0.5 * ni
        ) / (
            math.sqrt(3.0) / 2.0
        )

        angle = math.degrees(
            math.atan2(y, x)
        )

        if angle > 180.0:
            angle -= 360.0

        if angle <= -180.0:
            angle += 360.0

        self.mea_angle = angle

        self.mea_label.setText(
            f"MEA / mean QRS axis\n"
            f"{angle:+.1f}°\n"
            "recording-level mean; stays fixed during animation"
        )

    def refresh_time_plots(self):
        if self.t.size == 0:
            return

        start = float(
            self.start_spin.value()
        )
        end = (
            start
            + float(
                self.window_spin.value()
            )
        )

        mask = (
            (self.t >= start)
            & (self.t <= end)
        )

        if np.count_nonzero(mask) < 5:
            return

        for p in (
            self.plot_i,
            self.plot_ii,
            self.plot_iii,
            self.plot_law,
        ):
            p.clear()

        self.plot_i.plot(
            self.t[mask],
            self.lead_i[mask],
            pen=pg.mkPen(
                self.c["emerald"],
                width=1.3,
            ),
        )

        self.plot_ii.plot(
            self.t[mask],
            self.lead_ii[mask],
            pen=pg.mkPen(
                self.c["cyan"],
                width=1.3,
            ),
        )

        self.plot_iii.plot(
            self.t[mask],
            self.lead_iii[mask],
            pen=pg.mkPen(
                self.c["magenta"],
                width=1.3,
            ),
        )

        pred = (
            self.lead_i
            + self.lead_iii
        )

        self.plot_law.plot(
            self.t[mask],
            self.lead_ii[mask],
            pen=pg.mkPen(
                self.c["cyan"],
                width=1.3,
            ),
        )

        self.plot_law.plot(
            self.t[mask],
            pred[mask],
            pen=pg.mkPen(
                self.c["gold"],
                width=1.5,
                style=Qt.DashLine,
            ),
        )

        legend_text = pg.TextItem(
            "cyan = measured Lead II   |   gold dashed = Lead I + Lead III",
            color=self.c["text_secondary"],
            anchor=(0, 0),
        )
        legend_text.setPos(
            start + 0.15,
            float(
                np.nanmax(
                    self.lead_ii[mask]
                )
            ),
        )
        self.plot_law.addItem(legend_text)

        for p in (
            self.plot_i,
            self.plot_ii,
            self.plot_iii,
            self.plot_law,
        ):
            p.setXRange(
                start,
                end,
                padding=0,
            )

    def refresh_vector_plot(self):
        self.stop_animation(
            restore_static=False
        )

        self._draw_hexaxis()
        self._draw_mea_arrow()

        if self.avg_time.size == 0:
            return

        qrs_mask = (
            (self.avg_time >= -0.08)
            & (self.avg_time <= 0.12)
        )

        vx = self.avg_vx[qrs_mask]
        vy = self.avg_vy[qrs_mask]

        mag = np.sqrt(
            vx * vx + vy * vy
        )

        scale = (
            float(
                np.percentile(
                    mag,
                    99,
                )
            )
            if mag.size
            else 1.0
        )

        if (
            not np.isfinite(scale)
            or scale <= 0
        ):
            scale = 1.0

        nx = vx / scale
        ny = vy / scale

        self.vector_plot.plot(
            nx,
            ny,
            pen=pg.mkPen(
                self.c["emerald"],
                width=2,
            ),
        )

        self._avg_anim_x = nx
        self._avg_anim_y = ny

        self.animation_status.setText(
            f"Animation: static average QRS | {len(self.beat_vectors)} beats available"
        )

    def animate_average_qrs(self):
        if (
            not hasattr(self, "_avg_anim_x")
            or len(self._avg_anim_x) == 0
        ):
            return

        self.stop_animation(
            restore_static=False
        )
        self._draw_hexaxis()
        self._draw_mea_arrow()

        self.anim_mode = "average"
        self.anim_index = 0

        self.anim_trail_item = self.vector_plot.plot(
            [],
            [],
            pen=pg.mkPen(
                self.c["emerald"],
                width=2,
            ),
        )

        self.anim_arrow_item = self.vector_plot.plot(
            [],
            [],
            pen=pg.mkPen(
                self.c["cyan"],
                width=4,
            ),
        )

        self.anim_tip_item = pg.ScatterPlotItem(
            [],
            [],
            size=10,
            brush=pg.mkBrush(
                self.c["cyan"]
            ),
            pen=pg.mkPen(
                self.c["cyan"]
            ),
        )
        self.vector_plot.addItem(
            self.anim_tip_item
        )

        self.animation_status.setText(
            "Animation: average QRS"
        )

        self.anim_timer.start(
            self._animation_interval_ms()
        )

    def animate_all_beats(self):
        if not self.beat_vectors:
            return

        self.stop_animation(
            restore_static=False
        )
        self._draw_hexaxis()
        self._draw_mea_arrow()

        self.anim_mode = "recording"
        self.anim_index = 0
        self.anim_beat_index = 0

        self._start_current_beat_item()

        self.animation_status.setText(
            f"Animation: beat 1/{len(self.beat_vectors)}"
        )

        self.anim_timer.start(
            self._animation_interval_ms()
        )

    def _start_current_beat_item(self):
        if (
            self.anim_beat_index
            >= len(self.beat_vectors)
        ):
            return

        color = self._beat_color(
            self.anim_beat_index,
            len(self.beat_vectors),
        )

        self.anim_trail_item = self.vector_plot.plot(
            [],
            [],
            pen=pg.mkPen(
                color,
                width=2.2,
            ),
        )

        self.anim_arrow_item = self.vector_plot.plot(
            [],
            [],
            pen=pg.mkPen(
                color,
                width=4,
            ),
        )

        self.anim_tip_item = pg.ScatterPlotItem(
            [],
            [],
            size=9,
            brush=pg.mkBrush(color),
            pen=pg.mkPen(color),
        )

        self.vector_plot.addItem(
            self.anim_tip_item
        )

    def _animation_tick(self):
        if self.anim_mode == "average":
            self._tick_average_animation()
            return

        if self.anim_mode == "recording":
            self._tick_recording_animation()
            return

        self.anim_timer.stop()

    def _tick_average_animation(self):
        x = self._avg_anim_x
        y = self._avg_anim_y

        if self.anim_index >= len(x):
            self.anim_timer.stop()
            self.anim_mode = "idle"
            self.animation_status.setText(
                "Animation: average QRS complete"
            )
            return

        upto = self.anim_index + 1

        self.anim_trail_item.setData(
            x[:upto],
            y[:upto],
        )

        self.anim_arrow_item.setData(
            [0, x[self.anim_index]],
            [0, y[self.anim_index]],
        )

        self.anim_tip_item.setData(
            [x[self.anim_index]],
            [y[self.anim_index]],
        )

        self.anim_index += 1

    def _tick_recording_animation(self):
        if (
            self.anim_beat_index
            >= len(self.beat_vectors)
        ):
            self.anim_timer.stop()
            self.anim_mode = "idle"
            self.animation_status.setText(
                f"Animation: complete | {len(self.beat_vectors)} beats plotted"
            )
            return

        beat = self.beat_vectors[
            self.anim_beat_index
        ]

        x = (
            beat["vx"]
            / self.beat_vector_scale
        )
        y = (
            beat["vy"]
            / self.beat_vector_scale
        )

        if self.anim_index >= len(x):
            # Leave the completed trail permanently on the hexaxis.
            try:
                self.vector_plot.removeItem(
                    self.anim_arrow_item
                )
                self.vector_plot.removeItem(
                    self.anim_tip_item
                )
            except Exception:
                pass

            self.anim_beat_index += 1
            self.anim_index = 0

            if (
                self.anim_beat_index
                >= len(self.beat_vectors)
            ):
                self.anim_timer.stop()
                self.anim_mode = "idle"
                self.animation_status.setText(
                    f"Animation: complete | {len(self.beat_vectors)} beats plotted"
                )
                return

            self._start_current_beat_item()

            next_beat = self.beat_vectors[
                self.anim_beat_index
            ]

            self.animation_status.setText(
                f"Animation: beat {self.anim_beat_index + 1}/{len(self.beat_vectors)}"
                f" | R={next_beat['r_time']:.3f} s"
            )
            return

        upto = self.anim_index + 1

        self.anim_trail_item.setData(
            x[:upto],
            y[:upto],
        )

        self.anim_arrow_item.setData(
            [0, x[self.anim_index]],
            [0, y[self.anim_index]],
        )

        self.anim_tip_item.setData(
            [x[self.anim_index]],
            [y[self.anim_index]],
        )

        self.animation_status.setText(
            f"Animation: beat {self.anim_beat_index + 1}/{len(self.beat_vectors)}"
            f" | R={beat['r_time']:.3f} s"
        )

        # Faster settings advance more than one source sample per timer tick.
        step = {
            "0.5×": 1,
            "1×": 2,
            "2×": 4,
            "4×": 8,
        }.get(
            self.speed_box.currentText(),
            4,
        )

        self.anim_index += step

    def stop_animation(self, restore_static=True):
        self.anim_timer.stop()
        self.anim_mode = "idle"
        self.anim_index = 0
        self.anim_beat_index = 0

        if restore_static and self.avg_time.size:
            self._draw_hexaxis()
            self._draw_mea_arrow()

            qrs_mask = (
                (self.avg_time >= -0.08)
                & (self.avg_time <= 0.12)
            )

            vx = self.avg_vx[qrs_mask]
            vy = self.avg_vy[qrs_mask]

            mag = np.sqrt(
                vx * vx + vy * vy
            )
            scale = (
                float(
                    np.percentile(
                        mag,
                        99,
                    )
                )
                if mag.size
                else 1.0
            )

            if (
                not np.isfinite(scale)
                or scale <= 0
            ):
                scale = 1.0

            self.vector_plot.plot(
                vx / scale,
                vy / scale,
                pen=pg.mkPen(
                    self.c["emerald"],
                    width=2,
                ),
            )

            self.animation_status.setText(
                "Animation: stopped"
            )
