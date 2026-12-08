# app/open_cardiac_anatomy_vendor/cardiac_viewport.py
"""Reusable OCA host boundary for OpenPhysiologyLab and future shells.

Stage 1B-3:
- OPL uses an explicit view/camera/playback API.
- OPL no longer manipulates the hidden backend's Qt controls directly.
- The proven CardiacAnatomyViewer remains the temporary backend while renderer
  extraction continues.
"""

from __future__ import annotations

from PyQt5.QtWidgets import QWidget
from PyQt5.QtGui import QQuaternion, QVector3D

from .viewer import CardiacAnatomyViewer
from .cardiac_gl import AnatomicalGLViewWidget


class CardiacViewportBridge(QWidget):
    """Stable host API around the current proven OCA backend."""

    VIEW_PRESETS = (
        ("External anatomy + coronaries", "External anatomy + coronaries"),
        ("Ventricular walls + myocardium", "Ventricular walls + myocardium"),
        ("Four chambers", "Four chambers (ventricles emphasized)"),
        ("Valve orifices", "Valve orifices (registration audit)"),
        ("Coronary circulation", "Coronary circulation"),
        ("Source-motion surfaces", "FAU source-motion surfaces (layered)"),
        ("Registered atlas overview", "Registered atlas overview (unfitted valves hidden)"),
    )

    CAMERA_PRESETS = (
        "Free rotation", "Anterior", "Posterior", "Left lateral",
        "Right lateral", "Superior", "Inferior",
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self._backend = CardiacAnatomyViewer(self)
        # OPL requires a deterministic teaching camera. A personal opening
        # rotation saved by the standalone OCA app must not leak into OPL.
        self._backend._opl_force_builtin_camera = True
        self._backend.hide()
        self.hide()

        # OPL_GL_OWNERSHIP_V04
        # Create a fresh GL canvas for OPL instead of reparenting the one
        # created inside the hidden standalone viewer.
        self._install_host_native_gl_view()

    def _install_host_native_gl_view(self):
        backend = self._backend
        old_view = getattr(backend, "gl_view", None)

        if old_view is not None:
            try:
                old_parent = old_view.parentWidget()
                if old_parent is not None and old_parent.layout() is not None:
                    old_parent.layout().removeWidget(old_view)
            except Exception:
                pass
            try:
                old_view.hide()
                old_view.setParent(None)
                old_view.deleteLater()
            except Exception:
                pass

        if AnatomicalGLViewWidget is None:
            backend.gl_view = None
            return

        view = AnatomicalGLViewWidget()
        view.setBackgroundColor("#030406")
        view.opts["distance"] = 260
        view.cameraInteracted.connect(backend._camera_interacted)
        view.fitRequested.connect(backend.reset_view)

        backend.gl_view = view

        renderer = getattr(backend, "_mesh_renderer", None)
        if renderer is not None:
            renderer.clear_from_view()

    @property
    def gl_view(self):
        return getattr(self._backend, "gl_view", None)

    @property
    def ecg_trace(self):
        return getattr(self._backend, "ecg_trace", None)

    @property
    def ecg_recording(self):
        return getattr(self._backend, "ecg_recording", None)

    @ecg_recording.setter
    def ecg_recording(self, value):
        setattr(self._backend, "ecg_recording", value)

    def available_view_names(self):
        return tuple(display for display, _ in self.VIEW_PRESETS)

    def available_camera_names(self):
        return tuple(self.CAMERA_PRESETS)

    def set_view_index(self, index: int):
        index = max(0, min(int(index), len(self.VIEW_PRESETS) - 1))
        return self.set_view_name(self.VIEW_PRESETS[index][0])

    def set_view_name(self, display_name: str):
        mapping = dict(self.VIEW_PRESETS)
        backend_name = mapping.get(str(display_name), str(display_name))
        combo = self._backend.view_mode_combo
        index = combo.findText(backend_name)
        if index < 0:
            raise ValueError(f"Unknown cardiac view preset: {display_name}")
        combo.setCurrentIndex(index)

    def current_view_name(self):
        backend_name = str(self._backend.view_mode_combo.currentText())
        reverse = {backend: display for display, backend in self.VIEW_PRESETS}
        return reverse.get(backend_name, backend_name)

    def set_orientation(self, text: str):
        text = str(text)
        if text not in self.CAMERA_PRESETS:
            raise ValueError(f"Unknown anatomical camera: {text}")
        self._backend.orientation_combo.setCurrentText(text)

    def current_orientation(self):
        return str(self._backend.orientation_combo.currentText())

    def fit_view(self):
        return self._backend.reset_view()

    def refresh_view(self):
        """Re-render the current phase without changing the user's view preset."""
        backend = self._backend
        if getattr(backend, "study", None) is None:
            return
        phase = float(getattr(backend, "_playback_phase", 0.0)) % 1.0
        try:
            backend._set_phase(phase, restart_clock=False)
        finally:
            view = getattr(backend, "gl_view", None)
            if view is not None:
                view.update()

    def set_rendering_suspended(self, suspended: bool):
        """Prevent OpenGL mesh updates while the host tab is hidden."""
        renderer = getattr(self._backend, "_mesh_renderer", None)
        if renderer is not None:
            renderer.suspended = bool(suspended)

    def capture_camera_state(self):
        view = self.gl_view
        if view is None:
            return None
        try:
            centre = view.opts.get("center")
            rotation = view.opts.get("rotation")
            return {
                "center": (
                    float(centre.x()), float(centre.y()), float(centre.z())
                ) if centre is not None else None,
                "distance": float(view.opts.get("distance", 260.0)),
                "fov": float(view.opts.get("fov", 60.0)),
                "rotation": (
                    float(rotation.scalar()),
                    float(rotation.x()),
                    float(rotation.y()),
                    float(rotation.z()),
                ) if rotation is not None else None,
            }
        except Exception:
            return None

    def restore_camera_state(self, state):
        if not state or self.gl_view is None:
            return False
        try:
            cx = state.get("center")
            qr = state.get("rotation")
            if cx is not None:
                self.gl_view.opts["center"] = QVector3D(*cx)
            self.gl_view.opts["fov"] = float(state.get("fov", 60.0))
            rotation = QQuaternion(*qr) if qr is not None else None
            self.gl_view.setCameraPosition(
                distance=float(state.get("distance", 260.0)),
                rotation=rotation,
            )
            self._backend._update_transparent_draw_order()
            self.gl_view.update()
            return True
        except Exception:
            return False

    def rebuild_gl_scene(self, preserve_camera=True):
        """Recreate all GL mesh items after a hidden-tab/context transition."""
        backend = self._backend
        if getattr(backend, "study", None) is None:
            return

        view = getattr(backend, "gl_view", None)
        if view is None:
            return

        camera = None
        if preserve_camera:
            try:
                camera = {
                    "center": view.opts.get("center"),
                    "distance": float(view.opts.get("distance", 260.0)),
                    "rotation": view.opts.get("rotation"),
                    "fov": float(view.opts.get("fov", 60.0)),
                }
            except Exception:
                camera = None

        renderer = getattr(backend, "_mesh_renderer", None)
        if renderer is not None:
            renderer.rebuild_scene_items()

        phase = float(getattr(backend, "_playback_phase", 0.0)) % 1.0
        backend._set_phase(phase, restart_clock=False)

        if camera:
            try:
                if camera["center"] is not None:
                    view.opts["center"] = camera["center"]
                view.opts["fov"] = camera["fov"]
                view.setCameraPosition(
                    distance=camera["distance"],
                    rotation=camera["rotation"],
                )
            except Exception:
                pass

        try:
            view.update()
            view.repaint()
        except Exception:
            pass

    def reset_visual_view(self):
        """Restore the known-good teaching view and force a fresh render."""
        backend = self._backend
        backend.view_mode_combo.setCurrentText("External anatomy + coronaries")
        backend.orientation_combo.blockSignals(True)
        backend.orientation_combo.setCurrentText("Anterior")
        backend.orientation_combo.blockSignals(False)
        backend.set_anatomical_view("Anterior")
        backend.reset_view()
        self.refresh_view()

    def toggle_playback(self):
        return self._backend.toggle_playback()

    def set_heart_rate(self, bpm: int):
        self._backend.heart_rate_spin.setValue(int(bpm))
        return self._backend._playback_rate_changed()

    def set_playback_speed(self, speed: float):
        combo = self._backend.playback_speed_combo
        best = min(
            range(combo.count()),
            key=lambda i: abs(float(combo.itemData(i)) - float(speed)),
        )
        combo.setCurrentIndex(best)

    def jump_phase(self, direction: int):
        return self._backend._jump_relative_phase(int(direction))

    def step_time_ms(self, delta_ms: float):
        return self._backend._step_time_ms(float(delta_ms))

    def set_timeline_value(self, value: int):
        return self._backend._timeline_changed(int(value))

    def load_ecg(self):
        return self._backend.load_ecg()

    def review_ecg_peaks(self):
        return self._backend.review_ecg_peaks()

    def clear_ecg_gating(self):
        return self._backend.clear_ecg_gating()

    def playback_active(self) -> bool:
        return bool(self._backend._timer.isActive())

    def playback_phase(self) -> float:
        return float(getattr(self._backend, "_playback_phase", 0.0)) % 1.0

    def playback_beat_index(self) -> int:
        return int(getattr(self._backend, "_playback_beat_index", 0))

    def current_timing(self):
        return self._backend._current_timing()

    def sequence_durations_ms(self):
        return self._backend._sequence_durations_ms()

    def beat_sequence_count(self) -> int:
        return int(self._backend._beat_sequence_count())

    def ecg_gating_active(self) -> bool:
        return bool(self._backend._ecg_gating_active())


    # ----- embeddable widget ownership -----
    def take_gl_view(self, new_parent=None):
        """Attach the host-native GL canvas to its OPL viewport."""
        view = self.gl_view
        if view is None:
            return None
        if new_parent is not None and view.parentWidget() is not new_parent:
            view.setParent(new_parent)
        return view

    def take_ecg_trace(self, new_parent=None):
        """Transfer the proven ECG strip to a host-owned parent."""
        trace = self.ecg_trace
        if trace is None:
            return None
        try:
            parent = trace.parentWidget()
            if parent is not None and parent.layout() is not None:
                parent.layout().removeWidget(trace)
        except Exception:
            pass
        if new_parent is not None:
            trace.setParent(new_parent)
        return trace

    def __getattr__(self, name):
        backend = self.__dict__.get("_backend")
        if backend is not None and hasattr(backend, name):
            return getattr(backend, name)
        raise AttributeError(name)
