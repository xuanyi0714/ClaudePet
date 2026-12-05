"""Launcher: double-click (with the project venv's pythonw) to start the pet."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.main import main  # noqa: E402

sys.exit(main())
