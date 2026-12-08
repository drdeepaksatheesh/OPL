#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path


def locate_opl_root(explicit=None):
    candidates = []
    if explicit:
        candidates.append(Path(explicit).expanduser().resolve())
    candidates += [Path.cwd().resolve(), Path(__file__).resolve().parent]

    checked = set()
    for start in candidates:
        for p in [start, *start.parents]:
            if p in checked:
                continue
            checked.add(p)
            if (p / "acquisition" / "npg_lite.py").exists():
                return p
            nested = p / "software" / "OpenPhysiologyLab"
            if (nested / "acquisition" / "npg_lite.py").exists():
                return nested

    raise FileNotFoundError(
        "Could not locate software/OpenPhysiologyLab. "
        "Run this script from D:\\Projects\\OPL\\software\\OpenPhysiologyLab "
        "or pass --opl-root."
    )


def parse_args():
    ap = argparse.ArgumentParser(
        description="Test simultaneous 3-channel NPG Lite streaming through OPL."
    )
    ap.add_argument("--port", default="COM6")
    ap.add_argument("--baud", type=int, default=230400)
    ap.add_argument("--rate", type=int, default=500, choices=[250, 500, 1000])
    ap.add_argument("--channels", type=int, default=3, choices=[1, 2, 3, 4, 5, 6])
    ap.add_argument("--seconds", type=float, default=10.0)
    ap.add_argument("--opl-root", default=None)
    ap.add_argument("--output-dir", default=None)
    return ap.parse_args()


def response_ok(resp, command, value):
    target = f"OK,{command},{value}"
    if isinstance(resp, str):
        resp = [resp]
    return any(target in str(x) for x in (resp or []))


def main():
    args = parse_args()
    opl_root = locate_opl_root(args.opl_root)
    sys.path.insert(0, str(opl_root))
    from acquisition.npg_lite import NPGLite

    out_dir = Path(args.output_dir).expanduser().resolve() if args.output_dir else opl_root
    out_dir.mkdir(parents=True, exist_ok=True)
    out_csv = out_dir / f"npg_three_channel_probe_{datetime.now():%Y%m%d_%H%M%S}.csv"

    expected_span = max(1, int(round(args.rate * args.seconds)))

    print("=" * 72)
    print("OPL / NPG LITE THREE-CHANNEL PROBE")
    print("=" * 72)
    print(f"OPL root          : {opl_root}")
    print(f"Port              : {args.port}")
    print(f"Baud              : {args.baud}")
    print(f"Target rate       : {args.rate} Hz")
    print(f"Requested channels: {args.channels}")
    print(f"Target span       : {expected_span} samples (~{args.seconds:g} s)")
    print("No human/electrode connection is needed for this transport test.")
    print()

    device = NPGLite(port=args.port, baudrate=args.baud)
    rows = []
    started = False
    setrate_response = None
    setch_response = None

    try:
        print("[1/7] Connecting...")
        device.connect()

        print("[2/7] WHOAREYOU")
        print("      ", device.identify())

        print("[3/7] STATUS")
        print("      ", device.status())

        print(f"[4/7] SETRATE {args.rate}")
        setrate_response = device.set_rate(args.rate)
        print("      ", setrate_response)

        print(f"[5/7] SETCH {args.channels}")
        setch_response = device.set_channels(args.channels)
        print("      ", setch_response)

        print("[6/7] START")
        print("      ", device.start_streaming())
        started = True

        first_sample = None
        wall_start = time.time()
        last_progress = wall_start

        while True:
            line = device.read_sample_line()
            if not line:
                if time.time() - wall_start > args.seconds + 10:
                    print("      Timed out before target sample span.")
                    break
                continue

            parsed = device.parse_sample_line(line)
            if parsed is None:
                continue

            if first_sample is None:
                first_sample = int(parsed["sample"])

            rows.append(parsed)
            span = int(parsed["sample"]) - first_sample + 1

            now = time.time()
            if now - last_progress >= 1.0:
                print(f"      rows {len(rows):6d} | span {span:6d}/{expected_span}")
                last_progress = now

            if span >= expected_span:
                break

        print("[7/7] STOP")
        print("      ", device.stop_streaming())
        started = False

    finally:
        if started:
            try:
                device.stop_streaming()
            except Exception:
                pass
        try:
            device.disconnect()
        except Exception:
            pass

    if not rows:
        print("RESULT: FAIL — no parsed sample rows received.")
        raise SystemExit(2)

    fields = ["sample", "time_us", "ch1", "ch2", "ch3", "ch4", "ch5", "ch6"]
    with out_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

    samples = [int(r["sample"]) for r in rows]
    times_us = [int(r["time_us"]) for r in rows]
    unique_samples = len(set(samples))
    sample_span = samples[-1] - samples[0] + 1
    missing = max(0, sample_span - unique_samples)
    duplicates = len(samples) - unique_samples
    nonmono = sum(b <= a for a, b in zip(samples, samples[1:]))

    measured_rate = None
    if len(times_us) > 1 and times_us[-1] > times_us[0]:
        measured_rate = (len(times_us) - 1) * 1_000_000.0 / (times_us[-1] - times_us[0])

    dt = [b - a for a, b in zip(times_us, times_us[1:]) if b > a]

    present = {}
    channel_stats = {}
    for ch in range(1, 7):
        key = f"ch{ch}"
        vals = [r[key] for r in rows if r[key] is not None]
        present[key] = len(vals)
        if vals:
            channel_stats[key] = (
                min(vals),
                max(vals),
                statistics.fmean(vals),
                sum(v <= 0 for v in vals),
                sum(v >= 4095 for v in vals),
            )
        else:
            channel_stats[key] = None

    print()
    print("=" * 72)
    print("SUMMARY")
    print("=" * 72)
    print(f"Rows received       : {len(rows)}")
    print(f"Sample range        : {samples[0]} .. {samples[-1]}")
    print(f"Sample span         : {sample_span}")
    print(f"Missing samples     : {missing}")
    print(f"Duplicate rows      : {duplicates}")
    print(f"Non-monotonic steps : {nonmono}")
    if measured_rate is not None:
        print(f"Measured rate       : {measured_rate:.3f} Hz")
    if dt:
        print(f"Median dt           : {statistics.median(dt):.1f} us")
        print(f"Min / max dt        : {min(dt)} / {max(dt)} us")

    print()
    print("Channel presence:")
    for ch in range(1, 7):
        key = f"ch{ch}"
        s = channel_stats[key]
        if s is None:
            print(f"  {key}: blank")
        else:
            mn, mx, mean, rail0, rail4095 = s
            print(
                f"  {key}: {present[key]}/{len(rows)} values | "
                f"min {mn} | max {mx} | mean {mean:.1f} | "
                f"rail0 {rail0} | rail4095 {rail4095}"
            )

    setrate_ok = response_ok(setrate_response, "SETRATE", args.rate)
    setch_ok = response_ok(setch_response, "SETCH", args.channels)
    requested_full = all(present[f"ch{ch}"] == len(rows) for ch in range(1, args.channels + 1))

    passed = (
        setrate_ok
        and setch_ok
        and requested_full
        and missing == 0
        and duplicates == 0
        and nonmono == 0
    )

    print()
    if passed:
        print("RESULT: PASS")
        print(
            f"OPL successfully received {args.channels} simultaneous channels at "
            f"{args.rate} Hz with continuous sample numbering."
        )
    else:
        print("RESULT: CAUTION / FAIL")
        print(f"  SETRATE accepted       : {setrate_ok}")
        print(f"  SETCH accepted         : {setch_ok}")
        print(f"  requested channels full: {requested_full}")
        print(f"  missing samples        : {missing}")
        print(f"  duplicates             : {duplicates}")
        print(f"  non-monotonic steps    : {nonmono}")

    print(f"\nSaved CSV: {out_csv}")
    print("=" * 72)
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
