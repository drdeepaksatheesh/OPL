from __future__ import annotations

import csv
import html
import json
import os
import sys
import zipfile
from datetime import datetime
from pathlib import Path

import numpy as np

# Make OpenPhysiologyLab importable when launched from research_tools/.
APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

try:
    from app.ecg_core.io import load_ecg_csv, choose_default_channel_name
    from app.ecg_core.filters import ecg_review_filter
    from app.ecg_core.r_detection import (
        detect_r_peaks_calipers_style,
        complete_complex_peaks,
    )
except Exception as exc:
    raise SystemExit(
        "Could not import the current OPL ECG core. "
        "Run this tool from the OpenPhysiologyLab research copy.\n"
        f"Import error: {exc}"
    )

try:
    from scipy.signal import butter, sosfiltfilt, sosfreqz
except Exception as exc:
    raise SystemExit(f"SciPy is required for the morphology audit: {exc}")

try:
    import matplotlib.pyplot as plt
except Exception as exc:
    raise SystemExit(f"Matplotlib is required for the morphology audit: {exc}")

try:
    from PyQt5.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox
except Exception as exc:
    raise SystemExit(f"PyQt5 is required for the morphology audit file picker: {exc}")

AUDIT_VERSION = "1.0"
FILTER_ORDER = 4
PRE_R_S = 0.25
POST_R_S = 0.55
BASELINE_START_S = -0.25
BASELINE_END_S = -0.20


def finite_signal(x):
    y = np.asarray(x, dtype=float).copy()
    good = np.isfinite(y)
    if not good.any():
        raise ValueError("Selected channel contains no finite samples.")
    if not good.all():
        y[~good] = np.nanmedian(y[good])
    return y


def read_metadata(raw_path: Path) -> dict:
    p = raw_path.parent / "metadata.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def read_named_columns(raw_path: Path):
    """Read only timing/integrity columns from OPL raw.csv."""
    wanted = {"sample", "segment_id", "time_us", "pc_time_s", "sample_time_s"}
    columns = {k: [] for k in wanted}
    try:
        with raw_path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames:
                return {}
            actual = {name.strip(): name for name in reader.fieldnames}
            for row in reader:
                for key in wanted:
                    source = actual.get(key)
                    if source is None:
                        continue
                    text = str(row.get(source, "")).strip()
                    try:
                        columns[key].append(float(text))
                    except Exception:
                        columns[key].append(np.nan)
    except Exception:
        return {}
    return {k: np.asarray(v, dtype=float) for k, v in columns.items() if len(v) > 0}


def median_positive_diff(x):
    a = np.asarray(x, dtype=float)
    if len(a) < 2:
        return np.nan
    d = np.diff(a)
    d = d[np.isfinite(d) & (d > 0)]
    return float(np.median(d)) if len(d) else np.nan


def same_segment_mask(columns, n_diffs):
    seg = columns.get("segment_id")
    if seg is None or len(seg) < n_diffs + 1:
        return np.ones(n_diffs, dtype=bool)
    s = np.asarray(seg, dtype=float)
    return np.isfinite(s[:-1]) & np.isfinite(s[1:]) & (s[:-1] == s[1:])


def integrity_summary(metadata: dict, columns: dict, n: int):
    out = {
        "sample_count_rows": int(n),
        "metadata_integrity_status": metadata.get("integrity_status", ""),
        "metadata_missing_sample_estimate": metadata.get(
            "missing_sample_count_estimate_segment_aware", ""
        ),
    }

    fs_meta = None
    for key in (
        "sample_rate_target_hz",
        "target_sample_rate_hz",
        "sample_rate_hz",
        "fs_hz",
    ):
        try:
            value = float(metadata.get(key))
            if np.isfinite(value) and 20.0 <= value <= 10000.0:
                fs_meta = value
                out["metadata_sample_rate_key"] = key
                out["metadata_sample_rate_hz"] = value
                break
        except Exception:
            pass

    sample = columns.get("sample")
    missing = None
    resets = None
    if sample is not None and len(sample) >= 2:
        d = np.diff(sample)
        same = same_segment_mask(columns, len(d))
        d = d[same & np.isfinite(d)]
        if len(d):
            missing = int(np.sum(np.maximum(d - 1.0, 0.0)))
            resets = int(np.sum(d <= 0))
            out["sample_counter_missing_estimate"] = missing
            out["sample_counter_nonforward_steps"] = resets

    device_fs = None
    device_span = None
    time_us = columns.get("time_us")
    if time_us is not None and len(time_us) >= 2:
        d = np.diff(time_us)
        same = same_segment_mask(columns, len(d))
        d = d[same & np.isfinite(d) & (d > 0)]
        if len(d):
            med = float(np.median(d))
            device_fs = 1_000_000.0 / med
            out["device_time_median_sample_rate_hz"] = device_fs
        finite = time_us[np.isfinite(time_us)]
        if len(finite) >= 2:
            device_span = float((finite[-1] - finite[0]) / 1_000_000.0)
            out["device_time_span_s"] = device_span

    sample_time_fs = None
    sample_time = columns.get("sample_time_s")
    if sample_time is not None and len(sample_time) >= 2:
        med = median_positive_diff(sample_time)
        if np.isfinite(med) and med > 0:
            sample_time_fs = 1.0 / med
            out["sample_time_median_sample_rate_hz"] = sample_time_fs

    pc_span = None
    pc = columns.get("pc_time_s")
    if pc is not None and len(pc) >= 2:
        med = median_positive_diff(pc)
        if np.isfinite(med) and med > 0:
            out["pc_time_median_sample_rate_hz"] = 1.0 / med
        finite = pc[np.isfinite(pc)]
        if len(finite) >= 2:
            pc_span = float(finite[-1] - finite[0])
            out["pc_time_span_s"] = pc_span

    if device_span is not None and pc_span is not None:
        out["pc_minus_device_span_s"] = pc_span - device_span

    # Canonical sampling rate for this audit: metadata target first, then
    # device clock, then sample_time_s, then 500 Hz fallback.
    if fs_meta is not None:
        fs = fs_meta
        source = "metadata target sample rate"
    elif device_fs is not None and 20.0 <= device_fs <= 10000.0:
        fs = device_fs
        source = "device time_us median interval"
    elif sample_time_fs is not None and 20.0 <= sample_time_fs <= 10000.0:
        fs = sample_time_fs
        source = "sample_time_s median interval"
    else:
        fs = 500.0
        source = "fallback 500 Hz"

    out["audit_sampling_rate_hz"] = float(fs)
    out["audit_sampling_rate_source"] = source
    out["expected_duration_from_rows_s"] = float(n / fs)

    reasons = []
    if missing is not None and missing > 0:
        reasons.append(f"{missing} missing sample(s) estimated from the sample counter")
    if resets is not None and resets > 0:
        reasons.append(f"{resets} non-forward sample-counter step(s) within a segment")

    if reasons:
        out["morphology_audit_suitability"] = "WARNING"
        out["morphology_audit_suitability_reason"] = "; ".join(reasons)
    else:
        out["morphology_audit_suitability"] = "PASS"
        out["morphology_audit_suitability_reason"] = (
            "No sample-counter loss detected in available integrity columns."
        )

    return out, float(fs)


def sos_lowpass(signal, cutoff_hz, fs):
    sos = butter(FILTER_ORDER, cutoff_hz, btype="lowpass", fs=fs, output="sos")
    return sosfiltfilt(sos, finite_signal(signal))


def sos_bandpass(signal, low_hz, high_hz, fs):
    sos = butter(
        FILTER_ORDER, [low_hz, high_hz], btype="bandpass", fs=fs, output="sos"
    )
    return sosfiltfilt(sos, finite_signal(signal))


def extract_beats(signal, peaks, fs):
    y = np.asarray(signal, dtype=float)
    pre = int(round(PRE_R_S * fs))
    post = int(round(POST_R_S * fs))
    width = pre + post + 1
    beats = []
    kept = []
    for p in np.asarray(peaks, dtype=int):
        a = int(p) - pre
        b = int(p) + post + 1
        if a < 0 or b > len(y):
            continue
        beat = np.asarray(y[a:b], dtype=float)
        if len(beat) == width:
            beats.append(beat)
            kept.append(int(p))
    if not beats:
        raise ValueError("No complete R-centred beats could be extracted.")
    return np.vstack(beats), np.asarray(kept, dtype=int), pre, post


def baseline_align(beats, rel_t):
    mask = (rel_t >= BASELINE_START_S) & (rel_t <= BASELINE_END_S)
    if np.sum(mask) < 2:
        raise ValueError("Baseline-alignment window is too short for this sampling rate.")
    baseline = np.nanmedian(beats[:, mask], axis=1, keepdims=True)
    return beats - baseline


def regional_metrics(rel_t, raw_mean, condition_mean):
    # Engineering localization windows only; not clinical fiducial labels.
    windows = {
        "pre_R_slow": (-0.20, -0.05),
        "QRS_neighbourhood": (-0.05, 0.08),
        "early_post_QRS": (0.08, 0.20),
        "T_region": (0.20, 0.45),
        "late_post_T": (0.45, 0.55),
        "whole_beat": (-0.25, 0.55),
    }
    full_pp = float(np.nanpercentile(raw_mean, 99) - np.nanpercentile(raw_mean, 1))
    if not np.isfinite(full_pp) or full_pp <= 0:
        full_pp = 1.0
    rows = []
    for name, (a, b) in windows.items():
        mask = (rel_t >= a) & (rel_t <= b)
        if np.sum(mask) < 2:
            continue
        r = raw_mean[mask]
        c = condition_mean[mask]
        diff = c - r
        rms = float(np.sqrt(np.nanmean(diff ** 2)))
        max_abs = float(np.nanmax(np.abs(diff)))
        corr = np.nan
        if np.nanstd(r) > 0 and np.nanstd(c) > 0:
            corr = float(np.corrcoef(r, c)[0, 1])
        rows.append({
            "region": name,
            "start_ms": a * 1000.0,
            "end_ms": b * 1000.0,
            "rms_difference_raw_units": rms,
            "rms_difference_pct_raw_fullbeat_pp": 100.0 * rms / full_pp,
            "max_abs_difference_raw_units": max_abs,
            "correlation_with_raw": corr,
        })
    return rows


def write_csv(path: Path, fieldnames, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for row in rows:
            w.writerow(row)


def slug(name):
    return (
        name.lower().replace(" ", "_").replace("â€“", "-").replace("â€”", "-")
        .replace("/", "_").replace(".", "p")
    )


def frequency_response_sos(kind, fs):
    if kind == "lp40":
        sos = butter(FILTER_ORDER, 40.0, btype="lowpass", fs=fs, output="sos")
    elif kind == "bp005":
        sos = butter(FILTER_ORDER, [0.05, 40.0], btype="bandpass", fs=fs, output="sos")
    elif kind == "bp05":
        sos = butter(FILTER_ORDER, [0.5, 40.0], btype="bandpass", fs=fs, output="sos")
    elif kind == "bp5":
        sos = butter(FILTER_ORDER, [5.0, 40.0], btype="bandpass", fs=fs, output="sos")
    else:
        raise ValueError(kind)
    f, h = sosfreqz(sos, worN=8192, fs=fs)
    db = 20.0 * np.log10(np.maximum(np.abs(h), 1e-12))
    return f, db


def make_plots(outdir, rel_t, summaries, aligned_beats, fs, raw, r_peaks):
    x_ms = rel_t * 1000.0

    plt.figure(figsize=(12, 7))
    for name, s in summaries.items():
        plt.plot(x_ms, s["mean"], label=name, linewidth=1.6)
    plt.axvline(0.0, linestyle="--", linewidth=1.0)
    plt.xlabel("Time from fixed OPL R peak (ms)")
    plt.ylabel("Raw ADC units relative to local pre-R baseline")
    plt.title("ECG morphology audit: same R peaks, different filtering")
    plt.legend()
    plt.grid(True, alpha=0.2)
    plt.tight_layout()
    plt.savefig(outdir / "01_mean_beat_overlay.png", dpi=180)
    plt.close()

    all_means = np.concatenate([s["mean"] for s in summaries.values()])
    lo, hi = np.nanpercentile(all_means, [0.5, 99.5])
    pad = 0.08 * max(1.0, hi - lo)
    fig, axes = plt.subplots(
        len(summaries), 1, figsize=(12, 2.6 * len(summaries)), sharex=True, sharey=True
    )
    if len(summaries) == 1:
        axes = [axes]
    for ax, (name, s) in zip(axes, summaries.items()):
        ax.plot(x_ms, s["mean"], linewidth=1.5)
        ax.axvline(0.0, linestyle="--", linewidth=0.9)
        ax.set_title(name)
        ax.set_ylim(lo - pad, hi + pad)
        ax.grid(True, alpha=0.2)
        ax.set_ylabel("ADC rel. baseline")
    axes[-1].set_xlabel("Time from fixed OPL R peak (ms)")
    fig.suptitle("Mean R-centred beat â€” identical axes")
    fig.tight_layout()
    fig.savefig(outdir / "02_condition_panels.png", dpi=180)
    plt.close(fig)

    raw_mean = summaries["Raw ADC"]["mean"]
    plt.figure(figsize=(12, 7))
    for name, s in summaries.items():
        if name == "Raw ADC":
            continue
        plt.plot(x_ms, s["mean"] - raw_mean, label=f"{name} âˆ’ Raw", linewidth=1.4)
    plt.axhline(0.0, linestyle="--", linewidth=0.9)
    plt.axvline(0.0, linestyle="--", linewidth=0.9)
    plt.xlabel("Time from fixed OPL R peak (ms)")
    plt.ylabel("Filter-induced difference (raw ADC units)")
    plt.title("Difference waveforms: filtered mean beat minus raw mean beat")
    plt.legend()
    plt.grid(True, alpha=0.2)
    plt.tight_layout()
    plt.savefig(outdir / "03_difference_from_raw.png", dpi=180)
    plt.close()

    plt.figure(figsize=(12, 7))
    for label, kind in [
        ("LP 40 Hz only", "lp40"),
        ("0.05â€“40 Hz", "bp005"),
        ("0.5â€“40 Hz", "bp05"),
        ("5â€“40 Hz", "bp5"),
    ]:
        f, db = frequency_response_sos(kind, fs)
        mask = (f > 0) & (f <= min(100.0, fs / 2.0))
        plt.semilogx(f[mask], db[mask], label=label)
    plt.ylim(-100, 5)
    plt.xlim(0.01, min(100.0, fs / 2.0))
    plt.xlabel("Frequency (Hz)")
    plt.ylabel("Magnitude (dB)")
    plt.title("Audit filter magnitude responses (stable SOS design)")
    plt.legend()
    plt.grid(True, which="both", alpha=0.2)
    plt.tight_layout()
    plt.savefig(outdir / "04_filter_responses.png", dpi=180)
    plt.close()

    fig, axes = plt.subplots(2, 1, figsize=(12, 8), sharex=True, sharey=True)
    for ax, name in zip(axes, ["Raw ADC", "OPL current 0.5â€“40 Hz"]):
        b = aligned_beats[name]
        q25 = np.nanpercentile(b, 25, axis=0)
        q75 = np.nanpercentile(b, 75, axis=0)
        med = np.nanmedian(b, axis=0)
        ax.fill_between(x_ms, q25, q75, alpha=0.2, label="IQR")
        ax.plot(x_ms, med, linewidth=1.5, label="Median beat")
        ax.axvline(0.0, linestyle="--", linewidth=0.9)
        ax.set_title(name)
        ax.set_ylabel("ADC rel. baseline")
        ax.grid(True, alpha=0.2)
        ax.legend()
    axes[-1].set_xlabel("Time from fixed OPL R peak (ms)")
    fig.suptitle("Beat-to-beat morphology spread")
    fig.tight_layout()
    fig.savefig(outdir / "05_beat_variability.png", dpi=180)
    plt.close(fig)

    if len(r_peaks):
        center = int(r_peaks[len(r_peaks) // 2])
        half = int(round(2.0 * fs))
        a = max(0, center - half)
        b = min(len(raw), center + half)
        seg_t = (np.arange(a, b) - center) / fs
        plt.figure(figsize=(12, 6))
        for name in ["Raw ADC", "0.05â€“40 Hz", "OPL current 0.5â€“40 Hz", "5â€“40 Hz"]:
            sig = summaries[name]["full_signal"][a:b]
            sig = sig - np.nanmedian(sig)
            plt.plot(seg_t, sig, label=name, linewidth=1.0)
        plt.axvline(0.0, linestyle="--", linewidth=0.9)
        plt.xlabel("Time from selected R peak (s)")
        plt.ylabel("ADC units after segment median removal")
        plt.title("Representative segment: same samples under each processing condition")
        plt.legend()
        plt.grid(True, alpha=0.2)
        plt.tight_layout()
        plt.savefig(outdir / "06_representative_segment.png", dpi=180)
        plt.close()


def write_html_report(outdir, raw_path, channel_name, fs, integrity, r_peaks,
                      complete_peaks, metrics_rows, opl_vs_sos_rms):
    esc = lambda x: html.escape(str(x))
    integrity_rows = "\n".join(
        f"<tr><td>{esc(k)}</td><td>{esc(v)}</td></tr>" for k, v in integrity.items()
    )
    metric_rows = "\n".join(
        "<tr>" + "".join(
            f"<td>{esc(row.get(key, ''))}</td>" for key in [
                "condition", "region", "rms_difference_raw_units",
                "rms_difference_pct_raw_fullbeat_pp", "max_abs_difference_raw_units",
                "correlation_with_raw",
            ]
        ) + "</tr>" for row in metrics_rows
    )

    doc = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>OPL ECG Morphology Audit</title>
<style>
body {{ font-family: Arial, sans-serif; margin: 28px; line-height: 1.45; }}
h1, h2 {{ margin-top: 1.2em; }} table {{ border-collapse: collapse; width: 100%; margin: 12px 0; }}
th, td {{ border: 1px solid #bbb; padding: 6px 8px; text-align: left; }}
img {{ max-width: 100%; border: 1px solid #ddd; margin: 8px 0 20px; }}
code {{ background: #f3f3f3; padding: 2px 4px; }}
.note {{ padding: 12px; background: #f5f5f5; border-left: 4px solid #777; }}
</style></head><body>
<h1>OpenPhysiologyLab ECG Morphology Audit</h1>
<p><b>Audit version:</b> {AUDIT_VERSION}<br><b>Source:</b> {esc(raw_path)}<br>
<b>Channel:</b> {esc(channel_name)}<br><b>Audit sampling rate:</b> {fs:.6g} Hz<br>
<b>R peaks detected once:</b> {len(r_peaks)}<br><b>Complete R-centred beats used:</b> {len(complete_peaks)}</p>
<div class="note">This is a research engineering audit of preprocessing effects. It is not a clinical ECG interpretation tool.</div>
<h2>Acquisition integrity context</h2><table><tr><th>Item</th><th>Value</th></tr>{integrity_rows}</table>
<h2>What was compared</h2>
<ul><li>Raw ADC</li><li>Low-pass 40 Hz only</li><li>0.05â€“40 Hz, 4th-order Butterworth, zero-phase, stable SOS implementation</li>
<li>Current OPL 0.5â€“40 Hz review filter</li><li>5â€“40 Hz, 4th-order Butterworth, zero-phase, destructive control</li></ul>
<p><b>OPL current 0.5â€“40 vs stable SOS 0.5â€“40 full-signal RMS difference:</b> {opl_vs_sos_rms:.6g} raw ADC units.</p>
<h2>How to interpret this audit</h2>
<ul>
<li><b>First inspect Raw ADC.</b> If the questioned ST/T or post-wave morphology is already present there, move investigation upstream to electrodes, analogue front end, firmware, or acquisition.</li>
<li><b>Compare 0.05â€“40 Hz with 0.5â€“40 Hz.</b> A larger slow-wave deformation at 0.5 Hz supports a high-pass filtering contribution.</li>
<li><b>Use 5â€“40 Hz as a destructive positive control.</b> It should visibly damage slow P/ST/T morphology while leaving QRS conspicuous.</li>
<li><b>LP 40 Hz only</b> shows what happens when high-frequency noise is reduced without intentionally removing low-frequency morphology.</li>
<li>R peaks were detected once using the current OPL timing pipeline and then frozen for every condition. No condition redetected R.</li>
<li>Beat amplitudes were <b>not normalized</b>. Each beat had only a constant local baseline removed using âˆ’250 to âˆ’200 ms relative to R.</li>
<li>The regional windows in metrics.csv are engineering localization windows, not clinical fiducial annotations.</li>
<li>Do not diagnose ST elevation/depression from this engineering audit.</li>
</ul>
<h2>1. Mean R-centred beat overlay</h2><img src="01_mean_beat_overlay.png">
<h2>2. Same beat under each condition</h2><img src="02_condition_panels.png">
<h2>3. Filter-induced difference from raw</h2><img src="03_difference_from_raw.png">
<h2>4. Filter responses</h2><img src="04_filter_responses.png">
<h2>5. Beat-to-beat spread</h2><img src="05_beat_variability.png">
<h2>6. Representative segment</h2><img src="06_representative_segment.png">
<h2>Regional difference metrics</h2>
<table><tr><th>Condition</th><th>Region</th><th>RMS difference</th><th>RMS % raw full-beat p-p</th><th>Max abs difference</th><th>Correlation with raw</th></tr>{metric_rows}</table>
<h2>Files written</h2><ul><li><code>mean_beats.csv</code></li><li><code>metrics.csv</code></li><li><code>r_peaks.csv</code></li><li><code>integrity_summary.csv</code></li><li>Six PNG figures.</li></ul>
</body></html>"""
    (outdir / "morphology_audit_report.html").write_text(doc, encoding="utf-8")


def run_audit(raw_path: Path, channel_name: str):
    raw_path = Path(raw_path)
    if not raw_path.exists():
        raise FileNotFoundError(raw_path)

    # OPL loader is used for channel identification and channel values.
    _opl_time, channels, _headers, _columns, _time_idx = load_ecg_csv(raw_path)
    if channel_name not in channels:
        raise ValueError(f"Channel not found: {channel_name}")

    raw = finite_signal(channels[channel_name])
    metadata = read_metadata(raw_path)
    timing_cols = read_named_columns(raw_path)
    n = len(raw)
    timing_cols = {k: np.asarray(v[:n], dtype=float) for k, v in timing_cols.items() if len(v) >= n}

    integrity, fs = integrity_summary(metadata, timing_cols, n)
    time_s = np.arange(n, dtype=float) / fs

    # Current OPL timing path: current review filter -> current R detector.
    detection_signal = ecg_review_filter(raw, time_s=time_s, fs=fs)
    r_peaks = detect_r_peaks_calipers_style(detection_signal, time_s=time_s, fs=fs)
    complete = complete_complex_peaks(r_peaks, time_s, pre_r_s=PRE_R_S, post_r_s=POST_R_S)

    if len(r_peaks) < 3:
        raise ValueError(f"Only {len(r_peaks)} R peaks were detected; choose a cleaner recording.")
    if len(complete) < 3:
        raise ValueError(f"Only {len(complete)} complete R-centred beats are available.")

    sigs = {
        "Raw ADC": raw,
        "LP 40 Hz only": sos_lowpass(raw, 40.0, fs),
        "0.05â€“40 Hz": sos_bandpass(raw, 0.05, 40.0, fs),
        "OPL current 0.5â€“40 Hz": detection_signal,
        "5â€“40 Hz": sos_bandpass(raw, 5.0, 40.0, fs),
    }

    bp05_sos = sos_bandpass(raw, 0.5, 40.0, fs)
    opl_vs_sos_rms = float(np.sqrt(np.nanmean((detection_signal - bp05_sos) ** 2)))

    raw_beats, kept_peaks, pre_n, post_n = extract_beats(raw, complete, fs)
    rel_t = np.arange(-pre_n, post_n + 1, dtype=float) / fs

    aligned_beats = {}
    summaries = {}
    for name, sig in sigs.items():
        beats, kept, _pre, _post = extract_beats(sig, kept_peaks, fs)
        if not np.array_equal(kept, kept_peaks):
            raise RuntimeError("Internal audit error: beat indices changed between conditions.")
        aligned = baseline_align(beats, rel_t)
        aligned_beats[name] = aligned
        summaries[name] = {
            "mean": np.nanmean(aligned, axis=0),
            "median": np.nanmedian(aligned, axis=0),
            "full_signal": sig,
        }

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    outdir = raw_path.parent / f"morphology_audit_{stamp}"
    outdir.mkdir(parents=False, exist_ok=False)

    used_set = set(map(int, kept_peaks))
    r_rows = []
    for i, p in enumerate(r_peaks):
        rr_ms = "" if i == 0 else (int(p) - int(r_peaks[i - 1])) / fs * 1000.0
        r_rows.append({
            "r_number": i + 1,
            "sample_index_zero_based": int(p),
            "time_from_start_s": float(p) / fs,
            "rr_from_previous_ms": rr_ms,
            "used_in_complete_beat_average": int(int(p) in used_set),
        })
    write_csv(outdir / "r_peaks.csv", list(r_rows[0].keys()), r_rows)

    beat_rows = []
    for j, t in enumerate(rel_t):
        row = {"time_from_R_ms": t * 1000.0}
        for name, s in summaries.items():
            key = slug(name)
            row[f"{key}_mean"] = float(s["mean"][j])
            row[f"{key}_median"] = float(s["median"][j])
        beat_rows.append(row)
    write_csv(outdir / "mean_beats.csv", list(beat_rows[0].keys()), beat_rows)

    metrics_rows = []
    raw_mean = summaries["Raw ADC"]["mean"]
    for name, s in summaries.items():
        if name == "Raw ADC":
            continue
        for row in regional_metrics(rel_t, raw_mean, s["mean"]):
            metrics_rows.append({"condition": name, **row})
    write_csv(outdir / "metrics.csv", list(metrics_rows[0].keys()), metrics_rows)

    integrity_rows = [{"item": k, "value": v} for k, v in integrity.items()]
    write_csv(outdir / "integrity_summary.csv", ["item", "value"], integrity_rows)

    make_plots(outdir, rel_t, summaries, aligned_beats, fs, raw, r_peaks)
    write_html_report(
        outdir, raw_path, channel_name, fs, integrity, r_peaks, kept_peaks,
        metrics_rows, opl_vs_sos_rms
    )

    zip_path = outdir.parent / f"{outdir.name}.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in sorted(outdir.iterdir()):
            if item.is_file():
                zf.write(item, arcname=item.name)

    return outdir, zip_path, integrity, len(r_peaks), len(kept_peaks)


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    raw_file, _ = QFileDialog.getOpenFileName(
        None,
        "Select ONE OPL raw.csv for ECG morphology audit",
        str(APP_ROOT),
        "CSV files (*.csv);;All files (*.*)",
    )
    if not raw_file:
        return 0

    raw_path = Path(raw_file)
    try:
        _t, channels, _h, _c, _ti = load_ecg_csv(raw_path)
    except Exception as exc:
        QMessageBox.critical(None, "Morphology audit", f"Could not load ECG CSV:\n{exc}")
        return 1

    names = list(channels.keys())
    if not names:
        QMessageBox.critical(None, "Morphology audit", "No ECG-like channels were found.")
        return 1
    default_name = choose_default_channel_name(channels) or names[0]
    default_index = names.index(default_name) if default_name in names else 0
    channel, ok = QInputDialog.getItem(
        None, "ECG morphology audit", "Choose ECG channel:", names, default_index, False
    )
    if not ok:
        return 0

    try:
        outdir, zip_path, integrity, n_r, n_complete = run_audit(raw_path, channel)
    except Exception as exc:
        QMessageBox.critical(None, "Morphology audit failed", f"{type(exc).__name__}: {exc}")
        raise

    status = integrity.get("morphology_audit_suitability", "")
    QMessageBox.information(
        None,
        "Morphology audit complete",
        "Audit complete.\n\n"
        f"R peaks: {n_r}\nComplete beats: {n_complete}\n"
        f"Acquisition integrity context: {status}\n\n"
        f"Results folder:\n{outdir}\n\n"
        f"Upload bundle:\n{zip_path}\n\n"
        "The HTML report will now open.",
    )
    report = outdir / "morphology_audit_report.html"
    try:
        os.startfile(report)
    except Exception:
        print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
