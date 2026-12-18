# 按进程 id 抓取该进程顶层窗口的内容（PrintWindow，即使被其它窗口遮挡）。
# 用法：powershell -ExecutionPolicy Bypass -File capture_window.ps1 -ProcessId 1234 -OutFile out.png
#
# 为什么不用全屏截图：全屏抓的是"屏幕最上层"，被别的应用遮挡时拍到的是别的应用，
# 不能用来证明我们的窗口显示了什么。
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][int]$ProcessId,
    [Parameter(Mandatory = $true)][string]$OutFile
)

$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName System.Drawing
if (-not ('WinCap' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public class WinCap {
    [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr hwnd, IntPtr hdc, uint flags);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hwnd, out RECT rect);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")] public static extern int GetWindowTextLength(IntPtr hwnd);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern int GetWindowText(IntPtr hwnd, System.Text.StringBuilder text, int count);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc proc, IntPtr param);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
    public delegate bool EnumProc(IntPtr hwnd, IntPtr param);
    [StructLayout(LayoutKind.Sequential)]
    public struct RECT { public int Left, Top, Right, Bottom; }
}
'@
}

$script:target = [IntPtr]::Zero
$callback = [WinCap+EnumProc]{
    param([IntPtr]$hwnd, [IntPtr]$param)
    $pid2 = 0
    [void][WinCap]::GetWindowThreadProcessId($hwnd, [ref]$pid2)
    if ($pid2 -eq $ProcessId -and [WinCap]::IsWindowVisible($hwnd)) {
        $length = [WinCap]::GetWindowTextLength($hwnd)
        if ($length -gt 0) {
            $script:target = $hwnd
            return $false
        }
    }
    return $true
}
[void][WinCap]::EnumWindows($callback, [IntPtr]::Zero)

if ($script:target -eq [IntPtr]::Zero) {
    Write-Output "NO_WINDOW: 进程 $ProcessId 没有可见的顶层窗口"
    exit 3
}

$rect = New-Object WinCap+RECT
[void][WinCap]::GetWindowRect($script:target, [ref]$rect)
$width = $rect.Right - $rect.Left
$height = $rect.Bottom - $rect.Top
if ($width -le 0 -or $height -le 0) {
    Write-Output "BAD_RECT: $width x $height"
    exit 4
}

$titleBuilder = New-Object System.Text.StringBuilder 512
[void][WinCap]::GetWindowText($script:target, $titleBuilder, 512)

$bitmap = New-Object System.Drawing.Bitmap $width, $height
$graphics = [System.Drawing.Graphics]::FromImage($bitmap)
$hdc = $graphics.GetHdc()
# flags=2 (PW_RENDERFULLCONTENT)：Qt 这类自绘窗口需要它，否则可能抓到空白
$ok = [WinCap]::PrintWindow($script:target, $hdc, 2)
$graphics.ReleaseHdc($hdc)
$graphics.Dispose()

$directory = Split-Path -Parent $OutFile
if ($directory -and -not (Test-Path -LiteralPath $directory)) {
    New-Item -ItemType Directory -Force -Path $directory | Out-Null
}
$bitmap.Save($OutFile, [System.Drawing.Imaging.ImageFormat]::Png)
$bitmap.Dispose()

Write-Output ("CAPTURED: window='{0}' size={1}x{2} printwindow={3} -> {4}" -f
    $titleBuilder.ToString(), $width, $height, $ok, $OutFile)
