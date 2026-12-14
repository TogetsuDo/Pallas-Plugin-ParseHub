import asyncio
import re
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from nonebot import logger

from .config import Config
from .dedupe import Dedupe
from .delivery import deliver_result, media_type
from .links import content_key, is_safe_link, is_safe_media_url, session_key
from .paths import (
    UNCERTAIN_DELIVERY_MARKER,
    create_task_dir,
    remove_task_dir,
    task_root,
)

_MAX_LINKS_PER_MESSAGE = 3
_MAX_CARD_COVER_BYTES = 4 * 1024 * 1024
_SAFE_OUTPUT_EXTENSION = re.compile(r"[A-Za-z0-9]{1,16}\Z")
_DEDUPE_LEASE_RENEW_SECONDS = 60


class DownloadLimitExceeded(asyncio.CancelledError):
    """通过取消上游下载，停止无字节级大小控制的写盘。"""


def _items(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return [item for item in value if item is not None]
    return [value]


def _safe_output_extension(value: Any) -> bool:
    return value is None or (
        isinstance(value, str) and _SAFE_OUTPUT_EXTENSION.fullmatch(value) is not None
    )


def _media_paths(downloaded: Any, task_dir: Path) -> list[Path]:
    paths: list[Path] = []
    for item in _items(getattr(downloaded, "media", None)):
        for value in (
            getattr(item, "path", None),
            getattr(item, "video_path", None),
        ):
            if not value:
                continue
            candidate = Path(value).resolve()
            if candidate.is_relative_to(task_dir.resolve()) and candidate.is_file():
                paths.append(candidate)
    return paths


def _uses_ytdlp(parsed: Any) -> bool:
    return any(base.__name__ == "YtVideoParseResult" for base in type(parsed).__mro__)


def _byte_limit_callback(max_bytes: int):
    async def check_size(current: int, _total: int, unit: str, *_args, **_kwargs):
        if unit != "bytes" or current > max_bytes:
            raise DownloadLimitExceeded

    return check_size


async def _download_url_limited(
    url: str, save_path: Path, *, proxy: str | None, max_bytes: int
) -> Path:
    from parsehub.utils.downloader import download

    async def check_size(current: int, _total: int, *_args, **_kwargs):
        if current > max_bytes:
            raise DownloadLimitExceeded

    try:
        path = await download(
            url,
            save_path,
            proxy=proxy,
            connections=1,
            progress=check_size,
        )
    except BaseException:
        Path(save_path).unlink(missing_ok=True)
        raise
    result_path = Path(path)
    if result_path.stat().st_size > max_bytes:
        result_path.unlink(missing_ok=True)
        raise DownloadLimitExceeded
    return result_path


async def _download_media_item(
    parsed: Any,
    item: Any,
    item_dir: Path,
    task_dir: Path,
    *,
    proxy: str | None,
    max_bytes: int,
    max_total_bytes: int,
) -> tuple[list[Path], int]:
    original_media = parsed.media
    original_name = parsed.name
    video_url = getattr(item, "video_url", None)
    video_skipped = 0
    item_dir.mkdir(parents=True, exist_ok=True)
    parsed.media = item
    parsed.name = "parsehub-media"
    if video_url:
        item.video_url = None

    try:
        downloaded = await parsed.download(
            str(item_dir),
            proxy=proxy,
            connections=1,
            concurrency=1,
            callback=_byte_limit_callback(min(max_bytes, max_total_bytes)),
        )
        files = _media_paths(downloaded, task_dir)
        sizes = [path.stat().st_size for path in files]
        if any(size > max_bytes for size in sizes) or sum(sizes) > max_total_bytes:
            raise DownloadLimitExceeded
        if video_url:
            extension = getattr(item, "video_ext", "mp4")
            if not _safe_output_extension(extension) or not extension:
                extension = "mp4"
            video_path = item_dir / f"live-photo.{extension}"
            video_limit = min(max_bytes, max_total_bytes - sum(sizes))
            if video_limit <= 0:
                video_skipped = 1
            else:
                try:
                    video_path = await _download_url_limited(
                        video_url,
                        video_path,
                        proxy=proxy,
                        max_bytes=video_limit,
                    )
                except DownloadLimitExceeded:
                    video_skipped = 1
                else:
                    if video_path.stat().st_size > video_limit:
                        video_path.unlink(missing_ok=True)
                        video_skipped = 1
                    else:
                        media_files = _items(getattr(downloaded, "media", None))
                        if media_files:
                            media_files[0].video_path = video_path
        return _media_paths(downloaded, task_dir), video_skipped
    finally:
        parsed.media = original_media
        parsed.name = original_name
        if video_url:
            item.video_url = video_url


async def _download_card_cover(
    parsed: Any,
    task_dir: Path,
    *,
    proxy: str | None,
    max_bytes: int,
    max_total_bytes: int,
) -> Path | None:
    if max_total_bytes > 0 and not any(media_type(path) == "image" for path in task_dir.rglob("*")):
        for item in _items(getattr(parsed, "media", None)):
            url = str(getattr(item, "thumb_url", "") or "")
            if not is_safe_media_url(url):
                continue
            cover_path = task_dir / "card-cover.jpg"
            try:
                return await _download_url_limited(
                    url,
                    cover_path,
                    proxy=proxy,
                    max_bytes=min(max_bytes, max_total_bytes, _MAX_CARD_COVER_BYTES),
                )
            except DownloadLimitExceeded:
                cover_path.unlink(missing_ok=True)
                logger.warning("ParseHub card cover exceeded its download limit")
                return None
            except Exception as exc:
                logger.warning("ParseHub card cover download failed [{}]", type(exc).__name__)
                return None
    return None


async def _new_parsehub() -> Any:
    def create():
        from parsehub import ParseHub

        return ParseHub()

    return await asyncio.to_thread(create)


async def _thread_call(function, *args):
    task = asyncio.create_task(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.shield(task)
        raise


class ParseHubService:
    def __init__(
        self,
        config: Config,
        *,
        hub: Any | None = None,
        data_root: Path | None = None,
        dedupe: Dedupe | None = None,
        relay: Any | None = None,
    ) -> None:
        self.config = config
        self._hub = hub
        self._hub_lock = asyncio.Lock()
        self._data_root = data_root
        self.dedupe = dedupe or Dedupe()
        self.relay = relay
        self.semaphore = asyncio.Semaphore(config.parsehub_concurrency)

    @property
    def temp_root(self) -> Path:
        return self._data_root / "tmp" if self._data_root else task_root()

    async def _get_hub(self) -> Any:
        if self._hub is None:
            async with self._hub_lock:
                if self._hub is None:
                    self._hub = await _new_parsehub()
        return self._hub

    async def handle(self, bot: Any, event: Any, url: str) -> bool:
        if (
            not self.config.parsehub_allow_unverified_egress
            or not self.config.parsehub_auto
            or not is_safe_link(url)
        ):
            return False

        session = session_key(event)
        key = content_key(url)
        window = self.config.parsehub_dedupe_seconds
        claim = asyncio.create_task(asyncio.to_thread(self.dedupe.claim, session, key, window))
        try:
            claimed = await asyncio.shield(claim)
        except asyncio.CancelledError:
            claimed = await asyncio.shield(claim)
            if claimed:
                await _thread_call(self.dedupe.release, session, key)
            raise
        if not claimed:
            return False

        lease = asyncio.create_task(self._renew_dedupe_lease(session, key))
        task_dir: Path | None = None
        delivered = False
        try:
            async with self.semaphore:
                task_dir = create_task_dir(self.temp_root)
                delivered = await self._process_link(bot, event, url, task_dir)
                return delivered
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            host = url.split("/", 3)[2] if "://" in url else "unknown"
            logger.warning(
                "ParseHub processing failed for [{}] [{}]",
                host,
                type(exc).__name__,
            )
            return False
        finally:
            try:
                if task_dir is not None and not (task_dir / UNCERTAIN_DELIVERY_MARKER).exists():
                    cleanup = asyncio.create_task(asyncio.to_thread(remove_task_dir, task_dir))
                    try:
                        await asyncio.shield(cleanup)
                    except asyncio.CancelledError:
                        await asyncio.shield(cleanup)
                        raise
            finally:
                lease.cancel()
                await asyncio.gather(lease, return_exceptions=True)
                if delivered:
                    await _thread_call(self.dedupe.commit, session, key, window)
                else:
                    await _thread_call(self.dedupe.release, session, key)

    async def _renew_dedupe_lease(self, session: str, key: str) -> None:
        while True:
            await asyncio.sleep(_DEDUPE_LEASE_RENEW_SECONDS)
            await asyncio.to_thread(self.dedupe.renew, session, key)

    async def _process_link(self, bot: Any, event: Any, url: str, task_dir: Path) -> bool:
        if not self.config.parsehub_allow_unverified_egress:
            raise RuntimeError("ParseHub outbound egress is not enabled")
        hub = await self._get_hub()
        if await asyncio.to_thread(hub.get_parser, url) is None:
            return False

        proxy = self.config.parsehub_proxy.get_secret_value() or None
        cookie = self.config.parsehub_cookie.get_secret_value() or None
        max_bytes = self.config.parsehub_max_file_mb * 1024 * 1024
        max_total_bytes = self.config.parsehub_max_total_mb * 1024 * 1024
        async with asyncio.timeout(self.config.parsehub_timeout):
            parsed = await hub.parse(url, proxy=proxy, cookie=cookie)
            paths, skipped = await self._download_result(
                parsed, task_dir, proxy, max_bytes, max_total_bytes
            )
            remaining_bytes = max_total_bytes - sum(path.stat().st_size for path in paths)
            cover_path = await _download_card_cover(
                parsed,
                task_dir,
                proxy=proxy,
                max_bytes=max_bytes,
                max_total_bytes=remaining_bytes,
            )

        delivered = await self._deliver(bot, event, parsed, paths, task_dir, cover_path)
        if skipped:
            logger.warning(
                "ParseHub skipped [{}] media file(s) at the download limit",
                skipped,
            )
        return delivered

    async def _download_result(
        self,
        parsed: Any,
        task_dir: Path,
        proxy: str | None,
        max_bytes: int,
        max_total_bytes: int,
    ) -> tuple[list[Path], int]:
        media = []
        original_media = getattr(parsed, "media", None)
        skipped = 0
        for item in _items(original_media):
            if (
                not is_safe_media_url(str(getattr(item, "url", "") or ""))
                or not _safe_output_extension(getattr(item, "ext", None))
                or not _safe_output_extension(getattr(item, "video_ext", None))
            ):
                skipped += 1
                continue
            item.backup_urls = [
                backup
                for backup in getattr(item, "backup_urls", []) or []
                if is_safe_media_url(str(backup))
            ]
            video_url = getattr(item, "video_url", None)
            if video_url and not is_safe_media_url(str(video_url)):
                item.video_url = None
            media.append(item)
        if skipped:
            logger.warning("ParseHub returned unsafe media metadata; skipped [{}]", skipped)

        selected = media[: self.config.parsehub_max_media_items]
        if selected and _uses_ytdlp(parsed):
            logger.warning("ParseHub media download skipped; downloader has no byte progress")
            return [], skipped + len(selected)

        paths: list[Path] = []
        downloaded_bytes = 0
        for index, item in enumerate(selected):
            remaining_bytes = max_total_bytes - downloaded_bytes
            if remaining_bytes <= 0:
                skipped += len(selected) - index
                break
            item_dir = task_dir / f"media-{index + 1:03d}"
            try:
                item_paths, item_skipped = await _download_media_item(
                    parsed,
                    item,
                    item_dir,
                    task_dir,
                    proxy=proxy,
                    max_bytes=max_bytes,
                    max_total_bytes=remaining_bytes,
                )
            except DownloadLimitExceeded:
                shutil.rmtree(item_dir, ignore_errors=True)
                skipped += 1
                continue
            paths.extend(item_paths)
            downloaded_bytes += sum(path.stat().st_size for path in item_paths)
            skipped += item_skipped
        return paths, skipped

    async def _deliver(
        self,
        bot: Any,
        event: Any,
        parsed: Any,
        paths: list[Path],
        task_dir: Path,
        cover_path: Path | None,
    ) -> bool:
        delivery = asyncio.create_task(
            deliver_result(
                bot,
                event,
                parsed,
                paths,
                self.config,
                task_dir,
                cover_path,
                self.relay if self.config.parsehub_delivery == "http" else None,
            )
        )
        try:
            return await asyncio.shield(delivery)
        except asyncio.CancelledError:
            try:
                await asyncio.shield(delivery)
            finally:
                raise

    async def handle_event(self, bot: Any, event: Any) -> None:
        from .links import extract_event_links

        for url in extract_event_links(event, limit=_MAX_LINKS_PER_MESSAGE):
            await self.handle(bot, event, url)

    async def cleanup_stale(self) -> int:
        from .paths import cleanup_stale_task_dirs

        return await asyncio.to_thread(cleanup_stale_task_dirs, self.temp_root)
