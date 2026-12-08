from __future__ import annotations

import csv
import sys
from pathlib import Path

# OPL_AUDIT_IMPORT_PATH_FIX_V2
APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))
from datetime import datetime

import numpy as np
import matplotlib.pyplot as plt
from scipy.signal import butter, sosfiltfilt

from app.ecg_core.session import ECGStudy
from app.ecg_shared_r_detection import detect_ecg_r_peaks


def finite_rms(x):
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    return float(np.sqrt(np.mean(x * x))) if len(x) else float("nan")


def corr(a, b):
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    m = np.isfinite(a) & np.isfinite(b)
    if m.sum() < 3:
        return float("nan")
    aa = a[m] - np.mean(a[m])
    bb = b[m] - np.mean(b[m])
    den = np.sqrt(np.sum(aa * aa) * np.sum(bb * bb))
    return float(np.sum(aa * bb) / den) if den > 0 else float("nan")


def baseline_epoch(rel_t, beat):
    m = (rel_t >= -0.090) & (rel_t <= -0.050)
    base = float(np.nanmedian(beat[m])) if m.sum() >= 3 else float(np.nanmedian(beat))
    return beat - base


def make_epochs(t, signal, peaks, pre=0.25, post=0.55):
    t = np.asarray(t, dtype=float)
    signal = np.asarray(signal, dtype=float)

    finite_t = t[np.isfinite(t)]
    dt = float(np.nanmedian(np.diff(finite_t)))
    if not np.isfinite(dt) or dt <= 0:
        dt = 0.002

    rr = np.diff(t[peaks])
    rr = rr[np.isfinite(rr) & (rr > 0.25)]
    post_eff = min(post, max(0.38, 0.75 * float(np.nanmedian(rr)))) if len(rr) else post

    n = int(round((pre + post_eff) / dt)) + 1
    rel = np.linspace(-pre, post_eff, n)

    beats = []
    for p in peaks:
        rt = float(t[int(p)])
        if rt + rel[0] < t[0] or rt + rel[-1] > t[-1]:
            continue
        b = np.interp(rt + rel, t, signal)
        b = baseline_epoch(rel, b)
        if np.all(np.isfinite(b)):
            beats.append(b)

    return rel, np.asarray(beats, dtype=float)


def representative(rel, traces):
    med = np.nanmedian(traces, axis=0)
    q = (rel >= -0.05) & (rel <= 0.08)

    scales = np.nanmax(traces[:, q], axis=1) - np.nanmin(traces[:, q], axis=1)
    good = scales[np.isfinite(scales) & (scales > 1e-9)]
    fallback = float(np.nanmedian(good)) if len(good) else 1.0
    scales = np.where(np.isfinite(scales) & (scales > 1e-9), scales, fallback)

    nt = traces / scales[:, None]

    ms = float(np.nanmax(med[q]) - np.nanmin(med[q]))
    if not np.isfinite(ms) or ms <= 1e-9:
        ms = fallback
    nm = med / ms

    w = np.ones_like(rel)
    w[(rel >= -0.20) & (rel < -0.05)] = 2.0
    w[rel > 0.08] = 2.0

    d = np.nanmean(((nt - nm[None, :]) ** 2) * w[None, :], axis=1)
    i = int(np.nanargmin(d))
    return traces[i], i


def main():
    if len(sys.argv) < 2:
        print("ERROR: raw.csv path argument is required.")
        sys.exit(2)

    path = Path(sys.argv[1]).expanduser().resolve()
    if not path.exists():
        print(f"ERROR: file not found: {path}")
        sys.exit(2)

    print(f"[1/7] Loading study: {path}")
    study = ECGStudy().load_raw_csv(path)

    fs = float(study.fs_hz)
    raw = np.asarray(study.raw_signal.signal, dtype=float)
    current = np.asarray(study.morphology_signal.signal, dtype=float)
    timing = np.asarray(study.timing_signal.signal, dtype=float)
    t = np.asarray(study.sample_time_s, dtype=float)

    print(f"[2/7] Samples: {len(raw)} | fs: {fs:.6f} Hz")

    print("[3/7] Building numerically stable reference filters...")
    sos = butter(4, [0.05, 40.0], btype="bandpass", fs=fs, output="sos")
    stable = sosfiltfilt(sos, raw)

    sos_lp = butter(4, 40.0, btype="lowpass", fs=fs, output="sos")
    lp40 = sosfiltfilt(sos_lp, raw)

    print("[4/7] Detecting R peaks from timing stream...")
    r_result = detect_ecg_r_peaks(t, timing)
    if isinstance(r_result, dict):
        peaks = np.asarray(r_result.get("peaks", []), dtype=int)
    else:
        peaks = np.asarray(r_result, dtype=int)

    peaks = peaks[(peaks >= 0) & (peaks < len(t))]
    if len(peaks) < 3:
        raise RuntimeError("Too few R peaks detected for audit.")

    print(f"      R peaks: {len(peaks)}")

    print("[5/7] Building matched R-centered morphology epochs...")
    rel, e_cur = make_epochs(t, current, peaks)
    rel2, e_st = make_epochs(t, stable, peaks)
    rel3, e_lp = make_epochs(t, lp40, peaks)

    if not (len(rel) == len(rel2) == len(rel3)):
        raise RuntimeError("Epoch grids did not match.")

    n = min(len(e_cur), len(e_st), len(e_lp))
    if n < 3:
        raise RuntimeError("Too few complete morphology epochs.")

    e_cur = e_cur[:n]
    e_st = e_st[:n]
    e_lp = e_lp[:n]

    avg_cur = np.nanmean(e_cur, axis=0)
    avg_st = np.nanmean(e_st, axis=0)
    avg_lp = np.nanmean(e_lp, axis=0)

    rep_cur, i_cur = representative(rel, e_cur)
    rep_st, i_st = representative(rel, e_st)

    out = path.parent / ("morphology_stream_numerical_audit_v2_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    out.mkdir(parents=True, exist_ok=True)

    print(f"[6/7] Writing plots and metrics to:\n      {out}")

    plt.figure(figsize=(12, 6))
    plt.plot(rel * 1000, avg_cur, label="Current ECGStudy morphology")
    plt.plot(rel * 1000, avg_st, label="Stable SOS 0.05-40 Hz")
    plt.plot(rel * 1000, avg_lp, label="Stable LP40 only", alpha=0.8)
    plt.axvline(0, linewidth=0.8)
    plt.xlabel("Time relative to R (ms)")
    plt.ylabel("ADC-count deviation")
    plt.title("Average morphology: current stream vs stable references")
    plt.legend()
    plt.tight_layout()
    plt.savefig(out / "01_average_current_vs_stable.png", dpi=180)
    plt.close()

    plt.figure(figsize=(12, 5))
    plt.plot(rel * 1000, avg_cur - avg_st, label="Current - stable SOS")
    plt.axhline(0, linewidth=0.8)
    plt.axvline(0, linewidth=0.8)
    plt.xlabel("Time relative to R (ms)")
    plt.ylabel("Difference (ADC counts)")
    plt.title("Difference between live morphology stream and stable SOS reference")
    plt.legend()
    plt.tight_layout()
    plt.savefig(out / "02_difference_current_minus_stable.png", dpi=180)
    plt.close()

    plt.figure(figsize=(12, 6))
    plt.plot(rel * 1000, rep_cur, label=f"Current representative #{i_cur+1}")
    plt.plot(rel * 1000, rep_st, label=f"Stable SOS representative #{i_st+1}")
    plt.axvline(0, linewidth=0.8)
    plt.xlabel("Time relative to R (ms)")
    plt.ylabel("ADC-count deviation")
    plt.title("Representative real-beat morphology")
    plt.legend()
    plt.tight_layout()
    plt.savefig(out / "03_representative_current_vs_stable.png", dpi=180)
    plt.close()

    p = int(peaks[1])
    a = max(0, p - int(0.30 * fs))
    b = min(len(raw), p + int(0.60 * fs))
    tt = (t[a:b] - t[p]) * 1000
    bm = (tt >= -90) & (tt <= -50)

    def center(x):
        y = np.asarray(x[a:b], dtype=float).copy()
        if bm.sum() >= 3:
            y -= np.nanmedian(y[bm])
        return y

    plt.figure(figsize=(12, 6))
    plt.plot(tt, center(raw), label="Raw ADC")
    plt.plot(tt, center(current), label="Current morphology")
    plt.plot(tt, center(stable), label="Stable SOS 0.05-40")
    plt.axvline(0, linewidth=0.8)
    plt.xlabel("Time relative to R (ms)")
    plt.ylabel("Locally centered ADC")
    plt.title("Single real beat: raw vs live morphology vs stable SOS")
    plt.legend()
    plt.tight_layout()
    plt.savefig(out / "04_single_beat_raw_current_stable.png", dpi=180)
    plt.close()

    windows = {
        "P_region": (-0.20, -0.08),
        "QRS_region": (-0.06, 0.08),
        "ST_T_region": (0.08, 0.40),
        "late_region": (0.40, float(rel[-1])),
        "whole": (float(rel[0]), float(rel[-1])),
    }

    rows = []
    for name, (lo, hi) in windows.items():
        m = (rel >= lo) & (rel <= hi)
        d = avg_cur[m] - avg_st[m]
        rows.append({
            "window": name,
            "start_ms": lo * 1000,
            "end_ms": hi * 1000,
            "rms_current_minus_stable": finite_rms(d),
            "max_abs_difference": float(np.nanmax(np.abs(d))),
            "correlation": corr(avg_cur[m], avg_st[m]),
        })

    with (out / "metrics.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    with (out / "summary.txt").open("w", encoding="utf-8") as f:
        f.write(f"Source: {path}\n")
        f.write(f"fs: {fs:.6f} Hz\n")
        f.write(f"R peaks: {len(peaks)}\n")
        f.write(f"Epochs compared: {n}\n")
        f.write(f"Current morphology provenance: {study.morphology_signal.provenance}\n\n")
        for row in rows:
            f.write(
                f"{row['window']}: RMS diff {row['rms_current_minus_stable']:.6f}, "
                f"max abs {row['max_abs_difference']:.6f}, "
                f"corr {row['correlation']:.9f}\n"
            )

    print("[7/7] COMPLETE")
    print("")
    print("Results:")
    print(f"  {out}")
    print("")
    print("Please upload:")
    print("  summary.txt")
    print("  metrics.csv")
    print("  01_average_current_vs_stable.png")
    print("  02_difference_current_minus_stable.png")
    print("  03_representative_current_vs_stable.png")
    print("  04_single_beat_raw_current_stable.png")


if __name__ == "__main__":
    main()

