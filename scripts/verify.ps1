param(
    [Parameter(Mandatory = $true)][string]$OutputDirectory,
    [string[]]$TestPaths = @(),
    [string]$Python = 'python'
)
$ErrorActionPreference = 'Stop'
$taskRepo = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
Push-Location -LiteralPath $taskRepo
try {
    & git diff --check
    $taskDiffExit = $LASTEXITCODE
    if ($taskDiffExit -ne 0) { throw 'Git diff whitespace validation failed.' }
    & git diff --cached --check
    if ($LASTEXITCODE -ne 0) { throw 'Staged Git diff whitespace validation failed.' }
    $taskArgs = @((Join-Path $PSScriptRoot 'harness_pytest.py'), '--output-dir', $OutputDirectory, '--') + $TestPaths + @('-q', '-o', 'faulthandler_timeout=60')
    & $Python @taskArgs
    $taskTestExit = $LASTEXITCODE
    if ($taskTestExit -ne 0) { exit $taskTestExit }
    $taskSummary = Get-Content -LiteralPath (Join-Path $OutputDirectory 'summary.json') -Raw | ConvertFrom-Json
    if ($taskSummary.result -ne 'PASSED' -or -not $taskSummary.completed) { throw 'Test evidence is incomplete.' }
    Write-Output 'Verification passed; independent review remains pending.'
} finally {
    Pop-Location
}
