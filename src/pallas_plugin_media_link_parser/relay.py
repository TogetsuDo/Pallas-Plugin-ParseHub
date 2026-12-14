import hashlib
import hmac
import mimetypes
import os
import socket
from pathlib import Path

from aiohttp import web
from nonebot import logger


def detect_public_host() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            host = sock.getsockname()[0]
    except OSError:
        host = ""
    if host and not host.startswith("127."):
        return host
    try:
        host = socket.gethostbyname(socket.gethostname())
    except OSError:
        return "127.0.0.1"
    return host


class FileRelay:
    """按任务目录签名的只读临时文件服务，供 Docker 协议端读取媒体。"""

    def __init__(
        self,
        root: Path,
        *,
        host: str = "0.0.0.0",
        port: int = 21473,
        public_host: str = "",
    ) -> None:
        self.root = root
        self.host = host
        self.port = port
        self.public_host = public_host or detect_public_host()
        self._secret = os.urandom(32)
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None

    def _token(self, task_dir: Path) -> str:
        name = task_dir.name
        digest = hmac.new(self._secret, name.encode(), hashlib.sha256).hexdigest()[:24]
        return f"{name}.{digest}"

    def _task_from_token(self, token: str) -> Path | None:
        name, _, digest = token.partition(".")
        if not name or not digest:
            return None
        expected = hmac.new(self._secret, name.encode(), hashlib.sha256).hexdigest()[:24]
        if not hmac.compare_digest(digest, expected):
            return None
        return self.root / name

    def url_for(self, path: Path, task_dir: Path) -> str:
        relative = path.resolve().relative_to(task_dir.resolve()).as_posix()
        token = self._token(task_dir)
        return f"http://{self.public_host}:{self.port}/parsehub/{token}/{relative}"

    def resolve(self, token: str, name: str) -> Path | None:
        task_dir = self._task_from_token(token)
        if task_dir is None:
            return None
        candidate = (task_dir / name).resolve()
        try:
            candidate.relative_to(task_dir.resolve())
        except ValueError:
            return None
        return candidate if candidate.is_file() else None

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        candidate = self.resolve(
            request.match_info.get("token", ""),
            request.match_info.get("name", ""),
        )
        if candidate is None:
            raise web.HTTPNotFound
        content_type, _ = mimetypes.guess_type(candidate.name)
        return web.FileResponse(
            candidate,
            headers={"Content-Type": content_type or "application/octet-stream"},
        )

    async def start(self) -> None:
        app = web.Application()
        app.router.add_get("/parsehub/{token}/{name:.*}", self._handle)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, self.host, self.port)
        await self._site.start()
        logger.info(
            "ParseHub relay is serving [{}] on [{}:{}]",
            self.root,
            self.public_host,
            self.port,
        )

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
        self._runner = None
        self._site = None
