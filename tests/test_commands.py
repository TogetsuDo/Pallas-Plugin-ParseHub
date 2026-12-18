from types import SimpleNamespace

import pytest
from nonebot.adapters.onebot.v11 import Message, MessageSegment

from pallas_plugin_media_link_parser import commands
from pallas_plugin_media_link_parser.service import ParseOutcome


class FakeMatcher:
    def __init__(self):
        self.messages = []

    async def send(self, message):
        self.messages.append(message)


class FakeContext:
    def __init__(self, event):
        self.bot = SimpleNamespace()
        self.event = event
        self.matcher = FakeMatcher()
        self.finished = None

    async def finish(self, message):
        self.finished = message


def _event(text, *, reply=None, raw_message=""):
    return SimpleNamespace(
        get_plaintext=lambda: text,
        get_message=lambda: Message(),
        raw_message=raw_message,
        reply=reply,
    )


def test_command_remainder_handles_prefix_and_stats_argument():
    assert commands.command_remainder(_event("牛牛解析 统计")) == "统计"
    assert commands.command_remainder(_event("/牛牛解析 BV1xx411c7mD")) == "BV1xx411c7mD"
    assert commands.command_remainder(_event("牛牛解析")) == ""


@pytest.mark.asyncio
async def test_handle_parse_uses_quoted_card_and_forces_parse(monkeypatch):
    raw = '{"meta":{"detail_1":{"qqdocurl":"https://b23.tv/S9DodEM?share_source=qq"}}}'
    reply = SimpleNamespace(message=Message([MessageSegment("json", {"data": raw})]))
    event = _event("牛牛解析", reply=reply)
    context = FakeContext(event)
    calls = []

    async def fake_process(bot, event, url, *, force=False):
        calls.append((url, force))
        return ParseOutcome(True, "deliver", "success")

    monkeypatch.setattr(commands.SERVICE, "process", fake_process)
    await commands.handle_parse(context)

    assert calls == [("https://b23.tv/S9DodEM?share_source=qq", True)]
    assert context.finished is None


@pytest.mark.asyncio
async def test_handle_parse_reports_disabled_egress(monkeypatch):
    event = _event("牛牛解析 https://b23.tv/abc")
    context = FakeContext(event)

    async def fake_process(bot, event, url, *, force=False):
        return ParseOutcome(False, "skipped", "disabled", error="EgressDisabled")

    monkeypatch.setattr(commands.SERVICE, "process", fake_process)
    await commands.handle_parse(context)

    assert "尚未启用" in context.finished


@pytest.mark.asyncio
async def test_handle_parse_stats_checks_permission_and_formats(monkeypatch):
    event = _event("牛牛解析 统计")
    context = FakeContext(event)

    async def allow(bot, event, command_id):
        assert command_id == "media_link_parser.stats"
        return True

    snapshot = {
        "today": {("parse", "success"): 2, ("deliver", "success"): 2},
        "period": {("parse", "success"): 2, ("deliver", "success"): 2},
    }
    monkeypatch.setattr(commands, "satisfies_command_permission", allow)
    monkeypatch.setattr(commands.SERVICE.stats, "snapshot", lambda days=7: snapshot)
    await commands.handle_parse(context)

    assert "解析请求 2" in context.finished
    assert "发送成功 2" in context.finished
