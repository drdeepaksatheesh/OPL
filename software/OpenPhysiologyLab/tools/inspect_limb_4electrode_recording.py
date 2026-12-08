\
from __future__ import annotations

"""Inspect a 2-channel OPL RA/LA/LL/RL validation raw.csv."""

import argparse
import csv
import json
import sys
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.ecg_core.limb_leads import provisional_adc_candidates


def sf(v):
    try:
        s = str(v).strip()
        return float(s) if s else np.nan
    except Exception:
        return np.nan


def read_raw(path):
    with path.open("r", newline="", encoding="utf-8-sig") as f:
        r = csv.DictReader(f)
        fields = list(r.fieldnames or [])
        rows = list(r)
    if not rows:
        raise ValueError("raw.csv is empty")
    for ch in ("ch1", "ch2"):
        if ch not in fields:
            raise ValueError(f"raw.csv does not contain {ch}")
    ch1 = np.asarray([sf(x.get("ch1")) for x in rows])
    ch2 = np.asarray([sf(x.get("ch2")) for x in rows])

    if "sample_time_s" in fields:
        t = np.asarray([sf(x.get("sample_time_s")) for x in rows])
        if np.isfinite(t).sum() >= 3:
            return rows, t - t[np.isfinite(t)][0], "sample_time_s", ch1, ch2
    if "time_us" in fields:
        t = np.asarray([sf(x.get("time_us")) for x in rows])
        if np.isfinite(t).sum() >= 3:
            return rows, (t - t[np.isfinite(t)][0]) / 1e6, "time_us", ch1, ch2
    if "sample" in fields:
        t = np.asarray([sf(x.get("sample")) for x in rows])
        if np.isfinite(t).sum() >= 3:
            return rows, (t - t[np.isfinite(t)][0]) / 500.0, "sample_assuming_500_Hz", ch1, ch2
    return rows, np.arange(len(rows)) / 500.0, "row_index_assuming_500_Hz", ch1, ch2


def summary(a):
    g = np.asarray(a, dtype=float)
    g = g[np.isfinite(g)]
    if len(g) == 0:
        return {"finite_samples": 0, "median": None, "min": None, "max": None, "peak_to_peak": None}
    return {
        "finite_samples": int(len(g)),
        "median": float(np.median(g)),
        "min": float(np.min(g)),
        "max": float(np.max(g)),
        "peak_to_peak": float(np.ptp(g)),
    }


def fs_estimate(t):
    d = np.diff(np.asarray(t, dtype=float))
    d = d[np.isfinite(d) & (d > 0)]
    return float(1.0 / np.median(d)) if len(d) else None


def write_csv(path, t, leads):
    names = ["I", "II", "III", "aVR", "aVL", "aVF"]
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["time_s"] + [f"candidate_{n}_adc_deviation" for n in names])
        for k in range(len(t)):
            w.writerow([float(t[k])] + ["" if not np.isfinite(leads[n][k]) else float(leads[n][k]) for n in names])


def plot_optional(path, t, leads):
    try:
        import matplotlib.pyplot as plt
    except Exception:
        return False
    names = ["I", "II", "III", "aVR", "aVL", "aVF"]
    fig, axes = plt.subplots(6, 1, figsize=(14, 10), sharex=True)
    for ax, name in zip(axes, names):
        ax.plot(t, leads[name], linewidth=0.8)
        ax.set_ylabel(name)
        ax.grid(True, alpha=0.2)
    axes[-1].set_xlabel("Time (s)")
    fig.suptitle("OPL limb-lead validation — PROVISIONAL ADC-domain candidates")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return True


def main():
    p = argparse.ArgumentParser()
    p.add_argument("raw_csv")
    p.add_argument("--sign-i", type=int, choices=[-1, 1], default=1)
    p.add_argument("--sign-ii", type=int, choices=[-1, 1], default=1)
    a = p.parse_args()

    raw = Path(a.raw_csv).expanduser().resolve()
    rows, t, time_source, ch1, ch2 = read_raw(raw)
    provisional = provisional_adc_candidates(ch1, ch2, a.sign_i, a.sign_ii)
    leads = provisional["leads"]

    out_csv = raw.parent / "limb_6lead_provisional.csv"
    out_json = raw.parent / "limb_6lead_validation_report.json"
    out_png = raw.parent / "limb_6lead_provisional.png"
    write_csv(out_csv, t, leads)
    plotted = plot_optional(out_png, t, leads)

    report = {
        "source_raw_csv": str(raw),
        "status": provisional["status"],
        "rows": len(rows),
        "time_source": time_source,
        "estimated_fs_hz": fs_estimate(t),
        "intended_mapping": {
            "ch1": "LA vs shared RA/CN — candidate Lead I axis",
            "ch2": "LL vs shared RA/CN — candidate Lead II axis",
            "RA": "CN shared negative",
            "RL": "REF",
        },
        "polarity_hypothesis": {"I": a.sign_i, "II": a.sign_ii},
        "raw_channel_summary": {"ch1": summary(ch1), "ch2": summary(ch2)},
        "candidate_lead_summary": {k: summary(v) for k, v in leads.items()},
        "software_equations": provisional["equations"],
        "warning": provisional["warning"],
        "next_validation_steps": [
            "Verify simultaneous CH1/CH2 sampling and sample loss.",
            "Determine acquisition polarity independently for CH1 and CH2.",
            "Calibrate per-channel offset and gain onto one physical voltage scale.",
            "Record physical Lead III separately and compare with calibrated II - I.",
            "Only then promote candidate outputs to validated limb-lead labels.",
        ],
        "outputs": {"csv": str(out_csv), "png": str(out_png) if plotted else None},
    }
    out_json.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("OPL 4-electrode limb-lead validation inspector")
    print("Source:", raw)
    print("Rows:", len(rows))
    print("Estimated fs:", report["estimated_fs_hz"])
    print("CH1 p-p:", report["raw_channel_summary"]["ch1"]["peak_to_peak"])
    print("CH2 p-p:", report["raw_channel_summary"]["ch2"]["peak_to_peak"])
    print("Wrote:", out_csv)
    print("Wrote:", out_json)
    if plotted:
        print("Wrote:", out_png)
    print("STATUS: PROVISIONAL ADC-DOMAIN CANDIDATES ONLY")


if __name__ == "__main__":
    main()
