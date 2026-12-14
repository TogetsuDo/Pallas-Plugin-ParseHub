from pallas_plugin_media_link_parser.cookies import read_platform_cookie


def test_reads_upstream_platform_cookie(tmp_path):
    path = tmp_path / "cookies.toml"
    path.write_text(
        '[cookie]\nbilibili = "SESSDATA=abc"\ndouyin = "ttwid=xyz"\n',
        encoding="utf-8",
    )

    assert read_platform_cookie("bilibili", path=path) == "SESSDATA=abc"
    assert read_platform_cookie("douyin", path=path) == "ttwid=xyz"
    assert read_platform_cookie("xhs", path=path) == ""


def test_missing_or_invalid_cookie_file_is_empty(tmp_path):
    assert read_platform_cookie("bilibili", path=tmp_path / "missing.toml") == ""

    path = tmp_path / "cookies.toml"
    path.write_text("not = [valid", encoding="utf-8")
    assert read_platform_cookie("bilibili", path=path) == ""
