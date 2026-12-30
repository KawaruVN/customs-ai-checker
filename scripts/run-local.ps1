param([int]$Port = 8000)
$ErrorActionPreference = 'Stop'
if ($Port -lt 1024 -or $Port -gt 65535) { throw 'Choose a local port from 1024 to 65535.' }
Push-Location -LiteralPath ([IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..')))
try {
    $projectPython = Join-Path (Get-Location) '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $projectPython -PathType Leaf) {
        & $projectPython -m uvicorn customs_ai.main:app --host 127.0.0.1 --port $Port
    } else {
        python -m uvicorn customs_ai.main:app --host 127.0.0.1 --port $Port
    }
} finally {
    Pop-Location
}
