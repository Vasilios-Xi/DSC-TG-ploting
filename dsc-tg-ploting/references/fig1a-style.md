# Fig. 1a style contract

Reference:

K. Jiang et al., “Thermal stability of BaO–SiO2–B2O3–MgO–Al2O3 glass seals in reversible solid oxide cells,” *Ceramics International* (2026), DOI: 10.1016/j.ceramint.2026.06.190.

Publisher page: https://doi.org/10.1016/j.ceramint.2026.06.190

## Structural features to reproduce

- Temperature is the shared horizontal axis.
- TG is a thin black curve using the black left Y axis.
- DSC is a red curve using the red independent right Y axis.
- The graph has a white background and no grid.
- The top frame is visible but carries no tick labels.
- A two-row TG/DSC legend is placed at the upper right with EIS-style bounds: 1% X-span clearance from the right axis and 3.2% Y-span clearance from the top axis.
- Extend the upper ends of both Y axes enough to keep the legend clear of both data curves.
- An `Exo` direction marker is placed beside the right axis.
- Thermal events use compact editable annotations; a standalone graph displays its numeric `Tg` in a small white callout with a red border and dark text.
- Standalone graphs show the preliminary Tg value as `Tg = xxx.x °C`. The
  rendered text box must avoid the legend, both plotted curves, the Tp label,
  the Exo marker, and layer boundaries. Search adaptive candidates across the
  whole layer instead of fixing the box at the upper left, and fail if none is
  safe. An arrow from the box edge must terminate at the detected Tg point.
  Comparison graphs omit thermal-event text.
- Match the installed EIS workflow for typography and axes: Arial, 22 pt axis titles, 20 pt tick labels, and 2 pt axis/tick lines.

## Adaptations for standalone user figures

- Preserve explicit DSC units on the right axis because the source panel relies partly on its surrounding article context.
- Use the EIS workflow’s 8 × 6.3 inch standalone page and 14 × 10 cm layer instead of copying the original multi-panel dimensions.
- Keep the complete dual-axis artwork near the optical center by placing the layer 3.6 cm from the left and 2.3 cm from the top.
- Scale both Y axes to the actual sample data; do not copy the paper’s 99–100% TG range or 0–0.20 DSC range.
- Keep automatic event labels editable and preliminary.
- Retain the complete raw and derived datasets inside the OPJU.
