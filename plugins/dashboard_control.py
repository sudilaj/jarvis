"""Lets you open the Jarvis dashboard by voice."""
import subprocess
from pathlib import Path

_BASE = Path(__file__).resolve().parent.parent


def open_dashboard() -> str:
    """Opens the Jarvis dashboard window (activity, health, features, logs and settings)."""
    subprocess.Popen([str(_BASE / "venv" / "Scripts" / "pythonw.exe"), str(_BASE / "app.py")], cwd=str(_BASE))
    return "Opened your dashboard."


TOOLS = [open_dashboard]
PROMPT = "When the user asks for your dashboard, control panel or stats, call open_dashboard."
