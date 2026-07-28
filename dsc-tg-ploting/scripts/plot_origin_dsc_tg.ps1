[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [string]$InputPath,

    [Parameter(Mandatory = $true)]
    [string]$OutputDirectory,

    [Parameter(Mandatory = $false)]
    [string]$PythonExe = "python",

    [Parameter(Mandatory = $false)]
    [Nullable[double]]$BaselineFromC,

    [Parameter(Mandatory = $false)]
    [Nullable[double]]$BaselineToC,

    [Parameter(Mandatory = $false)]
    [switch]$Overwrite,

    [Parameter(Mandatory = $false)]
    [switch]$FrozenWorker,

    [Parameter(Mandatory = $false)]
    [string]$ResultJsonPath,

    [Parameter(Mandatory = $false)]
    [string]$PreparedManifestPath,

    [Parameter(Mandatory = $false)]
    [switch]$SkipPngNormalization
)

$ErrorActionPreference = "Stop"
$culture = [System.Globalization.CultureInfo]::InvariantCulture

function Format-Number([double]$Value) {
    return $Value.ToString("0.############", $culture)
}

function Escape-LabTalkString([string]$Value) {
    return $Value.Replace('"', '\"')
}

function Safe-OriginName([string]$Value) {
    $clean = [regex]::Replace($Value, '[^A-Za-z0-9_]', '_').Trim('_')
    if ([string]::IsNullOrWhiteSpace($clean)) {
        return "DSC_TG_Data"
    }
    if ($clean.Length -gt 24) {
        return $clean.Substring(0, 24)
    }
    return $clean
}

$hasInputPath = -not [string]::IsNullOrWhiteSpace($InputPath)
$hasPreparedManifest = -not [string]::IsNullOrWhiteSpace($PreparedManifestPath)
if ($hasInputPath -eq $hasPreparedManifest) {
    throw "Supply exactly one of InputPath or PreparedManifestPath."
}

$inputItems = @()
if ($hasPreparedManifest) {
    $resolvedManifest = (Resolve-Path -LiteralPath $PreparedManifestPath).Path
    $manifest = Get-Content -Raw -LiteralPath $resolvedManifest -Encoding UTF8 | ConvertFrom-Json
    foreach ($item in @($manifest.items)) {
        $sourcePath = (Resolve-Path -LiteralPath ([string]$item.source_file)).Path
        $preparedWorkDir = (Resolve-Path -LiteralPath ([string]$item.work_dir)).Path
        if ([System.IO.Path]::GetExtension($sourcePath).ToLowerInvariant() -ne ".csv") {
            throw "Prepared source file must use the .csv extension: $sourcePath"
        }
        foreach ($required in @("origin_data.csv", "summary.json")) {
            $requiredPath = Join-Path $preparedWorkDir $required
            if (-not (Test-Path -LiteralPath $requiredPath -PathType Leaf)) {
                throw "Prepared work directory is missing $required`: $preparedWorkDir"
            }
        }
        $inputItems += [pscustomobject]@{
            InputFile = Get-Item -LiteralPath $sourcePath
            WorkDir = $preparedWorkDir
            Prepared = $true
        }
    }
    if ($inputItems.Count -eq 0) {
        throw "Prepared manifest contains no input items: $resolvedManifest"
    }
}
else {
    $resolvedInput = (Resolve-Path -LiteralPath $InputPath).Path
    if (Test-Path -LiteralPath $resolvedInput -PathType Leaf) {
        if ([System.IO.Path]::GetExtension($resolvedInput).ToLowerInvariant() -ne ".csv") {
            throw "Input file must use the .csv extension: $resolvedInput"
        }
        $inputFiles = @((Get-Item -LiteralPath $resolvedInput))
    }
    else {
        $inputFiles = @(Get-ChildItem -File -LiteralPath $resolvedInput -Filter "*.csv" | Sort-Object Name)
    }
    if ($inputFiles.Count -eq 0) {
        throw "No CSV files were found in: $resolvedInput"
    }
    foreach ($inputFile in $inputFiles) {
        $inputItems += [pscustomobject]@{
            InputFile = $inputFile
            WorkDir = $null
            Prepared = $false
        }
    }
}

if ($BaselineFromC.HasValue -xor $BaselineToC.HasValue) {
    throw "BaselineFromC and BaselineToC must be supplied together."
}

$outputDir = [System.IO.Path]::GetFullPath($OutputDirectory)
[System.IO.Directory]::CreateDirectory($outputDir) | Out-Null
$tempDir = Join-Path $outputDir (".origin_dsc_tg_tmp_" + [Guid]::NewGuid().ToString("N"))
[System.IO.Directory]::CreateDirectory($tempDir) | Out-Null
$deliverableDir = Join-Path $tempDir "deliverables"
[System.IO.Directory]::CreateDirectory($deliverableDir) | Out-Null
$origin = $null
$results = @()
$publishPlan = @()
$seenOutputStems = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)

try {
    try {
        $origin = New-Object -ComObject Origin.Application
    }
    catch {
        throw "Origin COM automation is unavailable. Install/register Origin 2023 or newer. $($_.Exception.Message)"
    }
    $origin.Visible = 0

    $fileIndex = 0
    foreach ($inputItem in $inputItems) {
        $fileIndex++
        $inputFile = $inputItem.InputFile
        if ($inputItem.Prepared) {
            $workDir = [string]$inputItem.WorkDir
        }
        else {
            $workDir = Join-Path $tempDir ("file_" + $fileIndex)
            [System.IO.Directory]::CreateDirectory($workDir) | Out-Null
            if ($FrozenWorker) {
                $prepareArgs = @("--prepare-worker", $inputFile.FullName, $workDir)
            }
            else {
                $prepareScript = Join-Path $PSScriptRoot "prepare_dsc_tg_data.py"
                $prepareArgs = @($prepareScript, $inputFile.FullName, $workDir)
            }
            if ($BaselineFromC.HasValue) {
                $prepareArgs += @(
                    "--baseline-from-c", (Format-Number $BaselineFromC.Value),
                    "--baseline-to-c", (Format-Number $BaselineToC.Value)
                )
            }
            $prepareOutput = & $PythonExe @prepareArgs
            if ($LASTEXITCODE -ne 0) {
                throw "Data preparation failed for $($inputFile.FullName) with exit code $LASTEXITCODE."
            }
        }

        $summaryPath = Join-Path $workDir "summary.json"
        $dataPath = Join-Path $workDir "origin_data.csv"
        $summary = Get-Content -Raw -LiteralPath $summaryPath -Encoding UTF8 | ConvertFrom-Json
        $rows = @(Import-Csv -LiteralPath $dataPath)
        if ($rows.Count -lt 100) {
            throw "At least 100 heating-segment rows are required for plotting."
        }

        $outputStem = [string]$summary.output_stem
        if (-not $seenOutputStems.Add($outputStem)) {
            throw "Multiple input files resolve to the same output stem: $outputStem"
        }
        $finalOpjuPath = Join-Path $outputDir ($outputStem + ".opju")
        $finalPngPath = Join-Path $outputDir ($outputStem + ".png")
        foreach ($target in @($finalOpjuPath, $finalPngPath)) {
            if ((Test-Path -LiteralPath $target) -and (-not $Overwrite)) {
                throw "Output already exists; rerun with -Overwrite only if replacement is intended: $target"
            }
        }
        $opjuPath = Join-Path $deliverableDir ($outputStem + ".opju")
        $pngPath = Join-Path $deliverableDir ($outputStem + ".png")

        $columnNames = @(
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
            "gas_flow_mL_min"
        )
        $data = New-Object 'double[,]' $rows.Count, $columnNames.Count
        for ($rowIndex = 0; $rowIndex -lt $rows.Count; $rowIndex++) {
            for ($columnIndex = 0; $columnIndex -lt $columnNames.Count; $columnIndex++) {
                $value = $rows[$rowIndex].($columnNames[$columnIndex])
                if ([string]::IsNullOrWhiteSpace($value)) {
                    $data[$rowIndex, $columnIndex] = [double]::NaN
                }
                else {
                    $data[$rowIndex, $columnIndex] = [double]::Parse($value, $culture)
                }
            }
        }

        $origin.NewProject() | Out-Null
        $bookRequest = Safe-OriginName ([string]$summary.sample)
        $bookName = $origin.CreatePage(2, $bookRequest, "Origin")
        if (-not $bookName) {
            throw "Origin failed to create the data workbook."
        }
        if (-not $origin.PutWorksheet("[$bookName]Sheet1", $data, 0, 0)) {
            throw "Origin failed to receive the DSC/TG worksheet data."
        }

        $xFrom = Format-Number ([double]$summary.axes.x.from)
        $xTo = Format-Number ([double]$summary.axes.x.to)
        $xInc = Format-Number ([double]$summary.axes.x.inc)
        $tgFrom = Format-Number ([double]$summary.axes.tg.from)
        $tgTo = Format-Number ([double]$summary.axes.tg.to)
        $tgInc = Format-Number ([double]$summary.axes.tg.inc)
        $dscFrom = Format-Number ([double]$summary.axes.dsc.from)
        $dscTo = Format-Number ([double]$summary.axes.dsc.to)
        $dscInc = Format-Number ([double]$summary.axes.dsc.inc)
        $xSpan = Format-Number (([double]$summary.axes.x.to) - ([double]$summary.axes.x.from))
        $tgSpan = Format-Number (([double]$summary.axes.tg.to) - ([double]$summary.axes.tg.from))
        $escapedOutput = Escape-LabTalkString $deliverableDir
        $escapedStem = Escape-LabTalkString $outputStem

        $annotationLines = @()
        if ($null -ne $summary.events_preliminary.tg_C -and $null -ne $summary.annotations.tg_y_left) {
            $tgX = Format-Number ([double]$summary.events_preliminary.tg_C + 30.0)
            $tgY = Format-Number ([Math]::Min(
                [double]$summary.axes.tg.to - 0.04 * ([double]$summary.axes.tg.to - [double]$summary.axes.tg.from),
                [double]$summary.annotations.tg_y_left + 0.08 * ([double]$summary.axes.tg.to - [double]$summary.axes.tg.from)
            ))
            $annotationLines += @(
                "label -j 0 -sa -p 50 50 -n TgLabel `"T\-(g)`";",
                "TgLabel.font=font(Arial);",
                "TgLabel.fsize=16;",
                "TgLabel.color=color(`"#272727`");",
                "TgLabel.background=0;",
                "TgLabel.x=$tgX;",
                "TgLabel.y=$tgY;"
            )
        }
        if ($null -ne $summary.events_preliminary.tp_C -and $null -ne $summary.annotations.tp_y_left) {
            $tpX = Format-Number ([double]$summary.events_preliminary.tp_C + 20.0)
            $tpY = Format-Number ([Math]::Max(
                [double]$summary.axes.tg.from + 0.05 * ([double]$summary.axes.tg.to - [double]$summary.axes.tg.from),
                [double]$summary.annotations.tp_y_left - 0.08 * ([double]$summary.axes.tg.to - [double]$summary.axes.tg.from)
            ))
            $annotationLines += @(
                "label -j 0 -sa -p 50 50 -n TpLabel `"T\-(p)`";",
                "TpLabel.font=font(Arial);",
                "TpLabel.fsize=16;",
                "TpLabel.color=color(`"#E53935`");",
                "TpLabel.background=0;",
                "TpLabel.x=$tpX;",
                "TpLabel.y=$tpY;"
            )
        }

        $labTalk = @"
win -a $bookName;
wks.ncols=12;
wks.col1.type=4;
wks.col1.lname$="Temperature";
wks.col1.unit$="\+(o)C";
wks.col2.lname$="Time";
wks.col2.unit$="min";
wks.col3.lname$="DSC raw signal";
wks.col3.unit$="uV/mg";
wks.col4.lname$="Sensitivity";
wks.col4.unit$="uV/mW";
wks.col5.lname$="DSC raw heat flow";
wks.col5.unit$="mW/mg";
wks.col6.lname$="DSC fitted baseline";
wks.col6.unit$="mW/mg";
wks.col7.lname$="DSC baseline corrected and offset";
wks.col7.unit$="mW/mg";
wks.col8.lname$="Mass raw";
wks.col8.unit$="%";
wks.col9.lname$="TG normalized near 50 °C";
wks.col9.unit$="%";
wks.col10.lname$="TG display, 2 °C rolling median";
wks.col10.unit$="%";
wks.col11.lname$="Segment";
wks.col12.lname$="Gas flow";
wks.col12.unit$="mL/min";
plotxy iy:=[$bookName]Sheet1!((1,10),(1,7)) plot:=200 legend:=0 ogl:=<new template:=Origin>;
layer -gu;
range rTG=!1;
range rDSC=!2;
set rDSC -ay 2;
layer.y.IndivScale=1;
layer.x.showAxes=3;
layer.x.showLabels=1;
layer.x2.showlabel=0;
layer.x2.ticklength=0;
layer.x2.mticklength=0;
layer.x2.thickness=2;
layer.y.showAxes=3;
layer.y.showLabels=3;
layer.x.showGrids=0;
layer.y.showGrids=0;
layer.y2.showGrids=0;
layer.x.from=$xFrom;
layer.x.to=$xTo;
layer.x.inc=$xInc;
layer.x.rescale=1;
layer.y.from=$tgFrom;
layer.y.to=$tgTo;
layer.y.inc=$tgInc;
layer.y.rescale=1;
layer.y2.from=$dscFrom;
layer.y2.to=$dscTo;
layer.y2.inc=$dscInc;
layer.y2.rescale=1;
layer.x.color=color("#272727");
layer.y.color=color("#272727");
layer.y2.color=color("#E53935");
layer.x.thickness=2;
layer.y.thickness=2;
layer.y2.thickness=2;
layer.x.ticks=10;
layer.y.ticks=10;
layer.y2.ticks=10;
layer.x.mticks=1;
layer.y.mticks=1;
layer.y2.mticks=1;
layer.x.tickthickness=2;
layer.y.tickthickness=2;
layer.y2.tickthickness=2;
layer.x.label.font=font(Arial);
layer.y.label.font=font(Arial);
layer.y2.label.font=font(Arial);
layer.x.label.pt=20;
layer.y.label.pt=20;
layer.y2.label.pt=20;
set rTG -c color("#272727");
set rTG -l 1;
set rTG -wp 2.0;
set rDSC -c color("#E53935");
set rDSC -l 1;
set rDSC -wp 2.0;
label -xb "Temperature (\+(o)C)";
label -yl "TG (%)";
label -yr "DSC (mW mg\+(-1))";
xb.font=font(Arial);
yl.font=font(Arial);
yr.font=font(Arial);
xb.fsize=22;
yl.fsize=22;
yr.fsize=22;
xb.color=color("#272727");
yl.color=color("#272727");
yr.color=color("#E53935");
yr.show=1;
label -j 0 -sa -p 50 50 -n Legend "\l(1) TG\n\l(2) DSC";
Legend.font=font(Arial);
Legend.fsize=17;
Legend.color=color("#272727");
Legend.background=0;
label -j 0 -sl -n ExoLabel "Exo";
ExoLabel.font=font(Arial);
ExoLabel.fsize=15;
ExoLabel.color=color("#E53935");
ExoLabel.rotate=90;
ExoLabel.background=0;
ExoLabel.x=layer.x.to-0.035*$xSpan;
ExoLabel.y=layer.y.from+0.52*$tgSpan;
draw -n ExoArrow -l {layer.x.to-0.025*$xSpan,layer.y.from+0.59*$tgSpan,layer.x.to-0.025*$xSpan,layer.y.from+0.43*$tgSpan};
ExoArrow.color=color("#E53935");
ExoArrow.width=1.5;
ExoArrow.arrowEndShape=2;
$($annotationLines -join "`n")
page.updatetoprinter=0;
page.width=8*page.resx;
page.height=6.3*page.resy;
layer.unit=3;
layer.width=14;
layer.height=10;
layer.left=3.6;
layer.top=2.3;
layer.color=color(white);
doc -uw;
Legend.x1=layer.x.to-0.18*$xSpan;
Legend.y1=layer.y.to-0.032*$tgSpan;
doc -uw;
expGraph type:=png path:="$escapedOutput" filename:="$escapedStem" overwrite:=replace tr.margin:=2 tr1.unit:=2 tr1.width:=1800;
"@

        $scriptLineNumber = 0
        foreach ($scriptLine in ($labTalk -split "`r?`n")) {
            $scriptLineNumber++
            if ([string]::IsNullOrWhiteSpace($scriptLine)) {
                continue
            }
            if (-not $origin.Execute($scriptLine)) {
                throw "Origin rejected LabTalk line $scriptLineNumber`: $scriptLine"
            }
        }
        $origin.Run() | Out-Null

        if (-not $SkipPngNormalization) {
            if ($FrozenWorker) {
                & $PythonExe --normalize-worker $pngPath 1800 1377
            }
            else {
                $normalizeScript = Join-Path $PSScriptRoot "normalize_origin_png.py"
                & $PythonExe $normalizeScript $pngPath --width 1800 --height 1377
            }
            if ($LASTEXITCODE -ne 0) {
                throw "Origin PNG normalization failed with exit code $LASTEXITCODE."
            }
        }
        if (-not $origin.Save($opjuPath)) {
            throw "Origin failed to save the OPJU project: $opjuPath"
        }
        $origin.Run() | Out-Null
        if (-not (Test-Path -LiteralPath $pngPath)) {
            throw "Origin did not create the expected PNG: $pngPath"
        }
        if (-not (Test-Path -LiteralPath $opjuPath)) {
            throw "Origin did not create the expected OPJU: $opjuPath"
        }

        $results += [ordered]@{
            source_file = $inputFile.FullName
            sample = [string]$summary.sample
            heating_rows = [int]$summary.heating_rows
            temperature_range_C = @(
                [double]$summary.temperature_range_C[0],
                [double]$summary.temperature_range_C[1]
            )
            mass_change_percent_points = [double]$summary.mass_change_percent_points
            baseline_from_C = [double]$summary.baseline.from_C
            baseline_to_C = [double]$summary.baseline.to_C
            preliminary_Tg_C = $summary.events_preliminary.tg_C
            preliminary_Tp_C = $summary.events_preliminary.tp_C
            opju = $finalOpjuPath
            png = $finalPngPath
        }
        $publishPlan += [ordered]@{
            staged_opju = $opjuPath
            staged_png = $pngPath
            final_opju = $finalOpjuPath
            final_png = $finalPngPath
        }
    }

    if ($null -ne $origin) {
        $origin.Exit() | Out-Null
        [void][System.Runtime.InteropServices.Marshal]::FinalReleaseComObject($origin)
        $origin = $null
    }

    foreach ($artifact in $publishPlan) {
        foreach ($filePlan in @(
            [pscustomobject]@{
                staged = [string]$artifact.staged_opju
                final = [string]$artifact.final_opju
            },
            [pscustomobject]@{
                staged = [string]$artifact.staged_png
                final = [string]$artifact.final_png
            }
        )) {
            $staged = $filePlan.staged
            $final = $filePlan.final
            if (Test-Path -LiteralPath $final) {
                if (-not $Overwrite) {
                    throw "Output appeared during plotting; refusing to replace it: $final"
                }
                Remove-Item -LiteralPath $final -Force
            }
            Move-Item -LiteralPath $staged -Destination $final
        }
    }

    $resultJson = $results | ConvertTo-Json -Depth 6 -Compress
    if (-not [string]::IsNullOrWhiteSpace($ResultJsonPath)) {
        $resolvedResultJson = [System.IO.Path]::GetFullPath($ResultJsonPath)
        $resultParent = [System.IO.Path]::GetDirectoryName($resolvedResultJson)
        [System.IO.Directory]::CreateDirectory($resultParent) | Out-Null
        [System.IO.File]::WriteAllText(
            $resolvedResultJson,
            $resultJson,
            (New-Object System.Text.UTF8Encoding($false))
        )
    }
    $resultJson
}
finally {
    if ($null -ne $origin) {
        try { $origin.Exit() | Out-Null } catch { }
        try { [void][System.Runtime.InteropServices.Marshal]::FinalReleaseComObject($origin) } catch { }
    }
    if (Test-Path -LiteralPath $tempDir) {
        $resolvedTempDir = [System.IO.Path]::GetFullPath($tempDir)
        $tempParent = [System.IO.Path]::GetDirectoryName($resolvedTempDir)
        $tempName = [System.IO.Path]::GetFileName($resolvedTempDir)
        if (
            ($tempParent -eq $outputDir) -and
            $tempName.StartsWith(".origin_dsc_tg_tmp_", [System.StringComparison]::Ordinal)
        ) {
            Remove-Item -LiteralPath $resolvedTempDir -Recurse -Force
        }
    }
}
