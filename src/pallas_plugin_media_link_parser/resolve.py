import html
from urllib.parse import urljoin, urlsplit

import httpx
from nonebot import logger

from .links import is_safe_link, is_short_link, normalize_url

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
)


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


async def expand_short_link(
    url: str,
    *,
    proxy: str | None = None,
    timeout: float = 15.0,
    max_hops: int = 5,
) -> str:
    """逐跳校验白名单域名后展开短链；失败时返回空字符串。"""
    current = normalize_url(url)
    if not current or not is_short_link(current):
        return ""
    redirected = False
    try:
        async with httpx.AsyncClient(
            follow_redirects=False,
            timeout=timeout,
            headers={"User-Agent": _USER_AGENT},
            proxy=proxy or None,
        ) as client:
            for _ in range(max_hops):
                async with client.stream("GET", current) as response:
                    location = response.headers.get("location")
                    if response.is_redirect and location:
                        candidate = urljoin(current, html.unescape(location.strip()))
                        if not is_safe_link(candidate):
                            return ""
                        current = candidate
                        redirected = True
                        continue
                    if response.status_code < 400:
                        return current if redirected else ""
                    return ""
    except Exception as exc:
        logger.debug(
            "ParseHub short link expansion failed for [{}] [{}]",
            _host(url),
            type(exc).__name__,
        )
    return ""
