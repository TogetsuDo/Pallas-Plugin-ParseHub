import ast
from pathlib import Path

from pallas_plugin_media_link_parser import __plugin_meta__


def test_plugin_is_auto_and_command_enabled_for_onebot_v11():
    assert __plugin_meta__.supported_adapters == {"~onebot.v11"}
    assert "自动解析" in __plugin_meta__.usage
    assert "小程序" in __plugin_meta__.usage
    assert "无需命令" in __plugin_meta__.usage
    assert "牛牛解析" in __plugin_meta__.usage
    assert __plugin_meta__.extra["version"] == "0.2.0"
    assert __plugin_meta__.extra["command_permissions"]
    assert __plugin_meta__.extra["menu_data"]
    assert __plugin_meta__.extra["ingress_route"] == {
        "lane": "remote",
        "passive": True,
    }


def test_plugin_version_is_a_static_string():
    source = (
        Path(__file__).parents[1] / "src/pallas_plugin_media_link_parser/__init__.py"
    ).read_text(encoding="utf-8")
    module = ast.parse(source)
    metadata = next(
        statement.value
        for statement in module.body
        if isinstance(statement, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "__plugin_meta__"
            for target in statement.targets
        )
    )
    extra = next(keyword.value for keyword in metadata.keywords if keyword.arg == "extra")
    version = next(
        value
        for key, value in zip(extra.keys, extra.values)
        if isinstance(key, ast.Constant) and key.value == "version"
    )

    assert isinstance(version, ast.Constant)
    assert version.value == __plugin_meta__.extra["version"]
