param([string]$Desk = "", [switch]$NoPause)
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
function Done($m) { Write-Host ""; Write-Host $m; if (-not $NoPause) { Read-Host "按 Enter 關閉" | Out-Null }; exit }
try {
  $sh = New-Object -ComObject WScript.Shell
  $dirs = if ($Desk) { @($Desk) } else { @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("CommonDesktopDirectory"), [Environment]::GetFolderPath("Programs"), "$env:APPDATA\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar") }
  $found = @()
  foreach ($d in $dirs) { if ($d -and (Test-Path -LiteralPath $d)) { foreach ($f in Get-ChildItem -LiteralPath $d -Filter *.lnk -Recurse -ErrorAction SilentlyContinue) {
    $l = $sh.CreateShortcut($f.FullName); $t = "$($l.TargetPath) $($l.Arguments)"
    if ($t -match '([A-Za-z]:\\[^"]*?jarvis_desktop\.py)') { $found += $Matches[1] } elseif ($l.TargetPath -match 'JarvisDesktop\.exe$') { $exe = $l.TargetPath }
  } } }
  $found = @($found | Sort-Object -Unique | Where-Object { Test-Path -LiteralPath $_ })
  if (-not $found) {
    if ($exe) { Done "這台用的是打包好的 exe（$exe），不能直接換檔案。請在這個資料夾執行 build_windows.bat 重新打包，再用新的 dist\JarvisDesktop.exe 換掉它。" }
    $x = Read-Host "找不到 JARVIS 的捷徑。請把舊的 jarvis_desktop.py 拖進這個視窗再按 Enter"
    $x = $x.Trim().Trim('"'); if (-not (Test-Path -LiteralPath $x) -or $x -notmatch 'jarvis_desktop\.py$') { Done "沒有找到檔案，什麼都沒改。" }
    $found = @($x)
  }
  foreach ($p in $found) {
    $dir = Split-Path -Parent $p
    if ((Resolve-Path -LiteralPath $p).Path -eq (Resolve-Path -LiteralPath (Join-Path $here "jarvis_desktop.py")).Path) { Write-Host "捷徑用的就是這份，已經是新的：$p"; continue }
    Copy-Item -LiteralPath $p -Destination (Join-Path $dir ("jarvis_desktop.backup-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".py"))
    Copy-Item -LiteralPath (Join-Path $here "jarvis_desktop.py") -Destination $p -Force
    Copy-Item -LiteralPath (Join-Path $here "jarvis.ico") -Destination (Join-Path $dir "jarvis.ico") -Force
    Copy-Item -LiteralPath (Join-Path $here "install_home_helper.bat") -Destination (Join-Path $dir "install_home_helper.bat") -Force
    Write-Host "已更新：$p（舊檔留在同一個資料夾）"
  }
  Done "完成。把 JARVIS 視窗關掉再打開，就是新版。"
} catch { Done "沒有完成：$($_.Exception.Message)" }
