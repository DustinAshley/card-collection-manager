"""Card images from TCGdex (https://tcgdex.dev), cached on disk.

Pokemon/tcgdex_sets.json in the collection data maps each set folder to its TCGdex set id. A card is
matched by its printed number (Details.number, else the file number), and
the names must agree so a mismatched file never shows the wrong picture.

Everything downloaded goes under cache/ (git-ignored):
    cache/tcgdex/sets/<set id>.json      the set's card list, fetched once
    cache/tcgdex/images/<Set>/<n>-<size>.webp
    cache/tcgdex/symbols/<Set>.png       the set's expansion symbol
    cache/tcgdex/catalog.json            every set TCGdex has (refreshed daily)
    cache/tcgdex/catalog/<set id>.png    symbols for the set selection page
Delete cache/ to re-download.

Every download is logged at DEBUG level on the "tcgdex" logger, and kept in
a short in-memory history for the home page's live cache view. A background
prefetch job can download a whole set (or all sets) ahead of time.
"""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import os
import re
import threading
import time
import urllib.error
from urllib.parse import quote, unquote
import urllib.request

import datastore

API = "https://api.tcgdex.net/v2/en"
GRAPHQL = "https://api.tcgdex.net/v2/graphql"
SIZES = ("low", "high")          # low ~245px wide (~20 KB), high ~600px (~80 KB)
TIMEOUT = 20
REPLACE_ATTEMPTS = 40            # 2 seconds in all
CATALOG_MAX_AGE = 24 * 3600      # seconds before the list of all sets is fetched again
WORKERS = 4                      # parallel downloads; be gentle with the public service

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(ROOT_DIR, "cache", "tcgdex")
IMAGE_DIR = os.path.join(CACHE_DIR, "images")
SYMBOL_DIR = os.path.join(CACHE_DIR, "symbols")

log = logging.getLogger("tcgdex")

_index_lock = threading.Lock()   # for _indexes and its files; never held while downloading
_index_download = threading.Lock()   # one set list at a time
_indexes = {}                    # set id -> {number key: card}
_download_slots = threading.Semaphore(WORKERS)

_stats_lock = threading.Lock()
_recent = deque(maxlen=40)       # newest last: what was downloaded (or failed)
_session = {"downloads": 0, "bytes": 0, "failures": 0, "started": time.time()}

_available_lock = threading.Lock()
_available = {}                  # set name -> (stamp, [card numbers with a picture])


class NoImage(Exception):
    """TCGdex has no picture for this card (the message says why)."""


class Unavailable(Exception):
    """TCGdex couldn't be reached; worth trying again later."""


def _fetch(url, data=None):
    """The body at url; a POST of JSON if data (bytes) is given."""
    headers = {"User-Agent": "card-collection-manager"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return response.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise NoImage(f"not found on TCGdex ({url})")
        raise Unavailable(f"TCGdex answered HTTP {e.code}")
    except (urllib.error.URLError, OSError) as e:
        raise Unavailable(f"couldn't reach TCGdex: {e}")


def _write_atomic(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp = f"{path}.{threading.get_ident()}.part"
    with open(temp, "wb") as f:
        f.write(data)
    # Windows refuses to replace a file while another request is reading it.
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            os.replace(temp, path)
            return
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS - 1:
                os.remove(temp)
                raise
            time.sleep(0.05)


def number_key(number):
    """'H1', 'H01' and 'h1' compare equal; so do '7' and '007'."""
    match = re.fullmatch(r"([A-Za-z]*)0*(\d+)([A-Za-z]*)", str(number or "").strip())
    if not match:
        return None
    return match[1].upper(), int(match[2]), match[3].lower()


def card_key(number):
    """number_key, or the text itself for numbers without digits ('!', 'ONE').

    TCGdex writes Unown "?" as "%3F".
    """
    text = unquote(str(number or "")).strip()
    return number_key(text) or text.upper() or None


SYMBOLS = {"♂": " m", "♀": " f", "α": " alpha", "β": " beta", "γ": " gamma",
           "δ": " delta", "é": "e", "É": "e"}


def name_key(name):
    """Comparable form of a card name: 'Nidoran M' == 'Nidoran♂'."""
    name = str(name or "")
    try:   # some files hold UTF-8 read as code page 437 ("NidoranΓÖé")
        name = name.encode("cp437").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        pass
    for symbol, text in SYMBOLS.items():
        name = name.replace(symbol, text)
    return re.sub(r"[^a-z0-9]", "", name.lower())


def set_map():
    try:
        with open(datastore.set_map_file(), encoding="utf8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def tcgdex_set_id(set_name):
    return set_map().get(set_name)


def _index_path(set_id):
    return os.path.join(CACHE_DIR, "sets", f"{set_id}.json")


def set_index(set_id, fetch=True):
    """The set's cards keyed by number, from memory, disk, or (if fetch) TCGdex.

    Returns None when fetch is False and the set list isn't cached yet.
    """
    index = _cached_index(set_id)
    if index is not None or not fetch:
        return index
    with _index_download:
        index = _cached_index(set_id)      # another request may have fetched it while we waited
        if index is not None:
            return index
        started = time.time()
        raw = _fetch(f"{API}/sets/{set_id}")
        try:
            data = json.loads(raw)
        except ValueError as e:
            raise Unavailable(f"TCGdex sent an unreadable answer: {e}")
        with _index_lock:
            _write_atomic(_index_path(set_id), raw)
            index = _indexes[set_id] = _by_number(data)
        log.debug("cached set list %s: %d cards, %.1f KB in %.2fs",
                  set_id, len(data.get("cards", [])), len(raw) / 1024, time.time() - started)
        return index


def _by_number(data):
    return {card_key(c.get("localId")): c for c in data.get("cards", [])}


def _cached_index(set_id):
    """The set's cards from memory or disk, or None. Never waits for a download."""
    with _index_lock:
        if set_id not in _indexes:
            try:
                with open(_index_path(set_id), encoding="utf8") as f:
                    _indexes[set_id] = _by_number(json.load(f))
            except (OSError, ValueError):
                return None
        return _indexes[set_id]


def refresh_set(set_id):
    """The set's details straight from TCGdex, replacing any cached copy."""
    raw = _fetch(f"{API}/sets/{quote(set_id)}")
    data = json.loads(raw)
    with _index_lock:
        _write_atomic(_index_path(set_id), raw)
        _indexes.pop(set_id, None)
    return data


def card_details(card_id):
    """One card's full details ("base1-4"), downloaded each time."""
    with _download_slots:
        # Unown "?" has a literal "%3F" in its id, so that needs escaping again.
        return json.loads(_fetch(f"{API}/cards/{quote(card_id, safe='!')}"))


# ---------- Catalog: every set on TCGdex ----------

CATALOG_QUERY = ("{sets{id name releaseDate symbol serie{id name} "
                 "cardCount{total official} cards{localId}}}")
_catalog_lock = threading.Lock()


def _catalog_path():
    return os.path.join(CACHE_DIR, "catalog.json")


def _parse_catalog(raw):
    sets = []
    for s in json.loads(raw)["data"]["sets"]:
        serie = s.get("serie") or {}
        listed = len(s.get("cards") or [])
        sets.append({
            "id": s["id"],
            "name": s["name"],
            "series": serie.get("name") or "Other",
            "digital": serie.get("id") == "tcgp",     # Pokémon TCG Pocket: no physical cards
            "released": s.get("releaseDate") or None,
            "symbol": s.get("symbol") or None,
            "cards": listed,                           # cards TCGdex can give us...
            "total": max(listed, (s.get("cardCount") or {}).get("total") or 0),   # ...of this many
        })
    return sorted(sets, key=lambda s: s["released"] or "9999")


def catalog():
    """Every set on TCGdex, oldest first, from a daily-refreshed cached copy.

    If TCGdex can't be reached an older copy is used; without one this raises
    Unavailable.
    """
    path = _catalog_path()
    with _catalog_lock:
        cached = None
        try:
            with open(path, "rb") as f:
                cached = _parse_catalog(f.read())
            if time.time() - os.path.getmtime(path) < CATALOG_MAX_AGE:
                return cached
        except (OSError, ValueError, KeyError, TypeError):
            pass
        try:
            raw = _fetch(GRAPHQL, json.dumps({"query": CATALOG_QUERY}).encode("utf8"))
            fresh = _parse_catalog(raw)
        except (NoImage, Unavailable, ValueError, KeyError, TypeError) as e:
            log.warning("couldn't refresh the list of sets: %s", e)
            if cached is not None:
                return cached
            raise Unavailable(f"couldn't get the list of sets from TCGdex: {e}")
        _write_atomic(path, raw)
        log.debug("cached the list of sets: %d sets, %.1f KB", len(fresh), len(raw) / 1024)
        return fresh


def catalog_symbol_file(set_id):
    """Like symbol_file, for any set in the catalog, imported or not."""
    entry = next((s for s in catalog() if s["id"] == set_id), None)
    if not entry or not entry["symbol"]:
        raise NoImage(f"TCGdex has no symbol for set {set_id}")
    return _symbol(os.path.join(CACHE_DIR, "catalog", f"{set_id}.png"), entry["symbol"], set_id)


def _read_card(set_name, card_number):
    try:
        with open(os.path.join(datastore.game_dir(), set_name, f"{card_number}.json"), encoding="utf8") as f:
            return json.load(f)
    except (OSError, ValueError):
        raise NoImage("card file missing or unreadable")


def _match(index, set_id, data, need_image=True):
    printed = (data.get("Details") or {}).get("number") or data.get("_file_number")
    card = index.get(card_key(printed))
    if not card:
        raise NoImage(f"no card No. {printed} in TCGdex set {set_id}")
    if name_key(card.get("name")) != name_key(data.get("Name")):
        raise NoImage(f"TCGdex No. {printed} is {card.get('name')!r}, not {data.get('Name')!r}")
    if need_image and not card.get("image"):
        raise NoImage("TCGdex has no picture of this card")
    return card


def find_card(set_name, card_number, need_image=True, fetch=True):
    """The TCGdex card entry for one of our card files.

    With fetch False this never downloads, and raises Unavailable if the
    set's list isn't cached yet.
    """
    set_id = tcgdex_set_id(set_name)
    if not set_id:
        raise NoImage("this set isn't on TCGdex")
    data = _read_card(set_name, card_number)
    data["_file_number"] = card_number
    index = set_index(set_id, fetch=fetch)
    if index is None:
        raise Unavailable("the set's card list isn't downloaded yet")
    return _match(index, set_id, data, need_image)


def image_path(set_name, card_number, size):
    return os.path.join(IMAGE_DIR, set_name, f"{card_number}-{size}.webp")


def image_file(set_name, card_number, size):
    """Path of the cached .webp, downloading it the first time."""
    if size not in SIZES:
        raise ValueError(f"size must be one of {SIZES}")
    path = image_path(set_name, card_number, size)
    if os.path.isfile(path):
        return path
    card = find_card(set_name, card_number)
    with _download_slots:
        if os.path.isfile(path):   # another request fetched it while we waited
            return path
        url = f"{card['image']}/{size}.webp"
        started = time.time()
        try:
            body = _fetch(url)
        except (NoImage, Unavailable) as e:
            _record(set_name, card_number, card.get("name"), size, error=str(e))
            log.warning("download failed %s #%s (%s): %s", set_name, card_number, size, e)
            raise
        _write_atomic(path, body)
        seconds = time.time() - started
        _record(set_name, card_number, card.get("name"), size, size_bytes=len(body), seconds=seconds)
        log.debug("cached image %s #%s %s (%s): %.1f KB in %.2fs <- %s",
                  set_name, card_number, card.get("name"), size, len(body) / 1024, seconds, url)
    return path


def symbol_path(set_name):
    return os.path.join(SYMBOL_DIR, f"{set_name}.png")


def symbol_file(set_name):
    """Path of the set's cached symbol .png, downloading it the first time.

    The symbol's address comes from the set's details (the same cached set
    list the card pictures use). Some sets have none, e.g. the original Base
    Set, whose cards never printed one.
    """
    path = symbol_path(set_name)
    if os.path.isfile(path):
        return path
    set_id = tcgdex_set_id(set_name)
    if not set_id:
        raise NoImage("this set isn't on TCGdex")
    set_index(set_id)                  # makes sure the set's details are on disk
    try:
        with open(_index_path(set_id), encoding="utf8") as f:
            symbol = json.load(f).get("symbol")
    except (OSError, ValueError):
        symbol = None
    if not symbol:
        raise NoImage(f"TCGdex has no symbol for set {set_id}")
    return _symbol(path, symbol, set_name)


def _symbol(path, symbol, label):
    """path, after downloading the symbol there if it isn't already."""
    if os.path.isfile(path):
        return path
    with _download_slots:
        if os.path.isfile(path):       # another request fetched it while we waited
            return path
        url = f"{symbol}.png"          # not every set has .webp or .jpg
        started = time.time()
        try:
            body = _fetch(url)
        except (NoImage, Unavailable) as e:
            log.warning("symbol download failed %s: %s", label, e)
            raise
        _write_atomic(path, body)
        log.debug("cached symbol %s: %.1f KB in %.2fs <- %s",
                  label, len(body) / 1024, time.time() - started, url)
    return path


def release_date(set_name):
    """The set's release date ("1999-01-09") from its cached details, else None.

    Never downloads: the details arrive with the set's first picture or
    symbol, so a set not yet looked at (or not on TCGdex) has no date.
    """
    set_id = tcgdex_set_id(set_name)
    if not set_id:
        return None
    try:
        with open(_index_path(set_id), encoding="utf8") as f:
            date = json.load(f).get("releaseDate")
    except (OSError, ValueError, AttributeError):
        return None
    return date if isinstance(date, str) and date else None


def _record(set_name, card_number, name, size, size_bytes=0, seconds=0.0, error=None):
    with _stats_lock:
        _recent.append({
            "time": time.time(), "set": set_name, "card": card_number, "name": name,
            "size": size, "bytes": size_bytes, "seconds": round(seconds, 3), "error": error,
        })
        if error:
            _session["failures"] += 1
        else:
            _session["downloads"] += 1
            _session["bytes"] += size_bytes


# ---------- Cache status (for the home page) ----------

def _card_numbers(set_name):
    try:
        names = os.listdir(os.path.join(datastore.game_dir(), set_name))
    except OSError:
        return []
    return sorted(int(f[:-5]) for f in names if f.endswith(".json") and f[:-5].isdigit())


def available_cards(set_name, fetch=True):
    """Card numbers in the set that have a TCGdex picture.

    None if the set's list isn't cached and fetch is False. The answer is
    remembered until the set folder changes (a card file added or removed).
    """
    set_id = tcgdex_set_id(set_name)
    if not set_id:
        return []
    index = set_index(set_id, fetch=fetch)
    if index is None:
        return None
    try:
        stamp = (set_id, os.stat(os.path.join(datastore.game_dir(), set_name)).st_mtime)
    except OSError:
        return []
    with _available_lock:
        cached = _available.get(set_name)
        if cached and cached[0] == stamp:
            return cached[1]
    numbers = []
    for number in _card_numbers(set_name):
        try:
            data = _read_card(set_name, number)
            data["_file_number"] = number
            _match(index, set_id, data)
        except NoImage:
            continue
        numbers.append(number)
    with _available_lock:
        _available[set_name] = (stamp, numbers)
    return numbers


def cache_status(set_names):
    """Per-set picture counts on disk, plus this session's downloads."""
    mapping = set_map()
    sets = []
    for name in set_names:
        set_id = mapping.get(name)
        cached = {size: 0 for size in SIZES}
        disk = 0
        folder = os.path.join(IMAGE_DIR, name)
        try:
            entries = list(os.scandir(folder))
        except OSError:
            entries = []
        for entry in entries:
            match = re.fullmatch(r"\d+-(low|high)\.webp", entry.name)
            if match:
                cached[match[1]] += 1
                disk += entry.stat().st_size
        available = available_cards(name, fetch=False) if set_id else []
        sets.append({
            "name": name,
            "tcgdex": set_id,
            "cards": len(_card_numbers(name)),
            "available": None if available is None else len(available),
            "cached": cached,
            "bytes": disk,
        })
    with _stats_lock:
        recent = list(reversed(_recent))
        session = dict(_session)
    return {"sets": sets, "session": session, "recent": recent, "prefetch": prefetch_state()}


# ---------- Background prefetch ----------

_job_lock = threading.Lock()
_job = {"running": False}
_cancel = threading.Event()


def prefetch_state():
    with _job_lock:
        return dict(_job)


def start_prefetch(set_names, sizes):
    """Download every available picture of the given sets in the background.

    Returns False if a prefetch is already running.
    """
    with _job_lock:
        if _job.get("running"):
            return False
        _cancel.clear()
        _job.clear()
        _job.update({
            "running": True, "sets": list(set_names), "sizes": list(sizes),
            "total": 0, "done": 0, "downloaded": 0, "skipped": 0, "failed": 0,
            "current": None, "started": time.time(), "finished": None,
            "cancelled": False, "error": None,
        })
    log.info("prefetch started: %d set(s), sizes %s", len(set_names), ", ".join(sizes))
    threading.Thread(target=_run_prefetch, args=(list(set_names), list(sizes)),
                     name="tcgdex-prefetch", daemon=True).start()
    return True


def stop_prefetch():
    _cancel.set()


def _bump(**changes):
    with _job_lock:
        for key, value in changes.items():
            if key in ("done", "downloaded", "skipped", "failed", "total"):
                _job[key] += value
            else:
                _job[key] = value


def _fetch_one(set_name, number, size):
    if _cancel.is_set():
        return
    path = image_path(set_name, number, size)
    if os.path.isfile(path):
        _bump(done=1, skipped=1)
        return
    _bump(current=f"{set_name} #{number}")
    try:
        image_file(set_name, number, size)
        _bump(done=1, downloaded=1)
    except (NoImage, Unavailable, OSError):
        _bump(done=1, failed=1)


def _run_prefetch(set_names, sizes):
    try:
        # Set lists first (one small request per set), so the total is known up front.
        plan = []
        for set_name in set_names:
            if _cancel.is_set():
                break
            _bump(current=f"{set_name} (set list)")
            try:
                numbers = available_cards(set_name, fetch=True)
            except (NoImage, Unavailable) as e:
                log.warning("prefetch: skipping %s: %s", set_name, e)
                _bump(error=f"{set_name}: {e}")
                continue
            plan.append((set_name, [(n, size) for n in numbers for size in sizes]))
        _bump(total=sum(len(jobs) for _, jobs in plan))

        with ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="tcgdex") as pool:
            for set_name, jobs in plan:
                if _cancel.is_set():
                    break
                # Finish each set before the next, so progress reads in order.
                list(pool.map(lambda job, s=set_name: _fetch_one(s, *job), jobs))
    except Exception as e:   # never leave the job marked as running
        log.exception("prefetch crashed")
        _bump(error=str(e))
    finally:
        _bump(running=False, current=None, finished=time.time(), cancelled=_cancel.is_set())
        state = prefetch_state()
        log.info("prefetch %s: %d downloaded, %d already cached, %d failed",
                 "stopped" if state["cancelled"] else "finished",
                 state["downloaded"], state["skipped"], state["failed"])
