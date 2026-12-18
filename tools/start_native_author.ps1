# N2a 原生物料窗口启动入口。
#
# 特性：
#   - 以**本脚本自身位置**解析工程绝对路径，不依赖调用者的 cwd；
#   - 把 `python/` 放进 PYTHONPATH，再调用项目 .venv 的 python -m native_author；
#   - **不**自动联网安装依赖；缺依赖时给出明确提示。
#
# 用法：
#   powershell -ExecutionPolicy Bypass -File tools/start_native_author.ps1
#   powershell -ExecutionPolicy Bypass -File tools/start_native_author.ps1 path\to\工程.json

[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ProjectPath
)

$ErrorActionPreference = 'Stop'

# 以脚本自身位置为准（$PSScriptRoot = <工程>\tools）
$scriptDir = $PSScriptRoot
$root = Split-Path -Parent $scriptDir
if (-not $root) { $root = (Get-Location).Path }

$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    Write-Error "找不到项目虚拟环境解释器：$python`n请先在本工程内创建 .venv 并安装 requirements-native-author.txt。"
    exit 2
}

$pythonDir = Join-Path $root 'python'
if (-not (Test-Path -LiteralPath $pythonDir)) {
    Write-Error "找不到 python 源码目录：$pythonDir"
    exit 2
}

# 依赖自检（不自动安装）。
# 注意：不要用 `python -c "... if ..."` 做探测 —— PowerShell 会把它当表达式解析
# （实测报"意外的标记 if"）。这里改成检查 site-packages 里是否真有 PySide6 包目录。
$sitePackages = Join-Path $root '.venv\Lib\site-packages'
$pysideDir = Join-Path $sitePackages 'PySide6'
$shibokenDir = Join-Path $sitePackages 'shiboken6'
if (-not (Test-Path -LiteralPath $pysideDir) -or -not (Test-Path -LiteralPath $shibokenDir)) {
    Write-Error ("缺少 PySide6。请在项目 .venv 内执行：`n" +
        "  `"$python`" -m pip install -r requirements-native-author.txt`n" +
        "（脚本不会自动联网安装。）")
    exit 2
}

$env:PYTHONPATH = if ($env:PYTHONPATH) { "$pythonDir;$env:PYTHONPATH" } else { $pythonDir }
Push-Location $root
try {
    if ($ProjectPath -and $ProjectPath.Count -gt 0) {
        & $python -m native_author @ProjectPath
    } else {
        & $python -m native_author
    }
    $code = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $code
