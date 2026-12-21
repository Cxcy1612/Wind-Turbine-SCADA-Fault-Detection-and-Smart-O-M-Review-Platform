[CmdletBinding()]
param(
    [ValidateSet("offline","event58","smoke")][string]$Suite,
    [string]$Python = "",
    [ValidateSet("structured","legacy")][string]$ReportMode = "structured",
    [ValidateSet("bm25","hybrid","hybrid_rerank")][string]$RetrievalMode = "bm25",
    [switch]$Live,
    [switch]$DryRun
)
$ErrorActionPreference = "Stop"
if ($Live -and ($DryRun -or $Suite -eq "offline")) { throw "Conflicting live and offline flags." }
if (-not $Python) {
    $runtime = Join-Path $env:USERPROFILE ".cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
    if (Test-Path -LiteralPath $runtime -PathType Leaf) {
        $Python = $runtime
    } elseif (Test-Path -LiteralPath (Join-Path $PSScriptRoot ".venv\Scripts\python.exe")) {
        $Python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
    } else {
        $Python = (Get-Command python -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
    }
}
$secret = $null
$code = 1
Push-Location -LiteralPath $PSScriptRoot
try {
    [System.Environment]::SetEnvironmentVariable("DEEPSEEK_API_KEY",$null,"Process")
    $env:PYTHONUTF8 = "1"
    $env:HF_HUB_OFFLINE = "1"
    $env:TRANSFORMERS_OFFLINE = "1"
    $env:LANGCHAIN_TRACING_V2 = "false"
    $env:LANGSMITH_TRACING = "false"
    $arguments = @("-B","agent_acceptance.py",$Suite,"--report-mode",$ReportMode,"--retrieval-mode",$RetrievalMode)
    Write-Host "Python: $Python"
    if ($Live) {
        $max = if ($Suite -eq "smoke") { 15 } else { 5 }
        Write-Host "LIVE DeepSeek. Maximum $max paid API requests in total, 5 per task including retries. Ctrl+C to cancel."
        $secret = Read-Host "DeepSeek API Key" -AsSecureString
        if ($secret.Length -eq 0) { throw "Empty key. No request sent." }
        $env:DEEPSEEK_BASE_URL = "https://api.deepseek.com"
        $env:DEEPSEEK_API_KEY = [System.Net.NetworkCredential]::new("",$secret).Password
        $arguments += "--live"
    } else {
        Write-Host "Offline / Mock. Maximum paid API requests: 0."
    }
    & $Python @arguments
    $code = $LASTEXITCODE
    if ($code -ne 0) {
        Write-Warning "Validation failed. Check reports\agent_acceptance and run python -B diagnose_last_run.py."
    }
} finally {
    [System.Environment]::SetEnvironmentVariable("DEEPSEEK_API_KEY",$null,"Process")
    if ($null -ne $secret) { $secret.Dispose() }
    Pop-Location
}
exit $code
