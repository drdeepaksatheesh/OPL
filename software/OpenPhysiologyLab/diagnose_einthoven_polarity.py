#!/usr/bin/env python3
"""
Diagnose polarity / channel-sign combinations in a 3-channel limb ECG recording.

Tests all relative sign combinations for:
    s2*CH2 ≈ s1*CH1 + s3*CH3

Because multiplying all three leads by -1 leaves Einthoven's law unchanged,
only four distinct relative sign patterns need to be tested.

Also reports the four algebraically equivalent residual forms:
    CH2 - CH1 - CH3
    CH2 - CH1 + CH3
    CH2 + CH1 - CH3
    CH2 + CH1 + CH3

This is intended to diagnose wiring/polarity before changing OPL.
"""

import argparse
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.signal import butter, filtfilt, iirnotch


def filt(x, fs=500.0):
    x = np.asarray(x, dtype=float)
    x = x - np.median(x)
    b, a = iirnotch(50.0/(fs/2.0), 30.0)
    x = filtfilt(b, a, x)
    b, a = butter(4, [0.5/(fs/2.0), 40.0/(fs/2.0)], btype="band")
    return filtfilt(b, a, x)


def rms(x):
    return float(np.sqrt(np.mean(np.asarray(x, dtype=float)**2)))


def metrics(lhs, rhs):
    r = float(np.corrcoef(lhs, rhs)[0,1])
    slope, intercept = np.polyfit(rhs, lhs, 1)
    pred = slope*rhs + intercept
    sst = np.sum((lhs - np.mean(lhs))**2)
    ssr = np.sum((lhs - pred)**2)
    r2 = float(1 - ssr/sst) if sst > 0 else float("nan")
    resid = lhs-rhs
    return {
        "corr": r,
        "slope": float(slope),
        "intercept": float(intercept),
        "r2": r2,
        "resid_rms": rms(resid),
        "lhs_rms": rms(lhs),
        "pct": 100*rms(resid)/rms(lhs) if rms(lhs)>0 else float("nan")
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--fs", type=float, default=500.0)
    args = ap.parse_args()

    p = Path(args.csv).resolve()
    df = pd.read_csv(p)
    ch = {
        1: filt(df["ch1"].to_numpy(), args.fs),
        2: filt(df["ch2"].to_numpy(), args.fs),
        3: filt(df["ch3"].to_numpy(), args.fs),
    }

    # Fix s2 = +1 because global inversion is redundant.
    combos = [
        (+1, +1, +1),
        (-1, +1, +1),
        (+1, +1, -1),
        (-1, +1, -1),
    ]

    print("="*78)
    print("THREE-LEAD POLARITY DIAGNOSTIC")
    print("="*78)
    print("Testing: s2*CH2 ≈ s1*CH1 + s3*CH3")
    print("Global inversion of all 3 channels is algebraically irrelevant.\n")

    results = []
    for s1,s2,s3 in combos:
        lhs = s2*ch[2]
        rhs = s1*ch[1] + s3*ch[3]
        m = metrics(lhs, rhs)
        results.append((s1,s2,s3,m))
        print(
            f"s1={s1:+d}  s2={s2:+d}  s3={s3:+d} | "
            f"corr={m['corr']:+.5f}  slope={m['slope']:+.4f}  "
            f"R²={m['r2']:.4f}  residual={m['resid_rms']:.2f} ADC  "
            f"({m['pct']:.1f}% of CH2 RMS)"
        )

    # Rank primarily by residual percentage, secondarily by |corr-1|.
    best = min(results, key=lambda x: (x[3]["pct"], abs(1-x[3]["corr"])))
    s1,s2,s3,m = best

    print("\nBEST RELATIVE-SIGN MATCH")
    print("-"*78)
    print(f"CH2 ≈ ({s1:+d})*CH1 + ({s3:+d})*CH3")
    print(f"Correlation : {m['corr']:+.6f}")
    print(f"Slope       : {m['slope']:+.6f}")
    print(f"R²          : {m['r2']:.6f}")
    print(f"Residual RMS: {m['resid_rms']:.3f} ADC")
    print(f"Residual %  : {m['pct']:.2f}% of CH2 RMS")

    print("\nINTERPRETATION GUIDE")
    print("-"*78)
    print("Best +CH1 +CH3  -> present lead polarities are mutually consistent.")
    print("Best -CH1 +CH3  -> CH1 is opposite relative to CH2/CH3.")
    print("Best +CH1 -CH3  -> CH3 is opposite relative to CH1/CH2.")
    print("Best -CH1 -CH3  -> CH2 is opposite relative to CH1/CH3.")
    print()
    print("Do NOT rewire solely from this result if the residual is still large.")
    print("Large residual after the best sign match can indicate unequal channel gain,")
    print("wrong CN/switch topology, poor electrode contact, or a channel not measuring")
    print("the intended limb-potential difference.")
    print("="*78)


if __name__ == "__main__":
    main()
