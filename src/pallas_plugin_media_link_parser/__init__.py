import asyncio

from nonebot import get_driver, logger, on_message
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageEvent, PrivateMessageEvent
from nonebot.plugin import PluginMetadata
from nonebot.rule import Rule

from .config import Config, plugin_config
from .dedupe import Dedupe
from .links import extract_event_links
from .paths import dedupe_database_path, task_root
from .relay import FileRelay
from .service import ParseHubService

PLUGIN_ID = "media_link_parser"
VERSION = "0.1.0"

__plugin_meta__ = PluginMetadata(
    name="媒体链接解析",
    description="解析受支持的社交媒体链接；出站网络风险需部署者显式确认。",
    usage="在 WebUI 开启出站网络确认（PARSEHUB_ALLOW_UNVERIFIED_EGRESS）后自动解析链接。",
    type="application",
    homepage="https://github.com/TogetsuDo/Pallas-Plugin-ParseHub",
    config=Config,
    supported_adapters={"~onebot.v11"},
    extra={
        "help_tag": "tool",
        "version": VERSION,
        "reload_policy": "metadata",
        "ingress_route": {"lane": "remote", "passive": True},
    },
)

RELAY = FileRelay(
    task_root(),
    port=plugin_config.parsehub_relay_port,
    public_host=plugin_config.parsehub_relay_host,
)
SERVICE = ParseHubService(
    plugin_config,
    dedupe=Dedupe(dedupe_database_path()),
    relay=RELAY,
)
_cleanup_task: asyncio.Task | None = None


async def _should_parse(event: MessageEvent) -> bool:
    if not (
        SERVICE.config.parsehub_allow_unverified_egress
        and SERVICE.config.parsehub_auto
        and isinstance(event, (GroupMessageEvent, PrivateMessageEvent))
    ):
        return False
    links = extract_event_links(event)
    if links:
        logger.info("ParseHub matched [{}] link(s) in the message", len(links))
        return True
    if any(segment.type in {"json", "xml"} for segment in event.get_message()):
        logger.info("ParseHub saw a JSON/XML share without a supported link")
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
