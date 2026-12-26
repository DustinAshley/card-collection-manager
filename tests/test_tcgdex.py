"""tcgdex.py: card matching, the picture cache and background prefetch.

Every TCGdex request is answered by the fake_tcgdex fixture (or, for _fetch
itself, by a patched urlopen); the sandbox fails any test that tries to
reach the real network.
"""
import io
import os
import threading
import urllib.error
from concurrent.futures import ThreadPoolExecutor

import pytest

import tcgdex
from conftest import wait_for_prefetch
from factories import card


@pytest.fixture
def neo(sandbox, fake_tcgdex):
    """A small mapped set: three cards on file, matching TCGdex entries."""
    sandbox.write_sets(["Neo_Genesis"], {"Neo_Genesis": "neo1"})
    sandbox.write_card("Neo_Genesis", 1, card("Ampharos", 1))
    sandbox.write_card("Neo_Genesis", 2, card("Azumarill", 2))
    sandbox.write_card("Neo_Genesis", 3, card("Bellossom", 3))
    fake_tcgdex.add_set("neo1", [("1", "Ampharos"), ("2", "Azumarill"), ("3", "Bellossom")])
    return fake_tcgdex


# ---------- Keys ----------

@pytest.mark.parametrize("a, b", [
    ("7", "007"),
    ("H1", "H01"),
    ("h1", "H1"),
    ("12a", "12A"),
    (" 5 ", "5"),
    (5, "5"),
])
def test_number_key_treats_equivalent_numbers_alike(a, b):
    assert tcgdex.number_key(a) == tcgdex.number_key(b)


@pytest.mark.parametrize("a, b", [("1", "11"), ("H1", "1"), ("1a", "1b")])
def test_number_key_tells_different_numbers_apart(a, b):
    assert tcgdex.number_key(a) != tcgdex.number_key(b)


@pytest.mark.parametrize("value", [None, "", "SH-1", "1/64", "?"])
def test_number_key_is_none_for_unparseable_numbers(value):
    assert tcgdex.number_key(value) is None


@pytest.mark.parametrize("ours, theirs", [
    ("Nidoran M", "Nidoran♂"),
    ("Nidoran F", "Nidoran♀"),
    ("Pokemon Center", "Pokémon Center"),
    ("Mr. Mime", "Mr Mime"),
    ("Dark Dragonite", "dark dragonite"),
    ("Nidoran♂".encode("utf-8").decode("cp437"), "Nidoran♂"),   # mis-decoded file
])
def test_name_key_matches_equivalent_names(ours, theirs):
    assert tcgdex.name_key(ours) == tcgdex.name_key(theirs)


def test_name_key_tells_different_names_apart():
    assert tcgdex.name_key("Nidoran M") != tcgdex.name_key("Nidoran F")


# ---------- Set map and set lists ----------

def test_set_map_is_empty_without_a_map_file():
    assert tcgdex.set_map() == {}
    assert tcgdex.tcgdex_set_id("Base_Set") is None


def test_set_map_is_empty_when_the_file_is_broken(sandbox):
    sandbox.set_map_file.write_text("{not json", encoding="utf8")
    assert tcgdex.set_map() == {}


def test_set_index_downloads_the_set_list_once_and_caches_it(neo):
    index = tcgdex.set_index("neo1")
    assert index[tcgdex.number_key("2")]["name"] == "Azumarill"
    assert neo.requests == [f"{tcgdex.API}/sets/neo1"]
    assert os.path.isfile(tcgdex._index_path("neo1"))

    tcgdex.set_index("neo1")
    assert len(neo.requests) == 1          # served from memory


def test_set_index_reads_the_disk_cache_without_downloading(neo):
    tcgdex.set_index("neo1")
    tcgdex._indexes.clear()                # as after a server restart
    neo.requests.clear()
    assert tcgdex.set_index("neo1", fetch=False)[tcgdex.number_key("3")]["name"] == "Bellossom"
    assert neo.requests == []


def test_set_index_without_fetch_is_none_when_not_cached(neo):
    assert tcgdex.set_index("neo1", fetch=False) is None
    assert neo.requests == []


def test_cached_set_lists_do_not_wait_for_a_download(neo, monkeypatch):
    tcgdex.set_index("neo1")
    neo.add_set("base1", [(4, "Charizard")])
    real, started, release = tcgdex._fetch, threading.Event(), threading.Event()

    def slow(*args):
        started.set()
        assert release.wait(10)
        return real(*args)
    monkeypatch.setattr(tcgdex, "_fetch", slow)
    with ThreadPoolExecutor(4) as pool:
        try:
            downloads = [pool.submit(tcgdex.set_index, "base1") for _ in range(2)]
            assert started.wait(5)
            assert pool.submit(tcgdex.set_index, "neo1").result(timeout=3)
            assert pool.submit(tcgdex.set_index, "base1", fetch=False).result(timeout=3) is None
        finally:
            release.set()
        assert all(len(d.result(timeout=5)) == 1 for d in downloads)
    assert neo.requests.count(f"{tcgdex.API}/sets/base1") == 1       # the second one waited for the first


def test_set_index_passes_on_download_errors(neo):
    neo.offline = True
    with pytest.raises(tcgdex.Unavailable):
        tcgdex.set_index("neo1")
    assert not os.path.exists(tcgdex._index_path("neo1"))


# ---------- Matching a card file to TCGdex ----------

def test_find_card_matches_by_number_and_name(neo):
    assert tcgdex.find_card("Neo_Genesis", 2)["id"] == "neo1-2"


def test_find_card_prefers_the_printed_number(sandbox, neo):
    sandbox.write_card("Neo_Genesis", 9, card("Bellossom", "003"))
    assert tcgdex.find_card("Neo_Genesis", 9)["id"] == "neo1-3"


def test_find_card_falls_back_to_the_file_number(sandbox, neo):
    sandbox.write_card("Neo_Genesis", 2, card("Azumarill"))
    assert tcgdex.find_card("Neo_Genesis", 2)["id"] == "neo1-2"


def test_find_card_refuses_an_unmapped_set(sandbox, neo):
    sandbox.write_card("Unmapped", 1, card("Ampharos", 1))
    with pytest.raises(tcgdex.NoImage, match="isn't on TCGdex"):
        tcgdex.find_card("Unmapped", 1)
    assert neo.requests == []


def test_find_card_refuses_a_missing_card_file(neo):
    with pytest.raises(tcgdex.NoImage, match="missing or unreadable"):
        tcgdex.find_card("Neo_Genesis", 50)


def test_find_card_refuses_an_unreadable_card_file(sandbox, neo):
    sandbox.write_card("Neo_Genesis", 4, "{broken")
    with pytest.raises(tcgdex.NoImage, match="missing or unreadable"):
        tcgdex.find_card("Neo_Genesis", 4)


def test_find_card_refuses_a_number_tcgdex_lacks(sandbox, neo):
    sandbox.write_card("Neo_Genesis", 4, card("Celebi", 4))
    with pytest.raises(tcgdex.NoImage, match="no card No. 4"):
        tcgdex.find_card("Neo_Genesis", 4)


def test_find_card_refuses_a_name_mismatch(sandbox, neo):
    # Never show the wrong picture for a mis-numbered file.
    sandbox.write_card("Neo_Genesis", 1, card("Pikachu", 1))
    with pytest.raises(tcgdex.NoImage, match="'Ampharos', not 'Pikachu'"):
        tcgdex.find_card("Neo_Genesis", 1)


def test_find_card_refuses_a_card_without_a_picture(sandbox, neo):
    neo.add_set("neo1", [("1", "Ampharos", False)])
    with pytest.raises(tcgdex.NoImage, match="no picture"):
        tcgdex.find_card("Neo_Genesis", 1)


# ---------- Picture cache ----------

def test_image_file_downloads_once_then_serves_from_disk(neo):
    body = neo.add_image("neo1", "1", "low")
    path = tcgdex.image_file("Neo_Genesis", 1, "low")
    assert path == tcgdex.image_path("Neo_Genesis", 1, "low")
    with open(path, "rb") as f:
        assert f.read() == body
    assert neo.image_requests() == [f"{neo.ASSETS}/neo1/1/low.webp"]

    neo.requests.clear()
    assert tcgdex.image_file("Neo_Genesis", 1, "low") == path
    assert neo.requests == []


def test_image_file_keeps_sizes_apart(neo):
    low = neo.add_image("neo1", "1", "low", b"small")
    high = neo.add_image("neo1", "1", "high", b"large picture")
    with open(tcgdex.image_file("Neo_Genesis", 1, "low"), "rb") as f:
        assert f.read() == low
    with open(tcgdex.image_file("Neo_Genesis", 1, "high"), "rb") as f:
        assert f.read() == high


def test_image_file_rejects_unknown_sizes(neo):
    with pytest.raises(ValueError):
        tcgdex.image_file("Neo_Genesis", 1, "huge")
    assert neo.requests == []


def test_image_file_records_downloads_in_the_session_stats(neo):
    neo.add_image("neo1", "1", "low", b"12345")
    tcgdex.image_file("Neo_Genesis", 1, "low")
    status = tcgdex.cache_status([])
    assert status["session"]["downloads"] == 1
    assert status["session"]["bytes"] == 5
    recent = status["recent"][0]
    assert (recent["set"], recent["card"], recent["name"], recent["size"], recent["error"]) == \
        ("Neo_Genesis", 1, "Ampharos", "low", None)


def test_image_file_failure_is_recorded_and_nothing_is_cached(neo):
    # The set list is known but the picture itself 404s.
    with pytest.raises(tcgdex.NoImage):
        tcgdex.image_file("Neo_Genesis", 1, "low")
    assert not os.path.exists(tcgdex.image_path("Neo_Genesis", 1, "low"))
    status = tcgdex.cache_status([])
    assert status["session"]["failures"] == 1
    assert status["recent"][0]["error"]


def test_image_file_offline_raises_unavailable(neo):
    tcgdex.set_index("neo1")
    neo.offline = True
    with pytest.raises(tcgdex.Unavailable):
        tcgdex.image_file("Neo_Genesis", 1, "low")


# ---------- Set symbols ----------

def test_symbol_file_downloads_once_then_serves_from_disk(neo):
    neo.add_set("neo1", [("1", "Ampharos")], symbol=True)
    body = neo.add_symbol("neo1")
    path = tcgdex.symbol_file("Neo_Genesis")
    assert path == tcgdex.symbol_path("Neo_Genesis")
    with open(path, "rb") as f:
        assert f.read() == body
    assert neo.requests == [f"{tcgdex.API}/sets/neo1", f"{neo.symbol_url('neo1')}.png"]

    neo.requests.clear()
    assert tcgdex.symbol_file("Neo_Genesis") == path
    assert neo.requests == []


def test_symbol_file_without_a_symbol_raises_no_image(neo):
    # The neo fixture's set details have no "symbol", like Base Set's.
    with pytest.raises(tcgdex.NoImage, match="no symbol"):
        tcgdex.symbol_file("Neo_Genesis")
    assert neo.requests == [f"{tcgdex.API}/sets/neo1"]


def test_symbol_file_for_an_unmapped_set_raises_no_image(sandbox, fake_tcgdex):
    sandbox.write_sets(["Pikachu_World"], {"Pikachu_World": None})
    with pytest.raises(tcgdex.NoImage, match="isn't on TCGdex"):
        tcgdex.symbol_file("Pikachu_World")
    assert fake_tcgdex.requests == []


def test_symbol_file_failure_caches_nothing(neo):
    neo.add_set("neo1", [("1", "Ampharos")], symbol=True)   # but no symbol file
    with pytest.raises(tcgdex.NoImage):
        tcgdex.symbol_file("Neo_Genesis")
    assert not os.path.exists(tcgdex.symbol_path("Neo_Genesis"))


def test_symbol_file_offline_raises_unavailable(neo):
    neo.add_set("neo1", [("1", "Ampharos")], symbol=True)
    tcgdex.set_index("neo1")
    neo.offline = True
    with pytest.raises(tcgdex.Unavailable):
        tcgdex.symbol_file("Neo_Genesis")


# ---------- Release dates ----------

def test_release_date_comes_from_the_cached_set_details(neo):
    neo.add_set("neo1", [("1", "Ampharos")], released="2000-12-16")
    tcgdex.set_index("neo1")
    assert tcgdex.release_date("Neo_Genesis") == "2000-12-16"


def test_release_date_never_downloads(neo):
    assert tcgdex.release_date("Neo_Genesis") is None
    assert neo.requests == []


def test_release_date_is_none_when_tcgdex_gives_none(neo):
    tcgdex.set_index("neo1")
    assert tcgdex.release_date("Neo_Genesis") is None


def test_release_date_for_an_unmapped_set_is_none(sandbox, fake_tcgdex):
    sandbox.write_sets(["Pikachu_World"], {"Pikachu_World": None})
    assert tcgdex.release_date("Pikachu_World") is None


def test_release_date_ignores_unreadable_details(neo, sandbox):
    path = sandbox.cache_dir / "sets" / "neo1.json"
    path.parent.mkdir(parents=True)
    path.write_text("not json", encoding="utf8")
    assert tcgdex.release_date("Neo_Genesis") is None


def test_write_atomic_leaves_no_partial_files(tmp_path):
    target = tmp_path / "deep" / "folder" / "file.bin"
    tcgdex._write_atomic(str(target), b"data")
    assert target.read_bytes() == b"data"
    assert os.listdir(target.parent) == ["file.bin"]


# ---------- Cache status ----------

def test_available_cards_lists_only_matching_cards(sandbox, neo):
    sandbox.write_card("Neo_Genesis", 4, card("Celebi", 4))        # not on TCGdex
    sandbox.write_card("Neo_Genesis", 5, card("Wrong Name", 2))    # name mismatch
    assert tcgdex.available_cards("Neo_Genesis") == [1, 2, 3]


def test_available_cards_without_fetch_is_none_until_the_list_is_cached(neo):
    assert tcgdex.available_cards("Neo_Genesis", fetch=False) is None
    tcgdex.set_index("neo1")
    assert tcgdex.available_cards("Neo_Genesis", fetch=False) == [1, 2, 3]


def test_available_cards_is_empty_for_unmapped_sets(sandbox, neo):
    sandbox.write_card("Unmapped", 1, card("Ampharos", 1))
    assert tcgdex.available_cards("Unmapped") == []


def test_available_cards_notices_new_card_files(sandbox, neo):
    neo.add_set("neo1", [("1", "Ampharos"), ("2", "Azumarill"), ("3", "Bellossom"), ("4", "Celebi")])
    assert tcgdex.available_cards("Neo_Genesis") == [1, 2, 3]
    sandbox.write_card("Neo_Genesis", 4, card("Celebi", 4))
    # The answer is remembered by folder mtime; make sure the change is visible.
    folder = sandbox.data_dir / "Neo_Genesis"
    stat = os.stat(folder)
    os.utime(folder, (stat.st_atime, stat.st_mtime + 5))
    assert tcgdex.available_cards("Neo_Genesis") == [1, 2, 3, 4]


def test_cache_status_counts_pictures_on_disk(sandbox, neo):
    sandbox.write_sets(["Neo_Genesis", "Unmapped"], {"Neo_Genesis": "neo1"})
    neo.add_image("neo1", "1", "low", b"aaaa")
    neo.add_image("neo1", "2", "low", b"bb")
    neo.add_image("neo1", "2", "high", b"cccccc")
    tcgdex.image_file("Neo_Genesis", 1, "low")
    tcgdex.image_file("Neo_Genesis", 2, "low")
    tcgdex.image_file("Neo_Genesis", 2, "high")

    neo.requests.clear()
    status = tcgdex.cache_status(["Neo_Genesis", "Unmapped"])
    assert neo.requests == []              # status never downloads
    mapped, unmapped = status["sets"]
    assert mapped == {"name": "Neo_Genesis", "tcgdex": "neo1", "cards": 3, "available": 3,
                      "cached": {"low": 2, "high": 1}, "bytes": 12}
    assert unmapped == {"name": "Unmapped", "tcgdex": None, "cards": 0, "available": 0,
                        "cached": {"low": 0, "high": 0}, "bytes": 0}
    assert [r["card"] for r in status["recent"]] == [2, 2, 1]   # newest first
    assert status["prefetch"] == {"running": False}


def test_cache_status_reports_unknown_availability_before_the_set_list(neo):
    assert tcgdex.cache_status(["Neo_Genesis"])["sets"][0]["available"] is None
    assert neo.requests == []


# ---------- Prefetch ----------

def test_prefetch_downloads_every_available_picture(neo):
    for n in ("1", "2", "3"):
        neo.add_image("neo1", n, "low")
    assert tcgdex.start_prefetch(["Neo_Genesis"], ["low"]) is True
    state = wait_for_prefetch()
    assert (state["total"], state["done"], state["downloaded"], state["skipped"], state["failed"]) == \
        (3, 3, 3, 0, 0)
    assert state["cancelled"] is False and state["error"] is None and state["finished"]
    for n in (1, 2, 3):
        assert os.path.isfile(tcgdex.image_path("Neo_Genesis", n, "low"))


def test_prefetch_skips_cached_pictures_and_counts_failures(neo):
    neo.add_image("neo1", "1", "low")
    neo.add_image("neo1", "2", "low")       # no picture for card 3: it fails
    tcgdex.image_file("Neo_Genesis", 1, "low")
    tcgdex.start_prefetch(["Neo_Genesis"], ["low"])
    state = wait_for_prefetch()
    assert (state["total"], state["downloaded"], state["skipped"], state["failed"]) == (3, 1, 1, 1)


def test_prefetch_covers_each_size_asked_for(neo):
    for n in ("1", "2", "3"):
        neo.add_image("neo1", n, "low")
        neo.add_image("neo1", n, "high")
    tcgdex.start_prefetch(["Neo_Genesis"], ["low", "high"])
    assert wait_for_prefetch()["downloaded"] == 6


def test_prefetch_records_a_set_list_failure_and_finishes(neo):
    neo.offline = True
    tcgdex.start_prefetch(["Neo_Genesis"], ["low"])
    state = wait_for_prefetch()
    assert state["total"] == 0
    assert state["error"].startswith("Neo_Genesis:")


def test_only_one_prefetch_runs_at_a_time(neo):
    tcgdex._job["running"] = True          # as if a job were under way
    try:
        assert tcgdex.start_prefetch(["Neo_Genesis"], ["low"]) is False
    finally:
        tcgdex._job["running"] = False
    assert neo.requests == []


def test_stop_prefetch_cancels_before_downloading(neo, monkeypatch):
    for n in ("1", "2", "3"):
        neo.add_image("neo1", n, "low")
    real_available = tcgdex.available_cards

    def stop_during_planning(*args, **kwargs):
        tcgdex.stop_prefetch()
        return real_available(*args, **kwargs)
    monkeypatch.setattr(tcgdex, "available_cards", stop_during_planning)

    tcgdex.start_prefetch(["Neo_Genesis"], ["low"])
    state = wait_for_prefetch()
    assert state["cancelled"] is True
    assert state["downloaded"] == 0
    assert neo.image_requests() == []


# ---------- _fetch error handling (urlopen patched) ----------

class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def test_fetch_returns_the_body_and_identifies_itself(monkeypatch):
    seen = {}

    def fake_urlopen(request, timeout):
        seen["url"], seen["agent"], seen["timeout"] = (
            request.full_url, request.get_header("User-agent"), timeout)
        return FakeResponse(b"payload")
    monkeypatch.setattr(tcgdex.urllib.request, "urlopen", fake_urlopen)

    assert tcgdex._fetch("https://example.invalid/x") == b"payload"
    assert seen == {"url": "https://example.invalid/x", "agent": "card-collection-manager",
                    "timeout": tcgdex.TIMEOUT}


@pytest.mark.parametrize("error, expected, message", [
    (urllib.error.HTTPError("u", 404, "Not Found", {}, None), tcgdex.NoImage, "not found"),
    (urllib.error.HTTPError("u", 503, "Busy", {}, None), tcgdex.Unavailable, "HTTP 503"),
    (urllib.error.URLError("no route"), tcgdex.Unavailable, "couldn't reach"),
    (TimeoutError("timed out"), tcgdex.Unavailable, "couldn't reach"),
])
def test_fetch_maps_errors(monkeypatch, error, expected, message):
    def fake_urlopen(request, timeout):
        raise error
    monkeypatch.setattr(tcgdex.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(expected, match=message):
        tcgdex._fetch("https://example.invalid/x")
