import hashlib
import html
import ipaddress
import json
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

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

SHORT_LINK_HOSTS = frozenset(
    {
        "b23.tv",
        "bili2233.cn",
        "bili2233.com",
        "douc.cc",
        "v.douyin.com",
        "xhslink.cn",
        "xhslink.com",
    }
)

_URL_PATTERN = re.compile(
    r"https?://[^\s<>{}\"'，。、；：！？]+",
    re.IGNORECASE,
)
_BARE_URL_PATTERN = re.compile(
    r"(?<![\w@.])(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}(?::\d+)?(?:/[^\s<>{}\"'，。、；：！？]*)?",
    re.IGNORECASE,
)
_BV_PATTERN = re.compile(r"\bBV[0-9A-Za-z]{10}\b", re.IGNORECASE)
_AV_PATTERN = re.compile(r"(?<![0-9A-Za-z])av(\d{6,})(?![0-9A-Za-z])", re.IGNORECASE)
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
_CARD_STRING_KEYS = frozenset({"qqdocurl", "jumpurl", "jump_url", "url"})
_CARD_PRIORITY_PATHS = (
    (("meta", "detail_1", "qqdocurl"), "json:meta.detail_1.qqdocurl"),
    (("meta", "news", "jumpUrl"), "json:meta.news.jumpUrl"),
    (("meta", "music", "jumpUrl"), "json:meta.music.jumpUrl"),
)


@dataclass
class LinkExtraction:
    entries: list[tuple[str, str]] = field(default_factory=list)
    has_share_card: bool = False
    card_errors: list[str] = field(default_factory=list)

    @property
    def links(self) -> list[str]:
        return [url for url, _ in self.entries]

    @property
    def sources(self) -> list[str]:
        return list(dict.fromkeys(source for _, source in self.entries))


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


def is_short_link(url: str) -> bool:
    parts = _parts(url)
    if parts is None:
        return False
    _, host = parts
    return any(host == domain or host.endswith(f".{domain}") for domain in SHORT_LINK_HOSTS)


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


def _strip_url(url: str) -> str:
    value = html.unescape(url.strip())
    value = value.rstrip(_TRAILING)
    while value.endswith(")") and value.count(")") > value.count("("):
        value = value[:-1].rstrip(_TRAILING)
    return value


def normalize_url(url: str) -> str:
    """清理卡片转义、补全协议并校验平台域名，返回可安全解析的链接。"""
    value = _strip_url(str(url or ""))
    if not value:
        return ""
    if re.match(r"^https?%3a", value, re.IGNORECASE):
        value = _strip_url(unquote(value))
    if value.startswith("//"):
        value = "https:" + value
    elif not re.match(r"^https?://", value, re.IGNORECASE):
        value = "https://" + value
    return value if is_safe_link(value) else ""


def _add_text_links(
    text: str,
    source: str,
    found: list[tuple[int, str, str]],
) -> None:
    decoded = html.unescape(text or "")
    seen_spans: list[tuple[int, int]] = []
    for match in _URL_PATTERN.finditer(decoded):
        seen_spans.append(match.span())
        url = normalize_url(match.group())
        if url:
            found.append((match.start(), url, source))
    for match in _BARE_URL_PATTERN.finditer(decoded):
        start, end = match.span()
        if any(start < span_end and end > span_start for span_start, span_end in seen_spans):
            continue
        url = normalize_url(match.group())
        if url:
            found.append((start, url, source))
            seen_spans.append((start, end))
    for match in _BV_PATTERN.finditer(decoded):
        if any(start <= match.start() < end for start, end in seen_spans):
            continue
        found.append(
            (
                match.start(),
                f"https://www.bilibili.com/video/{match.group()}",
                source,
            )
        )
    for match in _AV_PATTERN.finditer(decoded):
        if any(start <= match.start() < end for start, end in seen_spans):
            continue
        found.append(
            (
                match.start(),
                f"https://www.bilibili.com/video/av{match.group(1)}",
                source,
            )
        )


def _ordered_links(
    found: list[tuple[int, str, str]],
    *,
    limit: int,
) -> list[tuple[str, str]]:
    if limit <= 0:
        return []
    entries: list[tuple[str, str]] = []
    seen: set[str] = set()
    for _, url, source in sorted(found, key=lambda item: item[0]):
        if url in seen:
            continue
        entries.append((url, source))
        seen.add(url)
        if len(entries) == limit:
            break
    return entries


def extract_links_with_sources(
    text: str, *, limit: int = 3, source: str = "text"
) -> list[tuple[str, str]]:
    found: list[tuple[int, str, str]] = []
    _add_text_links(text, source, found)
    return _ordered_links(found, limit=limit)


def extract_links(text: str, *, limit: int = 3) -> list[str]:
    """从消息正文中提取去重后的受支持 URL、裸 B 站 BV 号与 AV 号。"""
    return [url for url, _ in extract_links_with_sources(text, limit=limit)]


def _dig(obj: object, keys: tuple[str, ...]):
    current = obj
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _find_card_links(parsed: dict, *, limit: int = 3) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    visited_values: set[str] = set()

    def add_candidate(source: str, value: object) -> None:
        if not isinstance(value, str) or not value.strip() or value in visited_values:
            return
        visited_values.add(value)
        for url, _ in extract_links_with_sources(value, source=source, limit=limit):
            if url not in {existing for existing, _ in entries}:
                entries.append((url, source))

    for keys, source in _CARD_PRIORITY_PATHS:
        add_candidate(source, _dig(parsed, keys))

    def walk(value: object, path: tuple[str, ...]) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                child_path = (*path, str(key))
                if str(key).lower() in _CARD_STRING_KEYS and isinstance(child, str):
                    add_candidate("json:" + ".".join(child_path), child)
                walk(child, child_path)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, (*path, str(index)))

    walk(parsed, ())
    return entries[:limit]


def _decode_share_json(raw: str) -> dict | None:
    text = html.unescape(raw.strip())
    if not text:
        return None
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def extract_message_links_detailed(
    message: object,
    *,
    plaintext: str | None = None,
    limit: int = 3,
) -> LinkExtraction:
    result = LinkExtraction()
    found: list[tuple[int, str, str]] = []

    if plaintext is None:
        plaintext_fn = getattr(message, "extract_plain_text", None)
        plaintext = str(plaintext_fn() if callable(plaintext_fn) else "")
    _add_text_links(plaintext, "text", found)

    try:
        segments = list(message)  # type: ignore[arg-type]
    except TypeError:
        segments = []
    for segment in segments:
        segment_type = getattr(segment, "type", "")
        if segment_type not in {"json", "xml"}:
            continue
        data = getattr(segment, "data", None) or {}
        raw = data.get("data") if isinstance(data, dict) else None
        if raw is None and isinstance(data, dict):
            raw = data.get("raw")
        if not raw:
            continue
        result.has_share_card = True
        if isinstance(raw, (dict, list)):
            raw_text = json.dumps(raw, ensure_ascii=False)
        else:
            raw_text = str(raw)

        if segment_type == "json":
            parsed = _decode_share_json(raw_text)
            if parsed is None:
                result.card_errors.append("json_decode")
                before = len(found)
                _add_text_links(raw_text, "json:raw", found)
                if len(found) == before:
                    result.card_errors.append("json_no_link")
                continue
            before = len(found)
            base = max((index for index, _, _ in found), default=-1) + 1
            for offset, (url, source) in enumerate(_find_card_links(parsed, limit=limit)):
                found.append((base + offset, url, source))
            if len(found) == before:
                _add_text_links(raw_text, "json:raw", found)
            if len(found) == before:
                result.card_errors.append("json_no_link")
        else:
            before = len(found)
            _add_text_links(raw_text, "xml", found)
            if len(found) == before:
                result.card_errors.append("xml_no_link")

    result.entries = _ordered_links(found, limit=limit)
    return result


def extract_event_links_detailed(event: object, *, limit: int = 3) -> LinkExtraction:
    """从消息纯文本和 OneBot 分享 JSON/XML 段中提取链接及来源。"""
    plaintext_fn = getattr(event, "get_plaintext", None)
    plaintext = str(plaintext_fn() if callable(plaintext_fn) else "")
    message_fn = getattr(event, "get_message", None)
    if callable(message_fn):
        message = message_fn()
    else:
        message = getattr(event, "message", None)
    if message is None:
        return LinkExtraction(entries=extract_links_with_sources(plaintext, limit=limit))
    return extract_message_links_detailed(message, plaintext=plaintext, limit=limit)


def extract_event_links(event: object, *, limit: int = 3) -> list[str]:
    return extract_event_links_detailed(event, limit=limit).links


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
