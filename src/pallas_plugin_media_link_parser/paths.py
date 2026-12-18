import os
import shutil
import tempfile
import time
from pathlib import Path

from pallas.api.paths import plugin_data_dir

PLUGIN_NAME = "media_link_parser"
STALE_AFTER_SECONDS = 30 * 60
UNCERTAIN_DELIVERY_MARKER = ".delivery-in-flight"


def task_root() -> Path:
    root = plugin_data_dir(PLUGIN_NAME) / "tmp"
    root.mkdir(parents=True, exist_ok=True)
    return root


def dedupe_database_path() -> Path:
    return plugin_data_dir(PLUGIN_NAME, create=False) / "dedupe.sqlite3"


def stats_database_path() -> Path:
    return plugin_data_dir(PLUGIN_NAME, create=False) / "parse_stats.sqlite3"


def font_cache_dir() -> Path:
    path = plugin_data_dir(PLUGIN_NAME) / "fonts"
    path.mkdir(parents=True, exist_ok=True)
    return path


def create_task_dir(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="task-", dir=root))


def remove_task_dir(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def mark_delivery_uncertain(path: Path) -> None:
    (path / UNCERTAIN_DELIVERY_MARKER).touch()
    os.utime(path, None)


def cleanup_stale_task_dirs(root: Path, *, now: float | None = None) -> int:
    if not root.is_dir():
        return 0
    current = time.time() if now is None else now
    removed = 0
    for path in root.iterdir():
        try:
            if (
                path.is_dir()
                and path.name.startswith("task-")
                and current - path.stat().st_mtime > STALE_AFTER_SECONDS
            ):
                shutil.rmtree(path)
                removed += 1
        except OSError:
            continue
    return removed
