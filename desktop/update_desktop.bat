@echo off
rem Replace the installed JARVIS desktop app with the version in this folder (finds it through the JARVIS shortcut)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0update_desktop.ps1"
