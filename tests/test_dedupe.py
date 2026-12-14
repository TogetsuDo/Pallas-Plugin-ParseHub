import multiprocessing
import sqlite3
import time
from pathlib import Path


def _claim_after_barrier(database: Path, barrier, results) -> None:
    from nonebot import init

    init()
    from pallas_plugin_media_link_parser.dedupe import Dedupe

    barrier.wait()
    results.put(Dedupe(database).claim("group:100", "work", 120))


def test_dedupe_claims_are_session_scoped_and_committed_only_on_success():
    from pallas_plugin_media_link_parser.dedupe import Dedupe

    dedupe = Dedupe()

    assert dedupe.claim("group:100", "work", 120)
    assert not dedupe.claim("group:100", "work", 120)
    assert dedupe.claim("group:200", "work", 120)

    dedupe.commit("group:100", "work")
    dedupe.release("group:200", "work")

    assert not dedupe.claim("group:100", "work", 120)
    assert dedupe.claim("group:200", "work", 120)


def test_failed_work_can_be_retried_and_zero_window_disables_dedupe():
    from pallas_plugin_media_link_parser.dedupe import Dedupe

    dedupe = Dedupe()

    assert dedupe.claim("private:1", "work", 120)
    dedupe.release("private:1", "work")
    assert dedupe.claim("private:1", "work", 120)

    dedupe.commit("private:1", "work")
    assert dedupe.claim("private:1", "work", 0)


def test_independent_dedupe_instances_share_an_atomic_claim(tmp_path):
    from pallas_plugin_media_link_parser.dedupe import Dedupe

    database = tmp_path / "dedupe.sqlite3"
    first = Dedupe(database)
    second = Dedupe(database)

    assert first.claim("group:100", "work", 120)
    assert not second.claim("group:100", "work", 120)
    first.commit("group:100", "work", 120)
    assert not second.claim("group:100", "work", 120)


def test_concurrent_dedupe_instances_only_allow_one_claim(tmp_path):
    from pallas_plugin_media_link_parser.dedupe import Dedupe

    database = tmp_path / "dedupe.sqlite3"
    initializer = Dedupe(database)
    initializer.claim("init", "init", 0)
    initializer.release("init", "init")
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(2)
    results = context.Queue()
    processes = [
        context.Process(target=_claim_after_barrier, args=(database, barrier, results))
        for _ in range(2)
    ]
    try:
        for process in processes:
            process.start()
        for process in processes:
            process.join(timeout=10)
            assert not process.is_alive()
            assert process.exitcode == 0

        assert sorted((results.get(timeout=2), results.get(timeout=2))) == [False, True]
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
            process.join()


def test_shared_database_prunes_seen_claims_outside_the_dedupe_window(monkeypatch, tmp_path):
    from pallas_plugin_media_link_parser.dedupe import Dedupe

    database = tmp_path / "dedupe.sqlite3"
    now = time.time()
    first = Dedupe(database)
    assert first.claim("group:100", "work", 10)
    first.commit("group:100", "work", 10)
    monkeypatch.setattr("pallas_plugin_media_link_parser.dedupe.time.time", lambda: now + 11)
    second = Dedupe(database)

    assert second.claim("group:100", "work", 10)
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM claims").fetchone()[0] == 1


def test_shared_inflight_lease_can_be_renewed_beyond_its_initial_hour(monkeypatch, tmp_path):
    from pallas_plugin_media_link_parser.dedupe import _MAX_AGE_SECONDS, Dedupe

    database = tmp_path / "dedupe.sqlite3"
    first = Dedupe(database)
    assert first.claim("group:100", "work", 120)

    now = time.time()
    monkeypatch.setattr(
        "pallas_plugin_media_link_parser.dedupe.time.time", lambda: now + _MAX_AGE_SECONDS + 1
    )
    assert first.renew("group:100", "work")
    assert not Dedupe(database).claim("group:100", "work", 120)


def test_crashed_inflight_claim_expires_after_one_hour(monkeypatch, tmp_path):
    from pallas_plugin_media_link_parser.dedupe import _MAX_AGE_SECONDS, Dedupe

    database = tmp_path / "dedupe.sqlite3"
    first = Dedupe(database)
    assert first.claim("group:100", "work", 120)
    assert not Dedupe(database).claim("group:100", "work", 120)

    now = time.time()
    monkeypatch.setattr(
        "pallas_plugin_media_link_parser.dedupe.time.time", lambda: now + _MAX_AGE_SECONDS + 1
    )
    assert Dedupe(database).claim("group:100", "work", 120)


def test_runtime_uses_plugin_local_sqlite_not_audited_plugin_storage():
    from pallas_plugin_media_link_parser import SERVICE, __plugin_meta__
    from pallas_plugin_media_link_parser.paths import dedupe_database_path

    assert SERVICE.dedupe._database_path == dedupe_database_path()
    assert not __plugin_meta__.extra.get("plugin_storage")
