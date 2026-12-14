import tomllib
from pathlib import Path


def upstream_cookie_path() -> Path | None:
    try:
        from parsehub.cli_config import default_cookie_path
    except Exception:
        return None
    try:
        return Path(default_cookie_path())
    except Exception:
        return None


def read_platform_cookie(platform_id: str, *, path: Path | None = None) -> str:
    """读取 ParseHub 的按平台 Cookie；没有配置时返回空串。"""
    target = path or upstream_cookie_path()
    if target is None or not target.is_file():
        return ""
    try:
        data = tomllib.loads(target.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return ""
    cookies = data.get("cookie")
    if not isinstance(cookies, dict):
        return ""
    value = cookies.get(platform_id)
    return str(value) if value else ""
