"""prices.py: estimates from market prices, their cache, the background update and the API."""
import json
import os
import time

import pytest

import datastore
import prices
import server
import tcgdex
from conftest import wait_for_prices
from factories import card, copy

FIRST = prices.FIRST_OR_REVERSE


def record(tcgplayer=None, cardmarket=None, detailed=(), **variants):
    return {"fetched": time.time(), "id": "x-1", "variants": variants, "variants_detailed": list(detailed),
            "pricing": {"tcgplayer": tcgplayer, "cardmarket": cardmarket}}


NEO = record({"unit": "USD", "1st-edition-holofoil": {"marketPrice": 111.81},
              "unlimited-holofoil": {"marketPrice": 45.75}},
             {"idProduct": 7, "trend": 30.33, "trend-holo": 11.37}, firstEdition=True, holo=True)


# ---------- Estimates ----------

@pytest.mark.parametrize("condition, each", [
    ("Mint", 45.75), ("Near Mint", 45.75), ("Excellent", 36.6), ("Good", 27.45), ("Played", 18.3),
    ("Damaged", 11.44)])
def test_estimate_scales_the_market_price_by_condition(condition, each):
    result = prices.estimate(NEO, copy(2, condition=condition), "tcgplayer")
    assert result["each"] == each and result["total"] == round(each * 2, 2)
    assert result["price"] == 45.75 and result["basis"] == "unlimited holofoil"


def test_first_edition_uses_its_own_printing():
    assert prices.estimate(NEO, copy(1, FIRST), "tcgplayer")["price"] == 111.81


def test_reverse_holo_uses_the_reverse_price():
    furret = record({"normal": {"marketPrice": 0.23}, "reverse-holofoil": {"marketPrice": 0.41}},
                    {"trend": 0.12, "trend-holo": 0.4}, normal=True, reverse=True)
    assert prices.estimate(furret, copy(1, FIRST), "tcgplayer")["price"] == 0.41
    assert prices.estimate(furret, copy(1, FIRST), "cardmarket")["price"] == 0.4
    assert prices.estimate(furret, copy(1), "cardmarket")["price"] == 0.12


def test_mid_price_stands_in_for_a_missing_market_price():
    assert prices.estimate(record({"normal": {"marketPrice": None, "midPrice": 3}}), copy(), "tcgplayer")["price"] == 3


def test_cardmarket_first_edition_needs_a_product_of_its_own():
    assert "separately" in prices.estimate(NEO, copy(1, FIRST), "cardmarket")["reason"]

    def variant(product, trend, stamp=None):
        return {"stamp": stamp, "pricing": {"cardmarket": {"idProduct": product, "trend": trend}}}
    own = variant(9, 3096.21, ["1st-edition"])
    detailed = [variant(7, 361.18), {"stamp": ["1st-edition"], "pricing": None}, own]
    base = record(None, {"idProduct": 7, "trend": 361.18}, detailed, firstEdition=True)
    result = prices.estimate(base, copy(1, FIRST), "cardmarket")
    assert result["price"] == 3096.21 and "Shadowless" not in result["basis"]

    base["variants_detailed"].append(variant(9, 3096.21))
    assert "Shadowless" in prices.estimate(base, copy(1, FIRST), "cardmarket")["basis"]

    assert "Shadowless" in prices.estimate(base, copy(1, FIRST, "German"), "cardmarket")["reason"]

    own["pricing"]["cardmarket"]["trend"] = 0         # a product nobody has sold
    assert "reason" in prices.estimate(base, copy(1, FIRST), "cardmarket")


@pytest.mark.parametrize("item, market", [
    (copy(language="Japanese"), "tcgplayer"), (copy(language="Japanese"), "cardmarket"),
    (copy(language="German"), "tcgplayer"), (copy(language=""), "tcgplayer"),
    (copy(condition="Slabbed"), "tcgplayer"), (copy(version="Special"), "tcgplayer"),
    (copy(version="Promotional"), "tcgplayer"), ({}, "cardmarket")])
def test_no_estimate_rather_than_another_printings_price(item, market):
    result = prices.estimate(NEO, item, market, "Neo_Genesis")
    assert list(result) == ["reason"] and result["reason"]


def test_german_copies_and_promo_sets_are_priced():
    assert prices.estimate(NEO, copy(language="German"), "cardmarket")["price"] == 30.33
    assert prices.estimate(NEO, copy(version="Promotional"), "cardmarket", "Black_Star_Promos")["price"] == 30.33


@pytest.mark.parametrize("version", ["Normal", FIRST])
@pytest.mark.parametrize("market", prices.MARKETS)
def test_no_prices_at_all(version, market):
    assert "reason" in prices.estimate(record(), copy(version=version), market)


# ---------- Cache ----------

@pytest.fixture
def priced(sandbox, fake_tcgdex):
    """Neo Genesis: Ampharos (owned, no picture), Azumarill (not owned), and one TCGdex doesn't have."""
    sandbox.write_sets(["Neo_Genesis"], {"Neo_Genesis": "neo1"})
    sandbox.write_card("Neo_Genesis", 1, card("Ampharos", 1, [copy(2), copy(1, language="Japanese")]))
    sandbox.write_card("Neo_Genesis", 2, card("Azumarill", 2))
    sandbox.write_card("Neo_Genesis", 3, card("Missingno", 3, [copy(1)]))
    fake_tcgdex.add_set("neo1", [(1, "Ampharos", False), (2, "Azumarill")])
    fake_tcgdex.card_url = f"{tcgdex.API}/cards/neo1-1"
    fake_tcgdex.responses[fake_tcgdex.card_url] = json.dumps(
        {"name": "Ampharos", "pricing": NEO["pricing"], "variants": NEO["variants"]}).encode()
    return fake_tcgdex


def age(set_name, number):
    path = prices._path(set_name, number)
    with open(path, encoding="utf8") as f:
        data = json.load(f)
    data["fetched"] -= prices.MAX_AGE + 1
    with open(path, "w", encoding="utf8") as f:
        json.dump(data, f)


def test_prices_are_downloaded_once_a_day(priced):
    prices.fetch("Neo_Genesis", 1)
    prices.fetch("Neo_Genesis", 1)
    assert priced.requests.count(priced.card_url) == 1
    age("Neo_Genesis", 1)
    prices.fetch("Neo_Genesis", 1)
    assert priced.requests.count(priced.card_url) == 2


def test_older_prices_are_used_offline(priced):
    prices.fetch("Neo_Genesis", 1)
    age("Neo_Genesis", 1)
    priced.offline = True
    assert prices.fetch("Neo_Genesis", 1)["pricing"] == NEO["pricing"]
    prices.start_update([("Neo_Genesis", 1)])
    assert wait_for_prices()["failed"] == 1


def test_an_unreadable_answer_counts_as_unavailable(priced):
    priced.responses[priced.card_url] = b"<html>"
    with pytest.raises(tcgdex.Unavailable):
        prices.fetch("Neo_Genesis", 1)


def test_an_unreadable_set_list_counts_as_unavailable(priced, live_server):
    priced.responses[f"{tcgdex.API}/sets/neo1"] = b"<html>"
    with pytest.raises(tcgdex.Unavailable):
        prices.fetch("Neo_Genesis", 1)
    assert live_server.get("/api/prices/Neo_Genesis/1").status == 502
    assert live_server.get("/api/image/Neo_Genesis/1?size=low").status == 502


def test_cached_prices_are_not_reused_for_another_card(priced, sandbox):
    """As when switching to a collection with another card under the same set and number."""
    prices.fetch("Neo_Genesis", 1)
    owned = [copy(1)]
    assert prices.cached_value("Neo_Genesis", 1, owned)["tcgplayer"]["priced"] == 1

    sandbox.write_card("Neo_Genesis", 1, card("Azumarill", 2, owned))
    assert prices.cached_value("Neo_Genesis", 1, owned)["tcgplayer"]["priced"] == 0
    priced.offline = True
    with pytest.raises(tcgdex.Unavailable):             # not Ampharos's prices, even offline
        prices.fetch("Neo_Genesis", 1)
    priced.offline = False
    priced.responses[f"{tcgdex.API}/cards/neo1-2"] = json.dumps(
        {"pricing": {"tcgplayer": {"normal": {"marketPrice": 2}}}}).encode()
    prices.fetch("Neo_Genesis", 1)
    assert prices.cached_value("Neo_Genesis", 1, owned)["tcgplayer"]["total"] == 2


def test_cached_prices_need_the_set_list_to_be_checked(priced, monkeypatch):
    prices.fetch("Neo_Genesis", 1)
    monkeypatch.setattr(tcgdex, "_indexes", {})
    assert prices.cached("Neo_Genesis", 1)               # read from disk
    monkeypatch.setattr(tcgdex, "_indexes", {})
    os.remove(tcgdex._index_path("neo1"))
    before = len(priced.requests)
    assert prices.cached("Neo_Genesis", 1) is None
    assert len(priced.requests) == before


# ---------- API ----------

def test_api_card_prices(priced, live_server):
    body = live_server.get("/api/prices/Neo_Genesis/1").json()
    assert body["copies"][0]["tcgplayer"]["total"] == 91.5
    assert "reason" in body["copies"][1]["tcgplayer"]
    assert live_server.get("/api/prices/Neo_Genesis/3").status == 404
    assert live_server.get("/api/prices/Neo_Genesis/x").status == 400
    assert live_server.get("/api/prices/Nope/1").status == 400


def test_api_card_prices_offline(priced, live_server):
    priced.offline = True
    assert live_server.get("/api/prices/Neo_Genesis/1").status == 502


def test_totals_use_only_cached_prices(priced, live_server):
    assert live_server.get("/api/overview").json()["sets"][0]["value"]["tcgplayer"] == {"total": 0, "priced": 0}
    assert priced.requests == []

    assert live_server.post("/api/prices/update", {"sets": "all"}).status == 200
    done = wait_for_prices()
    assert (done["total"], done["done"], done["unmatched"], done["failed"]) == (2, 2, 1, 0)
    assert live_server.get("/api/prices").json()["update"]["running"] is False

    expected = {"total": 91.5, "priced": 2}
    assert live_server.get("/api/overview").json()["sets"][0]["value"]["tcgplayer"] == expected
    assert live_server.get("/api/sets/Neo_Genesis").json()["cards"][0]["value"]["tcgplayer"] == expected
    assert live_server.get("/api/search?q=ampharos").json()["cards"][0]["value"]["tcgplayer"] == expected


def test_api_update_refusals(priced, live_server, monkeypatch):
    assert live_server.post("/api/prices/update", {"sets": ["Nope"]}).status == 400
    monkeypatch.setattr(prices, "_job", {"running": True})
    assert live_server.post("/api/prices/update", {"sets": ["Neo_Genesis"]}).status == 409
    monkeypatch.setattr(prices, "_job", {"running": False})


def test_api_stop(priced, live_server):
    assert live_server.post("/api/prices/stop").status == 200
    assert prices._cancel.is_set()
    prices._update_one(("Neo_Genesis", 1), datastore.DATA_ROOT)        # does nothing once stopped
    assert priced.requests == []


def test_connecting_another_collection_stops_the_update(tmp_path, monkeypatch):
    fetched = []

    def switch(*card, check):                            # another collection is connected during the first lookup
        fetched.append(card)
        monkeypatch.setattr(datastore, "DATA_ROOT", str(tmp_path / "other"))
        return {"fetched": time.time()}
    monkeypatch.setattr(prices, "fetch", switch)
    monkeypatch.setattr(tcgdex, "WORKERS", 1)
    prices.start_update([("A", 1), ("A", 2), ("A", 3)])
    done = wait_for_prices()
    assert fetched == [("A", 1)]
    assert done["cancelled"] and (done["done"], done["failed"], done["unmatched"]) == (1, 0, 0)


@pytest.mark.parametrize("during, downloads", [("lookup", 0), ("download", 1), ("failed lookup", 0)])
def test_connecting_another_collection_stops_cards_in_progress(priced, tmp_path, monkeypatch, during, downloads):
    """Even with one card, already past the first check when the switch happens."""
    def switching(real, error=None):
        def call(*args, **kwargs):
            result = real(*args, **kwargs)
            monkeypatch.setattr(datastore, "DATA_ROOT", str(tmp_path / "other"))
            if error:
                raise error
            return result
        return call
    if during == "download":
        monkeypatch.setattr(tcgdex, "card_details", switching(tcgdex.card_details))
    else:
        error = tcgdex.NoImage("card file missing") if during == "failed lookup" else None
        monkeypatch.setattr(tcgdex, "find_card", switching(tcgdex.find_card, error))
    prices.start_update([("Neo_Genesis", 1)])
    done = wait_for_prices()
    assert done["cancelled"] and (done["done"], done["failed"], done["unmatched"]) == (0, 0, 0)
    assert priced.requests.count(priced.card_url) == downloads
    assert not os.path.exists(prices._path("Neo_Genesis", 1))


def test_overview_says_which_price_update_it_includes(priced, live_server, monkeypatch):
    assert live_server.get("/api/overview").json()["prices_finished"] is None
    prices.start_update([("Neo_Genesis", 1)])
    finished = wait_for_prices()["finished"]
    assert live_server.get("/api/overview").json()["prices_finished"] == finished

    real = prices.cached_value

    def finish_meanwhile(*args):                  # an update ends while the totals are being added up
        prices._job["finished"] = finished + 1
        return real(*args)
    monkeypatch.setattr(prices, "cached_value", finish_meanwhile)
    assert live_server.get("/api/overview").json()["prices_finished"] == finished


def test_one_broken_card_does_not_end_the_update(monkeypatch):
    def broken(*card, check):
        raise RuntimeError("boom")
    monkeypatch.setattr(prices, "fetch", broken)
    prices.start_update([("A", 1), ("A", 2)])
    assert wait_for_prices()["failed"] == 2


def test_unreadable_card_files_have_no_copies(priced, sandbox):
    sandbox.write_card("Neo_Genesis", 4, "{not json")
    assert server.cards_to_price(["Neo_Genesis"]) == [("Neo_Genesis", 1), ("Neo_Genesis", 3)]


# ---------- The user's own values ----------

@pytest.mark.parametrize("value, expected", [
    ("12.50", 12.5), (3, 3), (0, 0), ("0.00", 0), ("", None), (None, None), ("lots", None), ("-1", None),
    ("nan", None), ("inf", None), ([1], None)])
def test_manual_value(value, expected):
    assert prices.manual_value({"value": value}) == expected


def test_own_value_replaces_the_estimate_in_its_currency():
    mine = copy(2, language="Japanese", condition="Played", value="12.50", currency="EUR")
    assert prices.estimate(NEO, mine, "cardmarket") == {"manual": True, "each": 12.5, "total": 25.0}
    assert "EUR" in prices.estimate(NEO, mine, "tcgplayer")["reason"]
    assert prices.estimate(None, copy(value="4"), "tcgplayer")["total"] == 4     # USD unless it says otherwise


def test_fully_valued_cards_are_not_looked_up(priced, sandbox, live_server):
    valued = copy(1, value="5.00", currency="USD")
    sandbox.write_card("Neo_Genesis", 1, card("Ampharos", 1, [valued, copy(1, value=0, currency="EUR")]))
    sandbox.write_card("Neo_Genesis", 3, card("Missingno", 3, [valued, copy(0)]))
    priced.offline = True
    body = live_server.get("/api/prices/Neo_Genesis/1").json()
    assert body["fetched"] is None
    assert body["copies"][0]["tcgplayer"]["total"] == 5 and body["copies"][1]["cardmarket"]["total"] == 0
    assert live_server.post("/api/prices/update", {"sets": "all"}).status == 400
    assert priced.requests == []

    sandbox.write_card("Neo_Genesis", 1, card("Ampharos", 1, [valued, copy(1)]))
    assert server.cards_to_price(["Neo_Genesis"]) == [("Neo_Genesis", 1)]


def test_own_values_count_without_market_prices(priced, sandbox, live_server):
    sandbox.write_card("Neo_Genesis", 3, card("Missingno", 3, [copy(2, value="5.00", currency="USD"), copy(1)]))
    body = live_server.get("/api/prices/Neo_Genesis/3").json()      # not on TCGdex
    assert body["fetched"] is None
    assert body["copies"][0]["tcgplayer"]["total"] == 10
    assert "No market price" in body["copies"][1]["tcgplayer"]["reason"]
    assert live_server.get("/api/overview").json()["sets"][0]["value"]["tcgplayer"] == {"total": 10, "priced": 2}
