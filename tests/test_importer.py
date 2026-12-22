"""importer.py and the catalog: listing every set, and adding sets with nothing owned."""
import json
import os
import time

import pytest

import importer
import tcgdex
from conftest import wait_for_import
from factories import card, copy


def details(local_id, name, **extra):
    return {"localId": str(local_id), "name": name, "category": "Pokemon", **extra}


@pytest.fixture
def shop(sandbox, fake_tcgdex):
    """Jungle is in the collection; EX Dragon, Promos and an unlisted set aren't."""
    sandbox.write_sets(["Jungle", "World_Collection"], {"Jungle": "base2", "World_Collection": None})
    sandbox.write_card("Jungle", 1, card("Clefable", 1, [copy(2)]))
    sandbox.write_card("World_Collection", 1, card("Pikachu", 1))
    fake_tcgdex.add_catalog(
        dict(id="base2", name="Jungle", released="1999-06-16", series="Base", cards=[details(1, "Clefable")]),
        dict(id="promo", name="Promos", released="2004-01-01",
             cards=[details("P10", "Mew"), details("P9", "Muk"), details("2", "Abra"), details("ONE", "Lugia")]),
        dict(id="ex3", name="Dragon & Friends", released="2003-11-24", symbol="https://assets.tcgdex.net/ex3/symbol",
             cards=[details(1, "Absol", rarity="Rare"), details(2, "Altaria")]),
        dict(id="A1", name="Pocket", series_id="tcgp", total=5, cards=[]),
    )
    return fake_tcgdex


def run_import(*ids):
    assert importer.start(list(ids))
    return wait_for_import()


def sets_json(sandbox):
    return json.loads((sandbox.data_dir / "sets.json").read_text(encoding="utf8"))


# ---------- Catalog ----------

def test_catalog_lists_every_set_oldest_first_and_marks_imported_ones(shop):
    sets = importer.catalog()
    assert [(s["id"], s["folder"]) for s in sets] == [
        ("base2", "Jungle"), ("ex3", None), ("promo", None), ("A1", None),
        ("local:World_Collection", "World_Collection")]
    pocket, local = sets[3], sets[4]
    assert (pocket["digital"], pocket["cards"], pocket["total"]) == (True, 0, 5)
    assert (local["name"], local["cards"]) == ("World Collection", 1)


def test_catalog_is_downloaded_once_a_day(shop):
    tcgdex.catalog()
    tcgdex.catalog()
    assert shop.requests == [tcgdex.GRAPHQL]
    old = time.time() - tcgdex.CATALOG_MAX_AGE - 1
    os.utime(tcgdex._catalog_path(), (old, old))
    tcgdex.catalog()
    assert len(shop.requests) == 2


def test_catalog_falls_back_to_an_old_copy_offline(shop):
    tcgdex.catalog()
    os.utime(tcgdex._catalog_path(), (0, 0))
    shop.offline = True
    assert len(tcgdex.catalog()) == 4


def test_catalog_without_any_copy_is_unavailable_offline(shop, live_server):
    shop.offline = True
    with pytest.raises(tcgdex.Unavailable):
        tcgdex.catalog()
    assert live_server.get("/api/catalog").status == 502


def test_catalog_symbol(shop, live_server):
    shop.responses["https://assets.tcgdex.net/ex3/symbol.png"] = b"PNG"
    assert live_server.get("/api/catalog/symbol/ex3").body == b"PNG"
    assert live_server.get("/api/catalog/symbol/promo").status == 404
    assert live_server.get("/api/catalog/symbol/..%2F..%2Fx").status == 404


# ---------- Conversion ----------

def test_convert_card_matches_the_collection_format():
    converted = importer.convert_card({
        "category": "Pokemon", "localId": "4", "name": "Charizard", "illustrator": "Mitsuhiro Arita",
        "rarity": "Rare", "hp": 120, "level": 76, "types": ["Fire"], "stage": "Stage2",
        "evolveFrom": "Charmeleon", "dexId": [6], "retreat": 3,
        "abilities": [{"type": "Pokemon Power", "name": "Energy Burn", "effect": "Burn."}],
        "attacks": [{"cost": ["Fire", "Fire"], "name": "Fire Spin", "effect": "Discard 2.", "damage": 100},
                    {"name": "Growl"}, {"name": "Punch", "damage": "20×"}],
        "weaknesses": [{"type": "Water", "value": "×2"}],
        "resistances": [{"type": "Fighting", "value": "-30"}],
    }, "Base Set", "Base", "base1")
    assert converted == {"Name": "Charizard", "Collection": [], "Details": {
        "subtype": "Stage 2", "supertype": "Pokemon", "number": "4", "artist": "Mitsuhiro Arita",
        "series": "Base", "set": "Base Set", "setCode": "base1", "rarity": "Rare", "hp": "120", "level": "76",
        "evolvesFrom": "Charmeleon", "types": ["Fire"],
        "ability": {"name": "Energy Burn", "text": "Burn.", "type": "Pokemon Power"},
        "attacks": [
            {"name": "Fire Spin", "cost": ["Fire", "Fire"], "convertedEnergyCost": 2, "damage": "100",
             "text": "Discard 2."},
            {"name": "Growl", "cost": [], "convertedEnergyCost": 0, "damage": "", "text": ""},
            {"name": "Punch", "cost": [], "convertedEnergyCost": 0, "damage": "20x", "text": ""}],
        "weaknesses": [{"type": "Water", "value": "x2"}],
        "resistances": [{"type": "Fighting", "value": "-30"}],
        "retreatCost": ["Colorless"] * 3, "convertedRetreatCost": 3, "nationalPokedexNumber": 6}}


@pytest.mark.parametrize("source, subtype", [
    ({"category": "Trainer", "trainerType": "Supporter"}, "Supporter"),
    ({"category": "Energy", "energyType": "Normal"}, "Basic"),
    ({"category": "Energy", "energyType": "Special"}, "Special"),
    ({"category": "Pokemon", "suffix": "EX"}, "EX"),
    ({}, ""),
])
def test_convert_card_subtypes(source, subtype):
    assert importer.convert_card(source, "S", "S", "s")["Details"]["subtype"] == subtype


def test_convert_card_keeps_text_extra_abilities_and_odd_numbers():
    d = importer.convert_card({"localId": "%3F", "rarity": "None", "effect": "Draw.",
                               "abilities": [{"name": "A"}, {"name": "B"}]}, "S", "S", "s")["Details"]
    assert d["number"] == "?" and d["text"] == ["Draw."] and "rarity" not in d
    assert d["ability"]["name"] == "A" and [a["name"] for a in d["abilities"]] == ["A", "B"]


@pytest.mark.parametrize("name, folder", [
    ("FireRed & LeafGreen", "FireRed_and_LeafGreen"),
    ("Pokémon GO", "Pokemon_GO"),
    ("McDonald's Collection 2011", "McDonalds_Collection_2011"),
    ("EX trainer Kit (Latios)", "EX_trainer_Kit_Latios"),
    ("../../evil", "evil"),
    ("JUNGLE", "JUNGLE_x1-5"),       # taken (folders ignore case on Windows)
    ("???", "x1-5"),
])
def test_folder_name(name, folder):
    assert importer.folder_name(name, "x1-5", {"Jungle"}) == folder


# ---------- Importing ----------

def test_import_adds_the_set_with_nothing_owned(sandbox, shop):
    state = run_import("ex3")
    assert (state["done"], state["total"], state["cancelled"]) == (2, 2, False)
    assert state["sets"][0]["status"] == "done" and state["sets"][0]["folder"] == "Dragon_and_Friends"

    assert sets_json(sandbox) == ["Dragon_and_Friends", "Jungle", "World_Collection"]
    assert tcgdex.set_map()["Dragon_and_Friends"] == "ex3"
    first = sandbox.read_card("Dragon_and_Friends", 1)
    assert (first["Name"], first["Collection"], first["Details"]["rarity"]) == ("Absol", [], "Rare")
    assert sandbox.read_card("Jungle", 1)["Collection"] == [copy(2)]        # untouched
    assert next(s for s in importer.catalog() if s["id"] == "ex3")["folder"] == "Dragon_and_Friends"


def test_import_numbers_files_in_printed_order(sandbox, shop):
    run_import("promo")
    cards = [sandbox.read_card("Promos", n)["Details"]["number"] for n in (1, 2, 3, 4)]
    assert cards == ["2", "P9", "P10", "ONE"]


def test_imported_cards_find_their_pictures_even_without_digits(sandbox, shop):
    shop.add_set("promo", [("ONE", "Lugia")])
    sandbox.write_sets(["Promos"], {"Promos": "promo"})
    sandbox.write_card("Promos", 1, card("Lugia", "ONE"))
    assert tcgdex.find_card("Promos", 1)["image"].endswith("/promo/ONE")


def test_card_ids_are_asked_for_as_tcgdex_spells_them(shop):
    shop.responses[f"{tcgdex.API}/cards/exu-%253F"] = b'{"name": "Unown"}'
    assert tcgdex.card_details("exu-%3F") == {"name": "Unown"}


def test_a_card_without_details_keeps_its_name_and_number(sandbox, shop):
    del shop.responses[f"{tcgdex.API}/cards/ex3-2"]
    assert run_import("ex3")["sets"][0]["incomplete"] == 1
    second = sandbox.read_card("Dragon_and_Friends", 2)
    assert (second["Name"], second["Details"]["number"]) == ("Altaria", "2")


def test_a_failed_set_leaves_nothing_behind_and_the_rest_go_on(sandbox, shop, monkeypatch):
    real, tries = shop.fetch, []

    def flaky(url, data=None):
        if url.endswith("/cards/ex3-2"):
            tries.append(url)
            raise tcgdex.Unavailable("HTTP 500")
        return real(url, data)
    monkeypatch.setattr(tcgdex, "_fetch", flaky)
    state = run_import("ex3", "promo")
    assert [s["status"] for s in state["sets"]] == ["failed", "done"]
    assert "HTTP 500" in state["sets"][0]["error"]
    assert len(tries) == importer.ATTEMPTS
    assert state["done"] == state["total"]
    assert sets_json(sandbox) == ["Jungle", "Promos", "World_Collection"]
    assert not (sandbox.data_dir / "Dragon_and_Friends").exists()


def test_a_brief_outage_is_retried(sandbox, shop, monkeypatch):
    real, tries = shop.fetch, []

    def flaky(url, data=None):
        if url.endswith("/cards/ex3-1") and not tries:
            tries.append(url)
            raise tcgdex.Unavailable("timeout")
        return real(url, data)
    monkeypatch.setattr(tcgdex, "_fetch", flaky)
    assert run_import("ex3")["sets"][0]["status"] == "done"


def test_an_unlisted_folder_is_never_overwritten(sandbox, shop):
    sandbox.write_card("Dragon_and_Friends", 1, card("Mine", 1, [copy(3)]))
    state = run_import("ex3")
    assert state["sets"][0]["status"] == "failed" and "already exists" in state["sets"][0]["error"]
    assert sandbox.read_card("Dragon_and_Friends", 1)["Name"] == "Mine"


def test_a_failure_while_listing_the_set_is_undone(sandbox, shop, monkeypatch):
    real = tcgdex._write_atomic

    def full_disk(path, data):
        if path.endswith("sets.json") and not path.endswith("tcgdex_sets.json"):
            raise OSError("disk full")
        real(path, data)
    monkeypatch.setattr(tcgdex, "_write_atomic", full_disk)
    assert run_import("ex3")["sets"][0]["error"] == "disk full"
    assert not (sandbox.data_dir / "Dragon_and_Friends").exists()
    assert "Dragon_and_Friends" not in tcgdex.set_map()


def test_a_broken_set_map_is_not_overwritten(sandbox, shop):
    importer.catalog()
    sandbox.set_map_file.write_text("{broken", encoding="utf8")
    assert run_import("ex3")["sets"][0]["status"] == "failed"
    assert sandbox.set_map_file.read_text(encoding="utf8") == "{broken"


def test_stopping_keeps_finished_sets_only(sandbox, shop, monkeypatch):
    real = shop.fetch

    def stop_on_second_set(url, data=None):
        if url.endswith("/sets/promo"):
            importer.stop()
        return real(url, data)
    monkeypatch.setattr(tcgdex, "_fetch", stop_on_second_set)
    state = run_import("ex3", "promo")
    assert state["cancelled"] and [s["status"] for s in state["sets"]] == ["done", "stopped"]
    assert sets_json(sandbox) == ["Dragon_and_Friends", "Jungle", "World_Collection"]


# ---------- Over HTTP ----------

def test_import_end_to_end(sandbox, shop, live_server):
    assert live_server.get("/api/import").json() == {"running": False, "sets": []}
    assert live_server.post("/api/import", {"sets": ["ex3"]}).json() == {"success": True}
    wait_for_import()
    assert {"name": "Dragon_and_Friends", "count": 2} .items() <= live_server.get("/api/sets").json()[0].items()
    cards = live_server.get("/api/sets/Dragon_and_Friends").json()["cards"]
    assert [(c["name"], c["copies"]) for c in cards] == [("Absol", 0), ("Altaria", 0)]
    imported = [s["id"] for s in live_server.get("/api/catalog").json()["sets"] if s["folder"]]
    assert imported == ["base2", "ex3", "local:World_Collection"]


@pytest.mark.parametrize("payload, message", [
    ({}, "Pick at least one"), ({"sets": []}, "Pick at least one"), ({"sets": "ex3"}, "Pick at least one"),
    ({"sets": [1]}, "Pick at least one"), ([], "Pick at least one"),
    ({"sets": ["nope"]}, "Unknown set"), ({"sets": ["base2"]}, "already imported"),
    ({"sets": ["ex3", "A1"]}, "no card list"), ("{broken", ""),
])
def test_import_rejects_bad_requests(shop, live_server, payload, message):
    response = live_server.post("/api/import", payload)
    assert response.status == 400 and message in response.json()["message"]
    assert not importer.state()["running"]


def test_import_offline_without_a_catalog_is_502(shop, live_server):
    shop.offline = True
    assert live_server.post("/api/import", {"sets": ["ex3"]}).status == 502


def test_only_one_import_at_a_time(shop, live_server, monkeypatch):
    monkeypatch.setitem(importer._job, "running", True)
    try:
        assert live_server.post("/api/import", {"sets": ["ex3"]}).status == 409
    finally:
        importer._job["running"] = False


def test_stop_import(shop, live_server):
    assert live_server.post("/api/import/stop").json() == {"success": True}
    assert importer._cancel.is_set()


# ---------- Files in use (Windows) ----------

def test_write_atomic_waits_for_a_reader(sandbox, monkeypatch):
    path, real, tries = sandbox.root / "file.json", os.replace, []

    def busy_twice(source, target):
        tries.append(target)
        if len(tries) < 3:
            raise PermissionError("in use")
        real(source, target)
    monkeypatch.setattr(os, "replace", busy_twice)
    tcgdex._write_atomic(str(path), b"new")
    assert path.read_bytes() == b"new" and len(tries) == 3


def test_write_atomic_gives_up_and_cleans_up(sandbox, monkeypatch):
    def always_busy(source, target):
        raise PermissionError("in use")
    monkeypatch.setattr(os, "replace", always_busy)
    monkeypatch.setattr(tcgdex, "REPLACE_ATTEMPTS", 2)
    with pytest.raises(PermissionError):
        tcgdex._write_atomic(str(sandbox.web_dir / "file.json"), b"new")
    assert list(sandbox.web_dir.iterdir()) == []
