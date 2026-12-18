import httpx
import pytest

from pallas_plugin_media_link_parser import resolve


@pytest.mark.asyncio
async def test_short_link_follows_allowed_redirect(monkeypatch):
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        if str(request.url) == "https://b23.tv/abc":
            return httpx.Response(
                302,
                headers={"Location": "https://www.bilibili.com/video/BV1xx411c7mD"},
            )
        return httpx.Response(200, content=b"ok")

    real_client = httpx.AsyncClient

    def fake_client(**kwargs):
        return real_client(
            transport=httpx.MockTransport(handler),
            follow_redirects=False,
            timeout=kwargs.get("timeout"),
        )

    monkeypatch.setattr(resolve.httpx, "AsyncClient", fake_client)

    assert (
        await resolve.expand_short_link("https://b23.tv/abc")
        == "https://www.bilibili.com/video/BV1xx411c7mD"
    )
    assert requests == ["https://b23.tv/abc", "https://www.bilibili.com/video/BV1xx411c7mD"]


@pytest.mark.asyncio
async def test_short_link_rejects_redirect_outside_allowed_hosts(monkeypatch):
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(302, headers={"Location": "http://127.0.0.1/private"})

    real_client = httpx.AsyncClient

    def fake_client(**kwargs):
        return real_client(
            transport=httpx.MockTransport(handler),
            follow_redirects=False,
            timeout=kwargs.get("timeout"),
        )

    monkeypatch.setattr(resolve.httpx, "AsyncClient", fake_client)

    assert await resolve.expand_short_link("https://b23.tv/abc") == ""
    assert requests == ["https://b23.tv/abc"]


@pytest.mark.asyncio
async def test_non_short_link_is_not_requested(monkeypatch):
    async def fail_client(**kwargs):
        raise AssertionError("non-short links must not trigger expansion")

    monkeypatch.setattr(resolve.httpx, "AsyncClient", fail_client)
    assert await resolve.expand_short_link("https://www.bilibili.com/video/BV1xx411c7mD") == ""
