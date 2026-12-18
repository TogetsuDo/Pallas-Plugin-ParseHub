from types import SimpleNamespace

from pallas_plugin_media_link_parser.links import (
    content_key,
    extract_links,
    is_safe_link,
    safe_share_url,
    session_key,
)


def test_only_known_public_share_hosts_are_extracted():
    text = (
        "https://www.bilibili.com/video/BV1xx411c7mD，"
        "https://example.com/post/1 "
        "https://bilibili.com.evil.test/video/BV1xx411c7mD "
        "https://bilibili.com@127.0.0.1/video/BV1xx411c7mD"
    )

    assert extract_links(text) == ["https://www.bilibili.com/video/BV1xx411c7mD"]


def test_rejects_non_http_ip_credentials_and_nonstandard_ports():
    for url in (
        "file:///etc/passwd",
        "http://127.0.0.1/video/BV1xx411c7mD",
        "https://[::1]/video/BV1xx411c7mD",
        "https://user:pass@bilibili.com/video/BV1xx411c7mD",
        "https://bilibili.com:8080/video/BV1xx411c7mD",
    ):
        assert not is_safe_link(url)


def test_link_extraction_is_bounded_and_deduplicated():
    text = " ".join(
        (
            "https://b23.tv/one",
            "https://b23.tv/one",
            "https://www.bilibili.com/video/BV1xx411c7mD",
            "https://www.youtube.com/watch?v=abcdefghijk",
        )
    )

    assert extract_links(text, limit=2) == [
        "https://b23.tv/one",
        "https://www.bilibili.com/video/BV1xx411c7mD",
    ]


def test_dedupe_key_drops_tracking_secrets():
    first = "https://www.xiaohongshu.com/explore/abc?xsec_token=secret&utm_source=chat"
    second = "https://www.xiaohongshu.com/explore/abc?xsec_token=other"

    assert content_key(first) == content_key(second)
    assert "secret" not in content_key(first)


def test_share_card_url_drops_all_query_parameters_and_fragments():
    url = (
        "https://www.xiaohongshu.com/explore/abc?"
        "xsec_token=secret&session=one&sessionid=two&ticket=three&password=four&sid=five&foo=bar#private"
    )

    assert safe_share_url(url) == "https://www.xiaohongshu.com/explore/abc"


def test_share_card_keeps_only_the_required_youtube_video_id():
    url = "https://www.youtube.com/watch?v=abcdefghijk&sessionid=secret&sid=private&t=45"

    assert safe_share_url(url) == "https://www.youtube.com/watch?v=abcdefghijk"


def test_share_card_preserves_allowlisted_platform_resource_ids_only():
    cases = {
        "https://www.douyin.com/video/1?modal_id=123456&ticket=secret": (
            "https://www.douyin.com/video/1?modal_id=123456"
        ),
        "https://www.bilibili.com/video/BV1xx411c7mD?p=2&sid=secret": (
            "https://www.bilibili.com/video/BV1xx411c7mD?p=2"
        ),
        "https://www.facebook.com/watch/?v=123456&password=secret": (
            "https://www.facebook.com/watch/?v=123456"
        ),
        "https://www.youtube.com/playlist?list=PL_abc-123&session=secret": (
            "https://www.youtube.com/playlist?list=PL_abc-123"
        ),
    }

    assert {url: safe_share_url(url) for url in cases} == cases


def test_session_key_is_shared_across_bots_but_not_groups():
    group_a = SimpleNamespace(group_id=100, user_id=1)
    group_b = SimpleNamespace(group_id=200, user_id=1)
    private = SimpleNamespace(user_id=1)

    assert session_key(group_a) == "group:100"
    assert session_key(group_b) == "group:200"
    assert session_key(private) == "private:1"


def test_qq_miniapp_json_card_extracts_structured_qqdocurl():
    from nonebot.adapters.onebot.v11 import Message, MessageSegment

    from pallas_plugin_media_link_parser.links import extract_message_links_detailed

    raw = (
        '{"ver":"1.0.0.19","prompt":"[QQ小程序]知更鸟","app":"com.tencent.miniapp_01",'
        '"meta":{"detail_1":{"appid":"1109937557","title":"哔哩哔哩",'
        '"icon":"https://miniapp.gtimg.cn/icon.jpg",'
        '"preview":"https://qq.ugcimg.cn/preview.jpg",'
        '"url":"m.q.qq.com/a/s/123",'
        '"qqdocurl":"https://b23.tv/S9DodEM?share_source=qq&amp;bbid=abc"}}}'
    )
    message = Message([MessageSegment("json", {"data": raw})])

    result = extract_message_links_detailed(message, plaintext="")

    assert result.links == ["https://b23.tv/S9DodEM?share_source=qq&bbid=abc"]
    assert result.sources == ["json:meta.detail_1.qqdocurl"]
    assert result.has_share_card
    assert result.card_errors == []


def test_share_xml_and_malformed_json_fallback_are_extracted():
    from nonebot.adapters.onebot.v11 import Message, MessageSegment

    from pallas_plugin_media_link_parser.links import extract_message_links_detailed

    xml = '<msg url="https://v.douyin.com/i12345/">分享</msg>'
    result = extract_message_links_detailed(
        Message([MessageSegment("xml", {"data": xml})]),
        plaintext="",
    )
    assert result.links == ["https://v.douyin.com/i12345/"]
    assert result.sources == ["xml"]

    malformed = Message([MessageSegment("json", {"data": "broken https://b23.tv/abc"})])
    fallback = extract_message_links_detailed(malformed, plaintext="")
    assert fallback.links == ["https://b23.tv/abc"]
    assert "json_decode" in fallback.card_errors


def test_bare_bilibili_domains_and_av_ids_are_normalized():
    from pallas_plugin_media_link_parser.links import extract_links, normalize_url

    assert extract_links("看看 b23.tv/S9DodEM，复制打开") == ["https://b23.tv/S9DodEM"]
    assert extract_links("www.bilibili.com/video/BV1xx411c7mD") == [
        "https://www.bilibili.com/video/BV1xx411c7mD"
    ]
    assert extract_links("AV123456") == ["https://www.bilibili.com/video/av123456"]
    assert normalize_url("https%3A%2F%2Fb23.tv%2Fabc") == "https://b23.tv/abc"
    assert normalize_url("https://example.com/a") == ""
