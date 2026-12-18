from datetime import date

from pallas_plugin_media_link_parser.stats import Stats, format_stats


def test_memory_stats_aggregate_and_format():
    stats = Stats()
    stats.record("parse", "success", platform="bilibili")
    stats.record("parse", "failed", platform="douyin")
    stats.record("download", "success", platform="bilibili")
    stats.record("download", "partial", platform="bilibili")
    stats.record("deliver", "success", platform="bilibili")
    stats.record("skipped", "duplicate", platform="bilibili")

    snapshot = stats.snapshot(days=7, today=date.today())

    assert snapshot["today"][("parse", "success")] == 1
    assert snapshot["today"][("parse", "failed")] == 1
    assert snapshot["today"][("download", "partial")] == 1
    text = format_stats(snapshot)
    assert "解析请求 2" in text
    assert "50.0%" in text
    assert "去重跳过 1" in text


def test_sqlite_stats_persist_across_instances(tmp_path):
    path = tmp_path / "stats.sqlite3"
    first = Stats(path)
    first.record("parse", "success", platform="bilibili")
    first.record("deliver", "success", platform="bilibili")

    second = Stats(path)
    snapshot = second.snapshot(days=7, today=date.today())

    assert snapshot["period"][("parse", "success")] == 1
    assert snapshot["period"][("deliver", "success")] == 1
