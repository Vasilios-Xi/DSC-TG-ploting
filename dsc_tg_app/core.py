"""Reusable orchestration for the DSC-TG-ploting desktop application."""

from __future__ import annotations

import json
import locale
import math
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SKILL_SCRIPTS = PROJECT_ROOT / "dsc-tg-ploting" / "scripts"
if SKILL_SCRIPTS.is_dir() and str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

from normalize_origin_png import normalize_png
from prepare_dsc_tg_data import (
    choose_sample,
    decode_export,
    nice_step,
    prepare_file,
    read_table,
    safe_stem,
)
from verify_outputs import verify_output_directory


InputSelection = Path | str | Sequence[Path | str]

COMPARISON_STYLES: tuple[dict[str, str], ...] = (
    {"tg_color": "#272727", "dsc_color": "#E53935"},
    {"tg_color": "#2E7D32", "dsc_color": "#1F5AA6"},
    {"tg_color": "#6A3D9A", "dsc_color": "#C44E9B"},
    {"tg_color": "#546E7A", "dsc_color": "#FF7043"},
    {"tg_color": "#8B5A2B", "dsc_color": "#00A6A6"},
    {"tg_color": "#7CB342", "dsc_color": "#D4A000"},
)


def list_csv_files(input_path: InputSelection) -> list[Path]:
    """Return selected CSV files, or all top-level CSV files in a directory."""

    if isinstance(input_path, Sequence) and not isinstance(
        input_path,
        (str, bytes, Path),
    ):
        files: list[Path] = []
        seen: set[str] = set()
        for selected in input_path:
            path = Path(selected).resolve()
            if not path.is_file():
                raise FileNotFoundError(f"所选 CSV 文件不存在：{path}")
            if path.suffix.lower() != ".csv":
                raise ValueError(f"所选文件必须是 .csv 文件：{path}")
            key = str(path).casefold()
            if key in seen:
                raise ValueError(f"同一个 CSV 文件被重复选择：{path.name}")
            seen.add(key)
            files.append(path)
        if not files:
            raise ValueError("没有选择 CSV 文件。")
        return files

    path = Path(input_path).resolve()
    if path.is_file():
        if path.suffix.lower() != ".csv":
            raise ValueError("输入文件必须是 .csv 文件。")
        return [path]
    if path.is_dir():
        files = sorted(
            (
                item
                for item in path.iterdir()
                if item.is_file() and item.suffix.lower() == ".csv"
            ),
            key=lambda item: item.name.casefold(),
        )
        if not files:
            raise ValueError(f"文件夹中没有 CSV 文件：{path}")
        return files
    raise FileNotFoundError(f"输入路径不存在：{path}")


def validate_baseline_range(
    baseline_from_c: float | None,
    baseline_to_c: float | None,
) -> tuple[float | None, float | None]:
    """Validate an optional manual DSC baseline and retained-data interval."""

    if (baseline_from_c is None) ^ (baseline_to_c is None):
        raise ValueError("手动区间的起点和终点必须同时填写。")
    if baseline_from_c is None:
        return None, None
    start = float(baseline_from_c)
    end = float(baseline_to_c)
    if not math.isfinite(start) or not math.isfinite(end) or start >= end:
        raise ValueError("手动区间必须是有限数值，且起点温度低于终点温度。")
    return start, end


def inspect_inputs(input_path: InputSelection) -> list[dict[str, Any]]:
    """Inspect sample names and deterministic output stems without changing data."""

    inspected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for source in list_csv_files(input_path):
        text, encoding = decode_export(source)
        _frame, metadata, _columns = read_table(text)
        sample = choose_sample(metadata, source)
        output_stem = f"{safe_stem(sample)}_DSC-TG"
        key = output_stem.casefold()
        if key in seen:
            raise ValueError(
                f"多个 CSV 会生成同名结果“{output_stem}”，请先调整样品名或分批处理。"
            )
        seen.add(key)
        inspected.append(
            {
                "source_file": source,
                "sample": sample,
                "output_stem": output_stem,
                "encoding": encoding,
            }
        )
    return inspected


def comparison_output_stem(inspected: Sequence[dict[str, Any]]) -> str:
    """Build one deterministic and readable stem for an overlay comparison."""

    if len(inspected) < 2:
        raise ValueError("多文件对比至少需要选择 2 个 CSV 文件。")
    sample_stems = [safe_stem(str(item["sample"])) for item in inspected]
    readable = "_vs_".join(sample_stems)
    if len(readable) > 120:
        readable = f"{sample_stems[0][:80]}_等{len(sample_stems)}组"
    return f"{readable}_对比_DSC-TG"


def _comparison_legend_settings(
    diagnostics: Sequence[dict[str, Any]],
) -> dict[str, float | int]:
    """Return conservative legend constraints for an overlay graph."""

    row_count = max(2, 2 * len(diagnostics))
    longest_label_chars = max(
        len(str(item["sample"])) + len(" DSC")
        for item in diagnostics
    )
    font_size = 15
    if longest_label_chars > 24:
        font_size = min(font_size, 14)
    if longest_label_chars > 32:
        font_size = min(font_size, 13)
    if longest_label_chars > 40:
        font_size = min(font_size, 12)
    if row_count > 8:
        font_size = min(font_size, 13)
    if row_count > 12:
        font_size = min(font_size, 11)
    if row_count > 16:
        font_size = min(font_size, 9)
    return {
        "font_size_pt": font_size,
        "minimum_font_size_pt": 9,
        "maximum_width_fraction": 0.62,
        "maximum_height_fraction": 0.72,
        "right_margin_fraction": 0.025,
        "top_margin_fraction": 0.025,
        "display_name_max_chars": 48,
        "row_count": row_count,
        "longest_label_chars": longest_label_chars,
    }


def _combined_comparison_axes(
    diagnostics: Sequence[dict[str, Any]],
) -> dict[str, dict[str, float]]:
    axes: dict[str, dict[str, float]] = {}
    for axis_name in ("x", "tg", "dsc"):
        lows = [
            float(item["axes"][axis_name]["from"])
            for item in diagnostics
        ]
        highs = [
            float(item["axes"][axis_name]["to"])
            for item in diagnostics
        ]
        low = min(lows)
        high = max(highs)
        if axis_name == "x":
            step = nice_step(high - low)
            if high <= low:
                high = low + step
            axes[axis_name] = {
                "from": float(low),
                "to": float(high),
                "inc": float(step),
            }
            continue
        span = high - low
        if axis_name == "tg":
            legend_headroom = min(
                0.10 + 0.05 * max(0, len(diagnostics) - 2),
                0.35,
            )
            high += legend_headroom * span
        elif axis_name == "dsc":
            legend_headroom = min(
                0.20 + 0.08 * max(0, len(diagnostics) - 2),
                0.50,
            )
            high += legend_headroom * span
        step = nice_step(high - low)
        axis_low = (
            0.0
            if axis_name == "dsc"
            else math.floor(low / step) * step
        )
        axis_high = math.ceil(high / step) * step
        if axis_high <= axis_low:
            axis_high = axis_low + step
        axes[axis_name] = {
            "from": float(axis_low),
            "to": float(axis_high),
            "inc": float(step),
        }
    return axes


def expected_output_paths(
    input_path: InputSelection,
    output_directory: Path | str,
    *,
    comparison: bool = False,
) -> list[Path]:
    destination = Path(output_directory).resolve()
    inspected = inspect_inputs(input_path)
    stems = (
        [comparison_output_stem(inspected)]
        if comparison
        else [str(item["output_stem"]) for item in inspected]
    )
    return [
        destination / f"{stem}{suffix}"
        for stem in stems
        for suffix in (".opju", ".png")
    ]


def existing_output_files(
    input_path: InputSelection,
    output_directory: Path | str,
    *,
    comparison: bool = False,
) -> list[Path]:
    return [
        path
        for path in expected_output_paths(
            input_path,
            output_directory,
            comparison=comparison,
        )
        if path.exists()
    ]


def plot_script_path() -> Path:
    """Resolve the shared skill plotting script in source and frozen builds."""

    if getattr(sys, "frozen", False):
        return (
            Path(getattr(sys, "_MEIPASS"))
            / "app_resources"
            / "plot_origin_dsc_tg.ps1"
        )
    return SKILL_SCRIPTS / "plot_origin_dsc_tg.ps1"


def powershell_executable() -> Path:
    system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    executable = (
        system_root
        / "System32"
        / "WindowsPowerShell"
        / "v1.0"
        / "powershell.exe"
    )
    if not executable.is_file():
        raise FileNotFoundError("找不到 Windows PowerShell。")
    return executable


def _decode_process_bytes(data: bytes) -> str:
    if not data:
        return ""
    candidates = ("utf-8-sig", locale.getpreferredencoding(False), "gb18030")
    for encoding in candidates:
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def _run_origin_plotter(
    prepared_manifest: Path,
    stage: Path,
    result_json: Path,
) -> None:
    script = plot_script_path()
    if not script.is_file():
        raise FileNotFoundError(f"缺少 Origin 绘图脚本：{script}")
    command = [
        str(powershell_executable()),
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script),
        "-PreparedManifestPath",
        str(prepared_manifest),
        "-OutputDirectory",
        str(stage),
        "-ResultJsonPath",
        str(result_json),
        "-SkipPngNormalization",
        "-StagingOutput",
    ]
    completed = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=False,
    )
    if completed.returncode != 0:
        stderr = _decode_process_bytes(completed.stderr).strip()
        stdout = _decode_process_bytes(completed.stdout).strip()
        details = stderr or stdout or "Origin 自动化进程未返回错误详情。"
        raise RuntimeError(
            f"Origin 绘图失败（退出代码 {completed.returncode}）：\n{details}"
        )
    if not result_json.is_file():
        raise RuntimeError("Origin 绘图结束，但未生成工作流结果记录。")


def _publish_outputs(
    stage: Path,
    destination: Path,
    stems: list[str],
    *,
    overwrite: bool,
) -> list[dict[str, str]]:
    plans: list[tuple[Path, Path]] = []
    for stem in stems:
        for suffix in (".opju", ".png"):
            staged = stage / f"{stem}{suffix}"
            target = destination / staged.name
            if not staged.is_file():
                raise RuntimeError(f"暂存结果缺失：{staged}")
            if target.exists() and not overwrite:
                raise FileExistsError(f"结果已存在，未获准替换：{target}")
            plans.append((staged, target))

    for staged, target in plans:
        deadline = time.monotonic() + 15.0
        while True:
            try:
                os.replace(staged, target)
                break
            except PermissionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.2)
            except OSError as exc:
                if (
                    getattr(exc, "winerror", None) not in (32, 33)
                    or time.monotonic() >= deadline
                ):
                    raise
                time.sleep(0.2)

    return [
        {
            "stem": stem,
            "opju": str(destination / f"{stem}.opju"),
            "png": str(destination / f"{stem}.png"),
        }
        for stem in stems
    ]


def run_dsc_tg_job(
    input_path: InputSelection,
    output_directory: Path | str,
    *,
    baseline_from_c: float | None = None,
    baseline_to_c: float | None = None,
    comparison: bool = False,
    overwrite: bool = False,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Prepare CSV data, automate Origin, verify artifacts, then publish."""

    def report(message: str) -> None:
        if progress is not None:
            progress(message)

    source_files = list_csv_files(input_path)
    inspected = inspect_inputs(source_files)
    if comparison and len(inspected) < 2:
        raise ValueError("多文件对比至少需要选择 2 个 CSV 文件。")
    baseline_from_c, baseline_to_c = validate_baseline_range(
        baseline_from_c,
        baseline_to_c,
    )
    destination = Path(output_directory).resolve()
    destination.mkdir(parents=True, exist_ok=True)

    output_stems = (
        [comparison_output_stem(inspected)]
        if comparison
        else [str(item["output_stem"]) for item in inspected]
    )
    existing = [
        destination / f"{stem}{suffix}"
        for stem in output_stems
        for suffix in (".opju", ".png")
        if (destination / f"{stem}{suffix}").exists()
    ]
    if existing and not overwrite:
        names = "、".join(path.name for path in existing)
        raise FileExistsError(f"输出目录中已存在结果：{names}")

    prepared_diagnostics: list[dict[str, Any]] = []
    comparison_legend_layout: dict[str, Any] | None = None
    with tempfile.TemporaryDirectory(
        prefix=".dsc_tg_stage_",
        dir=destination,
        ignore_cleanup_errors=True,
    ) as temporary:
        stage = Path(temporary)
        prepared_root = stage / "prepared"
        prepared_root.mkdir()
        manifest_items: list[dict[str, str]] = []

        for index, item in enumerate(inspected, start=1):
            source_file = Path(item["source_file"])
            work_dir = prepared_root / f"file_{index:03d}"
            report(f"正在解析并准备：{source_file.name}")
            try:
                diagnostics = prepare_file(
                    source_file,
                    work_dir,
                    baseline_from_c,
                    baseline_to_c,
                )
            except Exception as exc:
                raise ValueError(
                    f"{source_file.name} 数据准备失败：{exc}"
                ) from exc
            prepared_diagnostics.append(diagnostics)
            style = COMPARISON_STYLES[
                (index - 1) % len(COMPARISON_STYLES)
            ]
            manifest_items.append(
                {
                    "source_file": str(source_file),
                    "work_dir": str(work_dir),
                    "sample": str(diagnostics["sample"]),
                    "tg_color": style["tg_color"],
                    "dsc_color": style["dsc_color"],
                }
            )

        manifest = stage / "prepared-manifest.json"
        manifest_payload: dict[str, Any] = {
            "mode": "comparison" if comparison else "batch",
            "items": manifest_items,
        }
        if comparison:
            manifest_payload["comparison"] = {
                "output_stem": output_stems[0],
                "axes": _combined_comparison_axes(prepared_diagnostics),
                "legend": _comparison_legend_settings(prepared_diagnostics),
            }
        manifest.write_text(
            json.dumps(manifest_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        result_json = stage / "origin-result.json"

        report("正在调用 Origin 生成可编辑 OPJU 和 PNG……")
        _run_origin_plotter(manifest, stage, result_json)
        try:
            origin_records = json.loads(result_json.read_text(encoding="utf-8"))
        except (ValueError, json.JSONDecodeError) as exc:
            raise RuntimeError(
                "Origin 未返回可验证的绘图结果记录，拒绝发布输出。"
            ) from exc
        if isinstance(origin_records, dict):
            origin_records = [origin_records]
        if not isinstance(origin_records, list):
            raise RuntimeError("Origin 绘图结果必须是一个对象或对象列表。")
        origin_records_by_stem = {
            str(record.get("stem", "")).casefold(): record
            for record in origin_records
            if isinstance(record, dict)
        }
        if comparison:
            try:
                comparison_legend_layout = origin_records[0][
                    "legend_layout"
                ]
            except (
                IndexError,
                KeyError,
                TypeError,
                ValueError,
                json.JSONDecodeError,
            ) as exc:
                raise RuntimeError(
                    "Origin 未返回可验证的图例边界，拒绝发布可能越界的对比图。"
                ) from exc

        report("正在规范化 PNG 画布并校验输出……")
        for stem in output_stems:
            normalize_png(
                stage / f"{stem}.png",
                1800,
                1377,
            )
        verification = verify_output_directory(stage)
        actual_stems = {
            str(item["stem"]).casefold()
            for item in verification["files"]  # type: ignore[index]
        }
        expected_stems = {stem.casefold() for stem in output_stems}
        if actual_stems != expected_stems:
            raise RuntimeError("校验结果与输入样品不匹配，拒绝发布输出。")

        report("校验通过，正在发布最终文件……")
        published = _publish_outputs(
            stage,
            destination,
            output_stems,
            overwrite=overwrite,
        )

    results: list[dict[str, Any]] = []
    published_by_stem = {item["stem"]: item for item in published}
    for diagnostics in prepared_diagnostics:
        stem = (
            output_stems[0]
            if comparison
            else str(diagnostics["output_stem"])
        )
        events = diagnostics["events_preliminary"]
        baseline = diagnostics["baseline"]
        data_window = diagnostics["data_window"]
        results.append(
            {
                "source_file": diagnostics["source_file"],
                "sample": diagnostics["sample"],
                "heating_rows": diagnostics["heating_rows"],
                "source_heating_rows": diagnostics["source_heating_rows"],
                "discarded_rows": data_window["discarded_rows"],
                "data_window_mode": data_window["mode"],
                "temperature_range_C": diagnostics["temperature_range_C"],
                "mass_change_percent_points": diagnostics[
                    "mass_change_percent_points"
                ],
                "baseline_from_C": baseline["from_C"],
                "baseline_to_C": baseline["to_C"],
                "preliminary_Tg_C": events["tg_C"],
                "preliminary_Tp_C": events["tp_C"],
                "tg_annotation_layout": origin_records_by_stem.get(
                    stem.casefold(),
                    {},
                ).get("tg_annotation_layout"),
                "opju": published_by_stem[stem]["opju"],
                "png": published_by_stem[stem]["png"],
            }
        )

    return {
        "input": (
            [str(path) for path in source_files]
            if isinstance(input_path, Sequence)
            and not isinstance(input_path, (str, bytes, Path))
            else str(Path(input_path).resolve())
        ),
        "output_directory": str(destination),
        "csv_files": len(inspected),
        "mode": "comparison" if comparison else "batch",
        "comparison_output": (
            published_by_stem[output_stems[0]]
            if comparison
            else None
        ),
        "legend_layout": comparison_legend_layout,
        "baseline_mode": (
            "manual" if baseline_from_c is not None else "automatic"
        ),
        "results": results,
        "verification": verification,
    }
