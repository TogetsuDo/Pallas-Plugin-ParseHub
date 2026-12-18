import sqlite3
import threading
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from nonebot import logger


class Stats:
    """按天记录解析各阶段结果；可选 SQLite 文件用于跨进程共享。"""

    def __init__(self, database_path: Path | None = None):
        self._database_path = database_path
        self._memory: dict[tuple[str, str, str, str], int] = {}
        self._lock = threading.Lock()
        self._warning_logged = False

    def record(self, stage: str, outcome: str, *, platform: str = "unknown") -> None:
        day = date.today().isoformat()
        platform_key = (platform or "unknown")[:64]
        key = (day, platform_key, stage, outcome)
        with self._lock:
            if self._database_path is None:
                self._memory[key] = self._memory.get(key, 0) + 1
                return
            try:
                self._record_database(key)
            except Exception as exc:
                self._warn_database(exc)

    def _connect(self) -> sqlite3.Connection:
        path = self._database_path
        if path is None:
            raise RuntimeError("SQLite stats path is not configured")
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path, timeout=5)
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS parse_stats (
                day TEXT NOT NULL,
                platform TEXT NOT NULL,
                stage TEXT NOT NULL,
                outcome TEXT NOT NULL,
                count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (day, platform, stage, outcome)
            )
            """
        )
        return connection

    def _record_database(self, key: tuple[str, str, str, str]) -> None:
        day, platform, stage, outcome = key
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO parse_stats(day, platform, stage, outcome, count)
                VALUES (?, ?, ?, ?, 1)
                ON CONFLICT(day, platform, stage, outcome)
                DO UPDATE SET count = count + 1
                """,
                (day, platform, stage, outcome),
            )

    def snapshot(
        self,
        *,
        days: int = 7,
        today: date | None = None,
    ) -> dict[str, dict[tuple[str, str], int]]:
        today_date = today or date.today()
        today_key = today_date.isoformat()
        cutoff = (today_date - timedelta(days=max(0, days - 1))).isoformat()
        result: dict[str, dict[tuple[str, str], int]] = {"today": {}, "period": {}}
        with self._lock:
            if self._database_path is None:
                rows = [
                    (day, stage, outcome, count)
                    for (day, _, stage, outcome), count in self._memory.items()
                ]
            else:
                try:
                    with closing(self._connect()) as connection:
                        rows = connection.execute(
                            """
                            SELECT day, stage, outcome, SUM(count)
                            FROM parse_stats
                            WHERE day >= ?
                            GROUP BY day, stage, outcome
                            """,
                            (cutoff,),
                        ).fetchall()
                except Exception as exc:
                    self._warn_database(exc)
                    rows = []
        for day, stage, outcome, count in rows:
            if day < cutoff:
                continue
            key = (stage, outcome)
            result["period"][key] = result["period"].get(key, 0) + int(count)
            if day == today_key:
                result["today"][key] = result["today"].get(key, 0) + int(count)
        return result

    def _warn_database(self, exc: Exception) -> None:
        if self._warning_logged:
            return
        self._warning_logged = True
        logger.warning("ParseHub stats database operation failed [{}]", type(exc).__name__)


def _count(data: dict[tuple[str, str], int], stage: str, outcome: str) -> int:
    return int(data.get((stage, outcome), 0))


def format_stats(snapshot: dict[str, dict[tuple[str, str], int]]) -> str:
    def section(title: str, data: dict[tuple[str, str], int]) -> list[str]:
        parse_ok = _count(data, "parse", "success")
        parse_fail = _count(data, "parse", "failed")
        parse_total = parse_ok + parse_fail
        download_ok = _count(data, "download", "success")
        download_partial = _count(data, "download", "partial")
        download_fail = _count(data, "download", "failed")
        deliver_ok = _count(data, "deliver", "success")
        deliver_fail = _count(data, "deliver", "failed")
        duplicate = _count(data, "skipped", "duplicate")
        rate = f"{deliver_ok * 100 / parse_total:.1f}%" if parse_total else "0.0%"
        parse_rate = f"{parse_ok * 100 / parse_total:.1f}%" if parse_total else "0.0%"
        return [
            f"{title}",
            f"解析请求 {parse_total}，成功 {parse_ok}（{parse_rate}）",
            f"媒体下载 成功 {download_ok} / 部分 {download_partial} / 失败 {download_fail}",
            f"发送成功 {deliver_ok}（{rate}），发送失败 {deliver_fail}",
            f"去重跳过 {duplicate}",
        ]

    lines = section("今天", snapshot.get("today", {}))
    lines.extend(section("近 7 天", snapshot.get("period", {})))
    return "\n".join(lines)
