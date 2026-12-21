[CmdletBinding()]
param([string]$Python = "")
& (Join-Path $PSScriptRoot "agent_runner.ps1") -Suite offline -Python $Python
exit $LASTEXITCODE
