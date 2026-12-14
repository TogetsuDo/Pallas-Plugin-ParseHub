import os

from pallas_plugin_media_link_parser.paths import (
    STALE_AFTER_SECONDS,
    cleanup_stale_task_dirs,
    create_task_dir,
)


def test_stale_cleanup_only_removes_expired_task_directories(tmp_path):
    old_task = create_task_dir(tmp_path)
    active_task = create_task_dir(tmp_path)
    unrelated = tmp_path / "keep"
    unrelated.mkdir()

    old = old_task.stat().st_mtime - STALE_AFTER_SECONDS - 1
    os.utime(old_task, (old, old))

    removed = cleanup_stale_task_dirs(
        tmp_path,
        now=old_task.stat().st_mtime + STALE_AFTER_SECONDS + 1,
    )

    assert removed == 1
    assert not old_task.exists()
    assert active_task.exists()
    assert unrelated.exists()
