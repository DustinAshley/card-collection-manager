"""Price estimates for owned copies, from the market prices TCGdex passes on.

TCGdex gives each card's TCGplayer (USD) and Cardmarket (EUR) prices. Neither
is broken down by condition: TCGplayer has one market price per printing, and
Cardmarket one trend per product. So a copy's estimate is

    price of its printing x CONDITION_FACTORS[its condition]

The factors are this app's own rule of thumb, not market data. A copy whose
printing or language has no price of its own gets no estimate, and a reason,
rather than another printing's price.

A copy can also carry a value the user typed in: "value" (for one copy) and
"currency" in its Collection entry. That's used as it is, instead of an
estimate, and counts toward the market with the same currency; there are no
exchange rates here.

TCGdex has no way to ask for many cards' prices at once, so each card is one
request, kept in cache/tcgdex/prices/<Set>/<n>.json. The card page refreshes a
price older than MAX_AGE; totals only use what's cached, and a background job
(start_update) downloads the prices of the owned cards.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import math
import os
import threading
import time

import datastore
import tcgdex

MAX_AGE = 24 * 3600              # seconds; the markets' prices change about daily

# Share of the market price a copy in each condition is taken to be worth.
CONDITION_FACTORS = {
    "Mint": 1.0,
    "Near Mint": 1.0,
    "Excellent": 0.8,
    "Good": 0.6,
    "Played": 0.4,
    "Damaged": 0.25,
}

MARKETS = {
    "tcgplayer": {"label": "TCGplayer", "currency": "USD", "languages": ["English"]},
    # One Cardmarket product covers every Western language.
    "cardmarket": {"label": "Cardmarket", "currency": "EUR", "languages": ["English", "German"]},
}

FIRST_OR_REVERSE = "Reverse / Edition 1"     # stored for both, shown as "1st Edition"

# TCGplayer's printings for each stored version, best match first.
PLAIN_PRINTINGS = ("unlimited", "unlimited-holofoil", "normal", "holofoil")
FIRST_PRINTINGS = ("1st-edition", "1st-edition-holofoil", "reverse-holofoil")

log = logging.getLogger("prices")


class NoEstimate(Exception):
    """There's no price for this copy (the message says why)."""


class Stopped(Exception):
    """The background update was stopped partway through a card."""


# ---------- Downloading and caching ----------

def _path(set_name, card_number):
    return os.path.join(tcgdex.CACHE_DIR, "prices", set_name, f"{card_number}.json")


def cached(set_name, card_number, entry=None):
    """The card's cached prices, however old, or None.

    Another collection can have a different card under the same set and number
    (and a card file can be corrected), so prices only count if they're for
    the TCGdex card this one is now: entry, or looked up without downloading.
    """
    try:
        with open(_path(set_name, card_number), encoding="utf8") as f:
            record = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict) or "fetched" not in record:
        return None
    try:
        entry = entry or tcgdex.find_card(set_name, card_number, need_image=False, fetch=False)
    except (tcgdex.NoImage, tcgdex.Unavailable):
        return None
    return record if record.get("id") == entry["id"] else None


def is_fresh(record):
    return record is not None and time.time() - record["fetched"] < MAX_AGE


def fetch(set_name, card_number, check=lambda: None):
    """The card's prices, downloaded if they're missing or old.

    If TCGdex can't be reached, older prices are used; without any this raises
    tcgdex.Unavailable. Raises tcgdex.NoImage if the card isn't on TCGdex.
    check is called before downloading and before saving; it can raise to stop.
    """
    entry = tcgdex.find_card(set_name, card_number, need_image=False)
    record = cached(set_name, card_number, entry)
    if is_fresh(record):
        return record
    check()
    try:
        try:
            details = tcgdex.card_details(entry["id"])
        except ValueError as e:
            raise tcgdex.Unavailable(f"TCGdex sent an unreadable answer: {e}")
    except tcgdex.Unavailable as e:
        if record is None:
            raise
        log.warning("using older prices for %s #%s: %s", set_name, card_number, e)
        return record
    check()
    record = {
        "fetched": time.time(),
        "id": entry["id"],
        "variants": details.get("variants") or {},
        "variants_detailed": details.get("variants_detailed") or [],
        "pricing": details.get("pricing") or {},
    }
    tcgdex._write_atomic(_path(set_name, card_number), json.dumps(record).encode("utf8"))
    log.debug("cached prices %s #%s (%s)", set_name, card_number, entry["id"])
    return record


# ---------- Estimates ----------

def _first_price(prices, *fields):
    """The first of the fields holding a real price (the markets use 0 for none)."""
    for field in fields:
        value = prices.get(field)
        if isinstance(value, (int, float)) and value > 0:
            return value
    return None


def _tcgplayer_price(record, version, language):
    printings = record["pricing"].get("tcgplayer") or {}
    wanted = FIRST_PRINTINGS if version == FIRST_OR_REVERSE else PLAIN_PRINTINGS
    for name in wanted:
        price = _first_price(printings.get(name) or {}, "marketPrice", "midPrice")
        if price:
            return price, name.replace("-", " ")
    raise NoEstimate("TCGplayer has no price for this printing")


def _cardmarket_price(record, version, language):
    prices = record["pricing"].get("cardmarket") or {}
    if version != FIRST_OR_REVERSE:
        price = _first_price(prices, "trend", "avg30", "avg")
        if price:
            return price, "price trend"
        raise NoEstimate("Cardmarket has no price for this card")

    if not record["variants"].get("firstEdition"):
        # The "-holo" prices are the reverse holos, on cards that have one.
        price = record["variants"].get("reverse") and _first_price(prices, "trend-holo", "avg30-holo", "avg-holo")
        if price:
            return price, "reverse holo price trend"
        raise NoEstimate("Cardmarket has no price for this printing")

    # Only some sets' 1st Editions are a product of their own.
    def product(variant):
        return ((variant.get("pricing") or {}).get("cardmarket") or {}).get("idProduct")
    variants = record["variants_detailed"]
    plain = prices.get("idProduct")
    for variant in variants:
        own = product(variant)
        if variant.get("stamp") != ["1st-edition"] or not own or own == plain:
            continue
        price = _first_price(variant["pricing"]["cardmarket"], "trend", "avg30", "avg")
        if price:
            shared = any(product(v) == own and "1st-edition" not in (v.get("stamp") or []) for v in variants)
            if shared and language != "English":      # only English cards were printed Shadowless
                raise NoEstimate("Cardmarket's 1st Edition price is for English Shadowless cards")
            return price, "1st Edition price trend" + (", which includes Shadowless copies" if shared else "")
    raise NoEstimate("Cardmarket doesn't price this card's 1st Edition separately")


def quantity_of(item):
    try:
        return max(0, int(item.get("quantity", 0)))
    except (TypeError, ValueError):
        return 0


def manual_value(item):
    """What the user says one copy is worth, or None if they haven't (or it isn't a price)."""
    try:
        value = float(item.get("value") or "nan") if item.get("value") != 0 else 0.0
    except (TypeError, ValueError):
        return None
    return round(value, 2) if math.isfinite(value) and value >= 0 else None


def estimate(record, item, market, set_name="", missing="No prices downloaded yet"):
    """One Collection entry's worth on one market.

    {"price", "factor", "each", "total", "basis"} for an estimate,
    {"manual": True, "each", "total"} for the user's own value, or {"reason"}
    without either. record may be None; missing then says why.
    """
    own = manual_value(item)
    if own is not None:
        currency = item.get("currency") or "USD"
        if currency != MARKETS[market]["currency"]:
            return {"reason": f"Your value for this copy is in {currency}"}
        return {"manual": True, "each": own, "total": round(own * quantity_of(item), 2)}
    if record is None:
        return {"reason": missing}
    version, language = item.get("version", ""), item.get("language", "")
    factor = CONDITION_FACTORS.get(item.get("condition"))
    try:
        if language not in MARKETS[market]["languages"]:
            raise NoEstimate(f"No {MARKETS[market]['label']} price for {language or 'unknown-language'} copies")
        if factor is None:
            raise NoEstimate("Unknown condition")
        # A promo is the only printing in a promo set; elsewhere it's a stamped
        # variant that these prices don't cover. "Special" could be anything.
        promo = version == "Promotional" and "promo" in set_name.lower()
        if version not in ("Normal", FIRST_OR_REVERSE) and not promo:
            raise NoEstimate("No price for this version")
        find = _tcgplayer_price if market == "tcgplayer" else _cardmarket_price
        price, basis = find(record, version, language)
    except NoEstimate as e:
        return {"reason": str(e)}
    each = round(price * factor, 2)
    return {"price": price, "factor": factor, "each": each,
            "total": round(each * quantity_of(item), 2), "basis": basis}


def card_estimates(set_name, card_number, collection):
    """Every entry's worth on every market, in the collection's order.

    Market prices are only fetched if a copy needs one. Without them this
    raises like fetch, unless the user has valued a copy: then "fetched" is
    None and the other copies say what went wrong.
    """
    record, missing = None, ""
    unvalued = [item for item in collection if manual_value(item) is None]
    if unvalued:
        try:
            record = fetch(set_name, card_number)
        except (tcgdex.NoImage, tcgdex.Unavailable) as e:
            if len(unvalued) == len(collection):
                raise
            missing = f"No market price: {e}"
    return {
        "fetched": record and record["fetched"],
        "copies": [{market: estimate(record, item, market, set_name, missing) for market in MARKETS}
                   for item in collection],
    }


def empty_value():
    return {market: {"total": 0, "priced": 0} for market in MARKETS}


def cached_value(set_name, card_number, collection):
    """{market: {"total": worth, "priced": copies with one}}, never downloading."""
    value = empty_value()
    if not collection:
        return value
    record = cached(set_name, card_number)
    for item in collection:
        for market, sums in value.items():
            result = estimate(record, item, market, set_name)
            if "total" in result:
                sums["total"] = round(sums["total"] + result["total"], 2)
                sums["priced"] += quantity_of(item)
    return value


def add_value(totals, value):
    for market, sums in value.items():
        totals[market]["total"] = round(totals[market]["total"] + sums["total"], 2)
        totals[market]["priced"] += sums["priced"]


# ---------- Background update ----------

_job_lock = threading.Lock()
_job = {"running": False}
_cancel = threading.Event()


def state():
    with _job_lock:
        return dict(_job)


def _bump(**counts):
    with _job_lock:
        for key, n in counts.items():
            _job[key] += n


def start_update(cards):
    """Download the prices of the given (set name, card number) pairs in the
    background, skipping fresh ones. False if an update is already running.

    Card files are looked up in the current collection, so the update stops if
    another one is connected.
    """
    with _job_lock:
        if _job.get("running"):
            return False
        _cancel.clear()
        _job.clear()
        _job.update({"running": True, "total": len(cards), "done": 0, "failed": 0, "unmatched": 0,
                     "started": time.time(), "finished": None, "cancelled": False})
    threading.Thread(target=_run_update, args=(list(cards), datastore.DATA_ROOT), name="price-update", daemon=True).start()
    return True


def stop():
    _cancel.set()


def _stopped(root):
    """Whether to stop: the user asked, or root is no longer the open collection."""
    if datastore.DATA_ROOT != root and not _cancel.is_set():
        log.info("price update stopped: another collection was connected")
        _cancel.set()
    return _cancel.is_set()


def _update_one(card, root):
    def check():
        if _stopped(root):
            raise Stopped()
    try:
        check()
        if not is_fresh(fetch(*card, check=check)):     # TCGdex is unreachable; kept the older prices
            _bump(failed=1)
    except Stopped:
        return
    except Exception as e:                   # one bad card shouldn't end the update
        if _stopped(root):                   # it may have been looked up in the wrong collection
            return
        if isinstance(e, tcgdex.NoImage):
            log.info("no prices for %s #%s: %s", *card, e)
            _bump(unmatched=1)
        else:
            log.warning("couldn't get prices for %s #%s: %s", *card, e)
            _bump(failed=1)
    _bump(done=1)


def _run_update(cards, root):
    try:
        with ThreadPoolExecutor(max_workers=tcgdex.WORKERS, thread_name_prefix="prices") as pool:
            list(pool.map(lambda card: _update_one(card, root), cards))
    finally:
        cancelled = _stopped(root)           # also if it happened during the last cards
        with _job_lock:
            _job.update(running=False, finished=time.time(), cancelled=cancelled)
