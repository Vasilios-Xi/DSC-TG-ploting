# DSC-TG-ploting

[下载最新版 Windows 软件与 Codex Skill](https://github.com/Vasilios-Xi/DSC-TG-ploting/releases/latest)

`DSC-TG-ploting` 是面向 NETZSCH DSC/TG CSV 数据的 Windows Origin 自动绘图工具，同时提供同名 Codex skill 和可打包为单文件 EXE 的中文桌面界面。

## 功能

- 选择一个 CSV 文件、批量选择包含 CSV 的文件夹，或显式选择多个 CSV 叠加为一张对比图。
- 对比模式按文件选择顺序配色：第 1 组 TG 黑/DSC 红，第 2 组 TG 深绿/DSC 深蓝；更多组使用不重复的扩展配色。
- 对比图例会按样品名长度和组数调整字号，并依据 Origin 实际渲染宽高锁定在坐标轴范围内。
- 自动识别 NETZSCH UTF-16/UTF-8 导出结构和第一升温段。
- 保留原始 DSC、灵敏度、质量、时间、分段和气体流量数据。
- 进行可追溯的 DSC 线性基线校正与 TG 归一化。
- 调用 Origin 生成可编辑 `.opju` 和 1800×1377 PNG。
- 兼容 Origin 2021/2021b 及更高版本，使用经典 Double-Y 双图层结构。
- 采用已确认的 Fig. 1a 双纵轴结构及 EIS 字体、画布、留白和图例约束。
- 支持自动基线或用户指定基线/保留温区；使用手动区间时，会在计算和输出前删除区间外的数据。
- 保存后主动关闭当前 Origin 工程，并对短暂文件占用进行重试。
- 所有结果生成并校验通过后才替换同名旧文件。
- 每张非对比图用白底红框显示一位小数的初步 `Tg` 温度，并从标注框边缘用箭头指向识别位置；标注会依据 Origin 实际尺寸在整个图层内自适应选位，避开图例、TG/DSC 曲线和其他图内标记。

## 使用 EXE

1. 安装并至少启动一次 Origin 2021/2021b 或更高版本。
2. 双击 `DSC-TG-ploting.exe`。
3. 单独绘图可选择 CSV 文件或文件夹；数据对比请点击“多文件对比…”并选择至少 2 个 CSV。
4. 默认使用自动 DSC 基线并保留完整升温段；如勾选手动区间，所填范围同时作为 DSC 基线区间和最终保留温区，区间外数据不会输出。
5. 点击“开始处理并绘图”。

多文件对比时，选择顺序决定组号和颜色。手动区间会应用于全部所选文件并截去每组区间外的数据，因此该区间必须同时位于每一组数据的升温范围内；若不满足，错误信息会指出具体文件。

每个样品输出：

```text
<样品>_DSC-TG.opju
<样品>_DSC-TG.png
```

对比模式只输出一套共享工程和图片：

```text
<样品1>_vs_<样品2>_对比_DSC-TG.opju
<样品1>_vs_<样品2>_对比_DSC-TG.png
```

对比 OPJU 中保留每个样品的完整数据工作簿，并在同一张经典 Double-Y 图中叠加所有 TG/DSC 曲线。图例固定在绘图区右上角并自动约束宽高；特别长的显示名称最多保留 48 个字符并以省略号结尾，工作簿中的完整样品名不变。为了避免遮挡，对比图不自动放置每组的 `Tg`/`Tp` 文字，但识别值仍会显示在软件日志中。

单独绘图及文件夹批处理生成的每张独立图会在白底红框中显示 `Tg = xxx.x °C`，并从框边缘用箭头指向 DSC 曲线上的识别位置。软件依据 Origin 实际渲染尺寸在全图候选位置中选择距离 Tg 较近且不遮挡图例、曲线、Tp、Exo 或坐标轴边界的位置，不再固定到左上角；若不存在安全位置则明确报错而不输出遮挡图。无法可靠识别 Tg 时不会虚构数值或生成标注。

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
