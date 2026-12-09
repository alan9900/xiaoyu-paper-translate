param([ValidateRange(1, 65535)][int]$Port = 8767)

$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $pdfJsFiles = @(
        'node_modules/pdfjs-dist/build/pdf.mjs',
        'node_modules/pdfjs-dist/build/pdf.worker.mjs',
        'node_modules/pdfjs-dist/web/pdf_viewer.mjs'
    )
    if ($pdfJsFiles | Where-Object { -not (Test-Path -LiteralPath $_) }) {
        & npm.cmd ci --omit=optional --ignore-scripts --no-audit
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    $env:PYTHONUTF8 = '1'
    Write-Host "Open http://127.0.0.1:$Port"
    & uv run --locked --python 3.12 python -m uvicorn app:app --host 127.0.0.1 --port $Port
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
