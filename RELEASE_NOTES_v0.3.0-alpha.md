# OpenPhysiologyLab v0.3.0-alpha (PHYSICON 2026 build)

This build gathers the three-lead ECG work and the cardiac-cycle visualisation
into one desktop environment, matching the PHYSICON 2026 abstract
*"Open Physiology Lab: an open-source educational platform from three-lead
electrocardiography to four-dimensional cardiac anatomy"*.

It stops at the cardiac-cycle visualisation (Wiggers chart). Later
experimental work, such as the Applied Experimental Physiology tab, is not
part of this build.

## Teaching path (visible tabs, in order)

| Tab | What the learner does |
| --- | --- |
| Setup | Chooses the ECG protocol, including simultaneous three-channel limb-axis ECG on NPG Lite. |
| Recorder | Records raw three-channel CSV with metadata and documented electrode polarity. Raw data are never overwritten. |
| ECG Calipers | Places P, QRS, J and T landmarks per beat and reads interval timing (ms) and amplitude from baseline. |
| Einthoven / Vector | Checks Einthoven's law (II ≈ I + III, with r, R² and residual), builds the average QRS and the mean QRS axis on the hexaxial reference, and animates beat vectors. |
| 6-Lead Explorer | Shows recorded I, II, III and the derived aVR, aVL, aVF with lead diagrams and formulas. |
| 4D Cardiac Anatomy | Plays open-data 3D cardiac anatomy through modelled cardiac-cycle phases, synchronised to reviewed R-R cycles of a recording. |
| Wiggers Chart | Cardiac Cycle Studio: 3D heart beside a synchronised Wiggers diagram (LV, aortic and LA pressure, LV volume, ECG, heart sounds) across the phases of the cycle. |
| RR Pairs, RR Triplets, RR / NN Table, Visual HRV | Earlier R-R and HRV teaching workflow, kept as before. |

## Added since v0.2.0-alpha

- Einthoven / Vector tab (`app/ecg_einthoven_vector_panel.py`).
- 6-Lead Explorer tab (`app/derived_six_lead_panel.py`).
- Wiggers Chart / Cardiac Cycle Studio v2 tab (`app/cardiac_cycle_studio_v2.py`).
- Rewritten ECG Calipers with per-beat landmark table, manual R override and R-peak detection.
- Three-channel ECG protocol and recorder support.
- Shared GL rendering helpers for the cardiac anatomy viewer
  (`cardiac_gl.py`, `cardiac_mesh_renderer.py`, `cardiac_viewport.py`,
  `hemodynamics_reference.py`).
- Bench tools for three-channel probing and Einthoven polarity checks
  (`probe_npg_three_channel.py`, `analyze_einthoven_three_lead.py`,
  `diagnose_einthoven_polarity.py`, `tools/`, `research_tools/`).

## Scientific boundary

ECG signals, R-peak timing and R-R intervals are measured. Augmented leads are
calculated from the recorded limb leads, not acquired. Mechanical phase
boundaries, valve states, pressures, volumes and wall motion are model-based
teaching representations, not subject-specific measurements.

OpenPhysiologyLab is for teaching and exploratory physiology. It is not a
diagnostic medical device.
