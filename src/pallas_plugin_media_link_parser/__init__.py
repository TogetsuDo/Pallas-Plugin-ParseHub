import asyncio

from nonebot import get_driver, logger, on_message
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageEvent, PrivateMessageEvent
from nonebot.plugin import PluginMetadata
from nonebot.rule import Rule
from pallas.api.commands import (
    command_limit_list,
    command_limit_row,
    command_perm_list,
    command_perm_row,
)
from pallas.api.metadata import SCENE_BOTH, join_usage, usage_line

from . import commands as _commands  # noqa: F401
from .config import Config
from .links import extract_event_links_detailed
from .runtime import RELAY, SERVICE

PLUGIN_ID = "media_link_parser"

__plugin_meta__ = PluginMetadata(
    name="媒体链接解析",
    description="自动解析群聊和私聊中的分享链接，发送信息卡片与视频、图片。",
    usage=join_usage(
        usage_line("发送分享链接、分享文案、BV 号", "自动解析，无需命令"),
        usage_line("牛牛解析 链接或 BV 号", "手动解析，也可引用分享卡片或消息"),
        usage_line("牛牛解析 统计", "查看近期解析与发送成功率"),
        usage_line("解析结果", "先发信息卡片，再发图片/视频；多文件或长正文合并转发"),
        usage_line("支持平台", "B 站、抖音、小红书、微博、知乎、YouTube 等"),
        usage_line(
            "QQ 小程序/分享卡片",
            "会自动读取其中的分享链接；没有链接的小程序无法解析",
        ),
        usage_line("媒体未能发送时", "会补一条提示，并尽量保留信息卡片与链接"),
    ),
    type="application",
    homepage="https://github.com/TogetsuDo/Pallas-Plugin-ParseHub",
    config=Config,
    supported_adapters={"~onebot.v11"},
    extra={
        "help_tag": "tool",
        "version": "0.2.0",
        "reload_policy": "metadata",
        "ingress_route": {"lane": "remote", "passive": True},
        "command_permissions": command_perm_list(
            command_perm_row("media_link_parser.parse", "媒体链接解析", "everyone"),
            command_perm_row("media_link_parser.stats", "视频解析统计", "group_moderator"),
        ),
        "command_limits": command_limit_list(
            command_limit_row("media_link_parser.parse", 3),
            command_limit_row("media_link_parser.stats", 5),
        ),
        "menu_data": [
            {
                "func": "手动解析媒体链接",
                "group": "媒体解析",
                "trigger_method": "on_cmd",
                "trigger_scene": SCENE_BOTH,
                "trigger_condition": "牛牛解析 链接或 BV 号 / 引用分享卡片",
                "command_permission": "media_link_parser.parse",
                "brief_des": "手动解析指定链接或引用消息中的分享卡片",
                "detail_des": (
                    "发送「牛牛解析 链接」或引用一条包含分享卡片、链接的消息，"
                    "立即解析并发送信息卡片与媒体。"
                ),
            },
            {
                "func": "媒体解析统计",
                "group": "媒体解析",
                "trigger_method": "on_cmd",
                "trigger_scene": SCENE_BOTH,
                "trigger_condition": "牛牛解析 统计",
                "command_permission": "media_link_parser.stats",
                "brief_des": "查看今天和近 7 天的解析成功率",
                "detail_des": "发送「牛牛解析 统计」查看解析成功、下载、发送成功与去重跳过的统计。",
            },
        ],
    },
)

_cleanup_task: asyncio.Task | None = None


async def _should_parse(event: MessageEvent) -> bool:
    if not (
        SERVICE.config.parsehub_allow_unverified_egress
        and SERVICE.config.parsehub_auto
        and isinstance(event, (GroupMessageEvent, PrivateMessageEvent))
    ):
        return False
    extraction = extract_event_links_detailed(event)
    if extraction.links:
        logger.debug(
            "ParseHub matched [{}] link(s) from [{}]",
            len(extraction.links),
            ",".join(extraction.sources) or "text",
        )
        return True
    if extraction.has_share_card:
        logger.debug(
            "ParseHub saw a JSON/XML share without a supported link [{}]",
            ",".join(extraction.card_errors) or "no_link",
        )
    return False


auto_matcher = on_message(
    rule=Rule(_should_parse),
    priority=20,
    block=False,
)


@auto_matcher.handle()
async def _handle_auto(bot: Bot, event: MessageEvent) -> None:
    await SERVICE.handle_event(bot, event)


async def _cleanup_stale_files() -> None:
    try:
        removed = await SERVICE.cleanup_stale()
    except Exception as exc:
        logger.warning("ParseHub stale-file cleanup failed [{}]", type(exc).__name__)
    else:
        if removed:
            logger.info("ParseHub removed [{}] stale temporary directories", removed)


async def _cleanup_periodically() -> None:
    while True:
        await asyncio.sleep(300)
        await _cleanup_stale_files()


async def _start_cleanup() -> None:
    global _cleanup_task
    if not SERVICE.config.parsehub_allow_unverified_egress:
        logger.info(
            "ParseHub parsing is disabled; set PARSEHUB_ALLOW_UNVERIFIED_EGRESS "
            "to accept outbound network risk"
        )
    else:
        logger.warning(
            "ParseHub egress is enabled without per-hop SSRF controls; isolate the bot network"
        )
    try:
        await RELAY.start()
    except Exception as exc:
        logger.warning("ParseHub relay failed to start [{}]", type(exc).__name__)
        SERVICE.relay = None
    await _cleanup_stale_files()
    _cleanup_task = asyncio.create_task(_cleanup_periodically())


async def _stop_cleanup() -> None:
    if _cleanup_task is not None:
        _cleanup_task.cancel()
        await asyncio.gather(_cleanup_task, return_exceptions=True)
    await RELAY.stop()


driver = get_driver()
driver.on_startup(_start_cleanup)
driver.on_shutdown(_stop_cleanup)
