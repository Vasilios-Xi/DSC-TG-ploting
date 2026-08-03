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
    [switch]$SkipPngNormalization,

    [Parameter(Mandatory = $false)]
    [switch]$StagingOutput
)

$ErrorActionPreference = "Stop"
$culture = [System.Globalization.CultureInfo]::InvariantCulture

function Format-Number([double]$Value) {
    return $Value.ToString("0.############", $culture)
}

function Escape-LabTalkString([string]$Value) {
    return $Value.Replace('"', '\"')
}

function Get-OriginLTVar(
    [object]$Application,
    [string]$Name
) {
    $flags = [System.Reflection.BindingFlags]::GetProperty
    return [double]$Application.GetType().InvokeMember(
        "LTVar",
        $flags,
        $null,
        $Application,
        @($Name)
    )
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

function Wait-FileUnlocked(
    [string]$Path,
    [int]$TimeoutMilliseconds = 15000
) {
    $deadline = [DateTime]::UtcNow.AddMilliseconds($TimeoutMilliseconds)
    while ($true) {
        $stream = $null
        try {
            $stream = [System.IO.File]::Open(
                $Path,
                [System.IO.FileMode]::Open,
                [System.IO.FileAccess]::Read,
                [System.IO.FileShare]::None
            )
            return
        }
        catch [System.IO.IOException] {
            if ([DateTime]::UtcNow -ge $deadline) {
                throw "Timed out waiting for Origin to release the project file: $Path"
            }
            Start-Sleep -Milliseconds 200
        }
        finally {
            if ($null -ne $stream) {
                $stream.Dispose()
            }
        }
    }
}

function New-PlotRectangle(
    [double]$Left,
    [double]$Right,
    [double]$Bottom,
    [double]$Top
) {
    return [pscustomobject]@{
        Left = $Left
        Right = $Right
        Bottom = $Bottom
        Top = $Top
    }
}

function Test-PlotRectangleOverlap(
    [object]$First,
    [object]$Second,
    [double]$XPadding = 0.0,
    [double]$YPadding = 0.0
) {
    return -not (
        ([double]$First.Right + $XPadding -le [double]$Second.Left) -or
        ([double]$First.Left - $XPadding -ge [double]$Second.Right) -or
        ([double]$First.Top + $YPadding -le [double]$Second.Bottom) -or
        ([double]$First.Bottom - $YPadding -ge [double]$Second.Top)
    )
}

function Test-CurvesIntersectRectangle(
    [object[]]$Rows,
    [object]$Rectangle,
    [double]$XPadding,
    [double]$YPadding,
    [double]$TgFrom,
    [double]$TgTo,
    [double]$DscFrom,
    [double]$DscTo
) {
    $left = [double]$Rectangle.Left - $XPadding
    $right = [double]$Rectangle.Right + $XPadding
    $bottom = [double]$Rectangle.Bottom - $YPadding
    $top = [double]$Rectangle.Top + $YPadding
    $tgSpan = $TgTo - $TgFrom
    $dscSpan = $DscTo - $DscFrom
    $previousX = $null
    $previousTgY = $null
    $previousDscY = $null
    foreach ($row in $Rows) {
        $x = [double]::Parse([string]$row.temperature_C, $culture)
        $tgY = [double]::Parse([string]$row.tg_plot_percent, $culture)
        $dscY = [double]::Parse([string]$row.dsc_plot_mW_mg, $culture)
        $mappedDscY = $TgFrom + (($dscY - $DscFrom) / $dscSpan) * $tgSpan
        if (
            (($x -ge $left) -and ($x -le $right)) -and
            (
                (($tgY -ge $bottom) -and ($tgY -le $top)) -or
                (($mappedDscY -ge $bottom) -and ($mappedDscY -le $top))
            )
        ) {
            return $true
        }
        if ($null -ne $previousX) {
            if (
                (Test-LineSegmentIntersectsPlotRectangle `
                    $previousX $previousTgY $x $tgY `
                    $left $right $bottom $top) -or
                (Test-LineSegmentIntersectsPlotRectangle `
                    $previousX $previousDscY $x $mappedDscY `
                    $left $right $bottom $top)
            ) {
                return $true
            }
        }
        $previousX = $x
        $previousTgY = $tgY
        $previousDscY = $mappedDscY
    }
    return $false
}

function Test-LineSegmentIntersectsPlotRectangle(
    [double]$X1,
    [double]$Y1,
    [double]$X2,
    [double]$Y2,
    [double]$Left,
    [double]$Right,
    [double]$Bottom,
    [double]$Top
) {
    $deltaX = $X2 - $X1
    $deltaY = $Y2 - $Y1
    $tMinimum = 0.0
    $tMaximum = 1.0
    foreach ($axis in @(
        [pscustomobject]@{ Start = $X1; Delta = $deltaX; Minimum = $Left; Maximum = $Right },
        [pscustomobject]@{ Start = $Y1; Delta = $deltaY; Minimum = $Bottom; Maximum = $Top }
    )) {
        if ([Math]::Abs([double]$axis.Delta) -lt 1.0e-12) {
            if (([double]$axis.Start -lt [double]$axis.Minimum) -or
                ([double]$axis.Start -gt [double]$axis.Maximum)) {
                return $false
            }
            continue
        }
        $first = ([double]$axis.Minimum - [double]$axis.Start) / [double]$axis.Delta
        $second = ([double]$axis.Maximum - [double]$axis.Start) / [double]$axis.Delta
        if ($first -gt $second) {
            $swap = $first
            $first = $second
            $second = $swap
        }
        $tMinimum = [Math]::Max($tMinimum, $first)
        $tMaximum = [Math]::Min($tMaximum, $second)
        if ($tMinimum -gt $tMaximum) {
            return $false
        }
    }
    return $true
}

function Get-SingleTgAnnotationLayout(
    [object[]]$Rows,
    [object]$Summary,
    [double]$LabelWidth,
    [double]$LabelHeight,
    [object]$LegendRectangle,
    [object]$TpRectangle
) {
    $xFrom = [double]$Summary.axes.x.from
    $xTo = [double]$Summary.axes.x.to
    $tgFrom = [double]$Summary.axes.tg.from
    $tgTo = [double]$Summary.axes.tg.to
    $dscFrom = [double]$Summary.axes.dsc.from
    $dscTo = [double]$Summary.axes.dsc.to
    $xSpan = $xTo - $xFrom
    $tgSpan = $tgTo - $tgFrom
    $eventX = [double]$Summary.events_preliminary.tg_C
    $eventY = [double]$Summary.annotations.tg_y_left
    $xPadding = 0.015 * $xSpan
    $yPadding = 0.020 * $tgSpan
    $edgeX = 0.010 * $xSpan
    $edgeY = 0.010 * $tgSpan
    $exoRectangle = New-PlotRectangle (
        $xTo - 0.060 * $xSpan
    ) $xTo (
        $tgFrom + 0.390 * $tgSpan
    ) (
        $tgFrom + 0.620 * $tgSpan
    )

    $minimumCenterX = $xFrom + $edgeX + 0.5 * $LabelWidth
    $maximumCenterX = $xTo - $edgeX - 0.5 * $LabelWidth
    $minimumCenterY = $tgFrom + $edgeY + 0.5 * $LabelHeight
    $maximumCenterY = $tgTo - $edgeY - 0.5 * $LabelHeight
    if (($minimumCenterX -gt $maximumCenterX) -or ($minimumCenterY -gt $maximumCenterY)) {
        throw "The rendered Tg annotation box is larger than the available plot layer."
    }

    $candidateSpecifications = @()
    $gridFractions = @(0.0, 0.25, 0.5, 0.75, 1.0)
    foreach ($verticalFraction in $gridFractions) {
        foreach ($horizontalFraction in $gridFractions) {
            $centerX = $minimumCenterX + $horizontalFraction * ($maximumCenterX - $minimumCenterX)
            $centerY = $minimumCenterY + $verticalFraction * ($maximumCenterY - $minimumCenterY)
            $normalizedDistance = [Math]::Pow(($centerX - $eventX) / $xSpan, 2) +
                [Math]::Pow(($centerY - $eventY) / $tgSpan, 2)
            $candidateSpecifications += [pscustomobject]@{
                Name = "adaptive-grid-$([int](100 * $horizontalFraction))-$([int](100 * $verticalFraction))"
                Left = $centerX - 0.5 * $LabelWidth
                Top = $centerY + 0.5 * $LabelHeight
                Score = $normalizedDistance
            }
        }
    }
    $candidateSpecifications = @($candidateSpecifications | Sort-Object Score, Name)

    foreach ($candidate in $candidateSpecifications) {
        $rectangle = New-PlotRectangle (
            [double]$candidate.Left
        ) (
            [double]$candidate.Left + $LabelWidth
        ) (
            [double]$candidate.Top - $LabelHeight
        ) (
            [double]$candidate.Top
        )
        $insideLayer = (
            ($rectangle.Left -ge $xFrom + $edgeX) -and
            ($rectangle.Right -le $xTo - $edgeX) -and
            ($rectangle.Bottom -ge $tgFrom + $edgeY) -and
            ($rectangle.Top -le $tgTo - $edgeY)
        )
        if (-not $insideLayer) {
            continue
        }
        if (Test-PlotRectangleOverlap $rectangle $LegendRectangle $xPadding $yPadding) {
            continue
        }
        if (Test-PlotRectangleOverlap $rectangle $exoRectangle $xPadding $yPadding) {
            continue
        }
        if (
            ($null -ne $TpRectangle) -and
            (Test-PlotRectangleOverlap $rectangle $TpRectangle $xPadding $yPadding)
        ) {
            continue
        }
        if (
            Test-CurvesIntersectRectangle `
                $Rows $rectangle $xPadding $yPadding `
                $tgFrom $tgTo $dscFrom $dscTo
        ) {
            continue
        }
        return [ordered]@{
            placement = [string]$candidate.Name
            left = [double]$rectangle.Left
            right = [double]$rectangle.Right
            bottom = [double]$rectangle.Bottom
            top = [double]$rectangle.Top
            event_x = $eventX
            event_y = $eventY
            leader_used = $true
            arrow_used = $true
            arrow_mode = "box-leader"
            clearance_passed = $true
            checks = [ordered]@{
                inside_layer = $true
                legend_clear = $true
                exo_clear = $true
                tp_clear = $true
                curves_clear = $true
            }
        }
    }
    throw "Unable to place the Tg annotation box without covering the legend, annotations, or plotted curves."
}

$hasInputPath = -not [string]::IsNullOrWhiteSpace($InputPath)
$hasPreparedManifest = -not [string]::IsNullOrWhiteSpace($PreparedManifestPath)
if ($hasInputPath -eq $hasPreparedManifest) {
    throw "Supply exactly one of InputPath or PreparedManifestPath."
}
if ($StagingOutput -and (-not $hasPreparedManifest)) {
    throw "StagingOutput requires PreparedManifestPath."
}

$inputItems = @()
$comparisonMode = $false
$comparisonSettings = $null
if ($hasPreparedManifest) {
    $resolvedManifest = (Resolve-Path -LiteralPath $PreparedManifestPath).Path
    $manifest = Get-Content -Raw -LiteralPath $resolvedManifest -Encoding UTF8 | ConvertFrom-Json
    $comparisonMode = ([string]$manifest.mode -eq "comparison")
    if ($comparisonMode) {
        $comparisonSettings = $manifest.comparison
        if (
            ($null -eq $comparisonSettings) -or
            [string]::IsNullOrWhiteSpace([string]$comparisonSettings.output_stem)
        ) {
            throw "Comparison manifest is missing its output stem."
        }
    }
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
            Sample = [string]$item.sample
            TgColor = [string]$item.tg_color
            DscColor = [string]$item.dsc_color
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
            Sample = ""
            TgColor = "#272727"
            DscColor = "#E53935"
        }
    }
}

if ($BaselineFromC.HasValue -xor $BaselineToC.HasValue) {
    throw "BaselineFromC and BaselineToC must be supplied together."
}

$outputDir = [System.IO.Path]::GetFullPath($OutputDirectory)
[System.IO.Directory]::CreateDirectory($outputDir) | Out-Null
$tempDir = $null
$deliverableDir = $outputDir
if (-not $StagingOutput) {
    $tempDir = Join-Path $outputDir (".origin_dsc_tg_tmp_" + [Guid]::NewGuid().ToString("N"))
    [System.IO.Directory]::CreateDirectory($tempDir) | Out-Null
    $deliverableDir = Join-Path $tempDir "deliverables"
    [System.IO.Directory]::CreateDirectory($deliverableDir) | Out-Null
}
$origin = $null
$results = @()
$publishPlan = @()
$seenOutputStems = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)

try {
    try {
        $origin = New-Object -ComObject Origin.Application
    }
    catch {
        throw "Origin COM automation is unavailable. Install/register Origin 2021/2021b or newer. $($_.Exception.Message)"
    }
    $origin.Visible = 0

    if ($comparisonMode) {
        if ($inputItems.Count -lt 2) {
            throw "Comparison plotting requires at least two prepared CSV files."
        }

        $outputStem = [string]$comparisonSettings.output_stem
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

        $origin.NewProject() | Out-Null
        $comparisonRecords = @()
        $fileIndex = 0
        foreach ($inputItem in $inputItems) {
            $fileIndex++
            $inputFile = $inputItem.InputFile
            $workDir = [string]$inputItem.WorkDir
            $summaryPath = Join-Path $workDir "summary.json"
            $dataPath = Join-Path $workDir "origin_data.csv"
            $summary = Get-Content -Raw -LiteralPath $summaryPath -Encoding UTF8 | ConvertFrom-Json
            $rows = @(Import-Csv -LiteralPath $dataPath)
            if ($rows.Count -lt 100) {
                throw "At least 100 heating-segment rows are required for comparison plotting: $($inputFile.FullName)"
            }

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

            $bookRequest = Safe-OriginName ("C" + $fileIndex + "_" + [string]$summary.sample)
            $bookName = $origin.CreatePage(2, $bookRequest, "Origin")
            if (-not $bookName) {
                throw "Origin failed to create comparison workbook $fileIndex."
            }
            if (-not $origin.PutWorksheet("[$bookName]Sheet1", $data, 0, 0)) {
                throw "Origin failed to receive comparison worksheet data for $($inputFile.Name)."
            }

            $worksheetLabTalk = @"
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
"@
            $worksheetLineNumber = 0
            foreach ($scriptLine in ($worksheetLabTalk -split "`r?`n")) {
                $worksheetLineNumber++
                if ([string]::IsNullOrWhiteSpace($scriptLine)) {
                    continue
                }
                if (-not $origin.Execute($scriptLine)) {
                    throw "Origin rejected comparison worksheet line $worksheetLineNumber`: $scriptLine"
                }
            }

            $tgColor = [string]$inputItem.TgColor
            $dscColor = [string]$inputItem.DscColor
            if ($tgColor -notmatch '^#[0-9A-Fa-f]{6}$') {
                $tgColor = "#272727"
            }
            if ($dscColor -notmatch '^#[0-9A-Fa-f]{6}$') {
                $dscColor = "#E53935"
            }
            $comparisonRecords += [pscustomobject]@{
                InputFile = $inputFile
                Summary = $summary
                BookName = [string]$bookName
                TgColor = $tgColor
                DscColor = $dscColor
            }
        }

        $xFrom = Format-Number ([double]$comparisonSettings.axes.x.from)
        $xTo = Format-Number ([double]$comparisonSettings.axes.x.to)
        $xInc = Format-Number ([double]$comparisonSettings.axes.x.inc)
        $tgFrom = Format-Number ([double]$comparisonSettings.axes.tg.from)
        $tgTo = Format-Number ([double]$comparisonSettings.axes.tg.to)
        $tgInc = Format-Number ([double]$comparisonSettings.axes.tg.inc)
        $dscFrom = Format-Number ([double]$comparisonSettings.axes.dsc.from)
        $dscTo = Format-Number ([double]$comparisonSettings.axes.dsc.to)
        $dscInc = Format-Number ([double]$comparisonSettings.axes.dsc.inc)
        $xSpan = Format-Number (
            ([double]$comparisonSettings.axes.x.to) -
            ([double]$comparisonSettings.axes.x.from)
        )
        $tgSpan = Format-Number (
            ([double]$comparisonSettings.axes.tg.to) -
            ([double]$comparisonSettings.axes.tg.from)
        )
        $escapedOutput = Escape-LabTalkString $deliverableDir
        $escapedStem = Escape-LabTalkString $outputStem

        $legendFontSize = 15.0
        $legendMinimumFontSize = 9.0
        $legendMaximumWidthFraction = 0.62
        $legendMaximumHeightFraction = 0.72
        $legendRightMarginFraction = 0.025
        $legendTopMarginFraction = 0.025
        $legendDisplayNameMaxChars = 48
        if ($null -ne $comparisonSettings.legend) {
            $legendSettings = $comparisonSettings.legend
            if ([double]$legendSettings.font_size_pt -ge 9.0) {
                $legendFontSize = [double]$legendSettings.font_size_pt
            }
            if ([double]$legendSettings.minimum_font_size_pt -ge 8.0) {
                $legendMinimumFontSize = [double]$legendSettings.minimum_font_size_pt
            }
            if (
                ([double]$legendSettings.maximum_width_fraction -ge 0.25) -and
                ([double]$legendSettings.maximum_width_fraction -le 0.90)
            ) {
                $legendMaximumWidthFraction = [double]$legendSettings.maximum_width_fraction
            }
            if (
                ([double]$legendSettings.maximum_height_fraction -ge 0.25) -and
                ([double]$legendSettings.maximum_height_fraction -le 0.90)
            ) {
                $legendMaximumHeightFraction = [double]$legendSettings.maximum_height_fraction
            }
            if (
                ([double]$legendSettings.right_margin_fraction -ge 0.0) -and
                ([double]$legendSettings.right_margin_fraction -le 0.15)
            ) {
                $legendRightMarginFraction = [double]$legendSettings.right_margin_fraction
            }
            if (
                ([double]$legendSettings.top_margin_fraction -ge 0.0) -and
                ([double]$legendSettings.top_margin_fraction -le 0.15)
            ) {
                $legendTopMarginFraction = [double]$legendSettings.top_margin_fraction
            }
            if (
                ([int]$legendSettings.display_name_max_chars -ge 8) -and
                ([int]$legendSettings.display_name_max_chars -le 120)
            ) {
                $legendDisplayNameMaxChars = [int]$legendSettings.display_name_max_chars
            }
        }
        $legendFontSizeText = Format-Number $legendFontSize
        $legendMinimumFontSizeText = Format-Number $legendMinimumFontSize
        $legendMaximumWidthText = Format-Number $legendMaximumWidthFraction
        $legendMaximumHeightText = Format-Number $legendMaximumHeightFraction
        $legendRightMarginText = Format-Number $legendRightMarginFraction
        $legendTopMarginText = Format-Number $legendTopMarginFraction

        $plotLines = @()
        $tgStyleLines = @()
        $dscStyleLines = @()
        $legendEntries = @()
        for ($recordIndex = 0; $recordIndex -lt $comparisonRecords.Count; $recordIndex++) {
            $record = $comparisonRecords[$recordIndex]
            $plotIndex = $recordIndex + 1
            $bookName = [string]$record.BookName
            if ($recordIndex -eq 0) {
                $plotLines += "plotxy iy:=[$bookName]Sheet1!(1,10) plot:=200 legend:=0 ogl:=<new template:=doubleY>;"
                $plotLines += "plotxy iy:=[$bookName]Sheet1!(1,7) plot:=200 legend:=0 ogl:=2;"
            }
            else {
                $plotLines += "plotxy iy:=[$bookName]Sheet1!(1,10) plot:=200 legend:=0 ogl:=1;"
                $plotLines += "plotxy iy:=[$bookName]Sheet1!(1,7) plot:=200 legend:=0 ogl:=2;"
            }

            $tgStyleLines += @(
                "range rTG$plotIndex=!$plotIndex;",
                "set rTG$plotIndex -c color(`"$($record.TgColor)`");",
                "set rTG$plotIndex -l 1;",
                "set rTG$plotIndex -wp 2.0;"
            )
            $dscStyleLines += @(
                "range rDSC$plotIndex=!$plotIndex;",
                "set rDSC$plotIndex -c color(`"$($record.DscColor)`");",
                "set rDSC$plotIndex -l 1;",
                "set rDSC$plotIndex -wp 2.0;"
            )
            $legendSample = [string]$record.Summary.sample
            $legendSample = [regex]::Replace($legendSample, '[\r\n]+', ' ').Replace('\', '/')
            if ($legendSample.Length -gt $legendDisplayNameMaxChars) {
                $legendSample = (
                    $legendSample.Substring(0, $legendDisplayNameMaxChars - 3) +
                    "..."
                )
            }
            $legendSample = Escape-LabTalkString $legendSample
            $legendEntries += "\l(1.$plotIndex) $legendSample TG\n\l(2.$plotIndex) $legendSample DSC"
        }
        $legendText = $legendEntries -join "\n"

        $labTalk = @"
$($plotLines -join "`n")
layer -s 1;
layer -gu;
layer.x.showAxes=3;
layer.x.showLabels=1;
layer.x2.showlabel=0;
layer.x2.ticklength=0;
layer.x2.mticklength=0;
layer.x2.thickness=2;
layer.y.showAxes=1;
layer.y.showLabels=1;
layer.x.showGrids=0;
layer.y.showGrids=0;
layer.x.from=$xFrom;
layer.x.to=$xTo;
layer.x.inc=$xInc;
layer.x.rescale=1;
layer.y.from=$tgFrom;
layer.y.to=$tgTo;
layer.y.inc=$tgInc;
layer.y.rescale=1;
layer.x.color=color("#272727");
layer.y.color=color("#272727");
layer.x.thickness=2;
layer.y.thickness=2;
layer.x.ticks=10;
layer.y.ticks=10;
layer.x.mticks=1;
layer.y.mticks=1;
layer.x.tickthickness=2;
layer.y.tickthickness=2;
layer.x.label.font=font(Arial);
layer.y.label.font=font(Arial);
layer.x.label.pt=20;
layer.y.label.pt=20;
$($tgStyleLines -join "`n")
label -xb "Temperature (\+(o)C)";
label -yl "TG (%)";
xb.font=font(Arial);
yl.font=font(Arial);
xb.fsize=22;
yl.fsize=22;
xb.color=color("#272727");
yl.color=color("#272727");
label -j 0 -sa -p 50 50 -n Legend "$legendText";
Legend.font=font(Arial);
Legend.fsize=$legendFontSizeText;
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
page.updatetoprinter=0;
page.width=8*page.resx;
page.height=6.3*page.resy;
layer.unit=3;
layer.width=14;
layer.height=10;
layer.left=3.6;
layer.top=2.3;
layer.color=color(white);
layer -s 2;
layer -gu;
layer.x.showAxes=0;
layer.x.showLabels=0;
layer.y.showAxes=2;
layer.y.showLabels=2;
layer.x.showGrids=0;
layer.y.showGrids=0;
layer.x.from=$xFrom;
layer.x.to=$xTo;
layer.x.inc=$xInc;
layer.x.rescale=1;
layer.y.from=$dscFrom;
layer.y.to=$dscTo;
layer.y.inc=$dscInc;
layer.y.rescale=1;
layer.y2.color=color("#E53935");
layer.y2.thickness=2;
layer.y2.ticks=10;
layer.y2.mticks=1;
layer.y2.tickthickness=2;
layer.y2.label.font=font(Arial);
layer.y2.label.pt=20;
$($dscStyleLines -join "`n")
label -yr "DSC (mW mg\+(-1))";
yr.font=font(Arial);
yr.fsize=22;
yr.color=color("#E53935");
yr.show=1;
layer.unit=3;
layer.width=14;
layer.height=10;
layer.left=3.6;
layer.top=2.3;
layer -s 1;
doc -uw;
if(Legend.dx>$legendMaximumWidthText*$xSpan) Legend.fsize=max($legendMinimumFontSizeText,Legend.fsize*$legendMaximumWidthText*$xSpan/Legend.dx);
doc -uw;
if(Legend.dy>$legendMaximumHeightText*$tgSpan) Legend.fsize=max($legendMinimumFontSizeText,Legend.fsize*$legendMaximumHeightText*$tgSpan/Legend.dy);
doc -uw;
Legend.x1=layer.x.to-Legend.dx-$legendRightMarginText*$xSpan;
Legend.y1=layer.y.to-$legendTopMarginText*$tgSpan;
doc -uw;
Legend.x1=Legend.x1+(layer.x.to-$legendRightMarginText*$xSpan-(Legend.x1+Legend.dx));
Legend.y1=Legend.y1+(layer.y.to-$legendTopMarginText*$tgSpan-Legend.y1);
doc -uw;
dscLegendLeft=Legend.x1;
dscLegendRight=Legend.x1+Legend.dx;
dscLegendBottom=Legend.y1-Legend.dy;
dscLegendTop=Legend.y1;
dscLegendFontSize=Legend.fsize;
expGraph type:=png path:="$escapedOutput" filename:="$escapedStem" overwrite:=replace tr.margin:=2 tr1.unit:=2 tr1.width:=1800;
"@

        $scriptLineNumber = 0
        foreach ($scriptLine in ($labTalk -split "`r?`n")) {
            $scriptLineNumber++
            if ([string]::IsNullOrWhiteSpace($scriptLine)) {
                continue
            }
            if (-not $origin.Execute($scriptLine)) {
                throw "Origin rejected comparison LabTalk line $scriptLineNumber`: $scriptLine"
            }
        }
        $origin.Run() | Out-Null

        $legendLayout = [ordered]@{
            left = Get-OriginLTVar $origin "dscLegendLeft"
            right = Get-OriginLTVar $origin "dscLegendRight"
            bottom = Get-OriginLTVar $origin "dscLegendBottom"
            top = Get-OriginLTVar $origin "dscLegendTop"
            font_size_pt = Get-OriginLTVar $origin "dscLegendFontSize"
            layer_left = [double]$comparisonSettings.axes.x.from
            layer_right = [double]$comparisonSettings.axes.x.to
            layer_bottom = [double]$comparisonSettings.axes.tg.from
            layer_top = [double]$comparisonSettings.axes.tg.to
        }
        $xTolerance = [Math]::Max(
            1e-9,
            0.002 * ($legendLayout.layer_right - $legendLayout.layer_left)
        )
        $yTolerance = [Math]::Max(
            1e-9,
            0.002 * ($legendLayout.layer_top - $legendLayout.layer_bottom)
        )
        if (
            ($legendLayout.left -lt $legendLayout.layer_left - $xTolerance) -or
            ($legendLayout.right -gt $legendLayout.layer_right + $xTolerance) -or
            ($legendLayout.bottom -lt $legendLayout.layer_bottom - $yTolerance) -or
            ($legendLayout.top -gt $legendLayout.layer_top + $yTolerance)
        ) {
            throw (
                "Origin legend exceeds the layer bounds after adaptive layout: " +
                ($legendLayout | ConvertTo-Json -Compress)
            )
        }

        if (-not $SkipPngNormalization) {
            if ($FrozenWorker) {
                & $PythonExe --normalize-worker $pngPath 1800 1377
            }
            else {
                $normalizeScript = Join-Path $PSScriptRoot "normalize_origin_png.py"
                & $PythonExe $normalizeScript $pngPath --width 1800 --height 1377
            }
            if ($LASTEXITCODE -ne 0) {
                throw "Origin comparison PNG normalization failed with exit code $LASTEXITCODE."
            }
        }
        if (-not $origin.Save($opjuPath)) {
            throw "Origin failed to save the comparison OPJU project: $opjuPath"
        }
        $origin.Run() | Out-Null
        if (-not (Test-Path -LiteralPath $pngPath)) {
            throw "Origin did not create the expected comparison PNG: $pngPath"
        }
        if (-not (Test-Path -LiteralPath $opjuPath)) {
            throw "Origin did not create the expected comparison OPJU: $opjuPath"
        }
        $origin.NewProject() | Out-Null
        $origin.Run() | Out-Null
        Wait-FileUnlocked -Path $opjuPath

        foreach ($record in $comparisonRecords) {
            $summary = $record.Summary
            $results += [ordered]@{
                source_file = $record.InputFile.FullName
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
                legend_layout = $legendLayout
                opju = $finalOpjuPath
                png = $finalPngPath
            }
        }
        $publishPlan += [ordered]@{
            staged_opju = $opjuPath
            staged_png = $pngPath
            final_opju = $finalOpjuPath
            final_png = $finalPngPath
        }
    }
    else {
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
        $tgAnnotationLayout = $null
        $tgPlainText = $null
        if ($null -ne $summary.events_preliminary.tg_C -and $null -ne $summary.annotations.tg_y_left) {
            $tgValueText = ([double]$summary.events_preliminary.tg_C).ToString("0.0", $culture)
            $tgPlainText = "Tg = $tgValueText °C"
            $tgOriginText = "T\-(g) = $tgValueText \+(o)C"
            $annotationLines += @(
                "label -j 0 -sa -p 50 50 -n TgLabel `"$tgOriginText`";",
                "TgLabel.font=font(Arial);",
                "TgLabel.fsize=16;",
                "TgLabel.color=color(`"#272727`");",
                "TgLabel.background=1;",
                "TgLabel.fillcolor=color(white);",
                "TgLabel.bordercolor=color(`"#E53935`");",
                "TgLabel.margin=20;",
                "TgLabel.x1=layer.x.from+0.025*$xSpan;",
                "TgLabel.y1=layer.y.to-0.025*$tgSpan;"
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
plotxy iy:=[$bookName]Sheet1!(1,10) plot:=200 legend:=0 ogl:=<new template:=doubleY>;
plotxy iy:=[$bookName]Sheet1!(1,7) plot:=200 legend:=0 ogl:=2;
layer -s 1;
layer -gu;
range rTG=!1;
layer.x.showAxes=3;
layer.x.showLabels=1;
layer.x2.showlabel=0;
layer.x2.ticklength=0;
layer.x2.mticklength=0;
layer.x2.thickness=2;
layer.y.showAxes=1;
layer.y.showLabels=1;
layer.x.showGrids=0;
layer.y.showGrids=0;
layer.x.from=$xFrom;
layer.x.to=$xTo;
layer.x.inc=$xInc;
layer.x.rescale=1;
layer.y.from=$tgFrom;
layer.y.to=$tgTo;
layer.y.inc=$tgInc;
layer.y.rescale=1;
layer.x.color=color("#272727");
layer.y.color=color("#272727");
layer.x.thickness=2;
layer.y.thickness=2;
layer.x.ticks=10;
layer.y.ticks=10;
layer.x.mticks=1;
layer.y.mticks=1;
layer.x.tickthickness=2;
layer.y.tickthickness=2;
layer.x.label.font=font(Arial);
layer.y.label.font=font(Arial);
layer.x.label.pt=20;
layer.y.label.pt=20;
set rTG -c color("#272727");
set rTG -l 1;
set rTG -wp 2.0;
label -xb "Temperature (\+(o)C)";
label -yl "TG (%)";
xb.font=font(Arial);
yl.font=font(Arial);
xb.fsize=22;
yl.fsize=22;
xb.color=color("#272727");
yl.color=color("#272727");
label -j 0 -sa -p 50 50 -n Legend "\l(1.1) TG\n\l(2.1) DSC";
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
Legend.x1=layer.x.to-Legend.dx-0.025*$xSpan;
Legend.y1=layer.y.to-0.025*$tgSpan;
layer -s 2;
layer -gu;
range rDSC=!1;
layer.x.showAxes=0;
layer.x.showLabels=0;
layer.y.showAxes=2;
layer.y.showLabels=2;
layer.x.showGrids=0;
layer.y.showGrids=0;
layer.x.from=$xFrom;
layer.x.to=$xTo;
layer.x.inc=$xInc;
layer.x.rescale=1;
layer.y.from=$dscFrom;
layer.y.to=$dscTo;
layer.y.inc=$dscInc;
layer.y.rescale=1;
layer.y2.color=color("#E53935");
layer.y2.thickness=2;
layer.y2.ticks=10;
layer.y2.mticks=1;
layer.y2.tickthickness=2;
layer.y2.label.font=font(Arial);
layer.y2.label.pt=20;
set rDSC -c color("#E53935");
set rDSC -l 1;
set rDSC -wp 2.0;
label -yr "DSC (mW mg\+(-1))";
yr.font=font(Arial);
yr.fsize=22;
yr.color=color("#E53935");
yr.show=1;
layer.unit=3;
layer.width=14;
layer.height=10;
layer.left=3.6;
layer.top=2.3;
layer -s 1;
doc -uw;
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

        if ($null -ne $tgPlainText) {
            $labelWidth = Get-OriginLTVar $origin "TgLabel.dx"
            $labelHeight = Get-OriginLTVar $origin "TgLabel.dy"
            if (($labelWidth -le 0.0) -or ($labelHeight -le 0.0)) {
                throw "Origin returned invalid rendered dimensions for the Tg value label."
            }
            $legendLeft = Get-OriginLTVar $origin "Legend.x1"
            $legendTop = Get-OriginLTVar $origin "Legend.y1"
            $legendRectangle = New-PlotRectangle `
                $legendLeft `
                ($legendLeft + (Get-OriginLTVar $origin "Legend.dx")) `
                ($legendTop - (Get-OriginLTVar $origin "Legend.dy")) `
                $legendTop
            $tpRectangle = $null
            if ($null -ne $summary.events_preliminary.tp_C -and $null -ne $summary.annotations.tp_y_left) {
                $tpLeft = Get-OriginLTVar $origin "TpLabel.x1"
                $tpTop = Get-OriginLTVar $origin "TpLabel.y1"
                $tpRectangle = New-PlotRectangle `
                    $tpLeft `
                    ($tpLeft + (Get-OriginLTVar $origin "TpLabel.dx")) `
                    ($tpTop - (Get-OriginLTVar $origin "TpLabel.dy")) `
                    $tpTop
            }
            $tgAnnotationLayout = Get-SingleTgAnnotationLayout `
                $rows $summary $labelWidth $labelHeight `
                $legendRectangle $tpRectangle
            $tgAnnotationLayout["text"] = $tgPlainText
            $tgAnnotationLayout["value_C"] = [double]$summary.events_preliminary.tg_C

            $tgLabelLeft = Format-Number ([double]$tgAnnotationLayout.left)
            $tgLabelTop = Format-Number ([double]$tgAnnotationLayout.top)
            $finalAnnotationLines = @(
                "TgLabel.x1=$tgLabelLeft;",
                "TgLabel.y1=$tgLabelTop;"
            )
            $leaderStartX = [Math]::Max(
                [double]$tgAnnotationLayout.left,
                [Math]::Min(
                    [double]$tgAnnotationLayout.event_x,
                    [double]$tgAnnotationLayout.right
                )
            )
            $leaderStartY = [Math]::Max(
                [double]$tgAnnotationLayout.bottom,
                [Math]::Min(
                    [double]$tgAnnotationLayout.event_y,
                    [double]$tgAnnotationLayout.top
                )
            )
            $finalAnnotationLines += @(
                "draw -n TgArrow -l {$(Format-Number $leaderStartX),$(Format-Number $leaderStartY),$(Format-Number ([double]$tgAnnotationLayout.event_x)),$(Format-Number ([double]$tgAnnotationLayout.event_y))};"
            )
            $finalAnnotationLines += @(
                "TgArrow.color=color(`"#272727`");",
                "TgArrow.width=1.2;",
                "TgArrow.arrowEndShape=2;"
            )
            $finalAnnotationLines += @(
                "doc -uw;"
            )
            foreach ($scriptLine in $finalAnnotationLines) {
                if (-not $origin.Execute($scriptLine)) {
                    throw "Origin rejected adaptive Tg annotation line: $scriptLine"
                }
            }
            $origin.Run() | Out-Null
        }

        $exportLine = "expGraph type:=png path:=`"$escapedOutput`" filename:=`"$escapedStem`" overwrite:=replace tr.margin:=2 tr1.unit:=2 tr1.width:=1800;"
        if (-not $origin.Execute($exportLine)) {
            throw "Origin rejected final PNG export after adaptive Tg layout."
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
        # Saving leaves the current OPJU open in Origin. Start an empty project
        # before publishing so Windows no longer sees the deliverable as in use.
        $origin.NewProject() | Out-Null
        $origin.Run() | Out-Null
        Wait-FileUnlocked -Path $opjuPath

        $results += [ordered]@{
            source_file = $inputFile.FullName
            sample = [string]$summary.sample
            stem = $outputStem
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
            tg_annotation_layout = $tgAnnotationLayout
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
    }

    if ($null -ne $origin) {
        $originExited = [bool]$origin.Exit()
        [void][System.Runtime.InteropServices.Marshal]::FinalReleaseComObject($origin)
        $origin = $null
        [GC]::Collect()
        [GC]::WaitForPendingFinalizers()
        if (-not $originExited) {
            throw "Origin refused to exit after the project was saved."
        }
    }

    if (-not $StagingOutput) {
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
        $origin = $null
        [GC]::Collect()
        [GC]::WaitForPendingFinalizers()
    }
    if (($null -ne $tempDir) -and (Test-Path -LiteralPath $tempDir)) {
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
