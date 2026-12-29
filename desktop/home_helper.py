"""已經併進 jarvis_desktop.py（介面齒輪 → 操控這台電腦）。舊的「JARVIS Control」捷徑點下去就是開 JARVIS。"""
import runpy
from pathlib import Path

runpy.run_path(str(Path(__file__).with_name("jarvis_desktop.py")), run_name="__main__")
