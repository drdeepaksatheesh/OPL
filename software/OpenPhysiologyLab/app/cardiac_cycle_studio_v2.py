from __future__ import annotations

"""OpenPhysiologyLab Cardiac Cycle Studio v2.1.

Performance-focused OPL-native cardiac cycle viewer:
- no hidden CardiacAnatomyViewer
- GL widget owned directly by this panel
- mesh objects created once; animation updates only vertex positions
- animation yields during mouse interaction
- playback timer sleeps while another OPL tab is active
- debounced resize fitting
- responsive split layout
- synchronized vector Wiggers diagram
"""

import math
import numpy as np

from PyQt5.QtCore import Qt, QElapsedTimer, QTimer, QRectF, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox,
    QSpinBox, QSlider, QSplitter, QFrame, QSizePolicy,
)

import pyqtgraph
import pyqtgraph.opengl as gl
try:
    from pyqtgraph.opengl import shaders as gl_shaders
except Exception:
    gl_shaders = None

from app.open_cardiac_anatomy_vendor.atlas import OpenHeartAtlasStudy
from app.open_cardiac_anatomy_vendor.cardiac_gl import DynamicMeshItem
from app.open_cardiac_anatomy_vendor.core import ANATOMY
from app.open_cardiac_anatomy_vendor.timing import (
    healthy_adult_cycle_timing,
    motion_phase_from_timing,
)

GOLD = "#D4AF37"
MUTED = "#8F96A6"
TEXT = "#F2F2F4"
CYAN = "#25D8FF"

EXTERNAL_LABELS = {1, 2, 3, 4, 6, 7, 8, 9, 10, 11, 17}
CHAMBER_GREAT_VESSEL_LABELS = {1, 2, 3, 4, 6, 7, 8, 9, 10}
CHAMBER_LABELS = {1, 2, 3, 4}
CORONARY_HIGHLIGHT_LABELS = set(EXTERNAL_LABELS)
WALL_LABELS = {1, 2, 5}
OVERVIEW_LABELS = set(ANATOMY) - {12, 13, 14, 15, 16}

PALETTE = {
    1: (0.82, 0.20, 0.22, 1.0),
    2: (0.72, 0.16, 0.19, 1.0),
    3: (0.70, 0.17, 0.22, 1.0),
    4: (0.63, 0.14, 0.20, 1.0),
    5: (0.76, 0.18, 0.20, 1.0),
    6: (0.94, 0.28, 0.24, 1.0),
    7: (0.28, 0.52, 0.86, 1.0),
    8: (0.22, 0.46, 0.78, 1.0),
    9: (0.22, 0.46, 0.78, 1.0),
    10: (0.55, 0.72, 0.94, 1.0),
    11: (1.00, 0.70, 0.08, 1.0),
    17: (0.20, 0.48, 0.92, 1.0),
}

CAMERAS = {
    "Anterior": (30.0, -45.0),
    "Posterior": (30.0, 135.0),
    "Left lateral": (30.0, 45.0),
    "Right lateral": (30.0, -135.0),
    "Superior": (89.0, -45.0),
    "Inferior": (-89.0, -45.0),
}


CAMERA_HEADLIGHT_SHADER = "opl_camera_headlight_v22"

def _register_camera_headlight_shader():
    """Camera-centred lighting copied from the user-validated OCA renderer."""
    if gl_shaders is None:
        return "shaded"
    if CAMERA_HEADLIGHT_SHADER in gl_shaders.ShaderProgram.names:
        return CAMERA_HEADLIGHT_SHADER

    modern = tuple(
        int(part) for part in pyqtgraph.__version__.split(".")[:2]
    ) >= (0, 14)

    if modern:
        vertex_source = """
            uniform mat4 u_mvp;
            uniform mat3 u_normal;
            attribute vec4 a_position;
            attribute vec3 a_normal;
            attribute vec4 a_color;
            varying vec4 v_color;
            varying vec3 v_normal;
            void main() {
                v_normal = normalize(u_normal * a_normal);
                v_color = a_color;
                gl_Position = u_mvp * a_position;
            }
        """
        fragment_source = """
            #ifdef GL_ES
            precision mediump float;
            #endif
            varying vec4 v_color;
            varying vec3 v_normal;
            void main() {
                float facing = abs(normalize(v_normal).z);
                float diffuse = 0.34 + 0.66 * pow(facing, 0.70);
                float rim = 0.05 * pow(1.0 - facing, 2.0);
                vec3 rgb = min(v_color.rgb * diffuse + vec3(rim), vec3(1.0));
                gl_FragColor = vec4(rgb, v_color.a);
            }
        """
    else:
        vertex_source = """
            varying vec3 normal;
            void main() {
                normal = normalize(gl_NormalMatrix * gl_Normal);
                gl_FrontColor = gl_Color;
                gl_BackColor = gl_Color;
                gl_Position = ftransform();
            }
        """
        fragment_source = """
            varying vec3 normal;
            void main() {
                float facing = abs(normalize(normal).z);
                float diffuse = 0.34 + 0.66 * pow(facing, 0.70);
                float rim = 0.05 * pow(1.0 - facing, 2.0);
                vec4 color = gl_Color;
                color.rgb = min(color.rgb * diffuse + vec3(rim), vec3(1.0));
                gl_FragColor = color;
            }
        """

    gl_shaders.ShaderProgram(
        CAMERA_HEADLIGHT_SHADER,
        [
            gl_shaders.VertexShader(vertex_source),
            gl_shaders.FragmentShader(fragment_source),
        ],
    )
    return CAMERA_HEADLIGHT_SHADER

MESH_SHADER = _register_camera_headlight_shader()

PHASE_COLORS = {
    "isovolumetric_contraction": "#8A6A1F",
    "rapid_ejection": "#B84747",
    "reduced_ejection": "#8F353D",
    "protodiastole": "#72507D",
    "isovolumetric_relaxation": "#52679A",
    "rapid_filling": "#247D89",
    "diastasis": "#2F6B55",
    "atrial_systole": "#885A91",
}


class StableGLView(gl.GLViewWidget):
    resetRequested = pyqtSignal()
    interactionStarted = pyqtSignal()
    interactionFinished = pyqtSignal()

    def mousePressEvent(self, event):
        self.interactionStarted.emit()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self.interactionFinished.emit()

    def wheelEvent(self, event):
        self.interactionStarted.emit()
        super().wheelEvent(event)
        self.interactionFinished.emit()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.resetRequested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class DirectAtlasViewport(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.study = OpenHeartAtlasStudy()
        self.phase = 0.0
        self.view_name = "External anatomy + coronaries"
        self.camera_name = "Anterior"

        self.mesh_items = {}
        self.topology_keys = {}
        self.bounds_cache = {}
        self.interacting = False

        self._resize_fit_timer = QTimer(self)
        self._resize_fit_timer.setSingleShot(True)
        self._resize_fit_timer.setInterval(150)
        self._resize_fit_timer.timeout.connect(self.reset_camera)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)

        self.gl_view = StableGLView(rotationMethod="euler")
        self.gl_view.setBackgroundColor("#020305")
        self.gl_view.resetRequested.connect(self.reset_camera)
        self.gl_view.interactionStarted.connect(self._interaction_started)
        self.gl_view.interactionFinished.connect(self._interaction_finished)
        lay.addWidget(self.gl_view)

        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self._render_phase(0.0)
        QTimer.singleShot(0, self.reset_camera)

    def visible_labels(self):
        if self.view_name == "Chambers + great vessels":
            return CHAMBER_GREAT_VESSEL_LABELS
        if self.view_name == "Four chambers":
            return CHAMBER_LABELS
        if self.view_name == "Coronaries highlighted":
            return CORONARY_HIGHLIGHT_LABELS
        if self.view_name == "Ventricles + myocardium":
            return WALL_LABELS
        if self.view_name == "Registered atlas overview":
            return OVERVIEW_LABELS
        return EXTERNAL_LABELS

    def set_view_name(self, name):
        self.view_name = str(name)
        self._render_phase(self.phase)
        self._resize_fit_timer.start()

    def set_camera_name(self, name):
        self.camera_name = str(name)
        self.reset_camera()

    def _interaction_started(self):
        self.interacting = True

    def _interaction_finished(self):
        self.interacting = False

    def _color(self, label):
        base = PALETTE.get(label)
        if base is None:
            r, g, b = ANATOMY[label].colour_rgb
            base = (r / 255.0, g / 255.0, b / 255.0, 1.0)

        if self.view_name == "Coronaries highlighted":
            if label == 11:
                return (1.0, 0.78, 0.05, 1.0)
            if label == 17:
                return (0.18, 0.55, 1.0, 1.0)
            return (
                0.46 * base[0],
                0.46 * base[1],
                0.46 * base[2],
                1.0,
            )

        return base

    def _render_phase(self, motion_phase):
        self.phase = float(motion_phase) % 1.0
        visible = self.visible_labels()
        active = set()

        for label in visible:
            mesh = self.study.mesh_for_phase(
                self.phase, label, source_faithful=False
            )
            if mesh is None:
                continue

            vertices, faces = mesh
            vertices = np.ascontiguousarray(vertices, dtype=np.float32)
            faces = np.ascontiguousarray(faces, dtype=np.uint32)
            topology_key = (len(vertices), len(faces))

            item = self.mesh_items.get(label)
            color = self._color(label)

            if item is None:
                meshdata = gl.MeshData(vertexes=vertices, faces=faces)
                item = DynamicMeshItem(
                    meshdata=meshdata,
                    color=color,
                    smooth=True,
                    computeNormals=True,
                    shader=MESH_SHADER,
                    drawEdges=False,
                )
                item.setGLOptions("opaque")
                self.gl_view.addItem(item)
                self.mesh_items[label] = item
                self.topology_keys[label] = topology_key

            elif (
                self.topology_keys.get(label) == topology_key
                and getattr(item, "vertexes", None) is not None
            ):
                item.opts["color"] = color
                item.set_vertexes_fast(vertices)

            else:
                meshdata = gl.MeshData(vertexes=vertices, faces=faces)
                item.setMeshData(
                    meshdata=meshdata,
                    color=color,
                    smooth=True,
                    computeNormals=True,
                    drawEdges=False,
                )
                self.topology_keys[label] = topology_key

            item.setVisible(True)
            active.add(label)

        for label, item in self.mesh_items.items():
            item.setVisible(label in active)

        self.gl_view.update()

    def set_time_phase(self, time_phase, timing):
        if self.interacting:
            return
        motion = motion_phase_from_timing(
            float(time_phase) % 1.0,
            timing,
            0.40,
        )
        self._render_phase(motion)

    def _bounds_for_current_view(self):
        labels = tuple(sorted(self.visible_labels()))
        cached = self.bounds_cache.get(labels)
        if cached is not None:
            return cached

        mins, maxs = [], []
        for label in labels:
            mesh = self.study.mesh_for_label(
                0, label, source_faithful=False
            )
            if mesh is None:
                continue
            v = np.asarray(mesh[0], dtype=float)
            mins.append(v.min(axis=0))
            maxs.append(v.max(axis=0))

        if not mins:
            return None

        result = (
            np.min(np.asarray(mins), axis=0),
            np.max(np.asarray(maxs), axis=0),
        )
        self.bounds_cache[labels] = result
        return result

    def reset_camera(self):
        bounds = self._bounds_for_current_view()
        if bounds is None:
            return

        minimum, maximum = bounds
        center = 0.5 * (minimum + maximum)
        radius = max(
            1.0,
            0.5 * float(np.linalg.norm(maximum - minimum)),
        )

        w = max(1.0, float(self.gl_view.width()))
        h = max(1.0, float(self.gl_view.height()))
        fov_x = math.radians(
            float(self.gl_view.opts.get("fov", 60.0))
        )
        tan_x = max(math.tan(fov_x * 0.5), 1e-4)
        tan_y = tan_x * h / w
        limiting = max(
            1e-4,
            min(math.atan(tan_x), math.atan(tan_y)),
        )
        distance = radius / math.sin(limiting) * 1.12

        self.gl_view.opts["center"].setX(float(center[0]))
        self.gl_view.opts["center"].setY(float(center[1]))
        self.gl_view.opts["center"].setZ(float(center[2]))

        elev, azim = CAMERAS.get(
            self.camera_name,
            CAMERAS["Anterior"],
        )
        self.gl_view.setCameraPosition(
            distance=float(distance),
            elevation=float(elev),
            azimuth=float(azim),
        )
        self.gl_view.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._resize_fit_timer.start()


def _smooth_interp(x, points):
    points = sorted((float(a), float(b)) for a, b in points)
    xs = np.asarray([p[0] for p in points])
    ys = np.asarray([p[1] for p in points])
    out = np.empty_like(x)

    for i, value in enumerate(x):
        if value <= xs[0]:
            out[i] = ys[0]
            continue
        if value >= xs[-1]:
            out[i] = ys[-1]
            continue

        j = int(np.searchsorted(xs, value, side="right") - 1)
        u = (value - xs[j]) / max(xs[j + 1] - xs[j], 1e-9)
        s = u * u * (3.0 - 2.0 * u)
        out[i] = ys[j] + (ys[j + 1] - ys[j]) * s

    return out


def wiggers_curves(timing, n=500):
    x = np.linspace(0.0, 1.0, n)

    def pf(key, loc=0.0):
        p = timing.phase_by_key(key)
        return (
            p.start_ms + loc * p.duration_ms
        ) / timing.cycle_ms

    re0 = pf("rapid_ejection")
    re45 = pf("rapid_ejection", 0.45)
    re90 = pf("rapid_ejection", 0.90)
    pro0 = pf("protodiastole")
    ivr0 = pf("isovolumetric_relaxation")
    rf0 = pf("rapid_filling")
    rf55 = pf("rapid_filling", 0.55)
    dia0 = pf("diastasis")
    at0 = pf("atrial_systole")
    at55 = pf("atrial_systole", 0.55)

    lv = _smooth_interp(
        x,
        [
            (0, 12), (0.45 * re0, 45), (re0, 82),
            (re45, 120), (re90, 112), (pro0, 96),
            (ivr0, 82), (rf0, 10), (rf55, 5),
            (dia0, 6), (at0, 7), (at55, 11), (1, 12),
        ],
    )
    ao = _smooth_interp(
        x,
        [
            (0, 80), (re0, 82), (re45, 120),
            (re90, 112), (pro0, 103), (ivr0 - 0.01, 96),
            (ivr0, 100), (ivr0 + 0.018, 94), (rf0, 90),
            (dia0, 86), (at0, 82), (1, 80),
        ],
    )
    la = _smooth_interp(
        x,
        [
            (0, 8), (0.03, 10), (re0, 6), (re45, 5),
            (pro0, 8), (ivr0, 11), (rf0, 10), (rf55, 5),
            (dia0, 6), (at0, 7), (at55, 12), (1, 8),
        ],
    )
    vol = _smooth_interp(
        x,
        [
            (0, 130), (re0, 130), (re45, 90),
            (re90, 55), (ivr0, 50), (rf0, 50),
            (rf55, 92), (dia0, 108), (at0, 112),
            (at55, 130), (1, 130),
        ],
    )

    ecg = np.zeros_like(x)

    def pulse(center, width, amp):
        nonlocal ecg
        ecg += amp * np.exp(
            -0.5 * ((x - center) / width) ** 2
        )

    pulse(max(0.0, at0 - 0.055), 0.010, 0.45)
    pulse(0.005, 0.004, -0.35)
    pulse(0.014, 0.003, 1.35)
    pulse(0.026, 0.005, -0.55)
    pulse(min(0.98, pro0 + 0.055), 0.018, 0.55)

    pcg = np.zeros_like(x)
    for center, amp in [
        (0.02, 1.0),
        (ivr0, 0.9),
        (rf0 + 0.05, 0.28),
    ]:
        env = np.exp(
            -0.5 * ((x - center) / 0.012) ** 2
        )
        pcg += (
            amp
            * env
            * np.sin(2 * np.pi * 140 * (x - center))
        )

    return {
        "x": x,
        "lv": lv,
        "ao": ao,
        "la": la,
        "vol": vol,
        "ecg": ecg,
        "pcg": pcg,
    }


class WiggersCanvas(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.timing = healthy_adult_cycle_timing(72)
        self.phase = 0.0
        self.curves = wiggers_curves(self.timing)
        self.setMinimumSize(320, 240)
        self.setSizePolicy(
            QSizePolicy.Expanding,
            QSizePolicy.Expanding,
        )

    def set_cycle(self, timing, phase):
        if abs(
            self.timing.cycle_ms - timing.cycle_ms
        ) > 0.5:
            self.timing = timing
            self.curves = wiggers_curves(timing)

        self.phase = float(phase) % 1.0
        self.update()

    def _path(self, rect, values, ymin, ymax):
        x = self.curves["x"]
        path = QPainterPath()

        for i, (fx, val) in enumerate(zip(x, values)):
            px = rect.left() + fx * rect.width()
            py = rect.bottom() - (
                (val - ymin) / max(ymax - ymin, 1e-9)
            ) * rect.height()

            if i == 0:
                path.moveTo(px, py)
            else:
                path.lineTo(px, py)

        return path

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(self.rect(), QColor("#030406"))

        full = self.rect().adjusted(42, 18, -14, -18)
        phase_h = max(28, int(full.height() * 0.11))
        pressure_h = int(full.height() * 0.38)
        volume_h = int(full.height() * 0.18)
        ecg_h = int(full.height() * 0.15)
        pcg_h = max(
            34,
            full.height()
            - phase_h
            - pressure_h
            - volume_h
            - ecg_h
            - 12,
        )

        y = full.top()
        phase_rect = QRectF(
            full.left(), y, full.width(), phase_h
        )
        y += phase_h + 3

        pr = QRectF(
            full.left(), y, full.width(), pressure_h
        )
        y += pressure_h + 3

        vr = QRectF(
            full.left(), y, full.width(), volume_h
        )
        y += volume_h + 3

        er = QRectF(
            full.left(), y, full.width(), ecg_h
        )
        y += ecg_h + 3

        sr = QRectF(
            full.left(), y, full.width(), pcg_h
        )

        p.setPen(
            QPen(QColor("#303744"), 1, Qt.DashLine)
        )
        for ph in self.timing.phases:
            xx = (
                full.left()
                + full.width()
                * ph.start_ms
                / self.timing.cycle_ms
            )
            p.drawLine(
                int(xx),
                int(phase_rect.bottom()),
                int(xx),
                int(sr.bottom()),
            )

        for ph in self.timing.phases:
            x0 = (
                phase_rect.left()
                + phase_rect.width()
                * ph.start_ms
                / self.timing.cycle_ms
            )
            x1 = (
                phase_rect.left()
                + phase_rect.width()
                * ph.end_ms
                / self.timing.cycle_ms
            )
            r = QRectF(
                x0,
                phase_rect.top(),
                max(1, x1 - x0),
                phase_rect.height(),
            )
            p.fillRect(
                r,
                QColor(
                    PHASE_COLORS.get(
                        ph.key,
                        "#303744",
                    )
                ),
            )

            p.setPen(QColor(TEXT))
            short = ph.name.replace(
                "Isovolumetric",
                "Iso.",
            )
            if (
                p.fontMetrics().horizontalAdvance(short)
                + 6
                < r.width()
            ):
                p.drawText(
                    r,
                    Qt.AlignCenter,
                    short,
                )

        p.setPen(QPen(QColor("#252A32"), 1))
        for i in range(5):
            yy = pr.top() + i * pr.height() / 4
            p.drawLine(
                int(pr.left()),
                int(yy),
                int(pr.right()),
                int(yy),
            )

        p.setPen(QPen(QColor("#B0B0B0"), 2))
        p.drawPath(
            self._path(
                pr,
                self.curves["ao"],
                0,
                140,
            )
        )

        p.setPen(QPen(QColor("#4D8CFF"), 2))
        p.drawPath(
            self._path(
                pr,
                self.curves["lv"],
                0,
                140,
            )
        )

        p.setPen(QPen(QColor("#D66FAF"), 2))
        p.drawPath(
            self._path(
                pr,
                self.curves["la"],
                0,
                140,
            )
        )

        p.setPen(QPen(QColor("#FF5A5A"), 2))
        p.drawPath(
            self._path(
                vr,
                self.curves["vol"],
                40,
                140,
            )
        )

        p.setPen(QPen(QColor("#89A8FF"), 2))
        p.drawPath(
            self._path(
                er,
                self.curves["ecg"],
                -0.8,
                1.6,
            )
        )

        p.setPen(QPen(QColor("#A0A0A0"), 1.5))
        p.drawPath(
            self._path(
                sr,
                self.curves["pcg"],
                -1.1,
                1.1,
            )
        )

        p.setPen(QColor("#C6CBD5"))
        p.drawText(
            2,
            int(pr.center().y()),
            "Pressure",
        )
        p.drawText(
            2,
            int(vr.center().y()),
            "Volume",
        )
        p.drawText(
            2,
            int(er.center().y()),
            "ECG",
        )
        p.drawText(
            2,
            int(sr.center().y()),
            "PCG",
        )

        p.setPen(QColor("#B0B0B0"))
        p.drawText(
            int(pr.right() - 120),
            int(pr.top() + 18),
            "Aortic pressure",
        )

        p.setPen(QColor("#4D8CFF"))
        p.drawText(
            int(pr.right() - 135),
            int(pr.top() + 38),
            "LV pressure",
        )

        p.setPen(QColor("#D66FAF"))
        p.drawText(
            int(pr.right() - 125),
            int(pr.top() + 58),
            "LA pressure",
        )

        p.setPen(QColor("#FF5A5A"))
        p.drawText(
            int(vr.right() - 120),
            int(vr.top() + 18),
            "LV volume",
        )

        xx = full.left() + self.phase * full.width()
        p.setPen(QPen(QColor(GOLD), 2))
        p.drawLine(
            int(xx),
            int(phase_rect.top()),
            int(xx),
            int(sr.bottom()),
        )


class CardiacCycleStudioV2(QWidget):
    """Dedicated Wiggers Chart tab.

    This tab intentionally contains no 3D renderer. 3D anatomy belongs to
    the separate 4D Cardiac Anatomy tab; this tab is reserved for Wiggers/
    hemodynamic teaching so the two systems cannot destabilize each other.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.phase = 0.0
        self.playing = False
        self.speed = 1.0
        self.hr = 72
        self.clock = QElapsedTimer()
        self.last_tick_ms = 0

        self._build_ui()

        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._tick)

        self._apply_cycle()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(4)

        title_row = QHBoxLayout()
        title = QLabel("Wiggers Chart")
        title.setStyleSheet(
            f"font-size:13px; font-weight:700; color:{GOLD};"
        )
        title_row.addWidget(title)

        subtitle = QLabel(
            "textbook cardiac-cycle physiology • reference curves • synchronized model clock"
        )
        subtitle.setStyleSheet(f"color:{MUTED};")
        title_row.addWidget(subtitle, 1)
        root.addLayout(title_row)

        controls = QHBoxLayout()

        self.play_btn = QPushButton("▶ Play")
        self.play_btn.clicked.connect(self._toggle)
        controls.addWidget(self.play_btn)

        controls.addWidget(QLabel("Heart rate"))
        self.hr_spin = QSpinBox()
        self.hr_spin.setRange(40, 140)
        self.hr_spin.setValue(72)
        self.hr_spin.setSuffix(" bpm")
        self.hr_spin.valueChanged.connect(self._hr_changed)
        controls.addWidget(self.hr_spin)

        controls.addWidget(QLabel("Speed"))
        self.speed_box = QComboBox()
        for text, value in (
            ("1×", 1.0),
            ("0.5×", 0.5),
            ("0.25×", 0.25),
            ("0.1×", 0.1),
        ):
            self.speed_box.addItem(text, value)
        self.speed_box.currentIndexChanged.connect(self._speed_changed)
        controls.addWidget(self.speed_box)

        reset = QPushButton("Reset cycle")
        reset.clicked.connect(self._reset_cycle)
        controls.addWidget(reset)

        controls.addStretch(1)

        boundary = QLabel(
            "Reference teaching model • not measured patient pressure/volume"
        )
        boundary.setStyleSheet(f"color:{MUTED};")
        controls.addWidget(boundary)

        root.addLayout(controls)

        frame = QFrame()
        frame.setObjectName("contentFrame")
        frame_layout = QVBoxLayout(frame)
        frame_layout.setContentsMargins(0, 0, 0, 0)
        frame_layout.setSpacing(2)

        header = QHBoxLayout()
        h = QLabel("Textbook-style Wiggers diagram")
        h.setStyleSheet(
            f"font-weight:700; color:{GOLD};"
        )
        header.addWidget(h)

        self.clock_label = QLabel()
        self.clock_label.setStyleSheet(f"color:{CYAN};")
        header.addWidget(self.clock_label, 0, Qt.AlignRight)
        frame_layout.addLayout(header)

        self.wiggers = WiggersCanvas()
        frame_layout.addWidget(self.wiggers, 1)

        root.addWidget(frame, 1)

        self.timeline = QSlider(Qt.Horizontal)
        self.timeline.setRange(0, 1000)
        self.timeline.valueChanged.connect(self._scrub)
        root.addWidget(self.timeline)

        self.status = QLabel()
        self.status.setStyleSheet(f"color:{CYAN};")
        root.addWidget(self.status)

    def _timing(self):
        return healthy_adult_cycle_timing(self.hr)

    def _apply_cycle(self):
        timing = self._timing()
        self.wiggers.set_cycle(timing, self.phase)

        self.timeline.blockSignals(True)
        self.timeline.setValue(int(round(self.phase * 1000)))
        self.timeline.blockSignals(False)

        phase_record, _ = timing.phase_at_fraction(self.phase)
        now_ms = self.phase * timing.cycle_ms

        self.clock_label.setText(
            f"{now_ms:.0f} / {timing.cycle_ms:.0f} ms"
        )
        self.status.setText(
            f"{phase_record.name} • "
            f"{now_ms:.0f}/{timing.cycle_ms:.0f} ms • "
            f"AV {phase_record.av_valves} • "
            f"semilunar {phase_record.semilunar_valves}"
        )

    def _toggle(self):
        self.playing = not self.playing
        self.play_btn.setText(
            "❚❚ Pause" if self.playing else "▶ Play"
        )

        if self.playing:
            self.clock.restart()
            self.last_tick_ms = 0
            if self.isVisible():
                self.timer.start()
        else:
            self.timer.stop()

    def _tick(self):
        elapsed = self.clock.elapsed()
        delta = max(0, elapsed - self.last_tick_ms)
        self.last_tick_ms = elapsed

        cycle_ms = max(1.0, self._timing().cycle_ms)
        self.phase = (
            self.phase + delta * self.speed / cycle_ms
        ) % 1.0
        self._apply_cycle()

    def _hr_changed(self, value):
        self.hr = int(value)
        self._apply_cycle()

    def _speed_changed(self):
        self.speed = float(
            self.speed_box.currentData() or 1.0
        )

    def _reset_cycle(self):
        self.phase = 0.0
        self._apply_cycle()

    def _scrub(self, value):
        self.phase = float(value) / 1000.0
        self._apply_cycle()

    def showEvent(self, event):
        super().showEvent(event)
        if self.playing:
            self.clock.restart()
            self.last_tick_ms = 0
            self.timer.start()

    def hideEvent(self, event):
        if self.timer.isActive():
            self.timer.stop()
        super().hideEvent(event)

    def set_external_theme(self, light_mode=False):
        pass
