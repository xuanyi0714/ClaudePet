"""Resident watcher: launches the pet whenever the Claude desktop app starts."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.watcher import main  # noqa: E402

sys.exit(main())
