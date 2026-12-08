# app/open_cardiac_anatomy_vendor/cardiac_mesh_renderer.py
"""Reusable mesh-render state for Open 4D Cardiac Anatomy.

Stage 1B-2:
- owns GL mesh items and mesh/normal caches
- owns topology keys and mesh centres
- performs the hot-path mesh update loop
- delegates view-specific policy (colour/opacity/cutaway/presets) to the host

This keeps the proven visual policy intact while physically moving renderer state
and the mesh update path out of the standalone CardiacAnatomyViewer class.
"""

from __future__ import annotations

import numpy as np

try:
    import pyqtgraph.opengl as gl
except Exception:
    gl = None

from .cardiac_gl import DynamicMeshItem
from .core import ANATOMY, MissingImagingDependency
from .timing import valve_open_fraction


class CardiacMeshRenderer:
    def __init__(self, host, mesh_shader="shaded", depth_glass_shader="shaded"):
        self.host = host
        self.mesh_shader = str(mesh_shader)
        self.depth_glass_shader = str(depth_glass_shader)
        self.suspended = False
        self.mesh_items = {}
        self.mesh_topology_keys = {}
        self.mesh_centres = {}
        self.mesh_cache = {}
        self.normal_cache = {}
        self.study_revision = 0

    def clear_from_view(self):
        view = getattr(self.host, "gl_view", None)
        for item in list(self.mesh_items.values()):
            if view is not None:
                try:
                    view.removeItem(item)
                except Exception:
                    pass
        self.mesh_items.clear()
        self.mesh_topology_keys.clear()
        self.mesh_centres.clear()

    def rebuild_scene_items(self):
        """Discard GL items/cache so the host can recreate them in a fresh context."""
        self.clear_from_view()
        self.invalidate()

    def invalidate(self):
        self.study_revision += 1
        self.mesh_cache.clear()
        self.normal_cache.clear()

    def reset_for_new_study(self):
        self.invalidate()
        self.clear_from_view()

    def mesh_data_with_cached_normals(self, vertices, faces, normal_key):
        if gl is None:
            return None
        mesh_data = gl.MeshData(vertexes=vertices, faces=faces)
        normals = self.normal_cache.get(normal_key)
        if normals is None or len(normals) != len(vertices):
            normals = np.asarray(mesh_data.vertexNormals(), dtype=np.float32)
            self.normal_cache[normal_key] = normals
        else:
            # Topology is constant across the atlas cycle. Reusing reference
            # normals preserves the existing fast playback behaviour.
            mesh_data._vertexNormals = normals
        return mesh_data

    def render(self, frame_index=None, phase=None, time_phase=None):
        if self.suspended:
            return
        host = self.host
        study = getattr(host, "study", None)
        view = getattr(host, "gl_view", None)
        if study is None or view is None or gl is None:
            return

        source_mode = host._source_motion_mode() and getattr(
            study, "is_open_heart_atlas", False
        )

        active_labels = set()

        try:
            for label, _definition in ANATOMY.items():
                if not host.chamber_checks[label].isChecked():
                    continue

                label_source_mode = source_mode or (
                    getattr(study, "is_open_heart_atlas", False)
                    and host._source_motion_for_label(label)
                )

                if phase is not None and hasattr(study, "mesh_for_phase"):
                    mesh = study.mesh_for_phase(
                        phase, label, source_faithful=label_source_mode
                    )
                else:
                    key = (
                        self.study_revision,
                        int(frame_index),
                        label,
                        label_source_mode,
                    )
                    if key not in self.mesh_cache:
                        if getattr(study, "is_open_heart_atlas", False):
                            self.mesh_cache[key] = study.mesh_for_label(
                                int(frame_index),
                                label,
                                source_faithful=label_source_mode,
                            )
                        else:
                            self.mesh_cache[key] = study.mesh_for_label(
                                int(frame_index), label
                            )
                    mesh = self.mesh_cache[key]

                if mesh is None:
                    continue

                vertices, faces = mesh
                vertices = np.asarray(vertices, dtype=np.float32)

                if (
                    time_phase is not None
                    and not label_source_mode
                    and label in {12, 13, 14, 15}
                    and host._procedural_valve_overlay_enabled()
                ):
                    overlay_rate = int(
                        round(
                            np.clip(
                                host._current_timing().heart_rate_bpm,
                                host.MIN_SUPPORTED_HEART_RATE
                                if hasattr(host, "MIN_SUPPORTED_HEART_RATE")
                                else 40,
                                host.MAX_SUPPORTED_HEART_RATE
                                if hasattr(host, "MAX_SUPPORTED_HEART_RATE")
                                else 140,
                            )
                        )
                    )
                    opening = valve_open_fraction(
                        label, time_phase, overlay_rate
                    )
                    if (
                        phase is not None
                        and hasattr(study, "procedural_valve_mesh")
                    ):
                        vertices, faces = study.procedural_valve_mesh(
                            label, phase, opening, current_vertices=vertices
                        )
                    elif hasattr(study, "animate_valve_vertices"):
                        vertices = study.animate_valve_vertices(
                            label, vertices, opening
                        )

                faces = host._cutaway_faces(
                    vertices, faces, label, label_source_mode
                )
                if not len(faces):
                    continue

                red, green, blue = host._colour_for_label(label)
                opacity = host._opacity_for_label(label)

                topology_frame = (
                    None
                    if getattr(study, "is_open_heart_atlas", False)
                    else int(frame_index)
                )
                normal_key = (
                    self.study_revision,
                    label,
                    label_source_mode,
                    host.cutaway_slider.value(),
                    topology_frame,
                )
                topology_key = normal_key + (len(vertices), len(faces))

                item = self.mesh_items.get(label)
                if item is None:
                    mesh_data = self.mesh_data_with_cached_normals(
                        vertices, faces, normal_key
                    )
                    item = DynamicMeshItem(
                        meshdata=mesh_data,
                        color=(red, green, blue, opacity),
                        smooth=True,
                        computeNormals=True,
                        shader=self.mesh_shader,
                        drawEdges=False,
                    )
                    view.addItem(item)
                    self.mesh_items[label] = item
                    self.mesh_topology_keys[label] = topology_key
                else:
                    # Stability contract: do not mutate GLMeshItem.vertexes
                    # directly. Rebuild MeshData so pyqtgraph owns coherent
                    # CPU/GPU buffers even after many animation frames and
                    # QTabWidget hide/show transitions.
                    mesh_data = self.mesh_data_with_cached_normals(
                        vertices, faces, normal_key
                    )
                    item.setMeshData(
                        meshdata=mesh_data,
                        color=(red, green, blue, opacity),
                        smooth=True,
                        computeNormals=True,
                        drawEdges=False,
                    )
                    self.mesh_topology_keys[label] = topology_key

                self.mesh_centres[label] = 0.5 * (
                    np.asarray(vertices).min(axis=0)
                    + np.asarray(vertices).max(axis=0)
                )

                desired_shader = (
                    self.depth_glass_shader
                    if host._uses_depth_cued_transparency(opacity)
                    else self.mesh_shader
                )
                if item.opts.get("shader") != desired_shader:
                    item.setShader(desired_shader)

                host._apply_mesh_render_state(item, label, opacity)
                item.setVisible(True)
                active_labels.add(label)

            for label, item in self.mesh_items.items():
                if label not in active_labels:
                    item.setVisible(False)

            host._update_transparent_draw_order()
            view.update()

        except MissingImagingDependency as exc:
            if hasattr(host, "status_label"):
                host.status_label.setText(str(exc))
        except Exception as exc:
            if hasattr(host, "status_label"):
                host.status_label.setText(
                    f"3D surface could not be regenerated: {exc}"
                )
