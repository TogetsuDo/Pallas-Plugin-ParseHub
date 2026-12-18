import asyncio
import re
import shutil
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nonebot import logger

from .config import Config
from .cookies import read_platform_cookie
from .dedupe import Dedupe
from .delivery import deliver_result
from .links import (
    content_key,
    extract_event_links_detailed,
    is_safe_link,
    is_safe_media_url,
    is_short_link,
    normalize_url,
    session_key,
)
from .paths import (
    UNCERTAIN_DELIVERY_MARKER,
    create_task_dir,
    remove_task_dir,
    task_root,
)
from .resolve import expand_short_link
from .stats import Stats

_MAX_LINKS_PER_MESSAGE = 3
_SAFE_OUTPUT_EXTENSION = re.compile(r"[A-Za-z0-9]{1,16}\Z")
_DEDUPE_LEASE_RENEW_SECONDS = 60
_NON_RETRYABLE_PARSE_ERRORS = frozenset(
    {
        "ContentUnavailableError",
        "ContentUnavailableFallbackError",
        "InvalidUrlError",
        "LoginRequiredError",
        "UnknownPlatform",
        "UnsupportedError",
    }
)


@dataclass
class ParseOutcome:
    delivered: bool
    stage: str = "skipped"
    result: str = "failed"
    platform: str = ""
    error: str = ""
    skipped_media: int = 0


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


def _host(url: str) -> str:
    try:
        return (url.split("/", 3)[2] if "://" in url else "unknown").lower()
    except IndexError:
        return "unknown"


def _retryable_parse_error(exc: Exception) -> bool:
    return type(exc).__name__ not in _NON_RETRYABLE_PARSE_ERRORS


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
        stats: Stats | None = None,
        relay: Any | None = None,
    ) -> None:
        self.config = config
        self._hub = hub
        self._hub_lock = asyncio.Lock()
        self._data_root = data_root
        self.dedupe = dedupe or Dedupe()
        self.stats = stats or Stats()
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

    async def _record_stat(self, stage: str, outcome: str, *, platform: str = "unknown") -> None:
        try:
            await asyncio.to_thread(self.stats.record, stage, outcome, platform=platform)
        except Exception as exc:
            logger.warning("ParseHub stat recording failed [{}]", type(exc).__name__)

    async def handle(self, bot: Any, event: Any, url: str, *, force: bool = False) -> bool:
        outcome = await self.process(bot, event, url, force=force)
        return outcome.delivered

    async def process(self, bot: Any, event: Any, url: str, *, force: bool = False) -> ParseOutcome:
        if not self.config.parsehub_allow_unverified_egress:
            await self._record_stat("skipped", "disabled")
            return ParseOutcome(False, "skipped", "disabled", error="EgressDisabled")
        if not force and not self.config.parsehub_auto:
            await self._record_stat("skipped", "disabled")
            return ParseOutcome(False, "skipped", "disabled", error="AutoDisabled")
        normalized = normalize_url(url)
        if not normalized or not is_safe_link(normalized):
            await self._record_stat("skipped", "unsupported")
            return ParseOutcome(False, "skipped", "unsupported", error="UnsupportedLink")
        host = _host(normalized)
        session = session_key(event)
        key = content_key(normalized)
        window = self.config.parsehub_dedupe_seconds
        claimed = False
        lease: asyncio.Task | None = None
        if not force:
            claim = asyncio.create_task(asyncio.to_thread(self.dedupe.claim, session, key, window))
            try:
                claimed = await asyncio.shield(claim)
            except asyncio.CancelledError:
                claimed = await asyncio.shield(claim)
                if claimed:
                    await _thread_call(self.dedupe.release, session, key)
                raise
            if not claimed:
                await self._record_stat("skipped", "duplicate", platform=host)
                return ParseOutcome(False, "skipped", "duplicate", error="Duplicate")
            lease = asyncio.create_task(self._renew_dedupe_lease(session, key))

        task_dir: Path | None = None
        delivered = False
        outcome = ParseOutcome(False, "parse", "failed")
        try:
            async with self.semaphore:
                task_dir = create_task_dir(self.temp_root)
                result = await self._process_link(bot, event, normalized, task_dir)
                if isinstance(result, ParseOutcome):
                    outcome = result
                else:
                    succeeded = bool(result)
                    outcome = ParseOutcome(
                        succeeded,
                        "deliver",
                        "success" if succeeded else "failed",
                    )
                delivered = outcome.delivered
                return outcome
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "ParseHub processing failed for [{}] [{}]",
                host,
                type(exc).__name__,
            )
            await self._record_stat("parse", "failed", platform=host)
            return ParseOutcome(False, "parse", "failed", error=type(exc).__name__)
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
                if lease is not None:
                    lease.cancel()
                    await asyncio.gather(lease, return_exceptions=True)
                if claimed:
                    if delivered:
                        await _thread_call(self.dedupe.commit, session, key, window)
                    else:
                        await _thread_call(self.dedupe.release, session, key)

    async def _renew_dedupe_lease(self, session: str, key: str) -> None:
        while True:
            await asyncio.sleep(_DEDUPE_LEASE_RENEW_SECONDS)
            await asyncio.to_thread(self.dedupe.renew, session, key)

    async def _parse_candidates(
        self,
        candidates: list[str],
        *,
        proxy: str | None,
    ) -> tuple[Any | None, str, str, str]:
        hub = await self._get_hub()
        fallback_cookie = self.config.parsehub_cookie.get_secret_value()
        retries = max(0, self.config.parsehub_parse_retries)
        last_platform = ""
        last_error = ""
        used_url = ""
        for candidate in candidates:
            used_url = candidate
            try:
                if await asyncio.to_thread(hub.get_parser, candidate) is None:
                    last_error = "Unsupported"
                    continue
                platform = await asyncio.to_thread(hub.get_platform, candidate)
                platform_id = str(getattr(platform, "id", "") or "")
                last_platform = platform_id or last_platform
                try:
                    platform_cookie = read_platform_cookie(platform_id)
                except Exception:
                    platform_cookie = ""
                cookie = platform_cookie or fallback_cookie or None
            except Exception as exc:
                last_error = type(exc).__name__
                continue
            for attempt in range(retries + 1):
                try:
                    async with asyncio.timeout(self.config.parsehub_timeout):
                        parsed = await hub.parse(candidate, proxy=proxy, cookie=cookie)
                    return parsed, platform_id, candidate, ""
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    last_error = type(exc).__name__
                    if attempt < retries and _retryable_parse_error(exc):
                        await asyncio.sleep(0.5 * (attempt + 1))
                        continue
                    break
        return None, last_platform, used_url, last_error

    async def _process_link(
        self,
        bot: Any,
        event: Any,
        url: str,
        task_dir: Path,
    ) -> ParseOutcome:
        if not self.config.parsehub_allow_unverified_egress:
            raise RuntimeError("ParseHub outbound egress is not enabled")
        started = time.monotonic()
        host = _host(url)
        proxy = self.config.parsehub_proxy.get_secret_value() or None
        candidates = [url]
        if is_short_link(url):
            expanded = await expand_short_link(
                url,
                proxy=proxy,
                timeout=min(15.0, float(self.config.parsehub_timeout)),
            )
            if expanded and expanded not in candidates and is_safe_link(expanded):
                candidates = [expanded, url]
                logger.info("ParseHub expanded short link [{}] to [{}]", host, _host(expanded))

        parsed, platform_id, used_url, parse_error = await self._parse_candidates(
            candidates, proxy=proxy
        )
        if parsed is None:
            logger.warning(
                "ParseHub parse failed for [{}] [{}]",
                host,
                parse_error or "ParseError",
            )
            await self._record_stat("parse", "failed", platform=platform_id or host)
            return ParseOutcome(
                False,
                "parse",
                "failed",
                platform=platform_id,
                error=parse_error or "ParseError",
            )
        platform = str(getattr(getattr(parsed, "platform", None), "id", "") or platform_id or host)
        parse_ms = int((time.monotonic() - started) * 1000)
        logger.info(
            "ParseHub parsed [{}] from [{}] in [{}ms]",
            platform,
            _host(used_url),
            parse_ms,
        )
        await self._record_stat("parse", "success", platform=platform)

        max_bytes = self.config.parsehub_max_file_mb * 1024 * 1024
        max_total_bytes = self.config.parsehub_max_total_mb * 1024 * 1024
        media_total = len(_items(getattr(parsed, "media", None)))
        download_error = ""
        paths: list[Path] = []
        skipped = 0
        try:
            async with asyncio.timeout(self.config.parsehub_timeout):
                paths, skipped = await self._download_result(
                    parsed, task_dir, proxy, max_bytes, max_total_bytes
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            download_error = type(exc).__name__
            paths = []
            skipped = max(1, media_total)
            for child in task_dir.glob("media-*"):
                shutil.rmtree(child, ignore_errors=True)
            logger.warning(
                "ParseHub download failed for [{}] [{}]; delivering metadata only",
                platform,
                download_error,
            )
        if download_error or (media_total and not paths and skipped):
            download_outcome = "failed"
        elif skipped:
            download_outcome = "partial"
        else:
            download_outcome = "success"
        await self._record_stat("download", download_outcome, platform=platform)

        delivered = await self._deliver(
            bot, event, parsed, paths, task_dir, proxy=proxy or "", skipped=skipped
        )
        if skipped:
            logger.warning(
                "ParseHub skipped [{}] media file(s) after download failure or size limit",
                skipped,
            )
        if delivered:
            logger.info(
                "ParseHub delivered [{}] from [{}] in [{}ms]",
                platform,
                _host(used_url),
                int((time.monotonic() - started) * 1000),
            )
            await self._record_stat("deliver", "success", platform=platform)
            return ParseOutcome(
                True,
                "deliver",
                "success",
                platform=platform,
                skipped_media=skipped,
            )
        logger.warning(
            "ParseHub delivery failed for [{}] from [{}]",
            platform,
            _host(used_url),
        )
        await self._record_stat("deliver", "failed", platform=platform)
        return ParseOutcome(
            False,
            "deliver",
            "failed",
            platform=platform,
            error="DeliveryFailed",
            skipped_media=skipped,
        )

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
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                shutil.rmtree(item_dir, ignore_errors=True)
                skipped += 1
                logger.warning(
                    "ParseHub media item download failed [{}]",
                    type(exc).__name__,
                )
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
        proxy: str = "",
        skipped: int = 0,
    ) -> bool:
        delivery = asyncio.create_task(
            deliver_result(
                bot,
                event,
                parsed,
                paths,
                self.config,
                task_dir,
                self.relay if self.config.parsehub_delivery == "http" else None,
                proxy,
                skipped,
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
        extraction = extract_event_links_detailed(event, limit=_MAX_LINKS_PER_MESSAGE)
        for url in extraction.links:
            await self.handle(bot, event, url)

    async def cleanup_stale(self) -> int:
        from .paths import cleanup_stale_task_dirs

        return await asyncio.to_thread(cleanup_stale_task_dirs, self.temp_root)
