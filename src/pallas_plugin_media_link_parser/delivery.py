import asyncio
from pathlib import Path
from typing import Any

from nonebot import logger
from nonebot.adapters.onebot.v11 import Message, MessageSegment

from .card import render_card
from .config import Config
from .links import safe_share_url
from .paths import mark_delivery_uncertain

IMAGE_EXTENSIONS = frozenset({".avif", ".gif", ".jpeg", ".jpg", ".png", ".webp"})
VIDEO_EXTENSIONS = frozenset({".avi", ".flv", ".m4v", ".mkv", ".mov", ".mp4", ".ts", ".webm"})
_UNCERTAIN_SEND_ERRORS = frozenset({"NetworkError", "TimeoutError"})
_UNAVAILABLE_SEND_ERRORS = frozenset({"ApiNotAvailable"})


def media_type(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        return "image"
    if suffix in VIDEO_EXTENSIONS:
        return "video"
    return "file"


def _error_name(exc: Exception) -> str:
    return type(exc).__name__


def _is_uncertain_send(exc: Exception) -> bool:
    return isinstance(exc, TimeoutError) or _error_name(exc) in _UNCERTAIN_SEND_ERRORS


def _body(parsed: Any, config: Config) -> str:
    content = str(getattr(parsed, "content", "") or "").strip()
    if len(content) <= config.parsehub_max_chars:
        return content
    return content[: config.parsehub_max_chars] + "\n……（正文已截断）"


def _node(bot: Any, message_type: str, data: dict[str, str]) -> dict[str, Any]:
    return {
        "type": "node",
        "data": {
            "uin": str(bot.self_id),
            "name": "ParseHub",
            "content": [{"type": message_type, "data": data}],
        },
    }


def _ref(path: Path, task_dir: Path, relay: Any | None) -> str:
    if relay is not None:
        return relay.url_for(path, task_dir)
    return path.resolve().as_uri()


async def _send_message(bot: Any, event: Any, message: Message, timeout: int) -> None:
    async with asyncio.timeout(timeout):
        await bot.send(event, message, _timeout=timeout)


async def _upload_file(
    bot: Any,
    event: Any,
    *,
    file: str,
    name: str,
    timeout: int,
) -> None:
    group_id = getattr(event, "group_id", None)
    if group_id is not None:
        api = "upload_group_file"
        target: dict[str, Any] = {"group_id": group_id}
    else:
        api = "upload_private_file"
        target = {"user_id": event.user_id}
    async with asyncio.timeout(timeout):
        await bot.call_api(api, **target, file=file, name=name, _timeout=timeout)


async def _send_text(bot: Any, event: Any, text: str, config: Config) -> bool:
    try:
        await _send_message(bot, event, Message(text), config.parsehub_send_timeout)
        return True
    except Exception as exc:
        logger.warning("ParseHub text delivery failed [{}]", _error_name(exc))
        return False


async def _send_link_fallback(bot: Any, event: Any, parsed: Any, config: Config) -> bool:
    platform = getattr(getattr(parsed, "platform", None), "display_name", "") or "ParseHub"
    title = str(getattr(parsed, "title", "") or platform).strip()[:120]
    url = safe_share_url(str(getattr(parsed, "raw_url", "") or ""))
    try:
        if url:
            segment = MessageSegment.share(url=url, title=title, content=platform)
            await _send_message(bot, event, Message([segment]), config.parsehub_send_timeout)
        else:
            await _send_message(
                bot, event, Message(f"{platform}\n{title}"), config.parsehub_send_timeout
            )
        return True
    except Exception as exc:
        logger.warning("ParseHub info card delivery failed [{}]", _error_name(exc))
        return await _send_text(bot, event, f"{platform}\n{title}", config)


async def _send_card(
    bot: Any,
    event: Any,
    parsed: Any,
    files: list[Path],
    task_dir: Path,
    relay: Any | None,
    config: Config,
    proxy: str = "",
) -> bool:
    try:
        card_path = await asyncio.to_thread(
            render_card,
            parsed,
            files,
            task_dir,
            proxy,
        )
    except Exception as exc:
        logger.warning("ParseHub image card rendering failed [{}]", _error_name(exc))
        return await _send_link_fallback(bot, event, parsed, config)
    if card_path is None:
        logger.warning("ParseHub image card rendering produced no cover")
        return await _send_link_fallback(bot, event, parsed, config)

    try:
        mark_delivery_uncertain(task_dir)
        await _send_message(
            bot,
            event,
            Message([MessageSegment.image(file=_ref(card_path, task_dir, relay))]),
            config.parsehub_send_timeout,
        )
        return True
    except Exception as exc:
        mark_delivery_uncertain(task_dir)
        logger.warning("ParseHub image card delivery failed [{}]", _error_name(exc))
        return await _send_link_fallback(bot, event, parsed, config)


async def _send_one(
    bot: Any,
    event: Any,
    path: Path,
    task_dir: Path,
    relay: Any | None,
    config: Config,
) -> bool:
    kind = media_type(path)
    mark_delivery_uncertain(task_dir)
    ref = _ref(path, task_dir, relay)
    timeout = config.parsehub_send_timeout
    try:
        if kind == "image":
            await _send_message(bot, event, Message([MessageSegment.image(file=ref)]), timeout)
        elif kind == "video":
            await _send_message(bot, event, Message([MessageSegment.video(file=ref)]), timeout)
        else:
            await _upload_file(bot, event, file=ref, name=path.name, timeout=timeout)
        return True
    except Exception as exc:
        mark_delivery_uncertain(task_dir)
        error_name = _error_name(exc)
        logger.warning("ParseHub media delivery failed [{}]", error_name)
        if kind == "video":
            if _is_uncertain_send(exc):
                logger.warning(
                    "ParseHub video delivery result uncertain; skipped file fallback resend"
                )
                return False
            if error_name in _UNAVAILABLE_SEND_ERRORS:
                logger.warning("ParseHub video file fallback skipped; protocol API unavailable")
                return False
            try:
                await _upload_file(
                    bot,
                    event,
                    file=ref,
                    name=path.name,
                    timeout=timeout,
                )
                logger.info("ParseHub video file fallback succeeded")
                return True
            except Exception as fallback_exc:
                logger.warning(
                    "ParseHub video file fallback failed [{}]",
                    _error_name(fallback_exc),
                )
        return False


async def _send_forward(
    bot: Any,
    event: Any,
    body: str,
    files: list[Path],
    config: Config,
    task_dir: Path,
    relay: Any | None,
) -> bool | None:
    if any(media_type(path) not in {"image", "video"} for path in files):
        return False

    api = (
        "send_group_forward_msg"
        if getattr(event, "group_id", None) is not None
        else "send_private_forward_msg"
    )
    target = (
        {"group_id": event.group_id}
        if api == "send_group_forward_msg"
        else {"user_id": event.user_id}
    )
    messages = [_node(bot, "text", {"text": body})] if body else []
    messages.extend(
        _node(
            bot,
            media_type(path),
            {"file": _ref(path, task_dir, relay)},
        )
        for path in files
    )
    if files:
        mark_delivery_uncertain(task_dir)
    timeout = config.parsehub_forward_timeout
    try:
        async with asyncio.timeout(timeout):
            await bot.call_api(
                api,
                **target,
                messages=messages,
                _timeout=timeout,
            )
        return True
    except Exception as exc:
        logger.warning("ParseHub forward delivery failed [{}]", _error_name(exc))
        if _is_uncertain_send(exc):
            return None
        return False


async def deliver_result(
    bot: Any,
    event: Any,
    parsed: Any,
    files: list[Path],
    config: Config,
    task_dir: Path,
    relay: Any | None = None,
    proxy: str = "",
    skipped_downloads: int = 0,
) -> bool:
    """先发链接图片卡，再把长正文与媒体合并转发。"""
    body = _body(parsed, config)
    max_file_bytes = config.parsehub_max_file_mb * 1024 * 1024
    accepted: list[Path] = []
    skipped = 0
    for path in files:
        try:
            if path.stat().st_size > max_file_bytes:
                skipped += 1
                continue
        except OSError:
            skipped += 1
            continue
        accepted.append(path)

    card_sent = await _send_card(bot, event, parsed, accepted, task_dir, relay, config, proxy)
    content_sent = True
    forward_media = len(accepted) > 1 or len(body) > 200
    if accepted and forward_media:
        chunk_size = max(1, config.parsehub_forward_timeout // 3)
        for start in range(0, len(accepted), chunk_size):
            batch = accepted[start : start + chunk_size]
            caption = body if start == 0 and (len(body) > 200 or len(accepted) > 1) else ""
            forward = await _send_forward(bot, event, caption, batch, config, task_dir, relay)
            if forward is True:
                continue
            if forward is None:
                logger.warning(
                    "ParseHub forward result uncertain; skipped fallback resend for batch"
                )
                content_sent = False
                continue
            if caption:
                content_sent = await _send_text(bot, event, caption, config) and content_sent
            for path in batch:
                content_sent = (
                    await _send_one(bot, event, path, task_dir, relay, config) and content_sent
                )
    elif accepted:
        if body:
            content_sent = await _send_text(bot, event, body, config)
        content_sent = (
            await _send_one(bot, event, accepted[0], task_dir, relay, config) and content_sent
        )
    elif body:
        if len(body) > 200:
            forward = await _send_forward(bot, event, body, [], config, task_dir, relay)
            if forward is False:
                content_sent = await _send_text(bot, event, body, config)
            elif forward is None:
                content_sent = False
        else:
            content_sent = await _send_text(bot, event, body, config)

    missing = skipped + skipped_downloads
    if missing:
        await _send_text(
            bot,
            event,
            f"有 {missing} 个媒体未发送：超过大小限制或下载失败。",
            config,
        )
    return content_sent if body or accepted else card_sent
