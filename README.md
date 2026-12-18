<p align="center">
  <img src="src/pallas_plugin_media_link_parser/assets/brand-avatar.png" width="220" height="220" alt="媒体链接解析">
</p>

<h1 align="center">媒体链接解析 media_link_parser</h1>

<p align="center">群聊与私聊里出现受支持的分享链接时自动解析，发送信息卡片与媒体；也支持手动解析与统计查看。</p>

<p align="center">
  <img alt="社区插件" src="https://img.shields.io/badge/%E7%A4%BE%E5%8C%BA%E6%8F%92%E4%BB%B6-4B5563">
  <img alt="OneBot v11" src="https://img.shields.io/badge/OneBot-v11-4EA94B">
  <img alt="版本" src="https://img.shields.io/github/v/tag/TogetsuDo/Pallas-Plugin-ParseHub?label=%E7%89%88%E6%9C%AC&color=2563EB">
</p>

当前版本：v0.2.0

需要 Pallas-Bot **4.0.0** 或更高版本，且仅支持 OneBot v11。

## 安装方式

可在控制台插件商店安装，也可按社区插件目录放入 `local/plugins/media_link_parser/`。

安装或更新后重启 Bot，使插件、命令和后台清理任务完成注册。出站网络开关默认关闭；当前部署需在配置或环境变量中启用后才会解析。

启用前请确认 Bot 所在网络已隔离内网访问，或能够接受未校验出站请求的风险：

```dotenv
PARSEHUB_ALLOW_UNVERIFIED_EGRESS=true
```

## 怎么使用

- 在群聊或私聊中直接发送受支持的平台链接、分享文案或裸 BV 号，插件会自动解析，不需要任何命令。
- 先发送一张信息卡片，再按顺序发送图片、视频和正文。
- 多个媒体或长正文会合并成一条转发消息分批发送；协议端不支持合并转发时回退为普通消息。
- 同一条消息最多处理 3 个链接；同一会话内相同链接默认 120 秒内去重。
- QQ 小程序、新闻、音乐分享卡片会优先读取结构化链接字段，并保留原始文本兜底；只有 `appid`、没有链接的小程序无法解析。
- B 站短链会先展开并逐跳校验平台域名；解析失败时回退原链接并有限重试临时网络错误。
- 媒体下载失败或超过限制时，仍会发送信息卡片、正文与原链接，并提示未发送的媒体数量。
- 视频发送被协议端明确拒绝时尝试群文件/私聊文件兜底；发送结果不确定时避免重复发送。
- 手动解析：`牛牛解析 链接或 BV 号`，或引用一条分享卡片/消息后发送 `牛牛解析`。
- 成功率统计：`牛牛解析 统计`，查看今天和近 7 天的解析、下载、发送与去重数据。

支持的平台来自上游 ParseHub，包括 B 站、抖音、小红书、微博、贴吧、知乎、YouTube 等；实际可用性取决于平台解析器、登录态和本地网络。平台与登录态要求见 [ParseHub 上游说明](https://github.com/z-mio/ParseHub/blob/master/README.md)。

## 配置项

可在控制台插件页修改，保存后热重载；也可通过环境变量配置。

| 配置项 | 默认值 | 说明 |
| --- | ---: | --- |
| `parsehub_auto` | `true` | 自动解析总开关 |
| `parsehub_allow_unverified_egress` | `false` | 显式接受未校验的出站网络风险；关闭时完全不解析 |
| `parsehub_dedupe_seconds` | `120` | 同一群或私聊内相同链接的去重秒数，`0` 关闭成功结果去重 |
| `parsehub_concurrency` | `2` | 同时处理的作品数，范围 1–8 |
| `parsehub_timeout` | `180` | 单个作品解析阶段或下载阶段的超时秒数，范围 5–600 |
| `parsehub_parse_retries` | `1` | 解析临时网络错误的额外重试次数，范围 0–3 |
| `parsehub_send_timeout` | `120` | 单次消息、媒体或文件发送超时秒数，范围 5–600 |
| `parsehub_max_file_mb` | `100` | 单个媒体文件的下载上限（MB），范围 1–2048 |
| `parsehub_max_total_mb` | `256` | 单个作品的媒体与封面下载总量上限（MB），范围 1–512 |
| `parsehub_max_media_items` | `20` | 单个作品最多处理的媒体数量，范围 1–100 |
| `parsehub_max_chars` | `3000` | 发送正文的最大字符数 |
| `parsehub_forward_timeout` | `60` | 单次合并转发的请求超时秒数，范围 1–300 |
| `parsehub_proxy` | 空 | 解析和下载使用的代理 |
| `parsehub_cookie` | 空 | 兜底 Cookie；优先读取 ParseHub 的 `cookies.toml` |
| `parsehub_delivery` | `file` | 媒体交付方式：`file` 要求协议端与 Bot 同机可读路径；`http` 使用临时中转服务 |
| `parsehub_relay_host` | 空 | HTTP 中转对外地址；留空自动探测本机地址 |
| `parsehub_relay_port` | `21473` | HTTP 中转监听端口 |

Cookie 和代理不会写入插件数据目录或日志。不要把凭据写进分享链接。

### Cookie

需要登录态的平台会先读取 ParseHub 自己的按平台 Cookie 文件（默认 `~/.config/parsehub/cookies.toml`），没有再使用插件配置里的 `parsehub_cookie` 兜底：

```bash
ph set cookie bilibili
ph set cookie xhs
```

`ph set cookie` 的完整说明和平台支持见 [ParseHub 上游 · 高级用法](https://github.com/z-mio/ParseHub/blob/master/README.md#-高级用法)。

手工编辑时，先创建并打开文件（Bot 以 root 运行时路径是 `/root/.config/parsehub/cookies.toml`）：

```bash
mkdir -p ~/.config/parsehub
nano ~/.config/parsehub/cookies.toml
```

粘贴内容形如：

```toml
[cookie]
bilibili = "SESSDATA=...; bili_jct=..."
douyin = "ttwid=...; sessionid=..."
```

保存后收紧权限：

```bash
chmod 600 ~/.config/parsehub/cookies.toml
```

Cookie 里包含 `"` 或 `\` 时手工转义容易出错，优先使用 `ph set cookie`。

微信视频号需要腾讯元宝（`yuanbao.tencent.com`）登录后的 Cookie：

```bash
ph set cookie weixin_channels
```

需要 Cookie 的平台包括 X、Instagram、Threads、YouTube、B 站、抖音、TikTok、快手、小红书、知乎、豆瓣、微信视频号等，具体以 [ParseHub 上游说明](https://github.com/z-mio/ParseHub/blob/master/README.md) 为准。插件配置里的 `parsehub_cookie` 是所有平台共用的兜底值，多平台建议使用 `cookies.toml`。

Cookie 由 ParseHub 保存在本地 TOML 文件，不写入 PostgreSQL；插件每次解析时读取，修改后不需要重启。

## 排障

| 现象 | 处理 |
| --- | --- |
| 发链接没有任何反应 | 确认 `parsehub_allow_unverified_egress` 和 `parsehub_auto` 均已开启，且链接属于支持的平台；可引用卡片发送 `牛牛解析` 手动重试。 |
| 只有卡片没有媒体 | 媒体可能超过单文件或单作品上限，或下载失败；插件会保留信息卡片与链接并提示未发送数量。 |
| 合并转发变成多条普通消息 | 协议端未实现 `send_group_forward_msg` / `send_private_forward_msg`，插件已自动回退；结果不确定的请求不会重复补发。 |
| 想查看失败情况 | 发送 `牛牛解析 统计` 查看近期解析、下载与发送成功率，或查看 Bot 日志中的 ParseHub 分阶段警告。 |
| 卡片中文显示不完整 | 系统缺少可用中文字体，安装后重启 Bot。 |
| 解析失败并提示网络错误 | 检查代理、Cookie、平台登录态和外网连通性。 |
| 临时文件占用磁盘 | 发送后的任务目录保留 30 分钟；过期文件启动时清理并每 5 分钟重试。 |

## 实现

源码位置：

- 插件入口：[`src/pallas_plugin_media_link_parser/__init__.py`](./src/pallas_plugin_media_link_parser/__init__.py)
- 配置定义：[`src/pallas_plugin_media_link_parser/config.py`](./src/pallas_plugin_media_link_parser/config.py)
- 解析与下载：[`src/pallas_plugin_media_link_parser/service.py`](./src/pallas_plugin_media_link_parser/service.py)
- 卡片与发送：[`src/pallas_plugin_media_link_parser/card/`](./src/pallas_plugin_media_link_parser/card/)、[`delivery.py`](./src/pallas_plugin_media_link_parser/delivery.py)
- 链接识别、短链展开与去重：[`links.py`](./src/pallas_plugin_media_link_parser/links.py)、[`resolve.py`](./src/pallas_plugin_media_link_parser/resolve.py)、[`dedupe.py`](./src/pallas_plugin_media_link_parser/dedupe.py)
- 命令与统计：[`commands.py`](./src/pallas_plugin_media_link_parser/commands.py)、[`stats.py`](./src/pallas_plugin_media_link_parser/stats.py)

实现要点：

- 解析能力来自 [z-mio/ParseHub](https://github.com/z-mio/ParseHub)，本插件不内置平台解析代码。
- 只向已知平台域名的链接交给 ParseHub；媒体地址和下载结果路径会再校验。
- 卡片复用参考插件的版式：封面铺满、渐变遮罩、平台 logo、标题与类型/时长信息。
- 协议端运行在 Docker 等隔离环境时，将 `parsehub_delivery` 设为 `http`；插件只对当前任务目录提供带签名的临时下载地址，协议端需能访问 `parsehub_relay_host:parsehub_relay_port`。
- 去重使用插件数据目录中的 SQLite，协调同机共享该目录的多个进程。
- 下载文件位于 `data/media_link_parser/tmp/`，异常和取消会立即清理，发送后的文件保留 30 分钟供协议端读取。

## 更新日志

版本变更见 [`CHANGELOG.md`](./CHANGELOG.md)；也可在控制台插件商店弹窗的「更新日志」分栏查看。

## 相关链接

- [Pallas 社区插件作者指南](https://pallasbot.github.io/Pallas-Bot-Docs/guide/community-plugin-author)
- [Pallas 社区插件商店](https://pallasbot.github.io/Pallas-Bot-Docs/guide/community-plugin-store)
- [上游 ParseHub](https://github.com/z-mio/ParseHub)

## 致谢

- [nonebot-plugin-parsehub](https://github.com/ByteColtX/nonebot-plugin-parsehub)：信息卡片的版式、字体与平台 logo 实现参考，MIT 许可。
- [ParseHub](https://github.com/z-mio/ParseHub)：社交媒体链接解析与媒体下载能力。
- 感谢 ByteColtX 与 z-mio 的开源工作。

## 许可

本插件使用 MIT 许可证。ParseHub 为独立上游项目，也使用 MIT 许可证。
