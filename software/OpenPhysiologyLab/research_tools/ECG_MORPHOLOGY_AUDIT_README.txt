OPL ECG Morphology Audit v1.0

Purpose
-------
Research-only audit to determine whether OPL ECG preprocessing changes slow P/ST/T morphology.

Method
------
1. Load one OPL raw.csv.
2. Use current OPL 0.5-40 Hz review filter + current OPL R detector ONCE.
3. Freeze the resulting R indices.
4. Compare the identical samples/beats under:
   - Raw ADC
   - Low-pass 40 Hz only
   - 0.05-40 Hz
   - current OPL 0.5-40 Hz
   - 5-40 Hz destructive control
5. Use exactly the same complete R-centred beats for every condition.
6. Remove only a constant beat baseline using -250 to -200 ms relative to R; do not normalize amplitude.
7. Export mean/median beats, difference metrics, R peaks, integrity context, filter response figures, and HTML report.

Interpretation
--------------
- If the strange ST/T shape is already present in Raw ADC, investigate acquisition/electronics/firmware.
- If it emerges or worsens from 0.05-40 to 0.5-40 to 5-40 Hz, high-pass filtering is contributing.
- LP 40 Hz only tests whether reducing high-frequency noise can preserve slow morphology.
- The tool also compares current OPL 0.5-40 output with a stable SOS 0.5-40 implementation as a numerical sanity check.

This is an engineering morphology audit, not a clinical ECG diagnostic tool.

The tool also creates a ZIP bundle next to the results folder for easy upload/review.
