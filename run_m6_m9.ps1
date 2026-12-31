param(
    [ValidateSet("Check","Browser","Review","Replay","Eval","Safety","Start","Build")]
    [string]$Action = "Check",
    [string]$Python = ""
)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
$oldNode = $env:NODE_PATH
$oldPath = $env:Path
$oldUtf = $env:PYTHONUTF8
$oldPaid = $env:SCADA_ALLOW_PAID
try {
    $bundle = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies'
    if (!$Python) {
        $Python = Join-Path $bundle 'python\python.exe'
        if (!(Test-Path -LiteralPath $Python)) { $Python = (Get-Command python -CommandType Application).Source }
    }
    if (Test-Path -LiteralPath $bundle) {
        $env:NODE_PATH = Join-Path $bundle 'node\node_modules'
        $env:Path = (Join-Path $bundle 'node\bin') + ';' + $oldPath
    }
    $env:PYTHONUTF8 = '1'
    $env:SCADA_ALLOW_PAID = 'no'
    if ($Action -in 'Start','Build') {
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action $Action -Python $Python
    } elseif ($Action -eq 'Check') {
        & $Python -B -m unittest -v scada_tests.test_review_ops
    } else {
        $modules = @{Browser='m69_browser';Review='m6_field';Replay='m8_replay';Eval='m9_eval';Safety='m9_safety'}
        $module = 'scada_tests.' + $modules[$Action]
        & $Python -B -m $module
    }
    if ($LASTEXITCODE) { throw "M6-M9 $Action failed ($LASTEXITCODE)" }
} finally {
    $env:Path = $oldPath
    $env:NODE_PATH = $oldNode
    $env:PYTHONUTF8 = $oldUtf
    $env:SCADA_ALLOW_PAID = $oldPaid
    Pop-Location
}
