@echo off
chcp 65001 >nul
rem 在 Windows 上打包成單一 JarvisDesktop.exe（不用每次開 Python）
rem 需要先安裝 Python 3.10 以上（安裝時勾選 Add to PATH）
cd /d "%~dp0"
where python >nul 2>nul || (echo 找不到 Python：請先到 https://www.python.org/downloads/ 安裝，安裝時勾選 Add python.exe to PATH & goto :err)
python -m venv .venv-build || goto :err
call .venv-build\Scripts\activate.bat
pip install -r requirements.txt pyinstaller || goto :err
pyinstaller --noconfirm --onefile --windowed --name JarvisDesktop --icon jarvis.ico --add-data "jarvis.ico;." jarvis_desktop.py || goto :err
echo.
echo 完成：dist\JarvisDesktop.exe（可以複製到桌面或釘選到工作列）
pause
exit /b 0
:err
echo 打包失敗
pause
exit /b 1
