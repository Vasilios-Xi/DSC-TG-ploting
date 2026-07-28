# DSC-TG-ploting

[下载最新版 Windows 软件与 Codex Skill](https://github.com/Vasilios-Xi/DSC-TG-ploting/releases/latest)

`DSC-TG-ploting` 是面向 NETZSCH DSC/TG CSV 数据的 Windows Origin 自动绘图工具，同时提供同名 Codex skill 和可打包为单文件 EXE 的中文桌面界面。

## 功能

- 选择一个 CSV 文件，或批量选择包含 CSV 的文件夹。
- 自动识别 NETZSCH UTF-16/UTF-8 导出结构和第一升温段。
- 保留原始 DSC、灵敏度、质量、时间、分段和气体流量数据。
- 进行可追溯的 DSC 线性基线校正与 TG 归一化。
- 调用 Origin 生成可编辑 `.opju` 和 1800×1377 PNG。
- 采用已确认的 Fig. 1a 双纵轴结构及 EIS 字体、画布、留白和图例约束。
- 支持自动基线或用户指定基线温区。
- 所有结果生成并校验通过后才替换同名旧文件。

## 使用 EXE

1. 安装并至少启动一次 Origin 2023 或更高版本。
2. 双击 `DSC-TG-ploting.exe`。
3. 选择 CSV 文件或文件夹以及输出目录。
4. 默认使用自动 DSC 基线；如有需要，可勾选手动基线并填写温度范围。
5. 点击“开始处理并绘图”。

每个样品输出：

```text
<样品>_DSC-TG.opju
<样品>_DSC-TG.png
```

自动识别的 `Tg`/`Tp` 是可编辑的初步标注，提交论文前应结合实验条件人工确认。

## 运行源码

```powershell
python -m dsc_tg_app.gui
```

## 构建单文件 EXE

请使用带 Tcl/Tk（`import tkinter` 可成功执行）的完整 Windows Python。

```powershell
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1 `
  -PythonExe "C:\Path\to\python.exe"
```

输出：

```text
dist\DSC-TG-ploting.exe
```

无界面环境自检：

```powershell
.\dist\DSC-TG-ploting.exe --self-test .\self-test.json
Get-Content .\self-test.json
```

## 代码结构

```text
dsc-tg-ploting/            # Codex skill 与唯一的数据/Origin 规则
dsc_tg_app/
├─ core.py                 # 事务式编排、校验与发布
└─ gui.py                  # 中文 GUI、冻结 EXE 后台工作进程与自检
packaging/                 # 图标和 Windows 版本信息
tests/                     # 单元测试和真实 CSV 端到端入口
build_exe.ps1              # PyInstaller 单文件构建
```
