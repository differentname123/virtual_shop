param([long]$Hwnd = 0, [string]$OutPath = "cap.png")
Add-Type -AssemblyName System.Drawing
if (-not ([System.Management.Automation.PSTypeName]'WinCap').Type) {
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class WinCap {
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
  [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr hWnd, IntPtr hdcBlt, uint nFlags);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }
}
"@
}
$targetH = [IntPtr]$Hwnd
if ($Hwnd -eq 0) {
  $p = Get-Process chrome -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
  $targetH = $p.MainWindowHandle
}
if ([WinCap]::IsIconic($targetH)) { [WinCap]::ShowWindow($targetH, 9) | Out-Null; Start-Sleep -Milliseconds 500 }
$r = New-Object WinCap+RECT
[WinCap]::GetWindowRect($targetH, [ref]$r) | Out-Null
$w = $r.Right - $r.Left
$ht = $r.Bottom - $r.Top
$bmp = New-Object System.Drawing.Bitmap $w, $ht
$g = [System.Drawing.Graphics]::FromImage($bmp)
$hdc = $g.GetHdc()
$ok = [WinCap]::PrintWindow($targetH, $hdc, 2)
$g.ReleaseHdc($hdc)
$g.Dispose()
$bmp.Save($OutPath, [System.Drawing.Imaging.ImageFormat]::Png)
$bmp.Dispose()
# Check non-black ratio by sampling pixels
$check = New-Object System.Drawing.Bitmap $OutPath
$nonBlack = 0
for ($x = 0; $x -lt $check.Width; $x += 25) {
  for ($y = 0; $y -lt $check.Height; $y += 25) {
    $c = $check.GetPixel($x, $y)
    if ($c.R -gt 30 -or $c.G -gt 30 -or $c.B -gt 30) { $nonBlack++ }
  }
}
$check.Dispose()
Write-Output "Saved $OutPath ($w x $ht) ok=$ok nonBlackSamples=$nonBlack"
