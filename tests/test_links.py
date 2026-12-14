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
