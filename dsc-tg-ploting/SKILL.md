---
name: dsc-tg-ploting
description: Create editable Origin DSC–TG dual-axis plots from NETZSCH thermal-analysis CSV exports. Use when Codex needs to parse UTF-16/UTF-8 DSC/TG CSV files, preserve raw thermal-analysis data, apply traceable DSC baseline correction and TG normalization, reproduce the visual structure of Fig. 1a in Jiang et al. (Ceramics International, 2026), or deliver publication-style OPJU and PNG previews for high-temperature sealing glass powders.
---

# DSC-TG-ploting

Use the bundled deterministic workflow. Origin must create the graph and editable project; do not replace it with Matplotlib, R, or another plotting backend.

## Input contract

Obtain:

1. One NETZSCH DSC/TG `.csv` file, a directory containing CSV files, or an
   ordered selection of at least two CSV files for one overlay comparison.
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

Use `-BaselineFromC` and `-BaselineToC` together only when the automatic pre-transition baseline window is unsuitable. The manual interval also becomes the retained data window: rows outside it are discarded before calculations and are not written to Origin. Use `-Overwrite` only when replacement of the exact generated outputs is intended.

## Data rules

- Decode UTF-16LE NETZSCH exports and UTF-8 CSV files.
- Find the real data header beginning with `##Temp`; do not assume a fixed metadata-row count.
- Require numeric temperature, DSC, and mass columns.
- In automatic mode, plot the first heating segment and preserve every valid point from it. In manual mode, discard rows outside the requested interval before all DSC/TG calculations and Origin output.
- Convert `DSC/(uV/mg)` to `mW/mg` by dividing by `Sensit./(uV/mW)` when a finite positive sensitivity is available.
- Preserve raw DSC, sensitivity, raw mass, time, segment, and gas-flow columns in the Origin workbook.
- Fit a first-order pre-transition DSC baseline and store the fitted baseline, corrected DSC, and the vertical plotting offset as separate, traceable values.
- Normalize plotted TG to the median mass near 50 °C while retaining the raw mass percentage.
- Store both the unfiltered normalized TG and a centered 2 °C rolling-median display trace; never overwrite the raw mass data.
- Treat automatic `Tg` and `Tp` labels as preliminary editable annotations, not definitive thermal-property measurements.
- Never infer atmosphere identity from a `purge1` or `purge2` column name.

## Plot contract

Follow [the Fig. 1a style contract](references/fig1a-style.md):

- Two overlaid, X-linked Origin layers using the classic `DOUBLEY` template:
  TG on layer 1 with the left Y axis and DSC on layer 2 with the right Y axis.
  This preserves independent Y scales in Origin 2021/2021b and newer.
- Black TG curve and left axis; red DSC curve and right axis.
- In comparison mode, preserve black TG/red DSC for group 1 and use dark-green TG
  (`#2E7D32`)/dark-blue DSC (`#1F5AA6`) for group 2. Use the declared
  extension palette for later groups and identify every sample and signal in
  the legend.
- Temperature on X, no grid, top frame line without top ticks or labels.
- Use the EIS typography contract: Arial, 22 pt axis titles, 20 pt tick labels, and 2 pt axis/tick lines.
- Add approximately 10% upper data headroom to both Y scales before nice-number rounding so the upper-right legend does not cover either curve.
- Use a two-row `TG`/`DSC` legend in the upper right. Adapt its initial font size to the longest sample name and number of entries, then use Origin's rendered `Legend.dx`/`Legend.dy` dimensions to cap its width and height.
- Position the legend from its top-left coordinate using the rendered width and height so its right and top edges retain 2.5% axis-span clearance. Validate all four rendered edges against the layer bounds before publishing.
- 8 × 6.3 inch page with both overlaid layers using the same 14 × 10 cm frame, following the installed EIS workflow.
- Place both layers 3.6 cm from the left and 2.3 cm from the top. This optically compensates for the wider right DSC title and bottom temperature title so the complete dual-axis artwork is centered.
- Export PNG at 1800 px width and preserve Origin’s natural page export without stretching.
- Editable workbook, curves, axes, legend, `Exo` direction marker, and preliminary thermal labels.
- In each non-comparison graph, render the preliminary value as
  `Tg = xxx.x °C` in a white box with a red border and dark text. Measure the
  Origin-rendered label and legend, then search a whole-layer adaptive grid for
  the closest collision-free position with at least 1.5% X-span and 2% Y-span
  clearance from both plotted curve segments. Reject candidates that collide
  with the legend, Tp, Exo, or layer bounds. Draw an arrow from the selected box
  edge to the detected Tg point. Do not use a fixed upper-left fallback; fail
  clearly if no safe candidate exists, and do not invent a label when Tg is null.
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

For ordinary single-file or folder processing, create for each input CSV:

```text
<sample>_DSC-TG.opju
<sample>_DSC-TG.png
```

For an ordered comparison selection, create one shared editable project and
PNG named from the selected samples. Keep one complete workbook per input
sample in the OPJU and overlay all curves on the same linked Double-Y graph.
Omit automatic Tg/Tp text labels from comparison graphs to prevent ambiguous
overlap, while retaining the preliminary values in the result diagnostics.

Close the saved project before Origin exits so Windows releases the OPJU handle.
Temporary CSV and JSON files must be removed after Origin exits.

## Failure handling

- If the parser cannot identify the NETZSCH columns, report the detected header and missing roles.
- If the baseline or retained-data window contains too few points, stop and request a wider explicit window rather than inventing a correction.
- If Origin COM automation is unavailable, report that Origin must be installed and registered.
- Never silently fall back to another plotting backend.
