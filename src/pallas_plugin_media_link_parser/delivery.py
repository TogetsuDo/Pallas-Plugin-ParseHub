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


def media_type(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        return "image"
    if suffix in VIDEO_EXTENSIONS:
        return "video"
    return "file"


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


async def _send_text(bot: Any, event: Any, text: str) -> bool:
    try:
        await bot.send(event, Message(text))
        return True
    except Exception as exc:
        logger.warning("ParseHub text delivery failed [{}]", type(exc).__name__)
        return False


async def _send_link_fallback(bot: Any, event: Any, parsed: Any) -> bool:
    platform = getattr(getattr(parsed, "platform", None), "display_name", "") or "ParseHub"
    title = str(getattr(parsed, "title", "") or platform).strip()[:120]
    url = safe_share_url(str(getattr(parsed, "raw_url", "") or ""))
    try:
        if url:
            segment = MessageSegment.share(url=url, title=title, content=platform)
            await bot.send(event, Message([segment]))
        else:
            await bot.send(event, Message(f"{platform}\n{title}"))
        return True
    except Exception as exc:
        logger.warning("ParseHub info card delivery failed [{}]", type(exc).__name__)
        return await _send_text(bot, event, f"{platform}\n{title}")


async def _send_card(
    bot: Any,
    event: Any,
    parsed: Any,
    files: list[Path],
    task_dir: Path,
    relay: Any | None,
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
        logger.warning("ParseHub image card rendering failed [{}]", type(exc).__name__)
        return await _send_link_fallback(bot, event, parsed)
    if card_path is None:
        logger.warning("ParseHub image card rendering produced no cover")
        return await _send_link_fallback(bot, event, parsed)

    try:
        mark_delivery_uncertain(task_dir)
        await bot.send(
            event,
            Message([MessageSegment.image(file=_ref(card_path, task_dir, relay))]),
        )
        return True
    except Exception as exc:
        mark_delivery_uncertain(task_dir)
        logger.warning("ParseHub image card delivery failed [{}]", type(exc).__name__)
        return await _send_link_fallback(bot, event, parsed)


async def _send_one(bot: Any, event: Any, path: Path, task_dir: Path, relay: Any | None) -> bool:
    kind = media_type(path)
    mark_delivery_uncertain(task_dir)
    ref = _ref(path, task_dir, relay)
    try:
        if kind == "image":
            await bot.send(event, Message([MessageSegment.image(file=ref)]))
        elif kind == "video":
            await bot.send(event, Message([MessageSegment.video(file=ref)]))
        else:
            group_id = getattr(event, "group_id", None)
            if group_id is not None:
                await bot.call_api(
                    "upload_group_file",
                    group_id=group_id,
                    file=ref,
                    name=path.name,
                )
            else:
                await bot.call_api(
                    "upload_private_file",
                    user_id=event.user_id,
                    file=ref,
                    name=path.name,
                )
        return True
    except Exception as exc:
        mark_delivery_uncertain(task_dir)
        logger.warning("ParseHub media delivery failed [{}]", type(exc).__name__)
        if kind == "video":
            group_id = getattr(event, "group_id", None)
            api = "upload_group_file" if group_id is not None else "upload_private_file"
            target = {"group_id": group_id} if group_id is not None else {"user_id": event.user_id}
            try:
                await bot.call_api(
                    api,
                    **target,
                    file=ref,
                    name=path.name,
                )
                return True
            except Exception as fallback_exc:
                logger.warning(
                    "ParseHub video file fallback failed [{}]",
                    type(fallback_exc).__name__,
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
) -> bool:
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
    try:
        await bot.call_api(
            api,
            **target,
            messages=messages,
            _timeout=config.parsehub_forward_timeout,
        )
        return True
    except Exception as exc:
        logger.warning("ParseHub forward delivery failed [{}]", type(exc).__name__)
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

    card_sent = await _send_card(bot, event, parsed, accepted, task_dir, relay, proxy)
    content_sent = True
    forward_media = len(accepted) > 1 or len(body) > 200
    if accepted and forward_media:
        chunk_size = max(1, config.parsehub_forward_timeout // 3)
        for start in range(0, len(accepted), chunk_size):
            batch = accepted[start : start + chunk_size]
            caption = body if start == 0 and (len(body) > 200 or len(accepted) > 1) else ""
            if await _send_forward(bot, event, caption, batch, config, task_dir, relay):
                continue
            if caption:
                content_sent = await _send_text(bot, event, caption) and content_sent
            for path in batch:
                content_sent = await _send_one(bot, event, path, task_dir, relay) and content_sent
    elif accepted:
        if body:
            content_sent = await _send_text(bot, event, body)
        content_sent = await _send_one(bot, event, accepted[0], task_dir, relay) and content_sent
    elif body:
        if len(body) > 200:
            content_sent = await _send_forward(bot, event, body, [], config, task_dir, relay)
            if not content_sent:
                content_sent = await _send_text(bot, event, body)
        else:
            content_sent = await _send_text(bot, event, body)

    missing = skipped + skipped_downloads
    if missing:
        await _send_text(
            bot,
            event,
            f"有 {missing} 个媒体未发送：超过大小限制或下载失败。",
        )
    return content_sent if body or accepted else card_sent
