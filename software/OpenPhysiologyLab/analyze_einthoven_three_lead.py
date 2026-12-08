#!/usr/bin/env python3
"""
Analyze a 3-channel NPG Lite recording for Einthoven's law.

Expected wiring:
  CH1 = Lead I candidate   = LA - RA
  CH2 = Lead II candidate  = LL - RA
  CH3 = Lead III candidate = LL - LA

The script:
- loads the probe CSV,
- filters each channel identically (0.5-40 Hz, optional 50 Hz notch),
- compares measured Lead II with Lead I + Lead III,
- computes the residual II - (I + III),
- saves a diagnostic PNG and a text report.

This is an experimental verification tool, not diagnostic software.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

try:
    from scipy.signal import butter, filtfilt, iirnotch
except Exception as e:
    raise SystemExit(
        "SciPy is required. Install with:\n"
        "  python -m pip install scipy\n"
        f"Original error: {e}"
    )


def parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv", help="Path to npg_three_channel_probe_*.csv")
    ap.add_argument("--fs", type=float, default=500.0)
    ap.add_argument("--start", type=float, default=5.0, help="Plot start time in seconds")
    ap.add_argument("--window", type=float, default=10.0, help="Plot duration in seconds")
    ap.add_argument("--no-notch", action="store_true", help="Disable 50 Hz notch")
    return ap.parse_args()


def bandpass(x, fs, low=0.5, high=40.0, order=4):
    nyq = fs / 2.0
    b, a = butter(order, [low / nyq, high / nyq], btype="band")
    return filtfilt(b, a, x)


def notch50(x, fs):
    # Q=30 is a conventional narrow mains-frequency notch.
    b, a = iirnotch(50.0 / (fs / 2.0), 30.0)
    return filtfilt(b, a, x)


def identical_filter(x, fs, use_notch=True):
    x = np.asarray(x, dtype=float)
    # Remove channel-specific ADC midrail/DC offset first.
    x = x - np.median(x)
    if use_notch:
        x = notch50(x, fs)
    x = bandpass(x, fs)
    return x


def rms(x):
    x = np.asarray(x, dtype=float)
    return float(np.sqrt(np.mean(x * x)))


def main():
    args = parse_args()
    csv_path = Path(args.csv).expanduser().resolve()
    if not csv_path.exists():
        raise SystemExit(f"File not found: {csv_path}")

    df = pd.read_csv(csv_path)

    required = ["sample", "time_us", "ch1", "ch2", "ch3"]
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise SystemExit(f"Missing required columns: {missing}")

    for c in ["ch1", "ch2", "ch3"]:
        if df[c].isna().any():
            raise SystemExit(f"{c} contains blank values; this recording is not complete.")

    fs = float(args.fs)

    # Prefer device time for the x-axis.
    t = (df["time_us"].to_numpy(dtype=float) - float(df["time_us"].iloc[0])) / 1e6

    I = identical_filter(df["ch1"].to_numpy(), fs, use_notch=not args.no_notch)
    II = identical_filter(df["ch2"].to_numpy(), fs, use_notch=not args.no_notch)
    III = identical_filter(df["ch3"].to_numpy(), fs, use_notch=not args.no_notch)

    predicted_II = I + III
    residual = II - predicted_II

    # Linear agreement metrics.
    x = predicted_II
    y = II
    slope, intercept = np.polyfit(x, y, 1)
    yhat = slope * x + intercept
    ss_res = np.sum((y - yhat) ** 2)
    ss_tot = np.sum((y - np.mean(y)) ** 2)
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else np.nan

    corr = np.corrcoef(predicted_II, II)[0, 1]
    ii_rms = rms(II)
    pred_rms = rms(predicted_II)
    residual_rms = rms(residual)
    residual_pct = (100.0 * residual_rms / ii_rms) if ii_rms > 0 else np.nan

    # Also report simple pairwise channel ranges after filtering.
    metrics = {
        "n_samples": len(df),
        "duration_s": float(t[-1] - t[0]) if len(t) > 1 else 0.0,
        "fs_assumed_hz": fs,
        "lead_I_rms_adc": rms(I),
        "lead_II_rms_adc": ii_rms,
        "lead_III_rms_adc": rms(III),
        "predicted_II_rms_adc": pred_rms,
        "einthoven_residual_rms_adc": residual_rms,
        "residual_as_percent_of_II_rms": residual_pct,
        "corr_measuredII_vs_IplusIII": float(corr),
        "fit_slope_measuredII_on_IplusIII": float(slope),
        "fit_intercept_adc": float(intercept),
        "fit_r2": float(r2),
    }

    report_path = csv_path.with_name(csv_path.stem + "_einthoven_report.txt")
    with report_path.open("w", encoding="utf-8") as f:
        f.write("OpenPhysiologyLab — Einthoven Law Experimental Check\n")
        f.write("=" * 60 + "\n")
        f.write(f"Source CSV: {csv_path}\n")
        f.write("Channels assumed:\n")
        f.write("  CH1 = Lead I candidate (LA - RA)\n")
        f.write("  CH2 = Lead II candidate (LL - RA)\n")
        f.write("  CH3 = Lead III candidate (LL - LA)\n\n")
        f.write("Identity tested:\n")
        f.write("  Lead II ≈ Lead I + Lead III\n")
        f.write("  residual = II - (I + III)\n\n")
        f.write("Filtering:\n")
        f.write("  channel median removed\n")
        f.write("  50 Hz notch: " + ("ON\n" if not args.no_notch else "OFF\n"))
        f.write("  0.5–40 Hz 4th-order Butterworth, zero-phase\n")
        f.write("  identical processing applied independently to all 3 channels\n\n")
        for k, v in metrics.items():
            if isinstance(v, float):
                f.write(f"{k}: {v:.6f}\n")
            else:
                f.write(f"{k}: {v}\n")
        f.write("\nInterpretation note:\n")
        f.write(
            "This is a first experimental consistency check in ADC units. "
            "A strong match supports the expected lead relationship, but final quantitative "
            "validation should include per-channel gain/voltage calibration and repeated recordings.\n"
        )

    # Choose plot window.
    start = max(0.0, float(args.start))
    end = min(float(t[-1]), start + float(args.window))
    mask = (t >= start) & (t <= end)
    if mask.sum() < 10:
        mask = np.ones_like(t, dtype=bool)
        start = float(t[0])
        end = float(t[-1])

    # Use no user-specified colors; matplotlib defaults only.
    fig = plt.figure(figsize=(14, 10))
    gs = fig.add_gridspec(5, 1, hspace=0.35)

    ax1 = fig.add_subplot(gs[0, 0])
    ax1.plot(t[mask], I[mask], linewidth=0.9)
    ax1.set_ylabel("Lead I\nADC")
    ax1.set_title("Three simultaneously acquired limb-lead candidates")

    ax2 = fig.add_subplot(gs[1, 0], sharex=ax1)
    ax2.plot(t[mask], II[mask], linewidth=0.9)
    ax2.set_ylabel("Lead II\nADC")

    ax3 = fig.add_subplot(gs[2, 0], sharex=ax1)
    ax3.plot(t[mask], III[mask], linewidth=0.9)
    ax3.set_ylabel("Lead III\nADC")

    ax4 = fig.add_subplot(gs[3, 0], sharex=ax1)
    ax4.plot(t[mask], II[mask], linewidth=0.9, label="Measured II")
    ax4.plot(t[mask], predicted_II[mask], linewidth=0.9, alpha=0.8, label="I + III")
    ax4.set_ylabel("II vs\nI+III")
    ax4.legend(loc="upper right")

    ax5 = fig.add_subplot(gs[4, 0], sharex=ax1)
    ax5.plot(t[mask], residual[mask], linewidth=0.9)
    ax5.set_ylabel("Residual\nADC")
    ax5.set_xlabel("Device time (s)")
    ax5.set_title(
        f"II - (I + III) | residual RMS = {residual_rms:.2f} ADC "
        f"({residual_pct:.1f}% of II RMS), r = {corr:.4f}, R² = {r2:.4f}"
    )

    fig.suptitle("OpenPhysiologyLab — Experimental Einthoven Law Check", fontsize=14)
    png_path = csv_path.with_name(csv_path.stem + "_einthoven.png")
    fig.savefig(png_path, dpi=160, bbox_inches="tight")
    plt.close(fig)

    print("=" * 70)
    print("EINTHOVEN LAW EXPERIMENTAL CHECK")
    print("=" * 70)
    print(f"Source: {csv_path}")
    print(f"Samples: {len(df)}")
    print(f"Duration: {metrics['duration_s']:.3f} s")
    print()
    print("Tested:")
    print("  Lead II ≈ Lead I + Lead III")
    print("  residual = II - (I + III)")
    print()
    print(f"Correlation, II vs I+III : {corr:.6f}")
    print(f"Linear-fit slope         : {slope:.6f}")
    print(f"Linear-fit R²            : {r2:.6f}")
    print(f"Lead II RMS              : {ii_rms:.3f} ADC")
    print(f"Residual RMS             : {residual_rms:.3f} ADC")
    print(f"Residual / Lead II RMS   : {residual_pct:.2f}%")
    print()
    print(f"Saved plot   : {png_path}")
    print(f"Saved report : {report_path}")
    print("=" * 70)


if __name__ == "__main__":
    main()
