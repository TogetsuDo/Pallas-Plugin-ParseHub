import asyncio
import os
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote, urlsplit

import pytest

from pallas_plugin_media_link_parser.config import Config
from pallas_plugin_media_link_parser.service import ParseHubService


class FakeBot:
    self_id = "9001"

    def __init__(self, *, on_send=None):
        self.calls = []
        self.on_send = on_send

    async def send(self, event, message, **kwargs):
        self.calls.append(("send", message))
        if self.on_send:
            await self.on_send(message)

    async def call_api(self, api, **kwargs):
        self.calls.append((api, kwargs))


class FakeParseResult:
    title = "测试标题"
    content = "短正文"
    name = "测试标题"
    raw_url = "https://www.bilibili.com/video/BV1xx411c7mD"
    platform = SimpleNamespace(id="bilibili", display_name="哔哩哔哩")

    def __init__(self, media):
        self.media = media
        self.downloaded_count = None

    async def download(self, path, *, proxy=None, callback=None, connections=4, concurrency=4):
        media = self.media if isinstance(self.media, list) else [self.media]
        self.downloaded_count = (self.downloaded_count or 0) + len(media)
        output = Path(path) / "download"
        output.mkdir()
        files = []
        for index, ref in enumerate(media):
            file = output / f"{index}.jpg"
            file.write_bytes(b"image")
            files.append(SimpleNamespace(path=file))
            if callback:
                await callback(file.stat().st_size, file.stat().st_size, "bytes")
        return SimpleNamespace(media=files)


class SourcePathParseResult:
    def __init__(self, media, name):
        self.media = media
        self.name = name
        self.download_names = []
        self.outputs = []

    async def download(self, path, *, proxy=None, callback=None, connections=4, concurrency=4):
        self.download_names.append(self.name)
        output_dir = Path(path).joinpath(self.name)
        output_dir.mkdir(parents=True, exist_ok=True)
        save_path = output_dir.joinpath(f"{self.name}.{self.media.ext}")
        save_dir, filename = os.path.split(str(save_path))
        destination = Path(os.path.abspath(save_dir)).joinpath(filename)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"untrusted media")
        self.outputs.append(destination)
        return SimpleNamespace(media=[SimpleNamespace(path=destination)])


class FakeHub:
    def __init__(self, result):
        self.result = result
        self.checked = []
        self.parsed = []

    def get_parser(self, url):
        self.checked.append(url)
        return object()

    def get_platform(self, url):
        return SimpleNamespace(id="bilibili")

    async def parse(self, url, *, proxy=None, cookie=None):
        self.parsed.append((url, proxy, cookie))
        return self.result


def make_event(*, group_id=100, user_id=7):
    return SimpleNamespace(group_id=group_id, user_id=user_id)


def make_service(tmp_path, hub, **config):
    config.setdefault("parsehub_allow_unverified_egress", True)
    return ParseHubService(Config(**config), hub=hub, data_root=tmp_path)


def paths_below(root):
    return [path for path in root.rglob("*") if path.is_file()]


def upstream_media_destination(save_dir, name, extension):
    output_dir = Path(save_dir).joinpath(name)
    save_path = output_dir.joinpath(f"{name}.{extension}")
    directory, filename = os.path.split(str(save_path))
    return Path(os.path.abspath(directory)).joinpath(filename)


def upstream_live_photo_destination(save_dir, name, extension):
    output_dir = Path(save_dir).joinpath(name)
    save_path = output_dir.joinpath(f"{name}_video.{extension}")
    directory, filename = os.path.split(str(save_path))
    return Path(os.path.abspath(directory)).joinpath(filename)


@pytest.mark.asyncio
async def test_invalid_and_untrusted_links_never_reach_parsehub(tmp_path):
    hub = FakeHub(FakeParseResult([]))
    service = make_service(tmp_path, hub)

    assert not await service.handle(FakeBot(), make_event(), "https://example.com/anything")
    assert hub.checked == []
    assert hub.parsed == []
    assert paths_below(tmp_path) == []


@pytest.mark.asyncio
async def test_default_config_requires_explicit_egress_opt_in(tmp_path):
    hub = FakeHub(FakeParseResult([]))
    service = ParseHubService(Config(), hub=hub, data_root=tmp_path)

    assert not await service.handle(
        FakeBot(), make_event(), "https://www.bilibili.com/video/BV1xx411c7mD"
    )
    assert hub.checked == []
    assert paths_below(tmp_path) == []


@pytest.mark.asyncio
async def test_untrusted_result_name_is_normalized_before_upstream_path_join(tmp_path):
    task_dir = tmp_path / "a" / "b" / "task"
    item_dir = task_dir / "media-001"
    item_dir.mkdir(parents=True)
    media = SimpleNamespace(
        url="https://cdn.example.com/image.jpg",
        ext="jpg",
        backup_urls=[],
        video_url=None,
        video_ext="mp4",
    )
    result = SourcePathParseResult(media, "../../escaped-name")
    outside_file = upstream_media_destination(item_dir, result.name, media.ext)
    assert outside_file.is_relative_to(tmp_path)
    outside_file.parent.mkdir(parents=True, exist_ok=True)
    outside_file.write_bytes(b"keep me")

    service = make_service(tmp_path, FakeHub(result))
    paths, skipped = await service._download_result(
        result,
        task_dir,
        None,
        1024 * 1024,
        1024 * 1024,
    )

    assert skipped == 0
    assert result.download_names == ["parsehub-media"]
    assert outside_file.read_bytes() == b"keep me"
    assert len(paths) == 1 and paths[0].is_relative_to(task_dir)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "field,value",
    [
        ("ext", "../../../../../escaped-ext.bin"),
        ("video_ext", "../../../../../escaped-video.bin"),
    ],
)
async def test_untrusted_extensions_are_rejected_before_upstream_download(
    field, value, tmp_path, monkeypatch
):
    task_dir = tmp_path / "a" / "b" / "task"
    item_dir = task_dir / "media-001"
    item_dir.mkdir(parents=True)
    media = SimpleNamespace(
        url="https://cdn.example.com/image.jpg",
        ext="jpg",
        backup_urls=[],
        video_url=("https://cdn.example.com/live-photo.mp4" if field == "video_ext" else None),
        video_ext="mp4",
    )
    setattr(media, field, value)
    result = SourcePathParseResult(media, "safe-name")
    outside_file = (
        upstream_media_destination(item_dir, result.name, media.ext)
        if field == "ext"
        else upstream_live_photo_destination(item_dir, result.name, media.video_ext)
    )
    assert outside_file.is_relative_to(tmp_path)
    assert not outside_file.is_relative_to(task_dir)
    outside_file.parent.mkdir(parents=True, exist_ok=True)
    outside_file.write_bytes(b"keep me")
    service = make_service(tmp_path, FakeHub(result))

    async def unexpected_video_download(*args, **kwargs):
        pytest.fail("invalid media metadata reached a download")

    monkeypatch.setattr(
        "pallas_plugin_media_link_parser.service._download_url_limited",
        unexpected_video_download,
    )
    paths, skipped = await service._download_result(
        result,
        task_dir,
        None,
        1024 * 1024,
        1024 * 1024,
    )

    assert paths == []
    assert skipped == 1
    assert result.download_names == []
    assert outside_file.read_bytes() == b"keep me"


@pytest.mark.asyncio
async def test_media_item_count_is_limited_before_download(tmp_path):
    result = FakeParseResult(
        [SimpleNamespace(url=f"https://cdn.example.com/{index}.jpg") for index in range(4)]
    )
    hub = FakeHub(result)
    service = make_service(tmp_path, hub, parsehub_max_media_items=2)

    await service.handle(
        FakeBot(),
        make_event(),
        "https://www.bilibili.com/video/BV1xx411c7mD",
    )

    assert result.downloaded_count == 2
    task_root = tmp_path / "tmp"
    assert len(list(task_root.glob("task-*/.delivery-in-flight"))) == 1
    assert len(list(task_root.glob("task-*/media-*/download/*.jpg"))) == 2


@pytest.mark.asyncio
async def test_active_service_renews_shared_inflight_lease(tmp_path, monkeypatch):
    from pallas_plugin_media_link_parser import service as service_module
    from pallas_plugin_media_link_parser.dedupe import _MAX_AGE_SECONDS, Dedupe
    from pallas_plugin_media_link_parser.links import content_key

    monkeypatch.setattr(service_module, "_DEDUPE_LEASE_RENEW_SECONDS", 0.01)
    database = tmp_path / "dedupe.sqlite3"
    service = ParseHubService(
        Config(parsehub_allow_unverified_egress=True),
        hub=FakeHub(FakeParseResult([])),
        data_root=tmp_path / "data",
        dedupe=Dedupe(database),
    )
    started = asyncio.Event()

    async def slow_process(bot, event, url, task_dir):
        started.set()
        await asyncio.sleep(0.08)
        return True

    service._process_link = slow_process
    url = "https://www.bilibili.com/video/BV1xx411c7mD"
    task = asyncio.create_task(
        service.handle(
            FakeBot(),
            make_event(),
            url,
        )
    )
    await asyncio.wait_for(started.wait(), timeout=1)
    now = time.time()
    monkeypatch.setattr(
        "pallas_plugin_media_link_parser.dedupe.time.time",
        lambda: now + _MAX_AGE_SECONDS + 1,
    )
    await asyncio.sleep(0.03)

    assert not Dedupe(database).claim(
        "group:100",
        content_key(url),
        120,
    )
    assert await task


@pytest.mark.asyncio
async def test_live_photo_download_keeps_both_files_for_one_media_item(tmp_path, monkeypatch):
    class LivePhotoResult(FakeParseResult):
        async def download(
            self,
            path,
            *,
            proxy=None,
            callback=None,
            connections=4,
            concurrency=4,
        ):
            output = Path(path) / "download"
            output.mkdir(parents=True)
            image = output / "live.jpg"
            image.write_bytes(b"photo")
            return SimpleNamespace(media=[SimpleNamespace(path=image)])

    class CaptureService(ParseHubService):
        async def _deliver(self, bot, event, parsed, paths, task_dir, proxy="", skipped=0):
            self.delivered_paths = paths
            return True

    async def download_companion(url, path, *, proxy, max_bytes):
        assert url == "https://cdn.example.com/live.mp4"
        path.write_bytes(b"video")
        return path

    result = LivePhotoResult(
        [
            SimpleNamespace(
                url="https://cdn.example.com/live.jpg",
                video_url="https://cdn.example.com/live.mp4",
                video_ext="mp4",
            )
        ]
    )
    hub = FakeHub(result)
    service = CaptureService(
        Config(parsehub_max_media_items=1, parsehub_allow_unverified_egress=True),
        hub=hub,
        data_root=tmp_path,
    )

    import pallas_plugin_media_link_parser.service as service_module

    monkeypatch.setattr(service_module, "_download_url_limited", download_companion)
    assert await service.handle(
        FakeBot(),
        make_event(),
        "https://www.bilibili.com/video/BV1xx411c7mD",
    )
    assert [path.suffix for path in service.delivered_paths] == [".jpg", ".mp4"]


@pytest.mark.asyncio
async def test_per_platform_cookie_prefers_upstream_and_falls_back(tmp_path, monkeypatch):
    import pallas_plugin_media_link_parser.service as service_module

    url = "https://www.bilibili.com/video/BV1xx411c7mD"
    hub = FakeHub(FakeParseResult([]))
    service = make_service(tmp_path, hub, parsehub_cookie="fallback-cookie")

    monkeypatch.setattr(service_module, "read_platform_cookie", lambda _pid: "platform-cookie")
    assert await service.handle(FakeBot(), make_event(), url)
    assert hub.parsed[-1][2] == "platform-cookie"

    hub.result = FakeParseResult([])
    monkeypatch.setattr(service_module, "read_platform_cookie", lambda _pid: "")
    assert await service.handle(FakeBot(), make_event(group_id=200), url)
    assert hub.parsed[-1][2] == "fallback-cookie"


@pytest.mark.asyncio
async def test_download_size_limit_is_enforced_during_parsehub_download(tmp_path):
    class OversizedResult(FakeParseResult):
        def __init__(self, media):
            super().__init__(media)
            self.callback_was_used = False
            self.connections = None
            self.concurrency = None

        async def download(self, path, *, proxy=None, callback=None, connections=4, concurrency=4):
            self.callback_was_used = callback is not None
            self.connections = connections
            self.concurrency = concurrency
            output = Path(path) / "download"
            output.mkdir(parents=True)
            (output / "partial.jpg").write_bytes(b"x" * (1024 * 1024 + 65536))
            if callback is None:
                raise AssertionError("the download must have a byte-limit callback")
            await callback(1024 * 1024 + 65536, 2 * 1024 * 1024, "bytes")
            raise AssertionError("oversized transfer must stop before completion")

    result = OversizedResult([SimpleNamespace(url="https://cdn.example.com/large.jpg")])
    service = make_service(tmp_path, FakeHub(result), parsehub_max_file_mb=1)

    await service.handle(
        FakeBot(),
        make_event(),
        "https://www.bilibili.com/video/BV1xx411c7mD",
    )

    assert result.callback_was_used
    assert result.connections == 1
    assert result.concurrency == 1
    assert not list((tmp_path / "tmp").glob("task-*"))


@pytest.mark.asyncio
async def test_total_download_limit_is_shared_across_media_files(tmp_path):
    sizes = [700 * 1024, 700 * 1024, 100 * 1024]

    class SizedResult(FakeParseResult):
        def __init__(self):
            self.media = [
                SimpleNamespace(
                    url=f"https://cdn.example.com/{index}.jpg",
                    name=f"item-{index}",
                    size=size,
                )
                for index, size in enumerate(sizes)
            ]
            self.attempted_sizes = []

        async def download(self, path, *, proxy=None, callback=None, connections=4, concurrency=4):
            item = self.media
            self.attempted_sizes.append(item.size)
            output = Path(path) / "download"
            output.mkdir()
            file = output / f"{item.name}.jpg"
            file.write_bytes(b"x" * item.size)
            if callback:
                await callback(item.size, item.size, "bytes")
            return SimpleNamespace(media=[SimpleNamespace(path=file)])

    result = SizedResult()
    service = make_service(
        tmp_path,
        FakeHub(result),
        parsehub_max_file_mb=1,
        parsehub_max_total_mb=1,
        parsehub_max_media_items=3,
    )

    assert await service.handle(
        FakeBot(),
        make_event(),
        "https://www.bilibili.com/video/BV1xx411c7mD",
    )

    downloaded = sorted(tmp_path.rglob("item-*.jpg"))
    assert result.attempted_sizes == sizes
    assert [path.stat().st_size for path in downloaded] == [sizes[0], sizes[2]]
    assert sum(path.stat().st_size for path in downloaded) <= 1024 * 1024


@pytest.mark.asyncio
async def test_parsehub_concurrency_bounds_active_work_items(tmp_path):
    entered = asyncio.Event()
    release = asyncio.Event()

    class BlockingResult(FakeParseResult):
        def __init__(self):
            super().__init__([SimpleNamespace(url="https://cdn.example.com/1.jpg")])
            self.active = 0
            self.max_active = 0
            self.started = 0

        async def download(self, path, *, proxy=None, callback=None, connections=4, concurrency=4):
            self.active += 1
            self.started += 1
            self.max_active = max(self.max_active, self.active)
            entered.set()
            await release.wait()
            output = Path(path) / "download"
            output.mkdir()
            file = output / "image.jpg"
            file.write_bytes(b"image")
            if callback:
                await callback(5, 5, "bytes")
            self.active -= 1
            return SimpleNamespace(media=[SimpleNamespace(path=file)])

    result = BlockingResult()
    service = make_service(
        tmp_path,
        FakeHub(result),
        parsehub_concurrency=1,
    )
    bot = FakeBot()
    first = asyncio.create_task(
        service.handle(
            bot,
            make_event(group_id=100),
            "https://www.bilibili.com/video/BV1xx411c7mD",
        )
    )
    await asyncio.wait_for(entered.wait(), timeout=2)
    second = asyncio.create_task(
        service.handle(
            bot,
            make_event(group_id=200),
            "https://www.bilibili.com/video/BV1yy411c7mD",
        )
    )
    await asyncio.sleep(0)

    assert result.started == 1
    assert result.max_active == 1
    release.set()
    assert all(await asyncio.gather(first, second))
    assert result.max_active == 1


@pytest.mark.asyncio
async def test_ytdlp_media_without_byte_progress_is_skipped(tmp_path):
    class YtVideoParseResult(FakeParseResult):
        async def download(self, *args, **kwargs):
            raise AssertionError("byte-unbounded downloader must not run")

    result = YtVideoParseResult([SimpleNamespace(url="https://cdn.example.com/large.mp4")])
    service = make_service(tmp_path, FakeHub(result), parsehub_max_file_mb=1)

    assert await service.handle(
        FakeBot(),
        make_event(),
        "https://www.bilibili.com/video/BV1xx411c7mD",
    )
    assert not list((tmp_path / "tmp").glob("task-*"))


@pytest.mark.asyncio
async def test_duplicate_claim_is_shared_across_bots_but_scoped_to_conversation(
    tmp_path,
):
    result = FakeParseResult([SimpleNamespace(url="https://cdn.example.com/1.jpg")])
    hub = FakeHub(result)
    service = make_service(tmp_path, hub)

    first = await service.handle(
        FakeBot(),
        make_event(group_id=100),
        "https://www.bilibili.com/video/BV1xx411c7mD",
    )
    duplicate = await service.handle(
        FakeBot(),
        make_event(group_id=100),
        "https://www.bilibili.com/video/BV1xx411c7mD",
    )
    another_group = await service.handle(
        FakeBot(),
        make_event(group_id=200),
        "https://www.bilibili.com/video/BV1xx411c7mD",
    )

    assert first and not duplicate and another_group
    assert len(hub.parsed) == 2


@pytest.mark.asyncio
async def test_failed_delivery_releases_dedupe_for_retry(tmp_path):
    result = FakeParseResult([SimpleNamespace(url="https://cdn.example.com/1.jpg")])
    hub = FakeHub(result)
    service = make_service(tmp_path, hub)

    class ImageFailureBot(FakeBot):
        async def send(self, event, message, **kwargs):
            if any(segment.type == "image" for segment in message):
                raise TimeoutError
            await super().send(event, message, **kwargs)

    first = await service.handle(
        ImageFailureBot(),
        make_event(),
        "https://www.bilibili.com/video/BV1xx411c7mD",
    )
    retry = await service.handle(
        FakeBot(),
        make_event(),
        "https://www.bilibili.com/video/BV1xx411c7mD",
    )

    assert not first and retry
    assert len(hub.parsed) == 2
    assert len(list((tmp_path / "tmp").glob("task-*"))) == 2


@pytest.mark.asyncio
async def test_unsafe_backup_media_url_is_removed_before_download(tmp_path):
    ref = SimpleNamespace(
        url="https://cdn.example.com/1.jpg",
        backup_urls=[
            "http://127.0.0.1/private",
            "https://backup.example.com/1.jpg",
        ],
    )
    result = FakeParseResult([ref])
    hub = FakeHub(result)
    service = make_service(tmp_path, hub)

    await service.handle(
        FakeBot(),
        make_event(),
        "https://www.bilibili.com/video/BV1xx411c7mD",
    )

    assert ref.backup_urls == ["https://backup.example.com/1.jpg"]
    assert len(list((tmp_path / "tmp").glob("task-*/media-*/download/*.jpg"))) == 1


@pytest.mark.asyncio
async def test_download_failure_cleans_partial_local_files(tmp_path):
    class BrokenResult(FakeParseResult):
        async def download(self, path, *, proxy=None, callback=None, connections=4, concurrency=4):
            partial = Path(path) / "partial"
            partial.write_bytes(b"partial")
            raise RuntimeError("download failed")

    hub = FakeHub(BrokenResult([SimpleNamespace(url="https://cdn.example.com/1.jpg")]))
    service = make_service(tmp_path, hub)
    bot = FakeBot()

    assert await service.handle(
        bot,
        make_event(),
        "https://www.bilibili.com/video/BV1xx411c7mD",
    )
    assert paths_below(tmp_path) == []
    assert any("1 个媒体未发送" in str(message) for _, message in bot.calls if _ == "send")


@pytest.mark.asyncio
async def test_cancelled_download_cleans_partial_local_files(tmp_path):
    started = asyncio.Event()

    class SlowResult(FakeParseResult):
        async def download(self, path, *, proxy=None, callback=None, connections=4, concurrency=4):
            partial = Path(path) / "partial"
            partial.write_bytes(b"partial")
            started.set()
            await asyncio.Event().wait()

    hub = FakeHub(SlowResult([SimpleNamespace(url="https://cdn.example.com/1.jpg")]))
    service = make_service(tmp_path, hub)
    task = asyncio.create_task(
        service.handle(
            FakeBot(),
            make_event(),
            "https://www.bilibili.com/video/BV1xx411c7mD",
        )
    )

    await asyncio.wait_for(started.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert paths_below(tmp_path) == []


@pytest.mark.asyncio
async def test_send_is_not_cancelled_or_cleaned_until_protocol_call_finishes(tmp_path):
    started = asyncio.Event()
    release = asyncio.Event()
    result = FakeParseResult([SimpleNamespace(url="https://cdn.example.com/1.jpg")])

    async def slow_send(message):
        image_segments = [segment for segment in message if segment.type == "image"]
        if not image_segments:
            return
        path = Path(unquote(urlsplit(image_segments[0].data["file"]).path))
        assert path.is_file()
        started.set()
        await release.wait()
        assert path.is_file()

    hub = FakeHub(result)
    service = make_service(tmp_path, hub)
    bot = FakeBot(on_send=slow_send)
    task = asyncio.create_task(
        service.handle(
            bot,
            make_event(),
            "https://www.bilibili.com/video/BV1xx411c7mD",
        )
    )

    await asyncio.wait_for(started.wait(), timeout=2)
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    assert paths_below(tmp_path)

    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    task_dir = next((tmp_path / "tmp").glob("task-*"))
    assert (task_dir / ".delivery-in-flight").exists()
    assert list(task_dir.rglob("0.jpg"))

    from pallas_plugin_media_link_parser.paths import STALE_AFTER_SECONDS, cleanup_stale_task_dirs

    expired_at = task_dir.stat().st_mtime + STALE_AFTER_SECONDS + 1
    assert cleanup_stale_task_dirs(tmp_path / "tmp", now=expired_at) == 1
    assert not task_dir.exists()


@pytest.mark.asyncio
async def test_oversized_files_are_not_sent_and_are_still_cleaned(tmp_path):
    class LargeResult(FakeParseResult):
        async def download(self, path, *, proxy=None, callback=None, connections=4, concurrency=4):
            output = Path(path) / "download"
            output.mkdir()
            file = output / "large.jpg"
            with file.open("wb") as stream:
                stream.truncate(1024 * 1024 + 1)
            return SimpleNamespace(media=[SimpleNamespace(path=file)])

    hub = FakeHub(LargeResult([SimpleNamespace(url="https://cdn.example.com/a.jpg")]))
    service = make_service(tmp_path, hub, parsehub_max_file_mb=1)
    bot = FakeBot()

    await service.handle(
        bot,
        make_event(),
        "https://www.bilibili.com/video/BV1xx411c7mD",
    )

    assert not any(
        segment.type in {"image", "video"} and Path(str(segment.data["file"])).name != "card.jpg"
        for _, message in bot.calls
        if isinstance(message, list)
        for segment in message
    )
    assert not list((tmp_path / "tmp").glob("task-*"))


@pytest.mark.asyncio
async def test_short_link_expands_before_original_and_falls_back_after_failure(
    tmp_path, monkeypatch
):
    import pallas_plugin_media_link_parser.service as service_module
    from pallas_plugin_media_link_parser.links import is_safe_link

    class FallbackHub(FakeHub):
        async def parse(self, url, *, proxy=None, cookie=None):
            self.parsed.append((url, proxy, cookie))
            if "expanded" in url:
                raise RuntimeError("expanded parse failed")
            return self.result

    hub = FallbackHub(FakeParseResult([]))
    service = make_service(tmp_path, hub, parsehub_parse_retries=0)

    async def fake_expand(url, *, proxy=None, timeout=15.0):
        assert url == "https://b23.tv/abc"
        return "https://www.bilibili.com/video/BVexpanded11"

    monkeypatch.setattr(service_module, "expand_short_link", fake_expand)
    assert is_safe_link("https://www.bilibili.com/video/BVexpanded11")

    assert await service.handle(
        FakeBot(),
        make_event(),
        "https://b23.tv/abc",
    )
    assert [entry[0] for entry in hub.parsed] == [
        "https://www.bilibili.com/video/BVexpanded11",
        "https://b23.tv/abc",
    ]


@pytest.mark.asyncio
async def test_transient_parse_failure_is_retried_once(tmp_path):
    class FlakyHub(FakeHub):
        def __init__(self, result):
            super().__init__(result)
            self.attempts = 0

        async def parse(self, url, *, proxy=None, cookie=None):
            self.attempts += 1
            if self.attempts == 1:
                raise TimeoutError
            return await super().parse(url, proxy=proxy, cookie=cookie)

    hub = FlakyHub(FakeParseResult([]))
    service = make_service(tmp_path, hub, parsehub_parse_retries=1)

    assert await service.handle(
        FakeBot(),
        make_event(),
        "https://www.bilibili.com/video/BV1xx411c7mD",
    )
    assert hub.attempts == 2
    assert len(hub.parsed) == 1


@pytest.mark.asyncio
async def test_partial_media_download_failure_still_delivers_remaining_media(tmp_path):
    class PartialResult(FakeParseResult):
        async def download(self, path, *, proxy=None, callback=None, connections=4, concurrency=4):
            item = self.media
            if "broken" in item.url:
                raise RuntimeError("item download failed")
            output = Path(path) / "download"
            output.mkdir(parents=True)
            file = output / "image.jpg"
            file.write_bytes(b"image")
            if callback:
                await callback(file.stat().st_size, file.stat().st_size, "bytes")
            return SimpleNamespace(media=[SimpleNamespace(path=file)])

    result = PartialResult(
        [
            SimpleNamespace(url="https://cdn.example.com/broken.jpg"),
            SimpleNamespace(url="https://cdn.example.com/good.jpg"),
        ]
    )
    bot = FakeBot()
    service = make_service(tmp_path, FakeHub(result))

    assert await service.handle(
        bot,
        make_event(),
        "https://www.bilibili.com/video/BV1xx411c7mD",
    )
    assert len(list((tmp_path / "tmp").glob("task-*/media-002/download/image.jpg"))) == 1
    assert any("1 个媒体未发送" in str(message) for _, message in bot.calls if _ == "send")


@pytest.mark.asyncio
async def test_manual_force_parse_bypasses_dedupe_and_records_stats(tmp_path):
    from pallas_plugin_media_link_parser.stats import Stats

    hub = FakeHub(FakeParseResult([]))
    service = make_service(tmp_path, hub)
    service.stats = Stats()
    url = "https://www.bilibili.com/video/BV1xx411c7mD"

    assert await service.handle(FakeBot(), make_event(), url)
    assert not await service.handle(FakeBot(), make_event(), url)
    assert await service.handle(FakeBot(), make_event(), url, force=True)
    assert len(hub.parsed) == 2
    snapshot = service.stats.snapshot()
    assert snapshot["today"][("parse", "success")] == 2
    assert snapshot["today"][("deliver", "success")] == 2
    assert snapshot["today"][("skipped", "duplicate")] == 1
