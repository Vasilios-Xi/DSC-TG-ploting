"""Chinese desktop interface for DSC-TG-ploting."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import traceback
from pathlib import Path
from typing import Any

import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

from PIL import Image, ImageTk

from normalize_origin_png import normalize_png
from prepare_dsc_tg_data import prepare_file

from . import __version__
from .core import (
    existing_output_files,
    inspect_inputs,
    plot_script_path,
    powershell_executable,
    run_dsc_tg_job,
    validate_baseline_range,
)


APP_NAME = "DSC-TG-ploting"
WINDOW_SIZE = "1180x790"
PREVIEW_SIZE = (520, 410)


def resource_path(name: str) -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS")) / "app_resources" / name
    return Path(__file__).resolve().parents[1] / "packaging" / name


def resource_icon() -> Path:
    return resource_path("app_icon.ico")


def _origin_uninstall_entries() -> list[dict[str, str]]:
    if sys.platform != "win32":
        return []
    import winreg

    entries: list[dict[str, str]] = []
    uninstall_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                uninstall = winreg.OpenKey(
                    root,
                    uninstall_path,
                    0,
                    winreg.KEY_READ | view,
                )
            except OSError:
                continue
            with uninstall:
                for index in range(winreg.QueryInfoKey(uninstall)[0]):
                    try:
                        key_name = winreg.EnumKey(uninstall, index)
                        with winreg.OpenKey(uninstall, key_name) as item:
                            name = str(winreg.QueryValueEx(item, "DisplayName")[0])
                            if not name.lower().startswith("origin"):
                                continue
                            try:
                                version = str(
                                    winreg.QueryValueEx(item, "DisplayVersion")[0]
                                )
                            except OSError:
                                version = ""
                            try:
                                location = str(
                                    winreg.QueryValueEx(item, "InstallLocation")[0]
                                )
                            except OSError:
                                location = ""
                            entries.append(
                                {
                                    "name": name,
                                    "version": version,
                                    "location": location,
                                }
                            )
                    except OSError:
                        continue
    unique = {
        (entry["name"], entry["version"]): entry
        for entry in entries
    }
    return sorted(unique.values(), key=lambda value: value["name"])


def origin_com_registered() -> bool:
    if sys.platform != "win32":
        return False
    import winreg

    for prog_id in (
        r"Origin.Application\CLSID",
        r"Origin.ApplicationSI\CLSID",
    ):
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog_id):
                return True
        except OSError:
            continue
    return False


def origin_status() -> dict[str, Any]:
    entries = _origin_uninstall_entries()
    years: list[int] = []
    for entry in entries:
        match = re.search(r"(?<!\d)(20\d{2})(?!\d)", entry["name"])
        if match:
            years.append(int(match.group(1)))
    registered = origin_com_registered()
    compatible = registered and (not years or max(years) >= 2021)
    if entries:
        display = " / ".join(
            f"{entry['name']} {entry['version']}".strip()
            for entry in entries
        )
    elif registered:
        display = "Origin COM 已注册（版本未知）"
    else:
        display = "未检测到 Origin COM"
    return {
        "compatible": compatible,
        "com_registered": registered,
        "entries": entries,
        "years": years,
        "display": display,
    }


def self_test_payload() -> dict[str, Any]:
    status = origin_status()
    icon = resource_icon()
    script = plot_script_path()
    dependencies: dict[str, str] = {}
    for package in ("numpy", "pandas", "Pillow"):
        dependencies[package] = importlib.metadata.version(package)
    try:
        powershell = powershell_executable()
    except Exception:
        powershell = Path()
    return {
        "app": APP_NAME,
        "version": __version__,
        "frozen": bool(getattr(sys, "frozen", False)),
        "resource_icon": str(icon),
        "resource_icon_exists": icon.is_file(),
        "plot_script": str(script),
        "plot_script_exists": script.is_file(),
        "powershell": str(powershell),
        "powershell_exists": powershell.is_file(),
        "dependencies": dependencies,
        "origin": status,
        "ok": bool(
            icon.is_file()
            and script.is_file()
            and powershell.is_file()
            and status["compatible"]
        ),
    }


def _write_worker_result(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def worker_main(request_path: Path, result_path: Path) -> int:
    try:
        request = json.loads(request_path.read_text(encoding="utf-8"))
        result = run_dsc_tg_job(
            request["input"],
            request["output_directory"],
            baseline_from_c=request.get("baseline_from_c"),
            baseline_to_c=request.get("baseline_to_c"),
            comparison=bool(request.get("comparison", False)),
            overwrite=bool(request.get("overwrite", False)),
        )
        payload = {"ok": True, "result": result}
    except Exception as exc:
        payload = {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "details": "".join(
                traceback.format_exception_only(type(exc), exc)
            ).strip(),
        }
    _write_worker_result(result_path, payload)
    return 0 if payload["ok"] else 1


def prepare_worker_main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("input_file", type=Path)
    parser.add_argument("work_dir", type=Path)
    parser.add_argument("--baseline-from-c", type=float)
    parser.add_argument("--baseline-to-c", type=float)
    args = parser.parse_args(arguments)
    prepare_file(
        args.input_file,
        args.work_dir,
        args.baseline_from_c,
        args.baseline_to_c,
    )
    return 0


def normalize_worker_main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("png", type=Path)
    parser.add_argument("width", type=int)
    parser.add_argument("height", type=int)
    args = parser.parse_args(arguments)
    normalize_png(args.png, args.width, args.height)
    return 0


class DSCTGApplication:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.running = False
        self.last_result: dict[str, Any] | None = None
        self.preview_photos: list[ImageTk.PhotoImage] = []
        self.comparison_mode = False
        self.comparison_files: list[str] = []

        root.title(f"{APP_NAME}  v{__version__}")
        try:
            root.iconbitmap(default=str(resource_icon()))
        except tk.TclError:
            pass
        root.geometry(WINDOW_SIZE)
        root.minsize(1020, 700)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.input_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.manual_baseline_var = tk.BooleanVar(value=False)
        self.baseline_from_var = tk.StringVar(value="100")
        self.baseline_to_var = tk.StringVar(value="600")
        self.status_var = tk.StringVar(
            value="请选择热分析 CSV 文件、文件夹，或多个 CSV 生成对比图。"
        )
        self.origin_var = tk.StringVar()

        self._configure_style()
        self._build_ui()
        self._refresh_origin_status()
        self._toggle_baseline()

    def _configure_style(self) -> None:
        style = ttk.Style(self.root)
        for theme in ("vista", "xpnative", "clam"):
            if theme in style.theme_names():
                style.theme_use(theme)
                break
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 18, "bold"))
        style.configure("Subtitle.TLabel", font=("Microsoft YaHei UI", 10))
        style.configure("Accent.TButton", font=("Microsoft YaHei UI", 11, "bold"))

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=18)
        outer.grid(row=0, column=0, sticky="nsew")
        self.root.rowconfigure(0, weight=1)
        self.root.columnconfigure(0, weight=1)
        outer.columnconfigure(0, weight=5)
        outer.columnconfigure(1, weight=5)
        outer.rowconfigure(2, weight=1)

        title_frame = ttk.Frame(outer)
        title_frame.grid(row=0, column=0, columnspan=2, sticky="ew")
        title_frame.columnconfigure(0, weight=1)
        ttk.Label(
            title_frame,
            text=APP_NAME,
            style="Title.TLabel",
        ).grid(row=0, column=0, sticky="w")

        ttk.Label(
            outer,
            text=(
                "读取 NETZSCH DSC/TG CSV，保留原始数据并调用 Origin 生成"
                "可编辑双纵轴 OPJU 与 1800 px PNG"
            ),
            style="Subtitle.TLabel",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 14))

        controls = ttk.LabelFrame(outer, text="绘图任务", padding=14)
        controls.grid(row=2, column=0, sticky="nsew", padx=(0, 10))
        controls.columnconfigure(1, weight=1)
        controls.rowconfigure(10, weight=1)

        ttk.Label(controls, text="CSV 输入").grid(
            row=0,
            column=0,
            sticky="w",
            pady=5,
        )
        self.input_entry = ttk.Entry(controls, textvariable=self.input_var)
        self.input_entry.grid(row=0, column=1, sticky="ew", padx=8, pady=5)
        input_buttons = ttk.Frame(controls)
        input_buttons.grid(row=0, column=2, pady=5)
        self.file_button = ttk.Button(
            input_buttons,
            text="文件…",
            width=8,
            command=self.choose_file,
        )
        self.file_button.grid(row=0, column=0)
        self.folder_button = ttk.Button(
            input_buttons,
            text="文件夹…",
            width=9,
            command=self.choose_input_folder,
        )
        self.folder_button.grid(row=0, column=1, padx=(4, 0))
        self.comparison_button = ttk.Button(
            input_buttons,
            text="多文件对比…",
            width=12,
            command=self.choose_comparison_files,
        )
        self.comparison_button.grid(row=0, column=2, padx=(4, 0))
        self.input_entry.bind("<KeyRelease>", self._input_entry_edited)

        ttk.Label(controls, text="输出目录").grid(
            row=1,
            column=0,
            sticky="w",
            pady=5,
        )
        self.output_entry = ttk.Entry(controls, textvariable=self.output_var)
        self.output_entry.grid(row=1, column=1, sticky="ew", padx=8, pady=5)
        self.output_button = ttk.Button(
            controls,
            text="选择目录…",
            command=self.choose_output,
        )
        self.output_button.grid(row=1, column=2, pady=5)

        baseline_box = ttk.LabelFrame(
            controls,
            text="DSC 基线与保留温区",
            padding=10,
        )
        baseline_box.grid(
            row=2,
            column=0,
            columnspan=3,
            sticky="ew",
            pady=(10, 4),
        )
        self.manual_baseline = ttk.Checkbutton(
            baseline_box,
            text="使用手动区间（区间外数据将从输出中删除）",
            variable=self.manual_baseline_var,
            command=self._toggle_baseline,
        )
        self.manual_baseline.grid(row=0, column=0, columnspan=4, sticky="w")
        ttk.Label(baseline_box, text="起点").grid(
            row=1,
            column=0,
            sticky="w",
            pady=(8, 0),
        )
        self.baseline_from_entry = ttk.Entry(
            baseline_box,
            textvariable=self.baseline_from_var,
            width=12,
        )
        self.baseline_from_entry.grid(row=1, column=1, padx=(6, 14), pady=(8, 0))
        ttk.Label(baseline_box, text="终点").grid(
            row=1,
            column=2,
            sticky="w",
            pady=(8, 0),
        )
        self.baseline_to_entry = ttk.Entry(
            baseline_box,
            textvariable=self.baseline_to_var,
            width=12,
        )
        self.baseline_to_entry.grid(row=1, column=3, padx=(6, 4), pady=(8, 0))
        ttk.Label(baseline_box, text="单位：°C").grid(
            row=1,
            column=4,
            sticky="w",
            padx=(4, 0),
            pady=(8, 0),
        )

        ttk.Separator(controls).grid(
            row=3,
            column=0,
            columnspan=3,
            sticky="ew",
            pady=10,
        )
        ttk.Label(controls, text="Origin 环境").grid(
            row=4,
            column=0,
            sticky="nw",
        )
        ttk.Label(
            controls,
            textvariable=self.origin_var,
            wraplength=520,
        ).grid(row=4, column=1, columnspan=2, sticky="w", padx=8)

        actions = ttk.Frame(controls)
        actions.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(14, 8))
        actions.columnconfigure(0, weight=1)
        self.start_button = ttk.Button(
            actions,
            text="开始处理并绘图",
            style="Accent.TButton",
            command=self.start,
        )
        self.start_button.grid(row=0, column=0, sticky="ew")
        self.open_button = ttk.Button(
            actions,
            text="打开输出目录",
            command=self.open_output,
            state="disabled",
        )
        self.open_button.grid(row=0, column=1, padx=(8, 0))

        self.progress = ttk.Progressbar(controls, mode="indeterminate")
        self.progress.grid(row=6, column=0, columnspan=3, sticky="ew", pady=(4, 6))
        ttk.Label(
            controls,
            textvariable=self.status_var,
            wraplength=570,
        ).grid(row=7, column=0, columnspan=3, sticky="w", pady=(2, 8))

        self.log = scrolledtext.ScrolledText(
            controls,
            height=11,
            wrap=tk.WORD,
            state="disabled",
            font=("Consolas", 9),
        )
        self.log.grid(row=10, column=0, columnspan=3, sticky="nsew")

        preview_box = ttk.LabelFrame(outer, text="PNG 预览", padding=10)
        preview_box.grid(row=2, column=1, sticky="nsew", padx=(10, 0))
        preview_box.rowconfigure(0, weight=1)
        preview_box.columnconfigure(0, weight=1)
        self.preview_tabs = ttk.Notebook(preview_box)
        self.preview_tabs.grid(row=0, column=0, sticky="nsew")
        placeholder = ttk.Label(
            self.preview_tabs,
            text="完成后在此显示 DSC–TG PNG 预览",
            anchor="center",
            justify="center",
        )
        self.preview_tabs.add(placeholder, text="等待绘图")

        ttk.Label(
            outer,
            text=(
                "单独绘图：<样品>_DSC-TG；多文件对比：一套共享坐标轴的 OPJU/PNG；"
                "自动 Tg/Tp 标注仅作为可编辑的初步识别结果。"
            ),
            foreground="#666666",
        ).grid(row=3, column=0, sticky="w", pady=(12, 0))
        ttk.Label(
            outer,
            text="Designed by WangXi",
            foreground="#777777",
            font=("Segoe UI", 9, "italic"),
        ).grid(row=3, column=1, sticky="e", pady=(12, 0))

    def _refresh_origin_status(self) -> None:
        status = origin_status()
        if status["compatible"]:
            self.origin_var.set(f"✓ {status['display']}（COM 可用）")
        elif status["com_registered"]:
            self.origin_var.set(
                f"⚠ {status['display']}（本软件要求 Origin 2021/2021b 或更高版本）"
            )
        else:
            self.origin_var.set(
                "✗ 未检测到 Origin COM；请安装 Origin 2021/2021b+ 并至少启动一次。"
            )

    def _toggle_baseline(self) -> None:
        state = "normal" if self.manual_baseline_var.get() else "disabled"
        self.baseline_from_entry.configure(state=state)
        self.baseline_to_entry.configure(state=state)

    def _after_input_selected(self, selected: str) -> None:
        self.comparison_mode = False
        self.comparison_files.clear()
        path = Path(selected)
        self.input_var.set(str(path))
        if not self.output_var.get().strip():
            base = path.parent if path.is_file() else path
            self.output_var.set(str(base / "DSC-TG绘图输出"))
        try:
            count = len(inspect_inputs(path))
            self.status_var.set(f"已识别 {count} 个 CSV 样品，可开始绘图。")
        except Exception as exc:
            self.status_var.set(f"输入检查失败：{exc}")

    def choose_file(self) -> None:
        selected = filedialog.askopenfilename(
            title="选择 DSC/TG CSV 文件",
            filetypes=[("CSV 文件", "*.csv"), ("所有文件", "*.*")],
        )
        if selected:
            self._after_input_selected(selected)

    def choose_input_folder(self) -> None:
        selected = filedialog.askdirectory(title="选择包含 DSC/TG CSV 的文件夹")
        if selected:
            self._after_input_selected(selected)

    def choose_comparison_files(self) -> None:
        selected = list(
            filedialog.askopenfilenames(
                title="按对比顺序选择至少 2 个 DSC/TG CSV 文件",
                filetypes=[("CSV 文件", "*.csv"), ("所有文件", "*.*")],
            )
        )
        if not selected:
            return
        if len(selected) < 2:
            messagebox.showwarning(
                "文件数量不足",
                "多文件对比至少需要选择 2 个 CSV 文件。",
            )
            return
        try:
            inspected = inspect_inputs(selected)
        except Exception as exc:
            messagebox.showerror("输入检查失败", str(exc))
            return

        self.comparison_mode = True
        self.comparison_files = selected
        names = "、".join(Path(path).name for path in selected)
        self.input_var.set(f"已选择 {len(selected)} 个 CSV（对比）：{names}")
        if not self.output_var.get().strip():
            parents = [str(Path(path).parent) for path in selected]
            try:
                base = Path(os.path.commonpath(parents))
            except ValueError:
                base = Path(selected[0]).parent
            self.output_var.set(str(base / "DSC-TG绘图输出"))
        self.status_var.set(
            f"对比模式：已按选择顺序识别 {len(inspected)} 组数据；"
            "第 1 组为黑/红，第 2 组为棕/黄。"
        )

    def _input_entry_edited(self, _event: tk.Event[Any]) -> None:
        if self.comparison_mode:
            self.comparison_mode = False
            self.comparison_files.clear()
            self.status_var.set("已切换为普通输入模式，请检查 CSV 路径。")

    def choose_output(self) -> None:
        initial = self.output_var.get().strip()
        options: dict[str, Any] = {"title": "选择输出目录"}
        if initial and Path(initial).exists():
            options["initialdir"] = initial
        selected = filedialog.askdirectory(**options)
        if selected:
            self.output_var.set(selected)

    def _set_running(self, running: bool) -> None:
        self.running = running
        state = "disabled" if running else "normal"
        for widget in (
            self.input_entry,
            self.output_entry,
            self.file_button,
            self.folder_button,
            self.comparison_button,
            self.output_button,
            self.manual_baseline,
            self.start_button,
        ):
            widget.configure(state=state)
        if running:
            self.baseline_from_entry.configure(state="disabled")
            self.baseline_to_entry.configure(state="disabled")
            self.progress.start(10)
            self.open_button.configure(state="disabled")
        else:
            self.progress.stop()
            self._toggle_baseline()

    def _write_log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert(tk.END, text.rstrip() + "\n")
        self.log.see(tk.END)
        self.log.configure(state="disabled")

    def _clear_log(self) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", tk.END)
        self.log.configure(state="disabled")

    def _baseline_values(self) -> tuple[float | None, float | None]:
        if not self.manual_baseline_var.get():
            return None, None
        try:
            start = float(self.baseline_from_var.get().strip())
            end = float(self.baseline_to_var.get().strip())
        except ValueError as exc:
            raise ValueError("手动区间的起点和终点必须是数字。") from exc
        return validate_baseline_range(start, end)

    def start(self) -> None:
        input_text = self.input_var.get().strip().strip('"')
        output_text = self.output_var.get().strip().strip('"')
        input_value: str | list[str] = (
            list(self.comparison_files)
            if self.comparison_mode
            else input_text
        )
        if not input_value:
            messagebox.showwarning(
                "缺少输入",
                "请选择 CSV 文件、文件夹或多个对比文件。",
            )
            return
        if not output_text:
            messagebox.showwarning("缺少输出", "请选择输出目录。")
            return
        try:
            inspected = inspect_inputs(input_value)
            baseline_from, baseline_to = self._baseline_values()
        except Exception as exc:
            messagebox.showerror("参数无效", str(exc))
            return

        status = origin_status()
        if not status["compatible"]:
            messagebox.showerror(
                "Origin 不可用",
                "未检测到兼容的 Origin COM。请安装 Origin 2021/2021b 或更高版本，"
                "启动一次 Origin 后重试。",
            )
            return

        output_path = Path(output_text)
        existing = existing_output_files(
            input_value,
            output_path,
            comparison=self.comparison_mode,
        )
        overwrite = bool(existing)
        if overwrite:
            names = "\n".join(path.name for path in existing)
            if not messagebox.askyesno(
                "确认替换结果",
                "以下结果文件已经存在：\n\n"
                f"{names}\n\n"
                "本次任务全部生成并通过校验后，才会替换这些同名文件；"
                "输出目录中的其他文件不会被删除。是否继续？",
            ):
                return

        self._clear_log()
        self.preview_photos.clear()
        for tab in self.preview_tabs.tabs():
            self.preview_tabs.forget(tab)
        waiting = ttk.Label(
            self.preview_tabs,
            text="正在调用 Origin，请稍候……",
            anchor="center",
        )
        self.preview_tabs.add(waiting, text="绘图中")
        self.last_result = None
        self._set_running(True)
        self.status_var.set("正在解析 CSV 并调用 Origin，请稍候……")
        baseline_text = (
            f"{baseline_from:g}–{baseline_to:g} °C"
            if baseline_from is not None and baseline_to is not None
            else "自动"
        )
        self._write_log(
            f"模式：{'多文件对比' if self.comparison_mode else '单独绘图/批处理'}\n"
            f"输入：{input_text}\n"
            f"样品数：{len(inspected)}\n"
            f"DSC 基线/保留温区：{baseline_text}\n"
            f"输出：{output_path}"
        )
        request = {
            "input": input_value,
            "output_directory": str(output_path),
            "baseline_from_c": baseline_from,
            "baseline_to_c": baseline_to,
            "comparison": self.comparison_mode,
            "overwrite": overwrite,
        }
        threading.Thread(
            target=self._run_request,
            args=(request,),
            daemon=True,
        ).start()

    def _run_request(self, request: dict[str, Any]) -> None:
        try:
            if getattr(sys, "frozen", False):
                with tempfile.TemporaryDirectory(prefix="dsc_tg_gui_") as temporary:
                    request_path = Path(temporary) / "request.json"
                    result_path = Path(temporary) / "result.json"
                    request_path.write_text(
                        json.dumps(request, ensure_ascii=False),
                        encoding="utf-8",
                    )
                    completed = subprocess.run(
                        [
                            sys.executable,
                            "--worker",
                            str(request_path),
                            str(result_path),
                        ],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        creationflags=getattr(
                            subprocess,
                            "CREATE_NO_WINDOW",
                            0,
                        ),
                        check=False,
                    )
                    if not result_path.is_file():
                        raise RuntimeError(
                            "后台绘图进程异常退出"
                            f"（代码 {completed.returncode}），且未生成结果记录。"
                        )
                    payload = json.loads(
                        result_path.read_text(encoding="utf-8")
                    )
            else:
                result = run_dsc_tg_job(
                    request["input"],
                    request["output_directory"],
                    baseline_from_c=request.get("baseline_from_c"),
                    baseline_to_c=request.get("baseline_to_c"),
                    comparison=bool(request.get("comparison", False)),
                    overwrite=request["overwrite"],
                )
                payload = {"ok": True, "result": result}
            if not payload.get("ok"):
                raise RuntimeError(
                    payload.get("details") or payload.get("error")
                )
        except Exception as exc:
            details = "".join(
                traceback.format_exception_only(type(exc), exc)
            ).strip()
            self.root.after(0, self._finish_error, details)
            return
        self.root.after(0, self._finish_success, payload["result"])

    def _finish_success(self, result: dict[str, Any]) -> None:
        self._set_running(False)
        self.last_result = result
        self.open_button.configure(state="normal")
        self.status_var.set("处理完成，OPJU 与 PNG 已通过自动校验。")

        for tab in self.preview_tabs.tabs():
            self.preview_tabs.forget(tab)
        summaries: list[str] = []
        comparison = result.get("mode") == "comparison"
        if comparison and result["results"]:
            self._add_preview(
                Path(result["results"][0]["png"]),
                "多文件对比",
                1,
            )
        for index, item in enumerate(result["results"], start=1):
            if not comparison:
                self._add_preview(Path(item["png"]), str(item["sample"]), index)
            temperature = item["temperature_range_C"]
            tg = item.get("preliminary_Tg_C")
            tp = item.get("preliminary_Tp_C")
            discarded_rows = int(item.get("discarded_rows", 0))
            tg_text = f"{float(tg):.1f} °C" if tg is not None else "未识别"
            tp_text = f"{float(tp):.1f} °C" if tp is not None else "未识别"
            truncation_text = (
                f"，已截去区间外 {discarded_rows} 点"
                if discarded_rows
                else ""
            )
            summaries.append(
                f"{item['sample']}：{item['heating_rows']} 点，"
                f"{float(temperature[0]):.1f}–{float(temperature[1]):.1f} °C，"
                f"初步 Tg={tg_text}，Tp={tp_text}{truncation_text}"
            )
        if comparison and result["results"]:
            shared = result["results"][0]
            summaries.append(
                "共享对比结果：\n"
                f"  OPJU：{shared['opju']}\n"
                f"  PNG：{shared['png']}"
            )
        else:
            for summary_index, item in enumerate(result["results"]):
                summaries[summary_index] += (
                    f"\n  OPJU：{item['opju']}\n"
                    f"  PNG：{item['png']}"
                )
        self._write_log("\n处理完成并通过校验。\n" + "\n".join(summaries))
        completion_text = (
            f"已将 {result['csv_files']} 个 CSV 样品叠加为一张对比图。\n"
            if comparison
            else f"已完成 {result['csv_files']} 个 CSV 样品。\n"
        )
        messagebox.showinfo(
            "处理完成",
            completion_text + "所有 OPJU 与 PNG 均已通过自动校验。",
        )

    def _finish_error(self, details: str) -> None:
        self._set_running(False)
        self.status_var.set("处理失败，请查看错误信息。")
        self._write_log("错误：\n" + details)
        for tab in self.preview_tabs.tabs():
            self.preview_tabs.forget(tab)
        failed = ttk.Label(
            self.preview_tabs,
            text="未生成可交付结果",
            anchor="center",
        )
        self.preview_tabs.add(failed, text="失败")
        messagebox.showerror("处理失败", details)

    def _add_preview(self, path: Path, sample: str, index: int) -> None:
        frame = ttk.Frame(self.preview_tabs)
        label = ttk.Label(frame, anchor="center", justify="center")
        label.pack(fill="both", expand=True)
        try:
            with Image.open(path) as image:
                preview = image.convert("RGB")
                preview.thumbnail(PREVIEW_SIZE, Image.Resampling.LANCZOS)
                preview = preview.copy()
            photo = ImageTk.PhotoImage(preview)
            self.preview_photos.append(photo)
            label.configure(image=photo)
        except Exception as exc:
            label.configure(text=f"PNG 已生成，但预览失败：\n{exc}")
        tab_name = sample if len(sample) <= 20 else sample[:17] + "…"
        self.preview_tabs.add(frame, text=tab_name or f"样品 {index}")

    def open_output(self) -> None:
        path = Path(self.output_var.get().strip().strip('"'))
        if not path.exists():
            messagebox.showwarning("目录不存在", f"找不到输出目录：\n{path}")
            return
        os.startfile(path)  # type: ignore[attr-defined]

    def on_close(self) -> None:
        if self.running:
            messagebox.showinfo(
                "任务正在运行",
                "Origin 自动化尚未结束，请等待任务完成后再关闭窗口。",
            )
            return
        self.root.destroy()


def configure_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] == "--worker":
        if len(arguments) != 3:
            return 2
        return worker_main(
            Path(arguments[1]).resolve(),
            Path(arguments[2]).resolve(),
        )
    if arguments and arguments[0] == "--prepare-worker":
        return prepare_worker_main(arguments[1:])
    if arguments and arguments[0] == "--normalize-worker":
        return normalize_worker_main(arguments[1:])
    if arguments and arguments[0] == "--self-test":
        if len(arguments) != 2:
            return 2
        output = Path(arguments[1]).resolve()
        try:
            payload = self_test_payload()
        except Exception as exc:
            payload = {
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
            }
        _write_worker_result(output, payload)
        return 0 if payload.get("ok") else 1

    if arguments and arguments[0] == "--gui-smoke-test":
        if len(arguments) != 2:
            return 2
        output = Path(arguments[1]).resolve()
        root: tk.Tk | None = None
        try:
            configure_dpi_awareness()
            root = tk.Tk()
            application = DSCTGApplication(root)
            root.update_idletasks()
            root.update()
            payload = {
                "ok": True,
                "title": root.title(),
                "window_size": [root.winfo_width(), root.winfo_height()],
                "comparison_button": application.comparison_button.cget(
                    "text"
                ),
            }
        except Exception as exc:
            payload = {
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
            }
        finally:
            if root is not None:
                root.destroy()
        _write_worker_result(output, payload)
        return 0 if payload.get("ok") else 1

    configure_dpi_awareness()
    root = tk.Tk()
    DSCTGApplication(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
