from pathlib import Path

from pallas_plugin_media_link_parser.relay import FileRelay


def make_relay(tmp_path: Path) -> tuple[FileRelay, Path]:
    task = tmp_path / "task-test"
    task.mkdir()
    return FileRelay(tmp_path, public_host="10.0.0.5", port=21473), task


def test_relay_url_is_signed_and_resolvable(tmp_path):
    relay, task = make_relay(tmp_path)
    media = task / "media.mp4"
    media.write_bytes(b"data")

    url = relay.url_for(media, task)
    token = url.split("/")[4]

    assert url == f"http://10.0.0.5:21473/parsehub/{token}/media.mp4"
    assert relay.resolve(token, "media.mp4") == media
    assert relay.resolve(token + "x", "media.mp4") is None


def test_relay_rejects_paths_outside_task(tmp_path):
    relay, task = make_relay(tmp_path)
    outside = tmp_path / "secret.txt"
    outside.write_text("secret", encoding="utf-8")
    media = task / "media.mp4"
    media.write_bytes(b"data")

    token = relay.url_for(media, task).split("/")[4]

    assert relay.resolve(token, "../secret.txt") is None
    assert relay.resolve(token, "missing.mp4") is None
