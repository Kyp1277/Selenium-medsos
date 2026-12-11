$ErrorActionPreference = "Stop"

$project = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $project

$localPackages = Join-Path $project ".codex-python-packages"
if (Test-Path -LiteralPath $localPackages) {
    if ($env:PYTHONPATH) {
        $env:PYTHONPATH = "$localPackages;$env:PYTHONPATH"
    } else {
        $env:PYTHONPATH = $localPackages
    }
}
$env:WDM_LOCAL = "1"
$env:PYTHONUNBUFFERED = "1"

$venvPython = Join-Path $project ".venv\Scripts\python.exe"
if (Test-Path -LiteralPath $venvPython) {
    $python = $venvPython
} else {
    $python = "python"
}

if ($args.Count -eq 0) {
    & $python -u collect_instagram_comments.py --interactive
} else {
    & $python -u collect_instagram_comments.py @args
}
