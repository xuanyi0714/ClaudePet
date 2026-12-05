"""Paths, palette and persisted settings."""
from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
FRAMES_DIR = ASSETS / "frames"
ICON_PATH = ASSETS / "images" / "avatar_icon.png"

DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "ClaudePet"
DATA_DIR.mkdir(parents=True, exist_ok=True)
SETTINGS_PATH = DATA_DIR / "settings.json"
TOKENS_DB = DATA_DIR / "tokens.sqlite3"
# Log and restart request live in the project folder: they must be the same files for every
# process (a pet launched from a sandboxed shell may see a virtualised %LOCALAPPDATA%).
LOG_DIR = ROOT / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_PATH = LOG_DIR / "claudepet.log"
RESTART_FLAG = ROOT / "run" / "restart.request"

CLAUDE_HOME = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
PROJECTS_DIR = CLAUDE_HOME / "projects"

FONT_FAMILY = "Microsoft YaHei UI"


class Palette:
    """Claude palette: cream paper, warm brown ink, Claude orange."""
    paper = "#FBF7F1"
    paper_edge = "#EADFD2"
    ink = "#3B2C24"
    ink_soft = "#7A665A"
    ink_faint = "#A8968A"
    orange = "#D97757"
    orange_deep = "#B9573A"
    orange_soft = "#F2C6B1"
    track = "#EFE5DA"
    amber = "#D99A2B"
    danger = "#C2412D"
    capsule = "#3A2B23"
    capsule_text = "#FBF3EA"
    capsule_dim = "#CDBBAE"
    green = "#6F8F5A"


_SAVE_LOCK = threading.Lock()

SIZE_PRESETS = {"small": 0.32, "medium": 0.40, "large": 0.50}


@dataclass
class Settings:
    size: str = "medium"
    pos: list | None = None            # top-left of the pet window, logical px
    always_on_top: bool = True
    idle_actions: bool = True
    status_link: bool = True
    random_lines: bool = True
    hide_on_fullscreen: bool = True
    show_capsule: bool = True
    last_morning: str = ""
    token_range: str = "7d"            # "today" | "7d" | "30d"
    claude_cli: str = ""               # override path to the standalone claude.exe
    follow_claude: bool = True         # start/quit together with the Claude desktop app

    @classmethod
    def load(cls) -> "Settings":
        s = cls()
        try:
            data = json.loads(SETTINGS_PATH.read_text("utf-8"))
            for k, v in data.items():
                if k in cls.__dataclass_fields__:
                    setattr(s, k, v)
        except (OSError, ValueError):
            pass
        if s.size not in SIZE_PRESETS:
            s.size = "medium"
        return s

    def save(self) -> None:
        data = asdict(self)
        tmp = SETTINGS_PATH.with_suffix(".tmp")
        text = json.dumps(data, ensure_ascii=False, indent=1)
        with _SAVE_LOCK:
            try:
                tmp.write_text(text, "utf-8")
                os.replace(tmp, SETTINGS_PATH)
            except OSError:
                # some sandboxed / redirected profiles refuse the rename: write in place instead
                try:
                    SETTINGS_PATH.write_text(text, "utf-8")
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass

    @property
    def scale(self) -> float:
        return SIZE_PRESETS[self.size]
