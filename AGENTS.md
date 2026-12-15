# AGENTS.md

## 项目

- **名称**：媒体链接解析 media_link_parser
- **类型**：Pallas-Bot 4.0 社区插件（NoneBot 插件包）
- **插件 ID**：`media_link_parser`（与安装目录 `local/plugins/media_link_parser/` 一致）
- **依赖**：运行时依赖 [Pallas-Bot](https://github.com/PallasBot/Pallas-Bot) `>=4.0`

## 目录

`src/pallas_plugin_media_link_parser/` 为包源码，仓库根为插件包；`pyproject.toml` 声明运行时版本与测试配置。

## 约定

- **仅允许 `pallas.api.*`**（社区插件 L1 规则）：勿 import `pallas.core.*` / `pallas.console.*` / `pallas.product.*` / `src.*`。
- 在本体仓校验：`uv run python tools/community_plugin_author.py check <本仓路径> --profile L1`。
- 测试：`uv run pytest tests/ -q`；格式检查以 `pyproject.toml` 的 Ruff 配置为准。
- **版本与更新日志**：遵循[语义化版本](https://semver.org/lang/zh-CN/)；维护 `CHANGELOG.md`（[Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)），日常改动记入 `## [Unreleased]`，发版时归档到 `## [X.Y.Z]` 并随本次功能/修复提交（不单独创建 `chore(release)` 提交）；同步 `pyproject.toml` 的 `[project].version`、`__init__.py` 的 `extra["version"]`、`community-index.entry.json` 的 `version` 与 CHANGELOG 顶部版本。
- **发版**：无 PyPI；在 `main` 上打签名 annotated tag `vX.Y.Z`（message 用提交标题）并 push `main` + tag。商店展示版本由官方版本快照（`results/latest-releases.json`）自动发现，无需为版本展示逐次提交索引 PR；仅快照未通过/不可用、私有索引或修改条目元数据时，才手工更新 [community-plugin-index](https://github.com/PallasBot/community-plugin-index) 并提 PR。
- 本地手动副本（`local/plugins/media_link_parser/`）发版后用 `git archive --format=tar HEAD | tar -x -C local/plugins/media_link_parser/` 覆盖源码，确认 diff 后重启 Bot；改源码不重启不生效。

详见 [社区插件开发者指南](https://github.com/PallasBot/Pallas-Bot/blob/dev/docs/guide/community-plugin-author.md)。
