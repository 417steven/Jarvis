@echo off
rem Packages JARVIS needs to control this PC (browser, mouse, keyboard). Run once, then use the gear menu in JARVIS.
py -m pip install --user playwright pyautogui pillow || python -m pip install --user playwright pyautogui pillow
pause
