"""server.py: the JSON API, static files and saving, over real HTTP on a local port.

Card data lives in the sandbox folder, `git status` is faked, and TCGdex is
either faked (fake_tcgdex) or stubbed at the tcgdex.image_file level.
"""
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import pytest

import datastore
import server
import tcgdex
from factories import card, copy


@pytest.fixture
def collection(sandbox):
    """Two sets: Base_Set with a gap and a broken file, Jungle with one card."""
    sandbox.write_sets(["Base_Set", "Jungle", "Empty Set"], {"Base_Set": "base1"})
    sandbox.write_card("Base_Set", 1, card("Alakazam", 1, [
        copy(2, "Normal", "English", "Mint"),
        copy(1, "Normal", "Japanese", "Good", notes="signed"),
        copy(1, "Shadowless", "English", "Excellent"),
    ], rarity="Rare Holo", supertype="Pokemon"))
    sandbox.write_card("Base_Set", 2, card("Blastoise", 2, rarity="Rare Holo"))   # not owned
    # 3 is missing
    sandbox.write_card("Base_Set", 4, "{not json")
    sandbox.write_card("Base_Set", 5, card("Chansey", 5, [copy(3, "Normal", "English")]))
    sandbox.write_card("Jungle", 1, card("Clefable", 1, [copy(1, "Edition 1", "German")]))
    return sandbox


# ---------- Pure functions ----------

def test_summarize_card_totals_copies_by_version_condition_and_language():
    summary = server.summarize_card(card("Alakazam", 1, [
        copy(2, "Normal", "English", "Mint"),
        copy(1, "Normal", "Japanese", "Mint"),
        copy(1, "Shadowless", "English", "Good"),
    ], rarity="Rare Holo", supertype="Pokemon"))
    assert summary["name"] == "Alakazam"
    assert (summary["number"], summary["rarity"], summary["supertype"]) == ("1", "Rare Holo", "Pokemon")
    assert summary["copies"] == 4
    assert summary["versions"] == {"Normal": 3, "Shadowless": 1}
    assert summary["conditions"] == {"Mint": 3, "Good": 1}
    assert summary["languages"] == {"English": 3, "Japanese": 1}
    assert summary["variants"] == {"Normal": {"English": 2, "Japanese": 1}, "Shadowless": {"English": 1}}
    assert len(summary["collection"]) == 3


@pytest.mark.parametrize("quantity", ["", "two", None, [1]])
def test_summarize_card_counts_bad_quantities_as_zero(quantity):
    summary = server.summarize_card({"Name": "X", "Collection": [{"quantity": quantity}]})
    assert summary["copies"] == 0


def test_summarize_card_handles_a_bare_file():
    summary = server.summarize_card({})
    assert summary["name"] == "" and summary["copies"] == 0 and summary["versions"] == {}


def test_card_count_is_the_highest_card_number(collection):
    collection.write_card("Base_Set", "notes", {})     # not a card file
    assert server.card_count("Base_Set") == 5
    assert server.card_count("Empty Set") == 0
    assert server.card_count("No_Such_Set") == 0


def test_changed_cards_parses_git_status(sandbox):
    sandbox.git_output = "\0".join([
        " M Pokemon/Base_Set/4.json",
        "A  Pokemon/Base_Set/12.json",
        "?? Pokemon/Jungle/7.json",
        "R  Pokemon/Jungle/9.json", "Pokemon/Jungle/8.json",   # rename: old path follows
        " M Pokemon/sets.json",                                  # not a card file
        " M Pokemon/card-manager-webapp.zip",
        " M audit-log.jsonl",                                    # not counted as a change
        "",
    ])
    assert datastore.changed_cards() == {
        "available": True,
        "changes": {"Base_Set": [4, 12], "Jungle": [7, 9]},
        "cards": 4,
        "files": 6,
    }


def test_changed_cards_without_git(sandbox):
    sandbox.git_available = False
    assert datastore.changed_cards() == {"available": False, "changes": {}, "cards": 0, "files": 0}


# ---------- GET /api/... ----------

def test_api_sets_lists_sets_with_counts(collection, live_server):
    response = live_server.get("/api/sets")
    assert response.status == 200
    assert response.headers["Content-Type"] == "application/json"
    assert response.json() == [
        {"name": "Base_Set", "count": 5, "released": None},
        {"name": "Jungle", "count": 1, "released": None},
        {"name": "Empty Set", "count": 0, "released": None},
    ]


def test_api_sets_gives_release_dates_from_cached_set_details(sandbox, fake_tcgdex, live_server):
    sandbox.write_sets(["Base_Set", "Jungle"], {"Base_Set": "base1", "Jungle": "base2"})
    fake_tcgdex.add_set("base1", [], released="1999-01-09")
    fake_tcgdex.add_set("base2", [], released="1999-06-16")
    tcgdex.set_index("base1")          # cache Base Set's details, as a symbol request would
    fake_tcgdex.requests.clear()

    sets = live_server.get("/api/sets").json()

    assert [s["released"] for s in sets] == ["1999-01-09", None]
    assert fake_tcgdex.requests == []  # never downloads just to list sets


def test_api_set_summary_has_one_entry_per_number(collection, live_server):
    collection.git_output = " M Pokemon/Base_Set/2.json\0"
    response = live_server.get("/api/sets/Base_Set")
    assert response.status == 200
    body = response.json()
    assert body["name"] == "Base_Set"
    cards = {c["card"]: c for c in body["cards"]}
    assert sorted(cards) == [1, 2, 3, 4, 5]

    assert cards[1]["name"] == "Alakazam" and cards[1]["copies"] == 4
    assert cards[1]["languages"] == {"English": 3, "Japanese": 1}
    assert cards[1]["collection"][1]["notes"] == "signed"
    assert cards[2]["copies"] == 0 and cards[2]["changed"] is True
    assert cards[1]["changed"] is False
    assert cards[3] == {"card": 3, "changed": False, "error": "missing"}
    assert cards[4] == {"card": 4, "changed": False, "error": "invalid JSON"}


def test_api_set_summary_decodes_set_names(collection, live_server):
    response = live_server.get("/api/sets/" + quote("Empty Set"))
    assert response.status == 200
    assert response.json() == {"name": "Empty Set", "cards": []}


def test_api_set_summary_unknown_set_is_404(collection, live_server):
    response = live_server.get("/api/sets/Nope")
    assert response.status == 404
    assert response.json() == {"message": "Unknown set"}


def test_overview_reports_its_progress(sandbox, live_server, monkeypatch):
    sandbox.write_sets(["Jungle"])
    for number in range(1, 4):
        sandbox.write_card("Jungle", number, card(f"Card {number}", number, [copy(1)]))
    reading, release, real = threading.Event(), threading.Event(), server.read_valued

    def pause_at_last(item):
        if item[1] == 3:
            reading.set()
            assert release.wait(10)
        return real(item)
    monkeypatch.setattr(server, "read_valued", pause_at_last)
    with ThreadPoolExecutor(1) as pool:
        overview = pool.submit(live_server.get, "/api/overview")
        try:
            assert reading.wait(5)
            deadline = time.time() + 5
            while (progress := live_server.get("/api/overview/progress").json())["done"] < 2 and time.time() < deadline:
                time.sleep(0.01)
            assert progress == {"done": 2, "total": 3}
        finally:
            release.set()
        assert overview.result(timeout=5).json()["sets"][0]["owned"] == 3
    assert live_server.get("/api/overview/progress").json() == {"done": 3, "total": 3}


def test_api_overview_totals_each_set(collection, live_server):
    collection.git_output = " M Pokemon/Jungle/1.json\0"
    sets = {s["name"]: s for s in live_server.get("/api/overview").json()["sets"]}
    assert sets["Base_Set"] == {
        "name": "Base_Set", "cards": 5, "owned": 2, "copies": 7, "unreadable": 2,
        "versions": {"Normal": 6, "Shadowless": 1},
        "languages": {"English": 6, "Japanese": 1},
        "changed": 0,
        "value": {"tcgplayer": {"total": 0, "priced": 0}, "cardmarket": {"total": 0, "priced": 0}},   # no prices downloaded
    }
    assert sets["Jungle"]["owned"] == 1 and sets["Jungle"]["changed"] == 1
    assert sets["Empty Set"]["cards"] == 0


def search_hits(live_server, query):
    response = live_server.get("/api/search?q=" + quote(query))
    assert response.status == 200
    body = response.json()
    assert body["query"] == query
    return [(c["set"], c["card"]) for c in body["cards"]]


def test_api_search_matches_names_in_every_set(collection, live_server):
    collection.write_card("Jungle", 2, card("Chansey", 3))
    collection.git_output = " M Pokemon/Jungle/2.json\0"
    body = live_server.get("/api/search?q=chan").json()
    assert [(c["set"], c["card"]) for c in body["cards"]] == [("Base_Set", 5), ("Jungle", 2)]
    hit = body["cards"][0]
    assert hit["name"] == "Chansey" and hit["copies"] == 3 and hit["changed"] is False
    assert hit["variants"] == {"Normal": {"English": 3}}
    assert body["cards"][1]["changed"] is True


def test_api_search_ignores_case_accents_and_spaces(collection, live_server):
    collection.write_card("Jungle", 2, card("Pokémon Breeder", 2))
    assert search_hits(live_server, "  POKEMON ") == [("Jungle", 2)]
    assert search_hits(live_server, "pokémon b") == [("Jungle", 2)]


def test_api_search_matches_exact_card_and_printed_numbers(collection, live_server):
    collection.write_card("Jungle", 2, card("Holo Thing", "H1"))
    assert search_hits(live_server, "1") == [("Base_Set", 1), ("Jungle", 1)]
    assert search_hits(live_server, "#5") == [("Base_Set", 5)]
    assert search_hits(live_server, "h1") == [("Jungle", 2)]
    assert search_hits(live_server, "12") == []          # numbers match exactly, not by prefix


def test_api_search_skips_missing_and_broken_files(collection, live_server):
    assert search_hits(live_server, "3") == []           # Base_Set/3 is missing
    assert search_hits(live_server, "4") == []           # Base_Set/4 isn't valid JSON


@pytest.mark.parametrize("path", ["/api/search", "/api/search?q=", "/api/search?q=%20%20"])
def test_api_search_without_a_query_finds_nothing(collection, live_server, path):
    assert live_server.get(path).json()["cards"] == []


def test_api_changes(collection, live_server):
    collection.git_output = " M Pokemon/Base_Set/1.json\0"
    assert live_server.get("/api/changes").json() == {
        "available": True, "changes": {"Base_Set": [1]}, "cards": 1, "files": 1}


def test_api_cache_reports_status_without_downloading(collection, fake_tcgdex, live_server):
    body = live_server.get("/api/cache").json()
    assert [s["name"] for s in body["sets"]] == ["Base_Set", "Jungle", "Empty Set"]
    assert body["sets"][0]["tcgdex"] == "base1"
    assert body["prefetch"] == {"running": False}
    assert fake_tcgdex.requests == []


# ---------- GET /api/image ----------

def test_api_image_serves_and_caches_the_picture(collection, fake_tcgdex, live_server):
    fake_tcgdex.add_set("base1", [("1", "Alakazam")])
    fake_tcgdex.add_image("base1", "1", "low", b"RIFF-low")
    response = live_server.get("/api/image/Base_Set/1?size=low")
    assert response.status == 200
    assert response.body == b"RIFF-low"
    assert response.headers["Content-Type"] == "image/webp"
    assert response.headers["Content-Length"] == "8"
    assert response.headers["Cache-Control"] == "max-age=604800"

    fake_tcgdex.requests.clear()
    assert live_server.get("/api/image/Base_Set/1?size=low").body == b"RIFF-low"
    assert fake_tcgdex.requests == []


def test_api_image_defaults_to_high(collection, fake_tcgdex, live_server):
    fake_tcgdex.add_set("base1", [("1", "Alakazam")])
    fake_tcgdex.add_image("base1", "1", "high", b"big")
    assert live_server.get("/api/image/Base_Set/1").body == b"big"


@pytest.mark.parametrize("path", [
    "/api/image/Base_Set/1?size=huge",
    "/api/image/Base_Set/abc",
    "/api/image/Base_Set",
    "/api/image/Nope/1",
    "/api/image/" + quote("../Base_Set/1", safe=""),
])
def test_api_image_rejects_bad_requests(collection, fake_tcgdex, live_server, path):
    response = live_server.get(path)
    assert response.status == 400
    assert fake_tcgdex.requests == []


def test_api_image_without_a_picture_is_404(collection, fake_tcgdex, live_server):
    response = live_server.get("/api/image/Jungle/1?size=low")      # Jungle isn't mapped
    assert response.status == 404
    assert "No image" in response.json()["message"]


def test_api_image_while_offline_is_502(collection, fake_tcgdex, live_server):
    fake_tcgdex.offline = True
    response = live_server.get("/api/image/Base_Set/1?size=low")
    assert response.status == 502
    assert "couldn't reach" in response.json()["message"]


# ---------- GET /api/symbol ----------

def test_api_symbol_serves_and_caches_the_symbol(collection, fake_tcgdex, live_server):
    fake_tcgdex.add_set("base1", [("1", "Alakazam")], symbol=True)
    fake_tcgdex.add_symbol("base1", b"PNG-star")
    response = live_server.get("/api/symbol/Base_Set")
    assert response.status == 200
    assert response.body == b"PNG-star"
    assert response.headers["Content-Type"] == "image/png"
    assert response.headers["Cache-Control"] == "max-age=604800"

    fake_tcgdex.requests.clear()
    assert live_server.get("/api/symbol/Base_Set").body == b"PNG-star"
    assert fake_tcgdex.requests == []


def test_api_symbol_without_one_is_a_cacheable_404(collection, fake_tcgdex, live_server):
    fake_tcgdex.add_set("base1", [("1", "Alakazam")])         # no symbol, like Base Set
    response = live_server.get("/api/symbol/Base_Set")
    assert response.status == 404
    assert "No symbol" in response.json()["message"]
    assert response.headers["Cache-Control"] == "max-age=86400"


@pytest.mark.parametrize("path", ["/api/symbol/Nope", "/api/symbol/" + quote("../Base_Set", safe="")])
def test_api_symbol_rejects_unknown_sets(collection, fake_tcgdex, live_server, path):
    assert live_server.get(path).status == 400
    assert fake_tcgdex.requests == []


def test_api_symbol_while_offline_is_502(collection, fake_tcgdex, live_server):
    fake_tcgdex.offline = True
    response = live_server.get("/api/symbol/Base_Set")
    assert response.status == 502
    assert "couldn't reach" in response.json()["message"]


# ---------- Static files ----------

def test_root_serves_the_web_ui_without_caching(sandbox, live_server):
    (sandbox.web_dir / "index.html").write_text("<h1>cards</h1>", encoding="utf8")
    response = live_server.get("/")
    assert response.status == 200
    assert response.body == b"<h1>cards</h1>"
    assert response.headers["Cache-Control"] == "no-cache"


def test_data_prefix_serves_card_files(collection, live_server):
    response = live_server.get("/data/Base_Set/1.json")
    assert response.status == 200
    assert json.loads(response.body)["Name"] == "Alakazam"
    assert live_server.get("/data/sets.json").json() == ["Base_Set", "Jungle", "Empty Set"]


def test_data_prefix_needs_a_path_boundary(collection, sandbox, live_server):
    (sandbox.web_dir / "database.html").write_text("web file", encoding="utf8")
    assert live_server.get("/database.html").body == b"web file"


def test_static_files_cannot_escape_their_folder(collection, sandbox, live_server):
    (sandbox.root / "secret.txt").write_text("secret", encoding="utf8")
    for path in ("/../secret.txt", "/data/../../secret.txt", "/%2e%2e/secret.txt"):
        response = live_server.get(path)
        assert b"secret" not in response.body, path


def test_unknown_files_are_404(sandbox, live_server):
    assert live_server.get("/nope.js").status == 404


# ---------- POST /save ----------

def test_save_writes_the_card_file(collection, live_server):
    data = card("Alakazam", 1, [copy(5, "Normal", "English")])
    data["Name"] = "Alakazam ♂ é"       # non-ASCII is written as-is
    response = live_server.post("/save", {"set": "Base_Set", "card": "1", "data": data})
    assert response.status == 200
    assert response.json() == {"success": True, "filename": "Pokemon/Base_Set/1.json"}
    assert collection.read_card("Base_Set", 1) == data
    text = (collection.data_dir / "Base_Set" / "1.json").read_text(encoding="utf8")
    assert "Alakazam ♂ é" in text and text.startswith('{\n  "Name"')


def test_save_can_create_a_new_card_file(collection, live_server):
    response = live_server.post("/save", {"set": "Jungle", "card": 2, "data": card("Electrode", 2)})
    assert response.status == 200
    assert collection.read_card("Jungle", 2)["Name"] == "Electrode"


@pytest.mark.parametrize("set_name", ["Nope", "..", ".", "", "../Base_Set", "Base_Set/..", "sets.json"])
def test_save_refuses_unknown_or_unsafe_sets(collection, live_server, set_name):
    response = live_server.post("/save", {"set": set_name, "card": 1, "data": {}})
    assert response.status == 400
    assert response.json()["success"] is False
    assert collection.read_card("Base_Set", 1)["Name"] == "Alakazam"


@pytest.mark.parametrize("number", ["abc", "1.json", None, "../1"])
def test_save_refuses_bad_card_numbers(collection, live_server, number):
    response = live_server.post("/save", {"set": "Base_Set", "card": number, "data": {}})
    assert response.status == 400
    assert "Invalid card number" in response.json()["message"]


def test_save_reports_a_malformed_request_as_a_server_error(collection, live_server, capsys):
    response = live_server.post("/save", {"set": "Base_Set"})     # no card or data
    assert response.status == 500
    assert response.json() == {"success": False, "message": "Server error while saving."}


def test_unknown_post_is_404(sandbox, live_server):
    assert live_server.post("/nope", {}).status == 404


# ---------- POST /api/cache/... ----------

@pytest.fixture
def prefetch_calls(monkeypatch):
    """Records start_prefetch calls instead of starting a download."""
    calls = []

    def fake_start(names, sizes):
        calls.append((names, sizes))
        return True
    monkeypatch.setattr(tcgdex, "start_prefetch", fake_start)
    return calls


def test_prefetch_all_sets(collection, live_server, prefetch_calls):
    response = live_server.post("/api/cache/prefetch", {"sets": "all", "sizes": ["low", "high"]})
    assert response.status == 200 and response.json() == {"success": True}
    assert prefetch_calls == [(["Base_Set", "Jungle", "Empty Set"], ["low", "high"])]


def test_prefetch_defaults_to_all_sets_low_size(collection, live_server, prefetch_calls):
    assert live_server.post("/api/cache/prefetch").status == 200
    assert prefetch_calls == [(["Base_Set", "Jungle", "Empty Set"], ["low"])]


def test_prefetch_keeps_only_known_sets_and_sizes(collection, live_server, prefetch_calls):
    response = live_server.post("/api/cache/prefetch",
                                {"sets": ["Jungle", "Nope"], "sizes": ["huge", "high"]})
    assert response.status == 200
    assert prefetch_calls == [(["Jungle"], ["high"])]


@pytest.mark.parametrize("payload", [
    {"sets": ["Nope"]},
    {"sets": "all", "sizes": ["huge"]},
    {"sets": [], "sizes": ["low"]},
])
def test_prefetch_with_nothing_to_do_is_400(collection, live_server, prefetch_calls, payload):
    response = live_server.post("/api/cache/prefetch", payload)
    assert response.status == 400
    assert prefetch_calls == []


def test_prefetch_while_running_is_409(collection, live_server, monkeypatch):
    monkeypatch.setattr(tcgdex, "start_prefetch", lambda names, sizes: False)
    response = live_server.post("/api/cache/prefetch", {"sets": "all"})
    assert response.status == 409
    assert response.json()["message"] == "A download is already running."


def test_prefetch_runs_end_to_end(collection, fake_tcgdex, live_server):
    from conftest import wait_for_prefetch
    fake_tcgdex.add_set("base1", [("1", "Alakazam"), ("2", "Blastoise"), ("5", "Chansey")])
    for n in ("1", "2", "5"):
        fake_tcgdex.add_image("base1", n, "low")
    assert live_server.post("/api/cache/prefetch", {"sets": ["Base_Set"]}).status == 200
    state = wait_for_prefetch()
    assert state["downloaded"] == 3 and state["failed"] == 0
    status = live_server.get("/api/cache").json()
    assert status["sets"][0]["cached"] == {"low": 3, "high": 0}


def test_stop_prefetch(sandbox, live_server):
    response = live_server.post("/api/cache/stop")
    assert response.status == 200 and response.json() == {"success": True}
    assert tcgdex._cancel.is_set()
