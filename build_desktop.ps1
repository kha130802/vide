param(
    [ValidateSet("onedir", "onefile")]
    [string]$Mode = "onedir",
    [string]$RuntimeTmpDir = "."
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RepoRoot

$PyInstaller = Join-Path $RepoRoot ".venv\Scripts\pyinstaller.exe"
if (-not (Test-Path -LiteralPath $PyInstaller -PathType Leaf)) {
    throw "PyInstaller not found at $PyInstaller"
}

$EntryPoint = Join-Path $RepoRoot "src\frontend\main.py"
if (-not (Test-Path -LiteralPath $EntryPoint -PathType Leaf)) {
    throw "Entrypoint not found at $EntryPoint"
}

$DataFiles = @(
    @{ Source = "planning\state.md"; Target = "planning" },
    @{ Source = "planning\contract.md"; Target = "planning" },
    @{ Source = "tests\contract\api_config.json"; Target = "tests\contract" },
    @{ Source = "tests\contract\story_bible.json"; Target = "tests\contract" },
    @{ Source = "tests\contract\project_state.json"; Target = "tests\contract" },
    @{ Source = "tests\contract\chat_intent_payload.json"; Target = "tests\contract" }
)

$AddDataArgs = @()
foreach ($item in $DataFiles) {
    $SourcePath = Join-Path $RepoRoot $item.Source
    if (-not (Test-Path -LiteralPath $SourcePath -PathType Leaf)) {
        throw "Required data file not found: $SourcePath"
    }
    $AddDataArgs += "--add-data"
    $AddDataArgs += "$SourcePath;$($item.Target)"
}

$TempBase = if ($env:TEMP) { $env:TEMP } elseif ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { [System.IO.Path]::GetTempPath() }
$BuildTemp = Join-Path $TempBase "vide_pyinstaller_build"
New-Item -ItemType Directory -Force -Path $BuildTemp | Out-Null

$PyInstallerArgs = @("--noconfirm")
if ($Mode -eq "onefile") {
    $PyInstallerArgs += @("--onefile", "--runtime-tmpdir", $RuntimeTmpDir)
} else {
    $PyInstallerArgs += "--onedir"
}
$PyInstallerArgs += @(
    "--windowed",
    "--name", "VideDesktopApp",
    "--paths", $RepoRoot,
    "--distpath", (Join-Path $RepoRoot "dist"),
    "--workpath", $BuildTemp,
    "--specpath", $BuildTemp,
    "--collect-all", "customtkinter",
    "--hidden-import", "src.backend",
    "--hidden-import", "src.backend.no_code_service",
    "--hidden-import", "src.backend.creative_support_service",
    "--hidden-import", "src.backend.audio_generation_service",
    "--hidden-import", "src.backend.gtts_provider",
    "--hidden-import", "src.backend.audio_playback_service",
    "--hidden-import", "src.backend.social_post_service",
    "--hidden-import", "src.backend.image_clip_service",
    "--hidden-import", "src.frontend"
)
$GttsCheck = & (Join-Path $RepoRoot ".venv\Scripts\python.exe") -c "import importlib.util; raise SystemExit(0 if importlib.util.find_spec('gtts') else 1)"
if ($LASTEXITCODE -eq 0) {
    $PyInstallerArgs += @("--collect-all", "gtts")
} else {
    Write-Warning "gTTS is not installed in .venv; the built app will show a Step 2 dependency message. Install gTTS to bundle TTS support."
}
$PyInstallerArgs += $AddDataArgs
$PyInstallerArgs += $EntryPoint

& $PyInstaller @PyInstallerArgs

if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

$BuiltExe = if ($Mode -eq "onefile") {
    Join-Path $RepoRoot "dist\VideDesktopApp.exe"
} else {
    Join-Path $RepoRoot "dist\VideDesktopApp\VideDesktopApp.exe"
}
Write-Host "Built ($Mode): $BuiltExe"
