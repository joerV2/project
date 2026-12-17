import os
from pathlib import Path

root = Path(__file__).resolve().parent
script = root / "backend" / "start.sh"

os.execvp("bash", ["bash", str(script)])