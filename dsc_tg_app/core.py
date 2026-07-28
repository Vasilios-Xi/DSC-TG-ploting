"""Reusable orchestration for the DSC-TG-ploting desktop application."""

from __future__ import annotations

import json
import locale
import math
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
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
    prepare_file,
    read_table,
    safe_stem,
)
from verify_outputs import verify_output_directory


def list_csv_files(input_path: Path | str) -> list[Path]:
    """Return one CSV or all top-level CSV files in a selected directory."""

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
    """Validate an optional manual DSC baseline interval."""

    if (baseline_from_c is None) ^ (baseline_to_c is None):
        raise ValueError("手动基线起点和终点必须同时填写。")
    if baseline_from_c is None:
        return None, None
    start = float(baseline_from_c)
    end = float(baseline_to_c)
    if not math.isfinite(start) or not math.isfinite(end) or start >= end:
        raise ValueError("手动基线必须是有限数值，且起点温度低于终点温度。")
    return start, end


def inspect_inputs(input_path: Path | str) -> list[dict[str, Any]]:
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


def expected_output_paths(
    input_path: Path | str,
    output_directory: Path | str,
) -> list[Path]:
    destination = Path(output_directory).resolve()
    return [
        destination / f"{item['output_stem']}{suffix}"
        for item in inspect_inputs(input_path)
        for suffix in (".opju", ".png")
    ]


def existing_output_files(
    input_path: Path | str,
    output_directory: Path | str,
) -> list[Path]:
    return [
        path
        for path in expected_output_paths(input_path, output_directory)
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
        os.replace(staged, target)

    return [
        {
            "stem": stem,
            "opju": str(destination / f"{stem}.opju"),
            "png": str(destination / f"{stem}.png"),
        }
        for stem in stems
    ]


def run_dsc_tg_job(
    input_path: Path | str,
    output_directory: Path | str,
    *,
    baseline_from_c: float | None = None,
    baseline_to_c: float | None = None,
    overwrite: bool = False,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Prepare CSV data, automate Origin, verify artifacts, then publish."""

    def report(message: str) -> None:
        if progress is not None:
            progress(message)

    source = Path(input_path).resolve()
    inspected = inspect_inputs(source)
    baseline_from_c, baseline_to_c = validate_baseline_range(
        baseline_from_c,
        baseline_to_c,
    )
    destination = Path(output_directory).resolve()
    destination.mkdir(parents=True, exist_ok=True)

    existing = [
        destination / f"{item['output_stem']}{suffix}"
        for item in inspected
        for suffix in (".opju", ".png")
        if (destination / f"{item['output_stem']}{suffix}").exists()
    ]
    if existing and not overwrite:
        names = "、".join(path.name for path in existing)
        raise FileExistsError(f"输出目录中已存在结果：{names}")

    prepared_diagnostics: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(
        prefix=".dsc_tg_stage_",
        dir=destination,
    ) as temporary:
        stage = Path(temporary)
        prepared_root = stage / "prepared"
        prepared_root.mkdir()
        manifest_items: list[dict[str, str]] = []

        for index, item in enumerate(inspected, start=1):
            source_file = Path(item["source_file"])
            work_dir = prepared_root / f"file_{index:03d}"
            report(f"正在解析并准备：{source_file.name}")
            diagnostics = prepare_file(
                source_file,
                work_dir,
                baseline_from_c,
                baseline_to_c,
            )
            prepared_diagnostics.append(diagnostics)
            manifest_items.append(
                {
                    "source_file": str(source_file),
                    "work_dir": str(work_dir),
                }
            )

        manifest = stage / "prepared-manifest.json"
        manifest.write_text(
            json.dumps({"items": manifest_items}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        result_json = stage / "origin-result.json"

        report("正在调用 Origin 生成可编辑 OPJU 和 PNG……")
        _run_origin_plotter(manifest, stage, result_json)

        report("正在规范化 PNG 画布并校验输出……")
        for item in inspected:
            normalize_png(
                stage / f"{item['output_stem']}.png",
                1800,
                1377,
            )
        verification = verify_output_directory(stage)
        actual_stems = {
            str(item["stem"]).casefold()
            for item in verification["files"]  # type: ignore[index]
        }
        expected_stems = {
            str(item["output_stem"]).casefold()
            for item in inspected
        }
        if actual_stems != expected_stems:
            raise RuntimeError("校验结果与输入样品不匹配，拒绝发布输出。")

        report("校验通过，正在发布最终文件……")
        published = _publish_outputs(
            stage,
            destination,
            [str(item["output_stem"]) for item in inspected],
            overwrite=overwrite,
        )

    results: list[dict[str, Any]] = []
    published_by_stem = {item["stem"]: item for item in published}
    for diagnostics in prepared_diagnostics:
        stem = str(diagnostics["output_stem"])
        events = diagnostics["events_preliminary"]
        baseline = diagnostics["baseline"]
        results.append(
            {
                "source_file": diagnostics["source_file"],
                "sample": diagnostics["sample"],
                "heating_rows": diagnostics["heating_rows"],
                "temperature_range_C": diagnostics["temperature_range_C"],
                "mass_change_percent_points": diagnostics[
                    "mass_change_percent_points"
                ],
                "baseline_from_C": baseline["from_C"],
                "baseline_to_C": baseline["to_C"],
                "preliminary_Tg_C": events["tg_C"],
                "preliminary_Tp_C": events["tp_C"],
                "opju": published_by_stem[stem]["opju"],
                "png": published_by_stem[stem]["png"],
            }
        )

    return {
        "input": str(source),
        "output_directory": str(destination),
        "csv_files": len(inspected),
        "baseline_mode": (
            "manual" if baseline_from_c is not None else "automatic"
        ),
        "results": results,
        "verification": verification,
    }
