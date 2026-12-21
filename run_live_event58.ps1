[CmdletBinding()]
param(
    [switch]$Live,
    [switch]$DryRun,
    [string]$Python = "",
    [ValidateSet("legacy","structured")][string]$ReportMode = "structured",
    [ValidateSet("bm25","hybrid","hybrid_rerank")][string]$RetrievalMode = "bm25"
)
& (Join-Path $PSScriptRoot "agent_runner.ps1") -Suite event58 @PSBoundParameters
exit $LASTEXITCODE
