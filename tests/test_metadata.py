from pallas_plugin_media_link_parser import __plugin_meta__


def test_plugin_is_passive_and_onebot_v11_only():
    assert __plugin_meta__.supported_adapters == {"~onebot.v11"}
    assert "自动解析" in __plugin_meta__.usage
    assert "小程序" in __plugin_meta__.usage
    assert "无需命令" in __plugin_meta__.description
    assert __plugin_meta__.extra["version"] == "0.1.0"
    assert "command_permissions" not in __plugin_meta__.extra
    assert "menu_data" not in __plugin_meta__.extra
    assert __plugin_meta__.extra["ingress_route"] == {
        "lane": "remote",
        "passive": True,
    }
