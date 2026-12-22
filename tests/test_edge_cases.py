"""Rare paths in server.py, tcgdex.py and importer.py: races between downloads,
stopping at awkward moments, crashes, missing folders and startup.

Kept apart from the main test files, which cover the everyday behaviour.
"""
import http.server
import json
import logging
import os
import runpy
import socketserver
import sys

import pytest

import importer
import server
import tcgdex
from conftest import wait_for_import, wait_for_prefetch
from factories import card


@pytest.fixture
def neo(sandbox, fake_tcgdex):
    """Neo_Genesis (neo1) with three matching cards, its details offering a symbol."""
    sandbox.write_sets(["Neo_Genesis"], {"Neo_Genesis": "neo1"})
    for number, name in ((1, "Ampharos"), (2, "Azumarill"), (3, "Bellossom")):
        sandbox.write_card("Neo_Genesis", number, card(name, number))
    fake_tcgdex.add_set("neo1", [("1", "Ampharos"), ("2", "Azumarill"), ("3", "Bellossom")], symbol=True)
    return fake_tcgdex


class SlotTakenByAnotherRequest:
    """Stands in for tcgdex._download_slots: while "waiting" for a slot,
    another request finishes the same download (writes the file)."""

    def __init__(self, path):
        self.path = path

    def __enter__(self):
        tcgdex._write_atomic(self.path, b"downloaded by the other request")

    def __exit__(self, *exc):
        return False


# ---------- tcgdex: downloads ----------

def test_fetch_posts_json_when_given_data(monkeypatch):
    seen = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b"{}"

    def fake_urlopen(request, timeout):
        seen.update(method=request.get_method(), data=request.data,
                    type=request.get_header("Content-type"))
        return Response()
    monkeypatch.setattr(tcgdex.urllib.request, "urlopen", fake_urlopen)

    assert tcgdex._fetch("https://example.invalid/graphql", b'{"query": "{sets{id}}"}') == b"{}"
    assert seen == {"method": "POST", "data": b'{"query": "{sets{id}}"}', "type": "application/json"}


def test_image_file_uses_a_picture_another_request_just_downloaded(neo, monkeypatch):
    path = tcgdex.image_path("Neo_Genesis", 1, "low")
    monkeypatch.setattr(tcgdex, "_download_slots", SlotTakenByAnotherRequest(path))
    assert tcgdex.image_file("Neo_Genesis", 1, "low") == path
    assert neo.image_requests() == []        # only the set list was fetched
    assert tcgdex.cache_status([])["session"]["downloads"] == 0


def test_symbol_file_uses_a_symbol_another_request_just_downloaded(neo, monkeypatch):
    path = tcgdex.symbol_path("Neo_Genesis")
    monkeypatch.setattr(tcgdex, "_download_slots", SlotTakenByAnotherRequest(path))
    assert tcgdex.symbol_file("Neo_Genesis") == path
    assert neo.requests == [f"{tcgdex.API}/sets/neo1"]


def test_symbol_file_when_the_cached_details_vanished(neo):
    tcgdex.set_index("neo1")                  # in memory and on disk
    os.remove(tcgdex._index_path("neo1"))     # e.g. cache/ deleted while the server runs
    with pytest.raises(tcgdex.NoImage, match="no symbol"):
        tcgdex.symbol_file("Neo_Genesis")


def test_catalog_symbol_is_downloaded_once(sandbox, fake_tcgdex):
    fake_tcgdex.add_catalog(dict(id="ex3", name="Dragon", symbol=f"{fake_tcgdex.ASSETS}/ex3/symbol", cards=[]))
    fake_tcgdex.responses[f"{fake_tcgdex.ASSETS}/ex3/symbol.png"] = b"PNG"
    path = tcgdex.catalog_symbol_file("ex3")
    fake_tcgdex.requests.clear()
    assert tcgdex.catalog_symbol_file("ex3") == path
    assert fake_tcgdex.requests == []


# ---------- tcgdex: cache status with missing folders ----------

def test_cache_status_copes_with_a_listed_set_without_a_folder(neo):
    status = tcgdex.cache_status(["Neo_Genesis", "Ghost"])
    assert status["sets"][1] == {"name": "Ghost", "tcgdex": None, "cards": 0, "available": 0,
                                 "cached": {"low": 0, "high": 0}, "bytes": 0}


def test_cache_status_ignores_other_files_in_the_picture_folder(neo):
    neo.add_image("neo1", "1", "low", b"1234")
    tcgdex.image_file("Neo_Genesis", 1, "low")
    folder = os.path.dirname(tcgdex.image_path("Neo_Genesis", 1, "low"))
    for stray in ("2-low.webp.4242.part", "notes.txt", "2-medium.webp"):
        with open(os.path.join(folder, stray), "wb") as f:
            f.write(b"xx")
    entry = tcgdex.cache_status(["Neo_Genesis"])["sets"][0]
    assert entry["cached"] == {"low": 1, "high": 0} and entry["bytes"] == 4


def test_available_cards_for_a_mapped_set_whose_folder_is_gone(sandbox, neo):
    sandbox.set_map_file.write_text(json.dumps({"Neo_Genesis": "neo1", "Ghost": "neo1"}), encoding="utf8")
    assert tcgdex.available_cards("Ghost") == []


# ---------- tcgdex: prefetch ----------

def test_a_cancelled_prefetch_download_does_nothing(neo):
    tcgdex.stop_prefetch()
    tcgdex._fetch_one("Neo_Genesis", 1, "low")
    assert neo.requests == []


def test_stopping_while_planning_skips_the_remaining_sets(sandbox, neo, monkeypatch):
    sandbox.write_sets(["Neo_Genesis", "Neo_Discovery"], {"Neo_Genesis": "neo1", "Neo_Discovery": "neo2"})
    real_available = tcgdex.available_cards

    def stop_after_first_set(*args, **kwargs):
        tcgdex.stop_prefetch()
        return real_available(*args, **kwargs)
    monkeypatch.setattr(tcgdex, "available_cards", stop_after_first_set)

    tcgdex.start_prefetch(["Neo_Genesis", "Neo_Discovery"], ["low"])
    state = wait_for_prefetch()
    assert state["cancelled"] and state["total"] == 3      # only Neo Genesis was planned
    assert f"{tcgdex.API}/sets/neo2" not in neo.requests


def test_a_crashing_prefetch_reports_the_error_and_stops(neo, monkeypatch, caplog):
    def broken(*args, **kwargs):
        raise RuntimeError("boom")
    monkeypatch.setattr(tcgdex, "available_cards", broken)

    with caplog.at_level(logging.ERROR, logger="tcgdex"):
        tcgdex.start_prefetch(["Neo_Genesis"], ["low"])
        state = wait_for_prefetch()
    assert state["running"] is False and state["error"] == "boom" and state["finished"]
    assert "prefetch crashed" in caplog.text


# ---------- importer ----------

def details(local_id, name):
    return {"localId": str(local_id), "name": name, "category": "Pokemon"}


@pytest.fixture
def two_sets(sandbox, fake_tcgdex):
    """An empty collection and two sets on TCGdex, ready to import."""
    sandbox.write_sets([], {})
    fake_tcgdex.add_catalog(
        dict(id="ex3", name="Dragon", released="2003-11-24", cards=[details(1, "Absol"), details(2, "Altaria")]),
        dict(id="ex4", name="Team Magma", released="2004-03-15", cards=[details(1, "Aggron")]),
    )
    return fake_tcgdex


def test_catalog_without_a_sets_file(sandbox, two_sets):
    os.remove(sandbox.data_dir / "sets.json")
    assert [(s["id"], s["folder"]) for s in importer.catalog()] == [("ex3", None), ("ex4", None)]


def test_two_imports_started_at_once_run_only_one(two_sets, monkeypatch):
    real_catalog = importer.catalog

    def another_import_starts_meanwhile():
        importer._job["running"] = True
        return real_catalog()
    monkeypatch.setattr(importer, "catalog", another_import_starts_meanwhile)
    try:
        assert importer.start(["ex3"]) is False
    finally:
        importer._job["running"] = False
    assert two_sets.requests == [tcgdex.GRAPHQL]        # nothing downloaded for the import


def test_stopping_between_sets_marks_the_rest_stopped(sandbox, two_sets, monkeypatch):
    real_add = importer._add_set

    def stop_once_added(*args):
        folder = real_add(*args)
        importer.stop()
        return folder
    monkeypatch.setattr(importer, "_add_set", stop_once_added)

    assert importer.start(["ex3", "ex4"])
    state = wait_for_import()
    assert state["cancelled"] and [s["status"] for s in state["sets"]] == ["done", "stopped"]
    assert json.loads((sandbox.data_dir / "sets.json").read_text(encoding="utf8")) == ["Dragon"]


def test_stopping_during_the_last_card_adds_nothing(sandbox, two_sets, monkeypatch):
    monkeypatch.setattr(tcgdex, "WORKERS", 1)           # cards one at a time, in order
    real_details = tcgdex.card_details

    def stop_after_last_card(card_id):
        result = real_details(card_id)
        if card_id == "ex3-2":
            importer.stop()
        return result
    monkeypatch.setattr(tcgdex, "card_details", stop_after_last_card)

    assert importer.start(["ex3"])
    state = wait_for_import()
    assert state["sets"][0]["status"] == "stopped"
    assert not (sandbox.data_dir / "Dragon").exists()
    assert "Dragon" not in tcgdex.set_map()


def test_a_set_whose_details_list_no_cards_fails(sandbox, two_sets):
    # The catalog promised cards, but the set's own details have none.
    two_sets.responses[f"{tcgdex.API}/sets/ex4"] = json.dumps(
        {"id": "ex4", "name": "Team Magma", "cards": []}).encode("utf8")
    assert importer.start(["ex4"])
    entry = wait_for_import()["sets"][0]
    assert entry["status"] == "failed" and "no card list" in entry["error"]
    assert not (sandbox.data_dir / "Team_Magma").exists()


# ---------- server ----------

def test_prefetch_request_with_a_broken_body_uses_the_defaults(sandbox, live_server, monkeypatch):
    sandbox.write_sets(["Base_Set", "Jungle"])
    calls = []
    monkeypatch.setattr(tcgdex, "start_prefetch", lambda names, sizes: calls.append((names, sizes)) or True)
    assert live_server.post("/api/cache/prefetch", "{broken").status == 200
    assert calls == [(["Base_Set", "Jungle"], ["low"])]


def test_unknown_post_always_gets_its_404(sandbox, live_server):
    # The body must be read before replying, or Windows can reset the
    # connection before the client sees the 404: about 3 requests in 100
    # failed that way, so 300 tries all but guarantee catching it.
    for _ in range(300):
        assert live_server.post("/nope", {}).status == 404


@pytest.mark.parametrize("path", ["/api/cache/stop", "/api/import/stop"])
def test_stop_requests_with_a_body_always_get_their_answer(sandbox, live_server, path):
    # Same as the 404 above: a body left unread can cost the client the response.
    for _ in range(300):
        assert live_server.post(path, {"reason": "user clicked stop"}).json() == {"success": True}


@pytest.mark.parametrize("length", ["abc", "0"])
def test_unknown_post_with_an_odd_or_empty_length_is_404(sandbox, live_server, length):
    response = live_server.request("POST", "/nope", headers={"Content-Length": length})
    assert response.status == 404


def test_running_server_py_serves_on_port_8000_until_ctrl_c(monkeypatch, capsys):
    started, logging_config = [], {}

    def no_bind(self):                        # never really take port 8000
        self.server_name, self.server_port = "localhost", self.server_address[1]

    def serve_until_ctrl_c(self, poll_interval=0.5):
        started.append(self)
        raise KeyboardInterrupt
    monkeypatch.setattr(http.server.HTTPServer, "server_bind", no_bind)
    monkeypatch.setattr(socketserver.TCPServer, "server_activate", lambda self: None)
    monkeypatch.setattr(socketserver.BaseServer, "serve_forever", serve_until_ctrl_c)
    monkeypatch.setattr(logging, "basicConfig", lambda **kwargs: logging_config.update(kwargs))
    monkeypatch.setattr(sys, "argv", ["server.py", "--log-level", "INFO"])

    runpy.run_path(server.__file__, run_name="__main__")      # returns: Ctrl+C is handled

    (httpd,) = started
    httpd.server_close()
    assert httpd.server_address == ("127.0.0.1", 8000)
    assert httpd.request_queue_size == 128
    assert httpd.RequestHandlerClass.__name__ == "CardHandler"
    assert logging_config["level"] == "INFO"
    assert "Serving card viewer at http://localhost:8000/" in capsys.readouterr().out
