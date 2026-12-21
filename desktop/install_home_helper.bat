@echo off
rem JARVIS home helper: install packages, create desktop shortcut "JARVIS Control", then start it (off by default)
cd /d "%~dp0"
py -m pip install --user playwright pyautogui pillow || python -m pip install --user playwright pyautogui pillow
powershell -NoProfile -Command "$p=(Get-Command pythonw -EA 0).Source; if(!$p){$p=(Get-Command pyw).Source}; $s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\JARVIS Control.lnk'); $s.TargetPath=$p; $s.Arguments='\"%~dp0home_helper.py\"'; $s.WorkingDirectory='%~dp0'; $s.IconLocation='%~dp0jarvis_control.ico'; $s.Save(); Start-Process $p -ArgumentList '\"%~dp0home_helper.py\"'"
