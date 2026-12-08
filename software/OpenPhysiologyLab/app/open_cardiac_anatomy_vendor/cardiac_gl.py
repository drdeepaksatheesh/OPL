# app/open_cardiac_anatomy_vendor/cardiac_gl.py
"""Reusable OpenGL widgets for Open 4D Cardiac Anatomy.

Stage 1B-1 extraction:
The GL interaction widget and fast-updating mesh item are now independent of
the standalone CardiacAnatomyViewer application shell.
"""

from __future__ import annotations

import numpy as np
from PyQt5.QtCore import pyqtSignal

try:
    import pyqtgraph.opengl as gl
    from pyqtgraph.opengl.items.GLMeshItem import DirtyFlag as MeshDirtyFlag
except Exception:
    gl = None
    MeshDirtyFlag = None


if gl is not None:
    class AnatomicalGLViewWidget(gl.GLViewWidget):
        """Two-button camera navigation with explicit interaction signals."""

        cameraInteracted = pyqtSignal()
        fitRequested = pyqtSignal()

        def __init__(self, *args, **kwargs):
            # GLViewWidget.reset() creates either Euler keys or the quaternion
            # key according to rotationMethod. Changing opts after construction
            # leaves the widget without opts["rotation"], and an early Windows
            # paint event then fails before the atlas preset can repair it.
            kwargs.pop("rotationMethod", None)
            super().__init__(*args, rotationMethod="quaternion", **kwargs)

        def mouseMoveEvent(self, event):
            position = (
                event.position() if hasattr(event, "position") else event.localPos()
            )
            if not hasattr(self, "mousePos"):
                self.mousePos = position
            diff = position - self.mousePos
            self.mousePos = position

            buttons = event.buttons()
            if buttons:
                if buttons & 1:  # left
                    self.orbit(-diff.x(), diff.y())
                    self.cameraInteracted.emit()
                    event.accept()
                    return
                if buttons & 2 or buttons & 4:  # right / middle
                    self.pan(diff.x(), diff.y(), 0, relative="view-upright")
                    self.cameraInteracted.emit()
                    event.accept()
                    return
            super().mouseMoveEvent(event)

        def wheelEvent(self, event):
            super().wheelEvent(event)
            self.cameraInteracted.emit()

        def mouseDoubleClickEvent(self, event):
            if event.button() == 1:
                self.fitRequested.emit()
                event.accept()
                return
            super().mouseDoubleClickEvent(event)


    class DynamicMeshItem(gl.GLMeshItem):
        """GL mesh whose constant topology can receive position-only updates."""

        def __init__(self, *args, **kwargs):
            self._position_dirty = False
            super().__init__(*args, **kwargs)

        def set_vertexes_fast(self, vertices):
            """Change geometry positions without re-uploading faces or normals."""
            self.vertexes = np.ascontiguousarray(vertices, dtype=np.float32)
            self._position_dirty = True
            self.update()

        def parseMeshData(self):
            dirty = super().parseMeshData()
            if self._position_dirty:
                dirty |= MeshDirtyFlag.POSITION
                self._position_dirty = False
            return dirty
else:
    AnatomicalGLViewWidget = None
    DynamicMeshItem = None
