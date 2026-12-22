"""Adds sets to the collection from TCGdex, with nothing owned yet.

For each set picked on the set selection page, a background job downloads
every card's details and writes them in this project's card format, with an
empty "Collection". A set appears only once it is complete: its files are
built under cache/import/, then moved to Pokemon/<Set>/ in the collection
data and listed in Pokemon/tcgdex_sets.json and Pokemon/sets.json. A set that
fails or is stopped part-way leaves nothing behind, and existing card files
are never touched. Each imported set is noted in the audit log.
"""
from bisect import insort
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import os
import re
import shutil
import threading
import time
import unicodedata
from urllib.parse import unquote

import datastore
import tcgdex

ATTEMPTS = 3                     # tries per download before the set is given up
RETRY_DELAY = 1.0                # seconds before the second try; doubles after that

log = logging.getLogger("importer")

_job_lock = threading.Lock()
_job = {"running": False}
_cancel = threading.Event()


class Stopped(Exception):
    """The user stopped the import."""


# ---------- Files ----------

def _sets_file():
    return datastore.sets_file()


def _imported_names():
    """The set folders in sets.json; none if there's no collection yet."""
    try:
        return _read_json(_sets_file(), [])
    except datastore.NotConfigured:
        return []


def _read_json(path, default):
    """The file's contents, or default if there's no such file.

    A broken file raises, so that it's never overwritten with a fresh one.
    """
    try:
        with open(path, encoding="utf8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def _dump(data, indent):
    return (json.dumps(data, indent=indent, ensure_ascii=False) + "\n").encode("utf8")


def folder_name(name, set_id, taken):
    """A set's folder: 'FireRed & LeafGreen' -> 'FireRed_and_LeafGreen'.

    Plain ASCII, as it's used in file paths and page addresses. If the name
    is taken, the TCGdex id is added.
    """
    text = unicodedata.normalize("NFKD", name.replace("&", " and "))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"['’.]", "", text)
    folder = re.sub(r"[^A-Za-z0-9-]+", "_", text).strip("_-")
    if not folder or folder.casefold() in {t.casefold() for t in taken}:
        folder = f"{folder}_{re.sub(r'[^A-Za-z0-9-]+', '_', set_id)}".strip("_")
    return folder


# ---------- Catalog ----------

def catalog():
    """Every set on TCGdex, each with the folder it's imported as (or None),
    then any set in the collection that TCGdex doesn't have."""
    names = _imported_names()
    ids = {name: tcgdex.tcgdex_set_id(name) for name in names}
    by_id = {set_id: name for name, set_id in ids.items() if set_id}
    sets = [{**s, "folder": by_id.get(s["id"])} for s in tcgdex.catalog()]
    listed = {s["id"] for s in sets}
    for name, set_id in ids.items():
        if set_id not in listed:
            count = len(tcgdex._card_numbers(name))
            sets.append({"id": f"local:{name}", "name": name.replace("_", " "), "series": "Other",
                         "digital": False, "released": None, "symbol": None,
                         "cards": count, "total": count, "folder": name})
    return sets


# ---------- Card conversion ----------

def _ascii_times(value):
    return str(value).replace("×", "x")


def convert_card(card, set_name, series, set_id):
    """A TCGdex card in this project's file format, with no copies owned."""
    category = card.get("category") or ""
    stage = card.get("stage") or card.get("suffix") or ""     # older Pokémon-ex have no stage
    details = {
        "subtype": {
            "Pokemon": re.sub(r"^Stage(\d)$", r"Stage \1", stage),
            "Trainer": card.get("trainerType") or "",
            "Energy": {"Normal": "Basic"}.get(card.get("energyType"), card.get("energyType") or ""),
        }.get(category, ""),
        "supertype": category,
        "number": unquote(str(card.get("localId", ""))),
        "artist": card.get("illustrator") or "",
        "series": series,
        "set": set_name,
        "setCode": set_id,
    }
    if card.get("rarity") and card["rarity"] != "None":
        details["rarity"] = card["rarity"]
    for ours, theirs in (("hp", "hp"), ("level", "level")):
        if card.get(theirs) is not None:
            details[ours] = str(card[theirs])
    if card.get("evolveFrom"):
        details["evolvesFrom"] = card["evolveFrom"]
    if card.get("types"):
        details["types"] = card["types"]
    abilities = [{"name": a.get("name") or "", "text": a.get("effect") or "", "type": a.get("type") or "Ability"}
                 for a in card.get("abilities") or []]
    if abilities:
        details["ability"] = abilities[0]
        if len(abilities) > 1:
            details["abilities"] = abilities
    if card.get("attacks"):
        details["attacks"] = [{
            "name": a.get("name") or "",
            "cost": a.get("cost") or [],
            "convertedEnergyCost": len(a.get("cost") or []),
            "damage": _ascii_times(a["damage"]) if a.get("damage") is not None else "",
            "text": a.get("effect") or "",
        } for a in card["attacks"]]
    for field in ("weaknesses", "resistances"):
        if card.get(field):
            details[field] = [{"type": w.get("type") or "", "value": _ascii_times(w.get("value") or "")}
                              for w in card[field]]
    if card.get("retreat") is not None:
        details["retreatCost"] = ["Colorless"] * card["retreat"]
        details["convertedRetreatCost"] = card["retreat"]
    if card.get("dexId"):
        details["nationalPokedexNumber"] = card["dexId"][0]
    if card.get("effect"):
        details["text"] = [card["effect"]]
    return {"Name": card.get("name") or "", "Collection": [], "Details": details}


def _number_order(card):
    """1, 2, 10, then SH1, SH2, then the ones without digits as TCGdex lists them."""
    key = tcgdex.number_key(card.get("localId"))
    if key is None:
        return (2, "", 0, "")
    prefix, number, suffix = key
    return (1 if prefix else 0, prefix, number, suffix)


# ---------- The import job ----------

def state():
    with _job_lock:
        return {**_job, "sets": [dict(s) for s in _job.get("sets", [])]}


def stop():
    _cancel.set()


def start(set_ids):
    """Import the sets with these TCGdex ids in the background.

    Raises ValueError if any can't be imported; returns False if an import is
    already running.
    """
    if not isinstance(set_ids, list) or not set_ids or not all(isinstance(i, str) for i in set_ids):
        raise ValueError("Pick at least one set to import.")
    if not datastore.configured():
        raise ValueError("There's no collection yet: create or connect one in Settings first.")
    if state()["running"]:
        return False
    known = {s["id"]: s for s in catalog()}
    chosen = []
    for set_id in dict.fromkeys(set_ids):
        entry = known.get(set_id)
        if not entry:
            raise ValueError(f"Unknown set: {set_id}")
        if entry["folder"]:
            raise ValueError(f"{entry['name']} is already imported.")
        if not entry["cards"]:
            raise ValueError(f"TCGdex has no card list for {entry['name']}.")
        chosen.append(entry)
    with _job_lock:
        if _job.get("running"):
            return False
        _cancel.clear()
        _job.clear()
        _job.update({
            "running": True, "started": time.time(), "finished": None, "cancelled": False,
            "total": sum(s["cards"] for s in chosen), "done": 0,
            # status: waiting, importing, done, failed or stopped
            "sets": [{"id": s["id"], "name": s["name"], "status": "waiting", "cards": s["cards"],
                      "folder": None, "incomplete": 0, "error": None} for s in chosen],
        })
    log.info("import started: %s", ", ".join(s["name"] for s in chosen))
    threading.Thread(target=_run, name="set-import", daemon=True).start()
    return True


def _run():
    try:
        for entry in _job["sets"]:
            if _cancel.is_set():
                _update(entry, status="stopped")
                continue
            _update(entry, status="importing")
            with _job_lock:
                done_before = _job["done"]
            try:
                folder, count, incomplete = _import_set(entry["id"])
                _update(entry, status="done", folder=folder, cards=count, incomplete=incomplete)
                log.info("imported %s: %d cards -> %s/%s", entry["name"], count, datastore.GAME, folder)
                try:
                    datastore.audit("import", f"Imported {entry['name']}: {count} card{'s' if count != 1 else ''}, none owned",
                                    game=datastore.GAME, set=folder, name=entry["name"],
                                    tcgdex=entry["id"], cards=count)
                except OSError as e:
                    log.warning("couldn't write the audit log: %s", e)
            except Stopped:
                _update(entry, status="stopped")
            except Exception as e:    # one set's trouble shouldn't stop the others
                expected = isinstance(e, (tcgdex.NoImage, tcgdex.Unavailable, ValueError, OSError))
                log.warning("import of %s failed: %s", entry["name"], e, exc_info=not expected)
                _update(entry, status="failed", error=str(e) or type(e).__name__)
            if entry["status"] != "stopped":
                with _job_lock:       # keep the bar honest after a failure
                    _job["done"] = done_before + entry["cards"]
    finally:
        with _job_lock:
            _job.update(running=False, finished=time.time(), cancelled=_cancel.is_set())


def _update(entry, **changes):
    with _job_lock:
        entry.update(changes)


def _retry(download, *args):
    for attempt in range(ATTEMPTS):
        if _cancel.is_set():
            raise Stopped()
        try:
            return download(*args)
        except (tcgdex.Unavailable, json.JSONDecodeError):
            if attempt == ATTEMPTS - 1:
                raise
            _cancel.wait(RETRY_DELAY * 2 ** attempt)


def _import_set(set_id):
    """Download, convert and add one set. Returns (folder, cards, incomplete)."""
    details = _retry(tcgdex.refresh_set, set_id)
    listed = sorted(details.get("cards") or [], key=_number_order)
    if not listed:
        raise ValueError("TCGdex has no card list for this set.")
    set_name = details.get("name") or set_id
    series = (details.get("serie") or {}).get("name") or ""

    def fetch(brief):
        """(card file contents, whether TCGdex had its details)"""
        try:
            card, complete = _retry(tcgdex.card_details, brief["id"]), True
        except tcgdex.NoImage:        # listed, but without a page of its own
            card, complete = {}, False
        with _job_lock:
            _job["done"] += 1
        return convert_card({**brief, **card}, set_name, series, set_id), complete

    pool = ThreadPoolExecutor(max_workers=tcgdex.WORKERS, thread_name_prefix="import")
    try:
        cards = list(pool.map(fetch, listed))
    finally:
        pool.shutdown(cancel_futures=True)
    if _cancel.is_set():
        raise Stopped()
    folder = _add_set(set_id, set_name, [card for card, _ in cards])
    return folder, len(cards), sum(not complete for _, complete in cards)


def _add_set(set_id, set_name, cards):
    """Write the card files, then list the set. Undone if any step fails."""
    names = _read_json(_sets_file(), [])
    map_file = datastore.set_map_file()
    mapping = _read_json(map_file, {})
    folder = folder_name(set_name, set_id, {*names, *mapping})
    target = os.path.join(datastore.game_dir(), folder)
    if os.path.exists(target):
        raise ValueError(f"{datastore.GAME}/{folder} already exists but isn't listed in sets.json. "
                         "Move it away or list it, then try again.")

    staging = os.path.join(os.path.dirname(tcgdex.CACHE_DIR), "import", folder)
    shutil.rmtree(staging, ignore_errors=True)     # left over from a crash
    old_mapping = dict(mapping)
    try:
        # Files are numbered 1, 2, 3... in printed order; Details.number has the printed number.
        os.makedirs(staging)
        for number, card in enumerate(cards, 1):
            with open(os.path.join(staging, f"{number}.json"), "w", encoding="utf8") as f:
                json.dump(card, f, indent=2, ensure_ascii=False)
        mapping[folder] = set_id
        tcgdex._write_atomic(map_file, _dump(dict(sorted(mapping.items())), 2))
        shutil.move(staging, target)
        insort(names, folder)
        tcgdex._write_atomic(_sets_file(), _dump(names, 4))
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(target, ignore_errors=True)  # ours: it didn't exist before
        tcgdex._write_atomic(map_file, _dump(old_mapping, 2))
        raise
    return folder
