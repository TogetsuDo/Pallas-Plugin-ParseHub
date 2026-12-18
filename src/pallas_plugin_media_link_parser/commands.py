import asyncio

from nonebot import logger
from nonebot.adapters.onebot.v11 import Message, MessageEvent
from pallas.api.commands import (
    PluginHandlerContext,
    bind_alias_handlers,
    extract_reply_id_from_raw_message,
    message_command,
)
from pallas.api.perm import satisfies_command_permission

from .links import (
    extract_links_with_sources,
    extract_message_links_detailed,
)
from .runtime import SERVICE
from .service import ParseOutcome
from .stats import format_stats

COMMAND = "牛牛解析"
parse_command = message_command(
    "media_link_parser.parse",
    COMMAND,
    cd_sec=3,
    priority=5,
    block=True,
)


def command_remainder(event: MessageEvent) -> str:
    text = str(event.get_plaintext() or "").strip()
    index = text.find(COMMAND)
    if index < 0:
        return text
    return text[index + len(COMMAND) :].strip().lstrip(" \t/|,，:：")


def _coerce_message(value: object) -> Message | None:
    if isinstance(value, Message):
        return value
    if isinstance(value, str):
        return Message(value)
    if isinstance(value, list):
        try:
            return Message(value)
        except Exception:
            return None
    return None


async def resolve_reply_message(bot, event: MessageEvent) -> Message | None:
    reply = getattr(event, "reply", None)
    if reply is not None:
        message = _coerce_message(getattr(reply, "message", None))
        if message is not None:
            return message
    reply_id = extract_reply_id_from_raw_message(str(getattr(event, "raw_message", "") or ""))
    if reply_id is None:
        for segment in event.get_message():
            if getattr(segment, "type", "") == "reply":
                try:
                    reply_id = int(segment.data.get("id"))
                except (TypeError, ValueError):
                    reply_id = None
                break
    if reply_id is None:
        return None
    try:
        data = await bot.call_api(
            "get_msg",
            message_id=reply_id,
            _timeout=SERVICE.config.parsehub_send_timeout,
        )
    except Exception as exc:
        logger.warning("ParseHub quoted message lookup failed [{}]", type(exc).__name__)
        return None
    if isinstance(data, dict):
        return _coerce_message(data.get("message"))
    return _coerce_message(data)


def format_failure(outcome: ParseOutcome) -> str:
    if outcome.result == "disabled":
        if outcome.error == "EgressDisabled":
            return "媒体解析尚未启用，请先开启出站网络许可后再试。"
        return "媒体自动解析当前已关闭。"
    if outcome.result == "unsupported":
        return "没有找到受支持的平台链接。"
    if outcome.stage == "parse":
        detail = f"（{outcome.error}）" if outcome.error else ""
        return f"解析失败{detail}，请检查链接、Cookie 登录态或稍后重试。"
    if outcome.stage == "deliver":
        return "解析完成，但消息发送失败，请稍后重试。"
    return "解析未能完成，请稍后重试。"


async def handle_parse(context: PluginHandlerContext) -> None:
    remainder = command_remainder(context.event)
    if remainder.startswith("统计"):
        if not await satisfies_command_permission(
            context.bot, context.event, "media_link_parser.stats"
        ):
            await context.finish("你没有权限查看解析统计。")
            return
        snapshot = await asyncio.to_thread(SERVICE.stats.snapshot, days=7)
        await context.finish(format_stats(snapshot))
        return

    entries: list[tuple[str, str]] = []
    if remainder:
        entries = extract_links_with_sources(remainder, source="command", limit=3)
        if not entries:
            await context.finish("没有找到受支持的平台链接。")
            return
    else:
        reply_message = await resolve_reply_message(context.bot, context.event)
        if reply_message is None:
            await context.finish("请发送要解析的链接、BV 号，或引用一条分享卡片/消息。")
            return
        detailed = extract_message_links_detailed(
            reply_message,
            plaintext=reply_message.extract_plain_text(),
            limit=3,
        )
        entries = list(detailed.entries)
        if not entries and detailed.has_share_card:
            await context.finish("引用的分享卡片里没有找到可解析的链接。")
            return

    urls: list[str] = []
    for url, _ in entries:
        if url not in urls:
            urls.append(url)
    if not urls:
        await context.finish("引用的消息里没有找到可解析的受支持链接。")
        return

    failures: list[ParseOutcome] = []
    delivered = 0
    for url in urls[:3]:
        outcome = await SERVICE.process(context.bot, context.event, url, force=True)
        if outcome.delivered:
            delivered += 1
        else:
            failures.append(outcome)
    if delivered == 0 and failures:
        await context.finish(format_failure(failures[0]))
    elif failures:
        await context.matcher.send(
            f"有 {len(failures)} 个链接未能完成解析：{format_failure(failures[0])}"
        )


bind_alias_handlers(parse_command, handle_parse)
