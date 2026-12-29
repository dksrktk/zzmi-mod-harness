$ErrorActionPreference = 'Stop'
$runtime = Join-Path $HOME '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe'
if (-not (Test-Path -LiteralPath $runtime)) {
    $runtime = (Get-Command python -ErrorAction Stop).Source
}
& $runtime -X utf8 -B (Join-Path $PSScriptRoot 'search.py') @args
exit $LASTEXITCODE
