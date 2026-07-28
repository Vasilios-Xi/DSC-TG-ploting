---
name: dsc-tg-ploting
description: Create editable Origin DSC–TG dual-axis plots from NETZSCH thermal-analysis CSV exports. Use when Codex needs to parse UTF-16/UTF-8 DSC/TG CSV files, preserve raw thermal-analysis data, apply traceable DSC baseline correction and TG normalization, reproduce the visual structure of Fig. 1a in Jiang et al. (Ceramics International, 2026), or deliver publication-style OPJU and PNG previews for high-temperature sealing glass powders.
---

# DSC-TG-ploting

Use the bundled deterministic workflow. Origin must create the graph and editable project; do not replace it with Matplotlib, R, or another plotting backend.

## Input contract

Obtain:

1. One NETZSCH DSC/TG `.csv` file or a directory containing CSV files.
2. An output directory.

Treat source CSV files as read-only. Use the sample metadata or source stem for output names.

## Run

Resolve a Python executable with `numpy`, `pandas`, and `Pillow`, then run:

```powershell
powershell -ExecutionPolicy Bypass -File <skill-dir>\scripts\plot_origin_dsc_tg.ps1 `
  -InputPath "<CSV file or directory>" `
  -OutputDirectory "<output directory>" `
  -PythonExe "<resolved-python.exe>"
```

Use `-BaselineFromC` and `-BaselineToC` together only when the automatic pre-transition baseline window is unsuitable. Use `-Overwrite` only when replacement of the exact generated outputs is intended.

## Data rules

- Decode UTF-16LE NETZSCH exports and UTF-8 CSV files.
- Find the real data header beginning with `##Temp`; do not assume a fixed metadata-row count.
- Require numeric temperature, DSC, and mass columns.
- Plot the first heating segment and preserve every valid point from that segment.
- Convert `DSC/(uV/mg)` to `mW/mg` by dividing by `Sensit./(uV/mW)` when a finite positive sensitivity is available.
- Preserve raw DSC, sensitivity, raw mass, time, segment, and gas-flow columns in the Origin workbook.
- Fit a first-order pre-transition DSC baseline and store the fitted baseline, corrected DSC, and the vertical plotting offset as separate, traceable values.
- Normalize plotted TG to the median mass near 50 °C while retaining the raw mass percentage.
- Store both the unfiltered normalized TG and a centered 2 °C rolling-median display trace; never overwrite the raw mass data.
- Treat automatic `Tg` and `Tp` labels as preliminary editable annotations, not definitive thermal-property measurements.
- Never infer atmosphere identity from a `purge1` or `purge2` column name.

## Plot contract

Follow [the Fig. 1a style contract](references/fig1a-style.md):

- One Origin layer with independent left and right Y scales.
- Black TG curve and left axis; red DSC curve and right axis.
- Temperature on X, no grid, top frame line without top ticks or labels.
- Use the EIS typography contract: Arial, 22 pt axis titles, 20 pt tick labels, and 2 pt axis/tick lines.
- Add approximately 10% upper data headroom to both Y scales before nice-number rounding so the upper-right legend does not cover either curve.
- Use a two-row `TG`/`DSC` legend in the upper right. Keep its rendered right edge 1% of the X-axis span inside the right axis and its top edge 3.2% of the left Y-axis span below the top axis.
- Position the two-row legend at the verified layer-relative center coordinates corresponding to approximately 1% right clearance and 3% top clearance; never let it touch an axis or overlap a curve.
- 8 × 6.3 inch page with a 14 × 10 cm layer, following the installed EIS workflow.
- Place the layer at 3.6 cm from the left and 2.3 cm from the top. This optically compensates for the wider right DSC title and bottom temperature title so the complete dual-axis artwork is centered.
- Export PNG at 1800 px width and preserve Origin’s natural page export without stretching.
- Editable workbook, curves, axes, legend, `Exo` direction marker, and preliminary thermal labels.
- No destructive smoothing: keep every raw column; the displayed DSC may use only the documented linear baseline correction and vertical offset, and the displayed TG may use only the documented rolling-median trace.

## Verify and review

Run:

```powershell
<python.exe> <skill-dir>\scripts\verify_outputs.py "<output directory>"
```

Inspect each PNG at original detail. Confirm that curves and labels are not clipped, the two axes match their curve colors, the legend and `Exo` marker are visible, and preliminary event labels do not overlap a curve or axis.

Stage every OPJU and PNG in a temporary directory. Publish or replace final files only after all selected CSV files have plotted successfully; never delete a valid prior result before its replacement is ready.

Before declaring final delivery, provide the PNG and OPJU preview to the user and wait for approval or revision notes. Do not call an unreviewed preview the final figure.

## Outputs

For each input CSV, create only:

```text
<sample>_DSC-TG.opju
<sample>_DSC-TG.png
```

Temporary CSV and JSON files must be removed after Origin exits.

## Failure handling

- If the parser cannot identify the NETZSCH columns, report the detected header and missing roles.
- If the baseline window contains too few points, stop and request an explicit window rather than inventing a correction.
- If Origin COM automation is unavailable, report that Origin must be installed and registered.
- Never silently fall back to another plotting backend.
