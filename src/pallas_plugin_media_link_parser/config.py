from typing import Literal

from pallas.api.config import install_hot_reload_config, plugin_config_proxy
from pydantic import BaseModel, Field, SecretStr


class Config(BaseModel, extra="ignore"):
    """被动解析配置；默认群聊和私聊均开启。"""

    parsehub_auto: bool = Field(default=True, description="自动解析总开关。")
    parsehub_allow_unverified_egress: bool = Field(
        default=False,
        description="显式接受未校验的出站网络风险；关闭时完全不解析。",
    )
    parsehub_dedupe_seconds: int = Field(
        default=120,
        ge=0,
        le=3600,
        description="同一群或私聊内相同链接的去重秒数；0 表示不按成功结果去重。",
    )
    parsehub_concurrency: int = Field(default=2, ge=1, le=8, description="同时处理的作品数。")
    parsehub_timeout: int = Field(
        default=180, ge=5, le=600, description="单个作品解析阶段或下载阶段的超时秒数。"
    )
    parsehub_parse_retries: int = Field(
        default=1, ge=0, le=3, description="解析遇到临时网络错误时的额外重试次数。"
    )
    parsehub_send_timeout: int = Field(
        default=120, ge=5, le=600, description="单次消息、媒体或文件发送的超时秒数。"
    )
    parsehub_max_file_mb: int = Field(
        default=100, ge=1, le=2048, description="单个媒体文件的下载上限（MB）。"
    )
    parsehub_max_total_mb: int = Field(
        default=256, ge=1, le=512, description="单个作品的媒体与封面下载总量上限（MB）。"
    )
    parsehub_max_media_items: int = Field(
        default=20, ge=1, le=100, description="单个作品最多处理的媒体数量。"
    )
    parsehub_max_chars: int = Field(
        default=3000, ge=1, le=10000, description="发送正文的最大字符数。"
    )
    parsehub_forward_timeout: int = Field(
        default=60, ge=1, le=300, description="单次合并转发的请求超时秒数。"
    )
    parsehub_proxy: SecretStr = Field(
        default=SecretStr(""), description="解析和下载使用的代理；留空表示直连。"
    )
    parsehub_cookie: SecretStr = Field(
        default=SecretStr(""),
        description="兜底 Cookie；优先读取 ParseHub 的 cookies.toml（按平台）。",
    )
    parsehub_delivery: Literal["file", "http"] = Field(
        default="file",
        description="媒体交给协议端的方式：file 要求同机文件系统；http 通过临时中转服务。",
    )
    parsehub_relay_host: str = Field(
        default="", description="HTTP 中转对外地址；留空自动探测本机地址。"
    )
    parsehub_relay_port: int = Field(
        default=21473, ge=1, le=65535, description="HTTP 中转监听端口。"
    )


plugin_webui = install_hot_reload_config(Config, config_module=__name__)
get_config = plugin_webui.get
plugin_config = plugin_config_proxy(get_config)
