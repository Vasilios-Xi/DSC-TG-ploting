"""Parse NETZSCH DSC/TG CSV exports and prepare traceable Origin plotting data."""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import re
from pathlib import Path

import numpy as np
import pandas as pd


OUTPUT_COLUMNS = [
    "temperature_C",
    "time_min",
    "dsc_raw_uV_mg",
    "sensitivity_uV_mW",
    "dsc_raw_mW_mg",
    "dsc_baseline_mW_mg",
    "dsc_plot_mW_mg",
    "mass_raw_percent",
    "tg_normalized_percent",
    "tg_plot_percent",
    "segment",
    "gas_flow_mL_min",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Prepare NETZSCH DSC/TG data for Origin.")
    parser.add_argument("input_file", type=Path)
    parser.add_argument("work_dir", type=Path)
    parser.add_argument("--baseline-from-c", type=float)
    parser.add_argument("--baseline-to-c", type=float)
    return parser.parse_args()


def decode_export(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    candidates = ["utf-16", "utf-8-sig", "gb18030", "cp1252"]
    errors: list[str] = []
    for encoding in candidates:
        try:
            text = raw.decode(encoding)
        except UnicodeError as exc:
            errors.append(f"{encoding}: {exc}")
            continue
        if "Temp" in text and ("DSC" in text or "Mass" in text):
            return text, encoding
    raise UnicodeError("Unable to decode thermal-analysis CSV. " + " | ".join(errors))


def parse_metadata(lines: list[str], header_index: int) -> dict[str, str]:
    metadata: dict[str, str] = {}
    for line in lines[:header_index]:
        stripped = line.strip()
        if not stripped.startswith("#") or "," not in stripped:
            continue
        key, value = stripped.split(",", 1)
        key = key.lstrip("#").strip().rstrip(":").strip()
        if key:
            metadata[key] = value.strip()
    return metadata


def normalized_name(value: object) -> str:
    text = str(value).strip().lower().replace("μ", "u").replace("µ", "u")
    return re.sub(r"\s+", "", text)


def find_column(columns: list[str], role: str) -> str | None:
    normalized = {column: normalized_name(column) for column in columns}
    predicates = {
        "temperature": lambda name: name.startswith("temp") and ("c" in name or "°" in name),
        "time": lambda name: name.startswith("time"),
        "dsc": lambda name: name.startswith("dsc"),
        "mass": lambda name: name.startswith("mass"),
        "sensitivity": lambda name: name.startswith("sensit"),
        "segment": lambda name: name == "segment",
        "gas": lambda name: name.startswith("gasflow"),
    }
    for column, name in normalized.items():
        if predicates[role](name):
            return column
    return None


def read_table(text: str) -> tuple[pd.DataFrame, dict[str, str], list[str]]:
    lines = text.splitlines()
    header_index = next(
        (
            index
            for index, line in enumerate(lines)
            if line.lstrip().startswith("##") and "Temp" in line and "," in line
        ),
        -1,
    )
    if header_index < 0:
        raise ValueError("No data header beginning with ##Temp was found.")
    header = lines[header_index].lstrip("#").strip()
    body = "\n".join([header, *lines[header_index + 1 :]])
    reader = csv.reader(io.StringIO(body), skipinitialspace=True)
    rows = list(reader)
    if len(rows) < 2:
        raise ValueError("The data table is empty.")
    columns = [value.strip() for value in rows[0]]
    width = len(columns)
    valid_rows = [row[:width] for row in rows[1:] if len(row) >= width]
    frame = pd.DataFrame(valid_rows, columns=columns)
    return frame, parse_metadata(lines, header_index), columns


def numeric(frame: pd.DataFrame, column: str | None, default: float = math.nan) -> pd.Series:
    if column is None:
        return pd.Series(np.full(len(frame), default), index=frame.index, dtype=float)
    return pd.to_numeric(frame[column].astype(str).str.strip(), errors="coerce")


def nice_step(span: float, target_intervals: int = 5) -> float:
    if not math.isfinite(span) or span <= 0:
        return 1.0
    raw = span / target_intervals
    exponent = math.floor(math.log10(raw))
    fraction = raw / (10**exponent)
    factor = min((1.0, 2.0, 2.5, 5.0, 10.0), key=lambda item: abs(item - fraction))
    return float(factor * (10**exponent))


def rounded_axis(low: float, high: float, *, include_zero: bool = False) -> dict[str, float]:
    if math.isclose(low, high):
        padding = max(abs(low) * 0.05, 0.1)
        low -= padding
        high += padding
    span = high - low
    low -= 0.06 * span
    high += 0.08 * span
    if include_zero:
        low = 0.0
    step = nice_step(high - low)
    axis_low = 0.0 if include_zero else math.floor(low / step) * step
    axis_high = math.ceil(high / step) * step
    if axis_high <= axis_low:
        axis_high = axis_low + step
    return {"from": float(axis_low), "to": float(axis_high), "inc": float(step)}


def smooth_on_grid(
    temperature: np.ndarray, values: np.ndarray, window_c: int = 11
) -> tuple[np.ndarray, np.ndarray]:
    start = int(math.ceil(max(50.0, float(temperature.min()))))
    stop = int(math.floor(float(temperature.max())))
    grid = np.arange(start, stop + 1, dtype=float)
    interpolated = np.interp(grid, temperature, values)
    window = max(3, int(window_c))
    if window % 2 == 0:
        window += 1
    kernel = np.ones(window, dtype=float) / window
    padded = np.pad(interpolated, window // 2, mode="edge")
    smoothed = np.convolve(padded, kernel, mode="valid")
    return grid, smoothed


def preliminary_events(
    temperature: np.ndarray, dsc_corrected: np.ndarray
) -> dict[str, float | None]:
    grid, smooth = smooth_on_grid(temperature, dsc_corrected)
    derivative = np.gradient(smooth, grid)
    search_low = float(temperature.min()) + 0.42 * float(np.ptp(temperature))
    search_high = float(temperature.min()) + 0.84 * float(np.ptp(temperature))
    mask = (grid >= search_low) & (grid <= search_high)
    if mask.sum() < 20:
        return {"tg_C": None, "tp_C": None, "transition_midpoint_C": None}

    candidate_indices = np.flatnonzero(mask)
    midpoint_index = int(candidate_indices[np.argmax(derivative[mask])])
    if (
        float(np.ptp(smooth[mask])) <= 1e-12
        or float(derivative[midpoint_index]) <= 1e-12
    ):
        return {"tg_C": None, "tp_C": None, "transition_midpoint_C": None}
    midpoint = float(grid[midpoint_index])

    pre_mask = (grid >= midpoint - 140.0) & (grid <= midpoint - 50.0)
    tangent_mask = (grid >= midpoint - 8.0) & (grid <= midpoint + 8.0)
    tg_value: float | None = None
    if pre_mask.sum() >= 20 and tangent_mask.sum() >= 8:
        pre_slope, pre_intercept = np.polyfit(grid[pre_mask], smooth[pre_mask], 1)
        tan_slope, tan_intercept = np.polyfit(grid[tangent_mask], smooth[tangent_mask], 1)
        denominator = tan_slope - pre_slope
        if abs(denominator) > 1e-12:
            intersection = (pre_intercept - tan_intercept) / denominator
            if midpoint - 100.0 <= intersection <= midpoint:
                tg_value = float(intersection)
    if tg_value is None:
        threshold = 0.12 * float(derivative[midpoint_index])
        before = np.flatnonzero((grid < midpoint) & (grid >= midpoint - 120.0) & (derivative >= threshold))
        if before.size:
            tg_value = float(grid[int(before[0])])

    dsc_span = max(float(np.ptp(smooth)), 1e-12)
    tp_low = midpoint + 20.0
    tp_high = min(midpoint + 220.0, float(temperature.max()) - 30.0)
    tp_mask = (grid >= tp_low) & (grid <= tp_high)
    tp_value: float | None = None
    candidates = np.flatnonzero(
        (smooth[1:-1] < smooth[:-2]) & (smooth[1:-1] <= smooth[2:])
    ) + 1
    candidates = candidates[tp_mask[candidates]]
    scored: list[tuple[float, int]] = []
    for index in candidates:
        left = smooth[midpoint_index:index]
        right = smooth[index : min(len(smooth), index + 120)]
        if left.size < 5 or right.size < 5:
            continue
        prominence = min(float(left.max() - smooth[index]), float(right.max() - smooth[index]))
        if prominence >= 0.04 * dsc_span:
            scored.append((prominence, int(index)))
    if scored:
        _, best_index = max(scored)
        tp_value = float(grid[best_index])

    return {
        "tg_C": tg_value,
        "tp_C": tp_value,
        "transition_midpoint_C": midpoint,
    }


def safe_stem(value: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]+', "_", value).strip(" ._")
    return cleaned or "DSC-TG"


def choose_sample(metadata: dict[str, str], input_file: Path) -> str:
    for key in ("SAMPLE", "IDENTITY"):
        value = metadata.get(key, "").strip()
        if value:
            return value
    stem = re.sub(r"^ExpDat_", "", input_file.stem, flags=re.IGNORECASE)
    return re.sub(r"\(\d+\)$", "", stem).strip() or input_file.stem


def prepare(
    frame: pd.DataFrame,
    metadata: dict[str, str],
    columns: list[str],
    input_file: Path,
    baseline_from_c: float | None,
    baseline_to_c: float | None,
) -> tuple[pd.DataFrame, dict[str, object]]:
    roles = {role: find_column(columns, role) for role in (
        "temperature", "time", "dsc", "mass", "sensitivity", "segment", "gas"
    )}
    missing = [role for role in ("temperature", "dsc", "mass") if roles[role] is None]
    if missing:
        raise ValueError(f"Missing required columns {missing}; detected header: {columns}")

    temperature = numeric(frame, roles["temperature"])
    time = numeric(frame, roles["time"])
    dsc_raw = numeric(frame, roles["dsc"])
    mass_raw = numeric(frame, roles["mass"])
    sensitivity = numeric(frame, roles["sensitivity"], default=1.0)
    segment = numeric(frame, roles["segment"], default=1.0)
    gas = numeric(frame, roles["gas"])

    clean = pd.DataFrame(
        {
            "temperature_C": temperature,
            "time_min": time,
            "dsc_raw_uV_mg": dsc_raw,
            "sensitivity_uV_mW": sensitivity,
            "mass_raw_percent": mass_raw,
            "segment": segment,
            "gas_flow_mL_min": gas,
        }
    ).dropna(subset=["temperature_C", "dsc_raw_uV_mg", "mass_raw_percent"])
    if len(clean) < 100:
        raise ValueError("Fewer than 100 valid DSC/TG rows remain after numeric cleaning.")

    valid_segments = clean["segment"].dropna()
    first_segment = float(valid_segments.iloc[0]) if not valid_segments.empty else 1.0
    clean = clean[np.isclose(clean["segment"], first_segment)].copy()
    clean = clean.sort_values("time_min", kind="stable").reset_index(drop=True)
    if len(clean) < 100:
        raise ValueError("The first heating segment contains fewer than 100 valid rows.")

    sensitivity_values = clean["sensitivity_uV_mW"].to_numpy(dtype=float, copy=True)
    valid_sensitivity = np.isfinite(sensitivity_values) & (sensitivity_values > 0)
    if not valid_sensitivity.any():
        sensitivity_values[:] = 1.0
        sensitivity_source = "defaulted to 1.0 because no finite positive sensitivity was present"
    else:
        replacement = float(np.median(sensitivity_values[valid_sensitivity]))
        sensitivity_values[~valid_sensitivity] = replacement
        sensitivity_source = "CSV sensitivity column"
    clean["sensitivity_uV_mW"] = sensitivity_values
    clean["dsc_raw_mW_mg"] = (
        clean["dsc_raw_uV_mg"].to_numpy(dtype=float) / sensitivity_values
    )

    source_heating_rows = int(len(clean))
    source_temperature = clean["temperature_C"].to_numpy(dtype=float)
    source_t_min = float(source_temperature.min())
    source_t_max = float(source_temperature.max())
    if (baseline_from_c is None) ^ (baseline_to_c is None):
        raise ValueError("--baseline-from-c and --baseline-to-c must be supplied together.")
    if baseline_from_c is None:
        source_t_span = source_t_max - source_t_min
        baseline_from = max(100.0, source_t_min + 0.06 * source_t_span)
        baseline_to = source_t_min + 0.55 * source_t_span
        baseline_mode = "automatic pre-transition window"
        data_window_mode = "full first heating segment"
        discarded_rows = 0
    else:
        baseline_from = float(baseline_from_c)
        baseline_to = float(baseline_to_c)
        baseline_mode = "user-specified window with data truncation"
        data_window_mode = "manual interval; rows outside were discarded"
    if (
        not math.isfinite(baseline_from)
        or not math.isfinite(baseline_to)
        or not baseline_from < baseline_to
    ):
        raise ValueError("DSC 基线起点温度必须低于终点温度。")
    if baseline_from_c is not None and (
        baseline_from < source_t_min or baseline_to > source_t_max
    ):
        raise ValueError(
            f"手动 DSC 基线区间 {baseline_from:g}–{baseline_to:g} °C "
            f"超出当前升温段 {source_t_min:g}–{source_t_max:g} °C。"
        )

    if baseline_from_c is not None:
        manual_mask = (
            (source_temperature >= baseline_from)
            & (source_temperature <= baseline_to)
        )
        retained_rows = int(manual_mask.sum())
        if retained_rows < 100:
            raise ValueError(
                f"手动 DSC 基线及保留区间 {baseline_from:g}–{baseline_to:g} °C "
                f"只有 {retained_rows} 个数据点，至少需要 100 个。"
            )
        clean = clean.loc[manual_mask].reset_index(drop=True)
        discarded_rows = source_heating_rows - retained_rows

    t = clean["temperature_C"].to_numpy(dtype=float)
    dsc = clean["dsc_raw_mW_mg"].to_numpy(dtype=float)
    t_min = float(t.min())
    t_max = float(t.max())
    t_span = t_max - t_min
    baseline_mask = (t >= baseline_from) & (t <= baseline_to)
    if int(baseline_mask.sum()) < 100:
        raise ValueError(
            f"DSC 基线区间 {baseline_from:g}–{baseline_to:g} °C "
            f"只有 {int(baseline_mask.sum())} 个数据点，至少需要 100 个。"
        )

    # Fit binned medians so each temperature interval contributes similarly.
    baseline_frame = pd.DataFrame({"temperature": t[baseline_mask], "dsc": dsc[baseline_mask]})
    baseline_frame["bin"] = np.floor(baseline_frame["temperature"] / 2.0)
    binned = baseline_frame.groupby("bin", as_index=False).agg(
        temperature=("temperature", "median"),
        dsc=("dsc", "median"),
    )
    if len(binned) < 2:
        raise ValueError(
            "DSC 基线区间过窄，无法得到至少两个独立温度区间用于线性拟合。"
        )
    slope, intercept = np.polyfit(binned["temperature"], binned["dsc"], 1)
    baseline = slope * t + intercept
    corrected = dsc - baseline
    corrected_span = max(float(np.ptp(corrected)), 1e-12)
    vertical_offset = -float(corrected.min()) + 0.035 * corrected_span
    dsc_plot = corrected + vertical_offset

    initial_mask = (t >= max(t_min, 45.0)) & (t <= min(t_max, 55.0))
    if initial_mask.sum() < 10:
        initial_mask = t <= t_min + 0.03 * t_span
    mass_reference = float(np.median(clean.loc[initial_mask, "mass_raw_percent"]))
    if not math.isfinite(mass_reference) or mass_reference <= 0:
        raise ValueError("Unable to determine a finite positive TG reference mass.")
    tg_normalized = clean["mass_raw_percent"].to_numpy(dtype=float) / mass_reference * 100.0
    points_per_c = len(clean) / max(t_span, 1e-12)
    tg_window_points = max(5, int(round(points_per_c * 2.0)))
    if tg_window_points % 2 == 0:
        tg_window_points += 1
    tg_plot = (
        pd.Series(tg_normalized)
        .rolling(tg_window_points, center=True, min_periods=1)
        .median()
        .to_numpy(dtype=float)
    )

    clean["dsc_baseline_mW_mg"] = baseline
    clean["dsc_plot_mW_mg"] = dsc_plot
    clean["tg_normalized_percent"] = tg_normalized
    clean["tg_plot_percent"] = tg_plot
    clean = clean[OUTPUT_COLUMNS]

    events = preliminary_events(t, corrected)
    if baseline_from_c is not None:
        x_from = float(baseline_from_c)
        x_to = float(baseline_to_c)
        x_step = nice_step(x_to - x_from)
    else:
        x_step = 200.0 if t_max >= 700 else 100.0
        x_from = 0.0
        x_to = math.ceil(t_max / x_step) * x_step
    annotation_headroom_fraction = 0.18 if events["tg_C"] is not None else 0.10
    tg_data_low = float(tg_plot.min())
    tg_data_high = float(tg_plot.max())
    tg_data_span = max(tg_data_high - tg_data_low, 1e-12)
    tg_axis = rounded_axis(
        tg_data_low,
        tg_data_high + annotation_headroom_fraction * tg_data_span,
    )
    dsc_axis = rounded_axis(
        0.0,
        float(dsc_plot.max()) * (1.0 + annotation_headroom_fraction),
        include_zero=True,
    )

    def mapped_left_y(event_temperature: float | None) -> float | None:
        if event_temperature is None:
            return None
        event_dsc = float(np.interp(event_temperature, t, dsc_plot))
        fraction = (event_dsc - dsc_axis["from"]) / (dsc_axis["to"] - dsc_axis["from"])
        return tg_axis["from"] + fraction * (tg_axis["to"] - tg_axis["from"])

    sample = choose_sample(metadata, input_file)
    start_band = tg_normalized[t <= t_min + 0.03 * t_span]
    end_band = tg_normalized[t >= t_max - 0.03 * t_span]
    diagnostics: dict[str, object] = {
        "source_file": str(input_file.resolve()),
        "encoding": metadata.pop("_encoding", None),
        "sample": sample,
        "output_stem": f"{safe_stem(sample)}_DSC-TG",
        "metadata": metadata,
        "detected_columns": roles,
        "source_rows": int(len(frame)),
        "heating_segment": first_segment,
        "heating_rows": int(len(clean)),
        "temperature_range_C": [t_min, t_max],
        "source_heating_rows": source_heating_rows,
        "source_temperature_range_C": [source_t_min, source_t_max],
        "data_window": {
            "mode": data_window_mode,
            "requested_from_C": (
                baseline_from if baseline_from_c is not None else None
            ),
            "requested_to_C": (
                baseline_to if baseline_to_c is not None else None
            ),
            "discarded_rows": discarded_rows,
        },
        "sensitivity_source": sensitivity_source,
        "baseline": {
            "mode": baseline_mode,
            "from_C": baseline_from,
            "to_C": baseline_to,
            "slope_mW_mg_per_C": float(slope),
            "intercept_mW_mg": float(intercept),
            "vertical_offset_mW_mg": vertical_offset,
        },
        "tg_normalization_reference_percent": mass_reference,
        "tg_display_filter": {
            "method": "centered rolling median",
            "window_C": 2.0,
            "window_points": tg_window_points,
        },
        "mass_change_percent_points": float(np.median(end_band) - np.median(start_band)),
        "events_preliminary": events,
        "axes": {
            "x": {"from": float(x_from), "to": float(x_to), "inc": x_step},
            "tg": tg_axis,
            "dsc": dsc_axis,
            "upper_headroom_fraction_before_rounding": annotation_headroom_fraction,
        },
        "annotations": {
            "tg_y_left": mapped_left_y(events["tg_C"]),
            "tp_y_left": mapped_left_y(events["tp_C"]),
        },
        "columns": OUTPUT_COLUMNS,
    }
    return clean, diagnostics


def prepare_file(
    input_file: Path | str,
    work_dir: Path | str,
    baseline_from_c: float | None = None,
    baseline_to_c: float | None = None,
) -> dict[str, object]:
    """Prepare one source CSV and write the deterministic Origin staging files."""

    input_file = Path(input_file).resolve()
    if not input_file.is_file() or input_file.suffix.lower() != ".csv":
        raise ValueError(f"Input must be an existing .csv file: {input_file}")
    work_dir = Path(work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)

    text, encoding = decode_export(input_file)
    frame, metadata, columns = read_table(text)
    metadata["_encoding"] = encoding
    data, diagnostics = prepare(
        frame,
        metadata,
        columns,
        input_file,
        baseline_from_c,
        baseline_to_c,
    )
    csv_path = work_dir / "origin_data.csv"
    summary_path = work_dir / "summary.json"
    data.to_csv(csv_path, index=False, float_format="%.12g")
    summary_path.write_text(
        json.dumps(diagnostics, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return diagnostics


def main() -> int:
    args = parse_args()
    diagnostics = prepare_file(
        args.input_file,
        args.work_dir,
        args.baseline_from_c,
        args.baseline_to_c,
    )
    # Keep stdout ASCII-safe for Windows PowerShell consoles using legacy code pages.
    print(json.dumps(diagnostics, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
