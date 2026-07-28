[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [string]$PythonExe = "python"
)

$ErrorActionPreference = "Stop"
$projectRoot = $PSScriptRoot
$skillScripts = Join-Path $projectRoot "dsc-tg-ploting\scripts"
$pythonTag = & $PythonExe -c "import sys; print(f'py{sys.version_info.major}{sys.version_info.minor}')"
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($pythonTag)) {
    throw "Unable to determine the selected Python version."
}
& $PythonExe -c "import tkinter"
if ($LASTEXITCODE -ne 0) {
    throw "The selected Python runtime does not include Tkinter. Choose a full Windows Python installation with Tcl/Tk support."
}
$buildDependencies = Join-Path $projectRoot (".build_deps\" + $pythonTag.Trim())
$uvCache = Join-Path $projectRoot ".uv_cache"
$requirementsFile = Join-Path $projectRoot "requirements-build.txt"
$entryPoint = Join-Path $projectRoot "launch_dsc_tg_gui.pyw"
$versionFile = Join-Path $projectRoot "packaging\version_info.txt"
$iconFile = Join-Path $projectRoot "packaging\app_icon.ico"
$iconPng = Join-Path $projectRoot "packaging\app_icon.png"
$iconSmallPng = Join-Path $projectRoot "packaging\app_icon_small.png"
$plotScript = Join-Path $skillScripts "plot_origin_dsc_tg.ps1"
$distDirectory = Join-Path $projectRoot "dist"
$workDirectory = Join-Path $projectRoot "build\work"
$specDirectory = Join-Path $projectRoot "build"

foreach ($required in @(
    $requirementsFile,
    $entryPoint,
    $versionFile,
    $iconFile,
    $iconPng,
    $iconSmallPng,
    $plotScript
)) {
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) {
        throw "Required build resource is missing: $required"
    }
}

[System.IO.Directory]::CreateDirectory($buildDependencies) | Out-Null
[System.IO.Directory]::CreateDirectory($uvCache) | Out-Null
$existingPythonPath = $env:PYTHONPATH
$pythonPaths = @($buildDependencies, $projectRoot, $skillScripts)
if (-not [string]::IsNullOrWhiteSpace($existingPythonPath)) {
    $pythonPaths += $existingPythonPath
}
$env:PYTHONPATH = $pythonPaths -join ";"

$dependencyChecks = @(
    [pscustomobject]@{ module = "PyInstaller"; requirement = "pyinstaller>=6.10,<7" },
    [pscustomobject]@{ module = "numpy"; requirement = "numpy>=2.0,<3" },
    [pscustomobject]@{ module = "pandas"; requirement = "pandas>=2.2,<4" },
    [pscustomobject]@{ module = "PIL"; requirement = "Pillow>=10,<13" },
    [pscustomobject]@{ module = "yaml"; requirement = "PyYAML>=6,<7" }
)
$missingRequirements = @()
foreach ($dependency in $dependencyChecks) {
    & $PythonExe -c "import $($dependency.module)"
    if ($LASTEXITCODE -ne 0) {
        $missingRequirements += $dependency.requirement
    }
}
if ($missingRequirements.Count -gt 0) {
    $uv = Get-Command uv.exe -ErrorAction SilentlyContinue
    if ($null -ne $uv) {
        & $uv.Source pip install --python $PythonExe --upgrade `
            --cache-dir $uvCache `
            --target $buildDependencies `
            @missingRequirements
    }
    else {
        & $PythonExe -m pip install --disable-pip-version-check --upgrade `
            --target $buildDependencies `
            @missingRequirements
    }
    if ($LASTEXITCODE -ne 0) {
        throw "Unable to install local build dependencies."
    }
}
& $PythonExe -c "import PyInstaller, numpy, pandas, PIL, yaml"
if ($LASTEXITCODE -ne 0) {
    throw "Build dependency verification failed."
}

Push-Location $projectRoot
try {
    & $PythonExe -m unittest discover -s tests -p "test_*.py" -v
    if ($LASTEXITCODE -ne 0) {
        throw "Unit tests failed; the executable was not built."
    }

    $arguments = @(
        "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name", "DSC-TG-ploting",
        "--icon", $iconFile,
        "--paths", $projectRoot,
        "--paths", $skillScripts,
        "--hidden-import", "prepare_dsc_tg_data",
        "--hidden-import", "normalize_origin_png",
        "--hidden-import", "verify_outputs",
        "--exclude-module", "numpy.tests",
        "--exclude-module", "pandas.tests",
        "--copy-metadata", "numpy",
        "--copy-metadata", "pandas",
        "--copy-metadata", "Pillow",
        "--add-data", "$iconFile;app_resources",
        "--add-data", "$iconPng;app_resources",
        "--add-data", "$iconSmallPng;app_resources",
        "--add-data", "$plotScript;app_resources",
        "--version-file", $versionFile,
        "--distpath", $distDirectory,
        "--workpath", $workDirectory,
        "--specpath", $specDirectory,
        $entryPoint
    )
    & $PythonExe @arguments
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed with exit code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
    $env:PYTHONPATH = $existingPythonPath
}

$executable = Join-Path $distDirectory "DSC-TG-ploting.exe"
if (-not (Test-Path -LiteralPath $executable -PathType Leaf)) {
    throw "The expected executable was not created: $executable"
}

$hash = Get-FileHash -LiteralPath $executable -Algorithm SHA256
[ordered]@{
    status = "ok"
    executable = $executable
    bytes = (Get-Item -LiteralPath $executable).Length
    sha256 = $hash.Hash
} | ConvertTo-Json -Compress
