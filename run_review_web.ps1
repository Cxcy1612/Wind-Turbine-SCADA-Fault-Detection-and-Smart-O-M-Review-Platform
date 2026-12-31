[CmdletBinding()]
param(
    [ValidateSet("Start", "Install", "Build", "Test", "Browser", "Scada", "Jobs", "Benchmark", "Stream", "Govern", "Forecast", "Similarity", "Profiles")]
    [string]$Action = "Start",
    [string]$Python = "",
    [ValidateRange(1,65535)][int]$Port = 8765,
    [switch]$Example
)
$ErrorActionPreference = 'Stop'
$deps = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies'
if (!$Python) {
    $Python = Join-Path $deps 'python\python.exe'
    if (!(Test-Path -LiteralPath $Python)) { $Python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe' }
    if (!(Test-Path -LiteralPath $Python)) { $Python = (Get-Command python -CommandType Application).Source }
}

function Invoke-ReviewPnpm([string[]]$CommandArgs) {
    $bundled = Join-Path $deps 'node\node_modules\pnpm\bin\pnpm.cjs'
    if (Test-Path -LiteralPath $bundled) {
        & node $bundled --dir frontend @CommandArgs
    } else {
        & pnpm.cmd --dir frontend @CommandArgs
    }
    if ($LASTEXITCODE) { throw "pnpm failed ($LASTEXITCODE)" }
}

Push-Location -LiteralPath $PSScriptRoot
$originalPath = $env:Path
try {
    $env:PYTHONUTF8 = '1'
    $env:Path = (Join-Path $deps 'node\bin') + ';' + $originalPath
    if ($Action -eq 'Install') {
        # Dependencies stay local to this workspace. No global Python/Node installation.
        & $Python -B -c "import src.review_web, importlib.util as u; exit(0 if all(u.find_spec(p) for p in ('fastapi','uvicorn','sqlalchemy','greenlet','psutil','numpy')) else 1)"
        if ($LASTEXITCODE) {
            & $Python -m pip install --target .web_deps -r requirements-review.txt
            if ($LASTEXITCODE) { throw 'Web dependency installation failed.' }
        }
        if (!$Example) {
            & $Python -B -c "import src.agent, importlib.util as u; exit(0 if u.find_spec('langgraph') else 1)"
            if ($LASTEXITCODE) {
                & $Python -m pip install --target .agent_deps -r requirements-agent.txt
                if ($LASTEXITCODE) { throw 'Agent dependency installation failed.' }
            }
        }
        Invoke-ReviewPnpm @('install','--frozen-lockfile','--store-dir','.pnpm-store')
    }
    if ($Action -in 'Build','Install') {
        Invoke-ReviewPnpm @('run','build')
    } elseif ($Action -eq 'Test') {
        # Limit the offline environment to this test process.
        & $Python -B -c "import os, unittest; os.environ.update(DEEPSEEK_API_KEY='', HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', LANGSMITH_TRACING='false', LANGCHAIN_TRACING_V2='false'); unittest.main(module=None)" discover -s web_tests -v
        if ($LASTEXITCODE) { throw 'Web API tests failed.' }
    } elseif ($Action -eq 'Benchmark') {
        & $Python -B -m scada_tests.m2_benchmark
        if ($LASTEXITCODE) { throw 'SCADA benchmark incomplete.' }
    } elseif ($Action -eq 'Profiles') {
        $env:NODE_PATH = Join-Path $deps 'node\node_modules'
        & $Python -B -m scada_tests.m5_acceptance
        if ($LASTEXITCODE) { throw 'M5 checks failed.' }
    } elseif ($Action -eq 'Similarity') {
        $env:NODE_PATH = Join-Path $deps 'node\node_modules'
        & $Python -B -m scada_tests.m4_acceptance
        if ($LASTEXITCODE) { throw 'M4 similarity checks failed.' }
    } elseif ($Action -eq 'Forecast') {
        $env:NODE_PATH = Join-Path $deps 'node\node_modules'
        & $Python -B -m scada_tests.m3_acceptance
        if ($LASTEXITCODE) { throw 'M3 verification incomplete. See reports/scada.' }
    } elseif ($Action -eq 'Govern') {
        $env:NODE_PATH = Join-Path $deps 'node\node_modules'
        & $Python -B -m scada_tests.m24_acceptance
        if ($LASTEXITCODE) { throw 'M2.4 verification incomplete. See reports/scada.' }
    } elseif ($Action -eq 'Stream') {
        $env:NODE_PATH = Join-Path $deps 'node\node_modules'
        & $Python -B -m scada_tests.m23_verify
        if ($LASTEXITCODE) { throw 'M2.3 verification incomplete. See reports/scada.' }
    } elseif ($Action -eq 'Jobs') {
        $env:NODE_PATH = Join-Path $deps 'node\node_modules'
        $env:SCADA_URL = "http://127.0.0.1:$Port/"
        & $Python -B -m scada_tests.m2_acceptance
        if ($LASTEXITCODE) { throw 'Jobs verification incomplete. See reports/scada.' }
    } elseif ($Action -eq 'Scada') {
        $env:NODE_PATH = Join-Path $deps 'node\node_modules'
        $env:SCADA_URL = "http://127.0.0.1:$Port/"
        & $Python -B -m scada_tests.acceptance
        if ($LASTEXITCODE) { throw 'SCADA verification incomplete. See reports/scada.' }
    } elseif ($Action -eq 'Browser') {
        $env:NODE_PATH = Join-Path $deps 'node\node_modules'
        $env:REVIEW_WEB_URL = "http://127.0.0.1:$Port"
        & node frontend/tests/review.cjs
        if ($LASTEXITCODE) { throw 'Browser checks failed.' }
    } else {
        if (!(Test-Path -LiteralPath 'frontend/dist/index.html')) { throw 'Run with -Action Install first.' }
        $cli = @('-B','-m','src.review_web','--port',"$Port")
        if ($Example) { $cli += '--example' }
        Write-Host "Local review: http://127.0.0.1:$Port/  (Ctrl+C to stop)"
        & $Python @cli
        if ($LASTEXITCODE) { throw 'Review server stopped with an error.' }
    }
} finally {
    $env:Path = $originalPath
    Pop-Location
}
