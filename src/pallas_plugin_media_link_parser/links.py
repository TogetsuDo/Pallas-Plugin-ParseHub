import hashlib
import ipaddress
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ALLOWED_HOSTS = frozenset(
    {
        "b23.tv",
        "bilibili.com",
        "bilibili.tv",
        "bili2233.cn",
        "coolapk.com",
        "douban.com",
        "douc.cc",
        "douyin.com",
        "facebook.com",
        "fixupx.com",
        "h5.pipix.com",
        "instagram.com",
        "izuiyou.com",
        "jandan.net",
        "kuaishou.com",
        "medium.com",
        "rednote.com",
        "snapchat.com",
        "threads.com",
        "tieba.baidu.com",
        "tiktok.com",
        "toutiao.com",
        "twitter.com",
        "weibo.cn",
        "weibo.com",
        "weixin.qq.com",
        "xiaochuankeji.cn",
        "xiaoheihe.cn",
        "xiaohongshu.com",
        "xhslink.cn",
        "xhslink.com",
        "x.com",
        "youtu.be",
        "youtube.com",
        "zhihu.com",
    }
)

_URL_PATTERN = re.compile(
    r"https?://[^\s<>{}\"'，。、；：！？]+",
    re.IGNORECASE,
)
_BV_PATTERN = re.compile(r"\bBV[0-9A-Za-z]{10}\b", re.IGNORECASE)
_TRAILING = ".,!?;:，。！？、；：）》】\"'"
_SECRET_QUERY_PARTS = ("auth", "code", "cookie", "key", "secret", "sign", "token")
_TRACKING_QUERY_KEYS = frozenset({"from", "share_source", "spm", "timestamp"})
_BLOCKED_SUFFIXES = (".internal", ".localhost", ".local", ".test", ".invalid")
_SHARE_QUERY_KEYS = {
    "youtube.com": frozenset({"v", "list", "index"}),
    "facebook.com": frozenset({"v"}),
    "douyin.com": frozenset({"modal_id"}),
    "bilibili.com": frozenset({"p"}),
    "weixin.qq.com": frozenset({"id"}),
    "zuiyou.com": frozenset({"pid"}),
    "weibo.com": frozenset({"fid"}),
    "weibo.cn": frozenset({"fid"}),
}
_SAFE_SHARE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")


def _sensitive_query_key(key: str) -> bool:
    lowered = key.lower()
    return any(part in lowered for part in _SECRET_QUERY_PARTS)


def _parts(url: str):
    try:
        parsed = urlsplit(url.strip())
        host = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except ValueError:
        return None
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or port is not None
        and port != (443 if parsed.scheme.lower() == "https" else 80)
    ):
        return None
    return parsed, host


def is_safe_link(url: str) -> bool:
    """仅允许 ParseHub 支持的平台域名，避免把任意 URL 交给解析器。"""
    parts = _parts(url)
    if parts is None:
        return False
    _, host = parts
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return any(host == domain or host.endswith(f".{domain}") for domain in ALLOWED_HOSTS)
    return False


def is_safe_media_url(url: str, *, allow_http: bool = False) -> bool:
    """拒绝非 HTTPS（或显式允许 HTTP）、用户信息、IP 字面量和明显的本机/内部媒体地址。"""
    parts = _parts(url)
    if parts is None:
        return False
    parsed, host = parts
    schemes = {"http", "https"} if allow_http else {"https"}
    if parsed.scheme.lower() not in schemes or host.endswith(_BLOCKED_SUFFIXES) or "." not in host:
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return True


def safe_share_url(url: str) -> str:
    """移除分享卡片中的查询参数，仅保留平台所需的公开资源 ID。"""
    if not is_safe_link(url):
        return ""
    parsed, host = _parts(url)
    allowed = next(
        (
            keys
            for domain, keys in _SHARE_QUERY_KEYS.items()
            if host == domain or host.endswith(f".{domain}")
        ),
        frozenset(),
    )
    youtube = host == "youtube.com" or host.endswith(".youtube.com")
    query = []
    seen = set()
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        if key not in allowed or key in seen:
            continue
        if key == "v" and youtube:
            valid = re.fullmatch(r"[A-Za-z0-9_-]{11}", value) is not None
        elif key in {"p", "index"}:
            valid = value.isdecimal() and len(value) <= 8
        else:
            valid = _SAFE_SHARE_ID.fullmatch(value) is not None
        if valid:
            query.append((key, value))
            seen.add(key)
    return urlunsplit(
        (
            parsed.scheme.lower(),
            parsed.netloc,
            parsed.path,
            urlencode(query, doseq=True),
            "",
        )
    )


def extract_links(text: str, *, limit: int = 3) -> list[str]:
    """从消息正文中提取去重后的受支持 URL 与裸 B 站 BV 号。"""
    if limit <= 0:
        return []
    found: list[tuple[int, str]] = []
    spans: list[tuple[int, int]] = []
    for match in _URL_PATTERN.finditer(text or ""):
        spans.append(match.span())
        url = match.group().rstrip(_TRAILING)
        while url.endswith(")") and url.count(")") > url.count("("):
            url = url[:-1]
        if is_safe_link(url):
            found.append((match.start(), url))
    for match in _BV_PATTERN.finditer(text or ""):
        if any(start <= match.start() < end for start, end in spans):
            continue
        found.append((match.start(), f"https://www.bilibili.com/video/{match.group()}"))

    urls: list[str] = []
    for _, url in sorted(found):
        if url not in urls:
            urls.append(url)
            if len(urls) == limit:
                break
    return urls


def extract_event_links(event: object, *, limit: int = 3) -> list[str]:
    """从消息纯文本和 OneBot 分享 JSON/XML 段中提取链接。"""
    parts = [str(getattr(event, "get_plaintext", lambda: "")() or "")]
    message = getattr(event, "get_message", lambda: ())()
    for segment in message:
        if getattr(segment, "type", "") not in {"json", "xml"}:
            continue
        raw = str(getattr(segment, "data", {}).get("data", "") or "")
        parts.append(raw.replace("\\/", "/").replace("\\u0026", "&"))
    return extract_links("\n".join(parts), limit=limit)


def content_key(url: str) -> str:
    """生成不含原始链接或查询凭据的进程内去重键。"""
    parts = _parts(url)
    if parts is None:
        return hashlib.sha256(url.encode("utf-8", errors="replace")).hexdigest()
    parsed, host = parts
    query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if not _sensitive_query_key(key)
        and key.lower() not in _TRACKING_QUERY_KEYS
        and not key.lower().startswith("utm_")
    ]
    normalized = urlunsplit(
        (
            parsed.scheme.lower(),
            host,
            parsed.path.rstrip("/"),
            urlencode(sorted(query), doseq=True),
            "",
        )
    )
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def session_key(event: object) -> str:
    """群会话按群号去重、私聊按用户号去重，不把 Bot ID 纳入键。"""
    group_id = getattr(event, "group_id", None)
    if group_id is not None:
        return f"group:{group_id}"
    user_id = getattr(event, "user_id", None)
    if user_id is None:
        user_id = getattr(event, "get_user_id")()
    return f"private:{user_id}"
