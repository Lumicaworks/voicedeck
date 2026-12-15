import sys
from pathlib import Path

# Ensure module imports work both directly and inside PyInstaller bundle
BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from ui import run_app  # noqa: E402


if __name__ == "__main__":
    run_app()
