# 仅本机，直接从脚本目录解析正式玩家依赖。
[CmdletBinding()]
param(
    [ValidateRange(1,65535)][int]$Port = 8731,
    [string]$Database
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root 'runtime\python.exe'
$node = Join-Path $root 'runtime\node.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    $python = Join-Path $root '.venv\Scripts\python.exe'
}
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw '未找到项目的 Python 环境。请检查 .venv。'
}
if (-not (Test-Path -LiteralPath $node -PathType Leaf)) {
    $node = (Get-Command node -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
}
if (-not $Database) { $Database = Join-Path $root '.local\player\matches.sqlite' }
$Database = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Database)
& $node (Join-Path $PSScriptRoot 'serve_player.mjs') $Port $Database $python
exit $LASTEXITCODE
