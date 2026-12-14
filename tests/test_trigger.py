import pytest
from nonebot.adapters.onebot.v11 import (
    GroupMessageEvent,
    Message,
    PrivateMessageEvent,
)
from nonebot.adapters.onebot.v11.event import Sender

from pallas_plugin_media_link_parser import SERVICE, _should_parse


def group_event(text):
    return GroupMessageEvent(
        time=1700000000,
        self_id=10000,
        post_type="message",
        message_type="group",
        sub_type="normal",
        message_id=1,
        group_id=123,
        user_id=456,
        message=Message(text),
        raw_message=text,
        font=0,
        sender=Sender(user_id=456, nickname="tester", card="", role="member", title=""),
    )


def private_event(text):
    return PrivateMessageEvent(
        time=1700000000,
        self_id=10000,
        post_type="message",
        message_type="private",
        sub_type="friend",
        message_id=1,
        user_id=456,
        message=Message(text),
        raw_message=text,
        font=0,
        sender=Sender(user_id=456, nickname="tester"),
    )


@pytest.mark.asyncio
async def test_passive_matcher_accepts_group_and_private_links_when_egress_is_enabled(
    monkeypatch,
):
    monkeypatch.setattr(SERVICE.config, "parsehub_allow_unverified_egress", True)
    url = "https://www.bilibili.com/video/BV1xx411c7mD"

    assert await _should_parse(group_event(url))
    assert await _should_parse(private_event(url))
    assert not await _should_parse(group_event("普通聊天"))


@pytest.mark.asyncio
async def test_auto_config_disables_the_passive_matcher(monkeypatch):
    monkeypatch.setattr(SERVICE.config, "parsehub_allow_unverified_egress", True)
    monkeypatch.setattr(SERVICE.config, "parsehub_auto", False)

    assert not await _should_parse(group_event("https://www.bilibili.com/video/BV1xx411c7mD"))


@pytest.mark.asyncio
async def test_egress_opt_in_defaults_to_disabled(monkeypatch):
    url = "https://www.bilibili.com/video/BV1xx411c7mD"
    monkeypatch.setattr(SERVICE.config, "parsehub_allow_unverified_egress", False)

    assert not await _should_parse(group_event(url))
    assert not await SERVICE.handle(object(), group_event(url), url)
