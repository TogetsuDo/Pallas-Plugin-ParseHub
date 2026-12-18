from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote, urlsplit

import pytest
from PIL import Image

from pallas_plugin_media_link_parser.config import Config
from pallas_plugin_media_link_parser.delivery import deliver_result
from pallas_plugin_media_link_parser.paths import (
    STALE_AFTER_SECONDS,
    UNCERTAIN_DELIVERY_MARKER,
    cleanup_stale_task_dirs,
)


class FakeBot:
    self_id = "9001"

    def __init__(self):
        self.sent = []
        self.calls = []

    async def send(self, event, message, **kwargs):
        self.sent.append((event, message))

    async def call_api(self, api, **kwargs):
        self.calls.append((api, kwargs))


def make_event(*, group_id=None):
    return SimpleNamespace(group_id=group_id, user_id=7)


def make_parsed(content):
    return SimpleNamespace(
        title="来源标题",
        content=content,
        raw_url="https://www.bilibili.com/video/BV1xx411c7mD",
        platform=SimpleNamespace(display_name="哔哩哔哩", id="bilibili"),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("event", "api"),
    [
        (make_event(group_id=100), "send_group_forward_msg"),
        (make_event(), "send_private_forward_msg"),
    ],
)
async def test_long_body_and_multiple_media_use_one_forward(event, api, tmp_path):
    bot = FakeBot()
    image = tmp_path / "image.jpg"
    video = tmp_path / "video.mp4"
    Image.new("RGB", (320, 240), (30, 90, 150)).save(image)
    video.write_bytes(b"video")
    files = [image, video]
    target_key, target_id = (
        ("group_id", event.group_id) if event.group_id is not None else ("user_id", event.user_id)
    )

    await deliver_result(
        bot,
        event,
        make_parsed("很长的正文。" * 80),
        files,
        Config(),
        tmp_path,
    )

    forward = next(kwargs for name, kwargs in bot.calls if name == api)
    assert forward[target_key] == target_id
    assert forward["_timeout"] == Config().parsehub_forward_timeout
    nodes = forward["messages"]
    assert len(nodes) == 3
    assert all(node["type"] == "node" for node in nodes)
    assert all(node["data"]["uin"] == bot.self_id for node in nodes)
    assert all(node["data"]["name"] == "ParseHub" for node in nodes)
    assert nodes[0]["data"]["content"] == [{"type": "text", "data": {"text": "很长的正文。" * 80}}]
    assert [
        (
            node["data"]["content"][0]["type"],
            node["data"]["content"][0]["data"]["file"],
        )
        for node in nodes[1:]
    ] == [("image", image.resolve().as_uri()), ("video", video.resolve().as_uri())]
    assert not any(
        segment.type in {"image", "video"}
        and Path(str(segment.data["file"])).name in {"image.jpg", "video.mp4"}
        for _, message in bot.sent
        for segment in message
    )


@pytest.mark.asyncio
async def test_today_card_is_a_real_jpeg_image_before_media(tmp_path):
    event = make_event(group_id=100)
    image = tmp_path / "single.png"
    Image.new("RGB", (320, 240), (180, 80, 40)).save(image)
    bot = FakeBot()

    await deliver_result(bot, event, make_parsed("正文"), [image], Config(), tmp_path)

    card = bot.sent[0][1][0]
    assert card.type == "image"
    card_path = Path(unquote(urlsplit(card.data["file"]).path))
    assert card_path.name == "card.jpg"
    assert card_path.read_bytes().startswith(b"\xff\xd8")


@pytest.mark.asyncio
async def test_skipped_downloads_are_reported_to_the_conversation(tmp_path):
    image = tmp_path / "single.png"
    Image.new("RGB", (320, 240), (180, 80, 40)).save(image)
    bot = FakeBot()

    await deliver_result(
        bot,
        make_event(group_id=100),
        make_parsed("正文"),
        [image],
        Config(),
        tmp_path,
        skipped_downloads=2,
    )

    assert any("2 个媒体未发送" in str(message) for _, message in bot.sent)


@pytest.mark.asyncio
async def test_live_photo_companion_is_not_clipped_by_media_item_limit(tmp_path):
    image = tmp_path / "live.jpg"
    video = tmp_path / "live.mp4"
    Image.new("RGB", (320, 240), (40, 140, 80)).save(image)
    video.write_bytes(b"video")
    bot = FakeBot()

    await deliver_result(
        bot,
        make_event(group_id=100),
        make_parsed("正文"),
        [image, video],
        Config(parsehub_max_media_items=1),
        tmp_path,
    )

    forwards = [kwargs["messages"] for api, kwargs in bot.calls if api == "send_group_forward_msg"]
    assert [
        (
            node["data"]["content"][0]["type"],
            Path(unquote(urlsplit(node["data"]["content"][0]["data"]["file"]).path)).name,
        )
        for node in forwards[0][1:]
    ] == [("image", "live.jpg"), ("video", "live.mp4")]


@pytest.mark.asyncio
async def test_long_body_and_many_media_are_batched_together(tmp_path):
    bot = FakeBot()
    files = []
    for index in range(22):
        path = tmp_path / f"image-{index}.jpg"
        Image.new("RGB", (32, 32), (index, 90, 150)).save(path)
        files.append(path)

    await deliver_result(
        bot,
        make_event(group_id=100),
        make_parsed("正文。" * 100),
        files,
        Config(parsehub_max_media_items=100),
        tmp_path,
    )

    forwards = [kwargs["messages"] for api, kwargs in bot.calls if api == "send_group_forward_msg"]
    assert [len(nodes) for nodes in forwards] == [21, 2]
    assert forwards[0][0]["data"]["content"][0]["type"] == "text"
    assert (
        sum(node["data"]["content"][0]["type"] == "image" for nodes in forwards for node in nodes)
        == 22
    )
    assert all(
        node["data"]["content"][0]["data"]["file"].startswith("file://")
        for nodes in forwards
        for node in nodes
        if node["data"]["content"][0]["type"] == "image"
    )
    assert all(node["data"]["content"][0]["type"] == "image" for node in forwards[1])
    assert not any(
        segment.type == "image" and Path(str(segment.data["file"])).name != "card.jpg"
        for _, message in bot.sent
        for segment in message
    )


@pytest.mark.parametrize(
    ("event", "api", "target"),
    [
        (make_event(group_id=100), "send_group_forward_msg", 100),
        (make_event(), "send_private_forward_msg", 7),
    ],
)
@pytest.mark.asyncio
async def test_failed_forward_falls_back_and_retains_files_until_stale_cleanup(
    event, api, target, tmp_path
):
    class UnsupportedForwardBot(FakeBot):
        async def call_api(self, api, **kwargs):
            self.calls.append((api, kwargs))
            if api in {"send_group_forward_msg", "send_private_forward_msg"}:
                raise RuntimeError("forward unsupported")

    task_dir = tmp_path / "task-1"
    task_dir.mkdir()
    image = task_dir / "image.jpg"
    video = task_dir / "video.mp4"
    Image.new("RGB", (32, 32), (30, 90, 150)).save(image)
    video.write_bytes(b"video")
    bot = UnsupportedForwardBot()

    await deliver_result(
        bot,
        event,
        make_parsed("很长的正文。" * 80),
        [image, video],
        Config(),
        task_dir,
    )

    forward = next(kwargs for name, kwargs in bot.calls if name == api)
    target_key = "group_id" if api == "send_group_forward_msg" else "user_id"
    assert forward[target_key] == target
    assert (task_dir / UNCERTAIN_DELIVERY_MARKER).exists()
    assert image.is_file() and video.is_file()
    assert any("很长的正文" in str(message) for _, message in bot.sent)
    fallback_media = [
        segment
        for _, message in bot.sent
        for segment in message
        if segment.type in {"image", "video"}
        and Path(unquote(urlsplit(segment.data["file"]).path)).name in {"image.jpg", "video.mp4"}
    ]
    assert [segment.type for segment in fallback_media] == ["image", "video"]

    expired_at = task_dir.stat().st_mtime + STALE_AFTER_SECONDS + 1
    assert cleanup_stale_task_dirs(tmp_path, now=expired_at) == 1
    assert not task_dir.exists()


@pytest.mark.asyncio
async def test_timed_out_media_retains_files_until_stale_cleanup(tmp_path):
    class TimedOutBot(FakeBot):
        async def call_api(self, api, **kwargs):
            self.calls.append((api, kwargs))
            if api == "send_group_forward_msg":
                raise TimeoutError

        async def send(self, event, message, **kwargs):
            if any(segment.type in {"image", "video"} for segment in message):
                raise TimeoutError
            await super().send(event, message, **kwargs)

    files = []
    for index in range(2):
        path = tmp_path / f"image-{index}.jpg"
        path.write_bytes(b"image")
        files.append(path)
    task_dir = tmp_path / "task-1"
    task_dir.mkdir()
    bot = TimedOutBot()

    await deliver_result(
        bot,
        make_event(group_id=100),
        make_parsed("正文"),
        files,
        Config(),
        task_dir,
    )

    assert (task_dir / UNCERTAIN_DELIVERY_MARKER).exists()
    assert all(path.is_file() for path in files)
    expired_at = task_dir.stat().st_mtime + STALE_AFTER_SECONDS + 1
    assert cleanup_stale_task_dirs(tmp_path, now=expired_at) == 1
    assert not task_dir.exists()


@pytest.mark.asyncio
async def test_action_failed_video_falls_back_to_group_file(tmp_path):
    class ActionFailed(Exception):
        pass

    class VideoFailBot(FakeBot):
        async def send(self, event, message, **kwargs):
            if any(segment.type == "video" for segment in message):
                raise ActionFailed
            await super().send(event, message, **kwargs)

        async def call_api(self, api, **kwargs):
            self.calls.append((api, kwargs))

    task_dir = tmp_path / "task-1"
    task_dir.mkdir()
    video = task_dir / "video.mp4"
    video.write_bytes(b"video")
    bot = VideoFailBot()

    delivered = await deliver_result(
        bot,
        make_event(group_id=100),
        make_parsed("正文"),
        [video],
        Config(),
        task_dir,
    )

    assert delivered
    assert any(api == "upload_group_file" for api, _ in bot.calls)


@pytest.mark.asyncio
async def test_uncertain_video_network_error_skips_file_fallback(tmp_path):
    class NetworkError(Exception):
        pass

    class NetworkFailBot(FakeBot):
        async def send(self, event, message, **kwargs):
            if any(segment.type == "video" for segment in message):
                raise NetworkError
            await super().send(event, message, **kwargs)

    task_dir = tmp_path / "task-1"
    task_dir.mkdir()
    video = task_dir / "video.mp4"
    video.write_bytes(b"video")
    bot = NetworkFailBot()

    delivered = await deliver_result(
        bot,
        make_event(group_id=100),
        make_parsed("正文"),
        [video],
        Config(),
        task_dir,
    )

    assert not delivered
    assert not any(api == "upload_group_file" for api, _ in bot.calls)
    assert (task_dir / UNCERTAIN_DELIVERY_MARKER).exists()


@pytest.mark.asyncio
async def test_send_uses_configured_timeout(tmp_path):
    class CaptureBot(FakeBot):
        def __init__(self):
            super().__init__()
            self.kwargs = []

        async def send(self, event, message, **kwargs):
            self.kwargs.append(kwargs)
            await super().send(event, message, **kwargs)

    task_dir = tmp_path / "task-1"
    task_dir.mkdir()
    video = task_dir / "video.mp4"
    video.write_bytes(b"video")
    bot = CaptureBot()
    config = Config(parsehub_send_timeout=77)

    await deliver_result(
        bot, make_event(group_id=100), make_parsed("正文"), [video], config, task_dir
    )

    assert any(item.get("_timeout") == 77 for item in bot.kwargs)
