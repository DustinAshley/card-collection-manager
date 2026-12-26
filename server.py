"""Lightweight local server for the card collection viewer.

Serves the web UI from ./web at "/" and the card data (the Pokemon folder of
the collection data, see datastore.py) at "/data/", plus:

    GET  /api/sets          sets with their card counts and release dates
    GET  /api/overview      collection totals per set (for the home page)
    GET  /api/overview/progress  how many cards that has read so far
    GET  /api/sets/<set>    per-card summary of one set (for the set page)
    GET  /api/search?q=...  cards in any set whose name or number matches
    GET  /api/changes       card files with uncommitted changes (git status)
    POST /api/changes/save  {"message": ...} (optional): commit every pending change
    GET  /api/data          where the collection data lives, and its git status
    POST /api/data/init     {"path": ...}: create a new collection there and use it
    POST /api/data/connect  {"path": ...}: use an existing collection
    GET  /api/audit?limit=&offset=&action=   the audit log, newest first
    GET  /api/image/<set>/<n>?size=low|high
                            the card's picture from TCGdex, cached in cache/
    GET  /api/symbol/<set>  the set's symbol (.png) from TCGdex, cached in cache/
    GET  /api/cache         picture cache status, recent downloads, prefetch progress
    POST /api/cache/prefetch  {"sets": [...] | "all", "sizes": ["low", "high"]}
    POST /api/cache/stop    stop the running prefetch
    GET  /api/catalog       every set on TCGdex, marked if imported (set selection page)
    GET  /api/catalog/symbol/<set id>  symbol (.png) of any set in the catalog
    GET  /api/import        progress of the running or last set import
    POST /api/import        {"sets": [TCGdex set ids]}: add sets, with nothing owned
    POST /api/import/stop   stop the import after the sets already finished
    GET  /api/prices        the markets, condition factors and price update progress
    GET  /api/prices/<set>/<n>  estimated value of each copy of a card
    POST /api/prices/update {"sets": [...] | "all"}: download owned cards' prices
    POST /api/prices/stop   stop the running price update
    POST /save              write a card's JSON back to disk (and log it in the audit log)

Usage:  py server.py [--host 127.0.0.1] [--port 8000] [--log-level DEBUG|INFO|WARNING]
        then open http://localhost:8000/
Picture downloads are logged at DEBUG, which is the default.
"""
from concurrent.futures import ThreadPoolExecutor
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, unquote, parse_qs
import argparse
import itertools
import json
import logging
import os
import unicodedata

import datastore
import importer
import prices
import tcgdex

PORT = 8000
HOST = "127.0.0.1"       # this machine only; --host 0.0.0.0 opens it to the network

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(ROOT_DIR, "web")
DATA_PREFIX = "/data"


class CardHandler(SimpleHTTPRequestHandler):

    cache_control = None   # set per response; None means "no-cache"

    def end_headers(self):
        # Make the browser re-check files on every load, so edits to the UI
        # and freshly saved card data show up on a normal refresh.
        self.send_header("Cache-Control", self.cache_control or "no-cache")
        self.cache_control = None
        super().end_headers()

    def do_GET(self):
        url = urlsplit(self.path)
        url_path = url.path
        if url_path == "/api/sets":
            self.send_json(200, list_sets())
        elif url_path.startswith("/api/sets/"):
            summary = set_summary(unquote(url_path[len("/api/sets/"):]))
            if summary is None:
                self.send_json(404, {"message": "Unknown set"})
            else:
                self.send_json(200, summary)
        elif url_path == "/api/overview/progress":
            self.send_json(200, _overview_progress)
        elif url_path == "/api/overview":
            self.send_json(200, overview())
        elif url_path == "/api/search":
            self.send_json(200, search(parse_qs(url.query).get("q", [""])[0]))
        elif url_path == "/api/cache":
            self.send_json(200, tcgdex.cache_status(set_names()))
        elif url_path == "/api/catalog":
            self.send_catalog()
        elif url_path == "/api/import":
            self.send_json(200, importer.state())
        elif url_path.startswith("/api/catalog/symbol/"):
            self.send_catalog_symbol(unquote(url_path[len("/api/catalog/symbol/"):]))
        elif url_path == "/api/changes":
            self.send_json(200, datastore.changed_cards())
        elif url_path == "/api/data":
            self.send_json(200, datastore.status())
        elif url_path == "/api/audit":
            self.send_audit(parse_qs(url.query))
        elif url_path == "/api/prices":
            self.send_json(200, {"markets": prices.MARKETS, "factors": prices.CONDITION_FACTORS,
                                 "update": prices.state()})
        elif url_path.startswith("/api/prices/"):
            self.send_prices(unquote(url_path[len("/api/prices/"):]))
        elif url_path.startswith("/api/image/"):
            size = parse_qs(url.query).get("size", ["high"])[0]
            self.send_image(unquote(url_path[len("/api/image/"):]), size)
        elif url_path.startswith("/api/symbol/"):
            self.send_symbol(unquote(url_path[len("/api/symbol/"):]))
        else:
            super().do_GET()

    def translate_path(self, path):
        # Route /data/... to the card data folder, everything else to web/.
        url_path = urlsplit(path).path
        if url_path == DATA_PREFIX or url_path.startswith(DATA_PREFIX + "/"):
            try:
                self.directory = datastore.game_dir()
            except datastore.NotConfigured:
                self.directory = os.path.join(ROOT_DIR, "no-collection-data")   # 404s
            path = path[len(DATA_PREFIX):] or "/"
        else:
            self.directory = WEB_DIR
        return super().translate_path(path)

    def do_POST(self):
        if self.path == "/api/cache/prefetch":
            self.start_prefetch()
            return
        if self.path == "/api/cache/stop":
            self.discard_body()
            tcgdex.stop_prefetch()
            self.send_json(200, {"success": True})
            return
        if self.path == "/api/prices/update":
            self.start_price_update()
            return
        if self.path == "/api/prices/stop":
            self.discard_body()
            prices.stop()
            self.send_json(200, {"success": True})
            return
        if self.path == "/api/import":
            self.start_import()
            return
        if self.path == "/api/import/stop":
            self.discard_body()
            importer.stop()
            self.send_json(200, {"success": True})
            return
        if self.path in ("/api/data/init", "/api/data/connect"):
            self.change_data_folder(self.path.rsplit("/", 1)[1])
            return
        if self.path == "/api/changes/save":
            self.save_changes()
            return
        if self.path != "/save":
            self.discard_body()
            self.send_error(404)
            return
        try:
            filename = self.save_card()
        except datastore.NotConfigured as e:
            self.send_json(409, {"success": False, "message": str(e)})
            return
        except ValueError as e:
            self.send_json(400, {"success": False, "message": str(e)})
            return
        except Exception:
            import traceback
            traceback.print_exc()
            self.send_json(500, {"success": False, "message": "Server error while saving."})
            return
        self.send_json(200, {"success": True, "filename": filename})

    def discard_body(self):
        """Read and drop the request body. Closing the connection with it
        unread makes Windows reset the connection, and the client can lose
        the response."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return
        if length > 0:
            self.rfile.read(length)

    def start_prefetch(self):
        try:
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"] or 0)) or b"{}")
        except ValueError:
            payload = {}
        known = set_names()
        wanted = payload.get("sets", "all")
        names = known if wanted == "all" else [n for n in known if n in wanted]
        sizes = [size for size in tcgdex.SIZES if size in payload.get("sizes", ["low"])]
        if not names or not sizes:
            self.send_json(400, {"success": False, "message": "Nothing to download."})
        elif tcgdex.start_prefetch(names, sizes):
            self.send_json(200, {"success": True})
        else:
            self.send_json(409, {"success": False, "message": "A download is already running."})

    def read_json_body(self):
        """The request's JSON object, or {} if it has none or it isn't valid."""
        try:
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"] or 0)) or b"{}")
        except ValueError:
            return {}
        return payload if isinstance(payload, dict) else {}

    def change_data_folder(self, action):
        """POST /api/data/init or /api/data/connect: {"path": ...}."""
        path = self.read_json_body().get("path")
        try:
            info = datastore.initialize(path) if action == "init" else datastore.connect(path)
        except ValueError as e:
            self.send_json(400, {"success": False, "message": str(e)})
        except datastore.GitError as e:
            self.send_json(500, {"success": False, "message": str(e)})
        except OSError as e:
            self.send_json(500, {"success": False, "message": f"Couldn't use that folder: {e}"})
        else:
            self.send_json(200, {"success": True, "data": info})

    def save_changes(self):
        """POST /api/changes/save, {"message": ...} (optional): commit everything
        pending in the data repository."""
        note = self.read_json_body().get("message")
        try:
            result = datastore.save_changes(note if isinstance(note, str) else "")
        except datastore.NotConfigured as e:
            self.send_json(409, {"success": False, "message": str(e)})
        except datastore.GitError as e:
            self.send_json(500, {"success": False, "message": str(e)})
        else:
            self.send_json(200, {"success": True, **result})

    def send_audit(self, query):
        def number(key, default):
            try:
                return max(0, int(query.get(key, [default])[0]))
            except ValueError:
                return default
        try:
            log = datastore.read_audit(limit=number("limit", 200) or 200, offset=number("offset", 0),
                                       action=query.get("action", [None])[0] or None)
        except datastore.NotConfigured:
            log = {"entries": [], "total": 0, "pending": 0}
        self.send_json(200, log)

    def send_catalog(self):
        try:
            self.send_json(200, {"sets": importer.catalog()})
        except tcgdex.Unavailable as e:
            self.send_json(502, {"message": str(e)})

    def start_import(self):
        try:
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"] or 0)) or b"{}")
            started = importer.start(payload.get("sets") if isinstance(payload, dict) else None)
        except ValueError as e:
            self.send_json(400, {"success": False, "message": str(e)})
        except tcgdex.Unavailable as e:
            self.send_json(502, {"success": False, "message": str(e)})
        else:
            if started:
                self.send_json(200, {"success": True})
            else:
                self.send_json(409, {"success": False, "message": "An import is already running."})

    def send_json(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode("utf-8"))

    def send_image(self, card_path, size):
        """/api/image/<set>/<n>: 404 when TCGdex has no picture, 502 if offline."""
        set_name, _, number = card_path.partition("/")
        if set_name not in set_names() or not number.isdigit() or size not in tcgdex.SIZES:
            self.send_json(400, {"message": "Expected /api/image/<set>/<number>?size=low|high"})
            return
        try:
            path = tcgdex.image_file(set_name, int(number), size)
        except tcgdex.NoImage as e:
            self.send_json(404, {"message": f"No image: {e}"})
            return
        except tcgdex.Unavailable as e:
            self.log_message("image %s: %s", card_path, e)
            self.send_json(502, {"message": str(e)})
            return
        self.send_file(path, "image/webp")

    def send_prices(self, card_path):
        """/api/prices/<set>/<n>: 404 when the card isn't on TCGdex, 502 if offline."""
        set_name, _, number = card_path.partition("/")
        if set_name not in set_names() or not number.isdecimal():
            self.send_json(400, {"message": "Expected /api/prices/<set>/<number>"})
            return
        try:
            collection = read_collection(set_name, int(number))
            self.send_json(200, prices.card_estimates(set_name, int(number), collection))
        except tcgdex.NoImage as e:
            self.send_json(404, {"message": f"No prices: {e}"})
        except tcgdex.Unavailable as e:
            self.send_json(502, {"message": str(e)})

    def start_price_update(self):
        wanted = self.read_json_body().get("sets", "all")
        names = [n for n in set_names() if wanted == "all" or (isinstance(wanted, list) and n in wanted)]
        cards = cards_to_price(names)
        if not cards:
            self.send_json(400, {"success": False, "message": "No owned cards need a market price."})
        elif prices.start_update(cards):
            self.send_json(200, {"success": True})
        else:
            self.send_json(409, {"success": False, "message": "A price update is already running."})

    def send_symbol(self, set_name):
        """/api/symbol/<set>: the set's symbol (.png); 404 if it has none, 502 if offline."""
        if set_name not in set_names():
            self.send_json(400, {"message": "Expected /api/symbol/<set>"})
            return
        self.send_symbol_file(tcgdex.symbol_file, set_name)

    def send_catalog_symbol(self, set_id):
        self.send_symbol_file(tcgdex.catalog_symbol_file, set_id)

    def send_symbol_file(self, find, name):
        try:
            path = find(name)
        except tcgdex.NoImage as e:
            # Every tile on a set page asks for its set's symbol: let the
            # browser remember that there isn't one.
            self.cache_control = "max-age=86400"
            self.send_json(404, {"message": f"No symbol: {e}"})
            return
        except tcgdex.Unavailable as e:
            self.log_message("symbol %s: %s", name, e)
            self.send_json(502, {"message": str(e)})
            return
        self.send_file(path, "image/png")

    def send_file(self, path, content_type):
        with open(path, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.cache_control = "max-age=604800"   # pictures don't change; skip re-checks
        self.end_headers()
        self.wfile.write(body)

    def save_card(self):
        length = int(self.headers["Content-Length"])
        payload = json.loads(self.rfile.read(length))

        # Only allow writing <existing set folder>/<number>.json inside the game folder.
        set_name = str(payload["set"])
        set_dir = os.path.join(datastore.game_dir(), set_name)
        if (os.path.basename(set_name) != set_name
                or set_name in ("", ".", "..")
                or not os.path.isdir(set_dir)):
            raise ValueError(f"Unknown set: {set_name!r}")
        try:
            card_number = int(payload["card"])
        except (TypeError, ValueError):
            raise ValueError(f"Invalid card number: {payload['card']!r}")

        filename = os.path.join(set_dir, f"{card_number}.json")
        try:
            with open(filename, encoding="utf8") as f:
                before = json.load(f)
        except (OSError, ValueError):
            before = None
        with open(filename, "w", encoding="utf8") as f:
            json.dump(payload["data"], f, indent=2, ensure_ascii=False)
        datastore.audit_card_change(set_name, card_number, before, payload["data"])
        return os.path.relpath(filename, datastore.root()).replace(os.sep, "/")


def set_names():
    """The sets in sets.json; none if there's no collection yet."""
    try:
        with open(datastore.sets_file(), encoding="utf8") as f:
            return json.load(f)
    except FileNotFoundError:      # includes datastore.NotConfigured
        return []


def card_count(name):
    """Number of cards in a set: the highest N.json present."""
    set_dir = os.path.join(datastore.game_dir(), name)
    if not os.path.isdir(set_dir):
        return 0
    return max(
        (int(f[:-5]) for f in os.listdir(set_dir) if f.endswith(".json") and f[:-5].isdigit()),
        default=0,
    )


def read_collection(set_name, number):
    """The card file's Collection; empty if the file is missing or unreadable."""
    try:
        with open(os.path.join(datastore.game_dir(), set_name, f"{number}.json"), encoding="utf8") as f:
            return json.load(f).get("Collection", [])
    except (OSError, ValueError):
        return []


def cards_to_price(names):
    """(set name, card number) of every card in these sets with an owned copy
    the user hasn't valued."""
    return [(name, number) for name in names for number in range(1, card_count(name) + 1)
            if any(prices.quantity_of(item) and prices.manual_value(item) is None
                   for item in read_collection(name, number))]


def list_sets():
    """Sets from sets.json, each with its card count and TCGdex release date (or None)."""
    return [{"name": name, "count": card_count(name), "released": tcgdex.release_date(name)}
            for name in set_names()]


def set_summary(name):
    """One entry per card in the set, with copy counts; None if unknown set."""
    if name not in set_names():
        return None
    changed = set(datastore.changed_cards()["changes"].get(name, []))
    cards = []
    for number in range(1, card_count(name) + 1):
        entry = {"card": number, "changed": number in changed}
        path = os.path.join(datastore.game_dir(), name, f"{number}.json")
        try:
            with open(path, encoding="utf8") as f:
                data = json.load(f)
        except FileNotFoundError:
            entry["error"] = "missing"
            cards.append(entry)
            continue
        except ValueError:
            entry["error"] = "invalid JSON"
            cards.append(entry)
            continue
        entry.update(summarize_card(data))
        entry["value"] = prices.cached_value(name, number, entry["collection"])
        cards.append(entry)
    return {"name": name, "cards": cards}


def summarize_card(data):
    """Copy counts and headline details of one card file."""
    details = data.get("Details", {})
    versions = {}      # copies per version, e.g. {"Normal": 2}
    conditions = {}    # copies per condition, e.g. {"Mint": 1}
    variants = {}      # copies per version and language, e.g. {"Normal": {"English": 2}}
    languages = {}     # copies per language, e.g. {"Japanese": 1}
    copies = 0
    for item in data.get("Collection", []):
        try:
            quantity = int(item.get("quantity", 0))
        except (TypeError, ValueError):
            quantity = 0
        copies += quantity
        version = item.get("version", "")
        versions[version] = versions.get(version, 0) + quantity
        condition = item.get("condition", "")
        conditions[condition] = conditions.get(condition, 0) + quantity
        by_language = variants.setdefault(version, {})
        language = item.get("language", "")
        by_language[language] = by_language.get(language, 0) + quantity
        languages[language] = languages.get(language, 0) + quantity
    return {
        "name": data.get("Name", ""),
        "number": details.get("number", ""),
        "rarity": details.get("rarity", ""),
        "supertype": details.get("supertype", ""),
        "types": details.get("types", []),
        "copies": copies,
        "versions": versions,
        "conditions": conditions,
        "variants": variants,
        "languages": languages,
        # The raw entries, for the set page's tooltips (condition, notes).
        "collection": data.get("Collection", []),
    }


# Opening a file Windows hasn't seen lately takes several ms (antivirus checks it
# first), which adds up over thousands of cards. It's mostly waiting, so what
# reads every card does several at once.
READERS = 8

_overview_progress = {"done": 0, "total": 0}     # cards read by the latest overview()


def read_summary(card):
    """summarize_card of a (set name, card number), or None if it's unreadable."""
    name, number = card
    try:
        with open(os.path.join(datastore.game_dir(), name, f"{number}.json"), encoding="utf8") as f:
            return summarize_card(json.load(f))
    except (OSError, ValueError):
        return None


def read_valued(card):
    """(summary, value) of a card, or (None, None)."""
    summary = read_summary(card)
    return (summary, prices.cached_value(*card, summary["collection"])) if summary else (None, None)


def overview():
    """Totals per set: cards, owned, copies, and copies by version and language.

    "prices_finished" is when the last price update ended (None if none has, or
    one is running), as of before the totals were added up: if /api/prices
    gives another time, these values are out of date.
    """
    global _overview_progress
    prices_finished = prices.state().get("finished")
    changes = datastore.changed_cards()["changes"]
    counts = {name: card_count(name) for name in set_names()}
    progress = _overview_progress = {"done": 0, "total": sum(counts.values())}
    cards = [(name, number) for name, count in counts.items() for number in range(1, count + 1)]
    result = []
    with ThreadPoolExecutor(READERS) as pool:
        read = pool.map(read_valued, cards)
        for name, count in counts.items():
            result.append(set_totals(name, count, changes, read, progress))
    return {"sets": result, "prices_finished": prices_finished}


def set_totals(name, count, changes, read, progress):
    """One set's entry in overview(), from the next count items of read."""
    totals = {"name": name, "cards": 0, "owned": 0, "copies": 0, "unreadable": 0,
              "versions": {}, "languages": {}, "changed": len(changes.get(name, [])),
              "value": prices.empty_value()}
    for card, value in itertools.islice(read, count):
        totals["cards"] += 1
        progress["done"] += 1
        if card is None:
            totals["unreadable"] += 1
            continue
        totals["copies"] += card["copies"]
        prices.add_value(totals["value"], value)
        totals["owned"] += card["copies"] > 0
        for field in ("versions", "languages"):
            for key, count in card[field].items():
                totals[field][key] = totals[field].get(key, 0) + count
    return totals


def fold(text):
    """Lowercase without accents, so "pokemon" finds "Pokémon"."""
    decomposed = unicodedata.normalize("NFKD", str(text))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold().strip()


def search(query):
    """Cards in every set whose name contains the query, or whose card number
    or printed number is exactly the query ("4", "#4", "h1").

    Returns {"query": ..., "cards": [...]}: set-summary entries, each with its
    "set", in sidebar order then by card number. An empty query finds nothing.
    """
    q = fold(query)
    number = q.lstrip("#").strip()
    if not q:
        return {"query": query, "cards": []}
    changes = datastore.changed_cards()["changes"]
    everything = [(name, card) for name in set_names() for card in range(1, card_count(name) + 1)]
    with ThreadPoolExecutor(READERS) as pool:
        summaries = list(pool.map(read_summary, everything))
    cards = []
    for (name, card), summary in zip(everything, summaries):
        if summary is None:
            continue     # unreadable files can't match a name; the set page lists them
        if (q in fold(summary["name"])
                or number == str(card)
                or (number and number == fold(summary["number"]))):
            cards.append({"set": name, "card": card, "changed": card in changes.get(name, []), **summary,
                          "value": prices.cached_value(name, card, summary["collection"])})
    return {"query": query, "cards": cards}


class CardServer(ThreadingHTTPServer):
    # A page asks for dozens of pictures at once. With Python's default queue
    # of 5, Windows refuses the rest and they (or the page's data) go missing.
    request_queue_size = 128


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Card collection viewer server")
    parser.add_argument("--host", default=HOST,
                        help="address to listen on: 127.0.0.1 (default, this machine only) "
                             "or 0.0.0.0 (every device on your network)")
    parser.add_argument("--port", type=int, default=PORT, help=f"port to listen on (default {PORT})")
    parser.add_argument("--log-level", default="DEBUG", choices=["DEBUG", "INFO", "WARNING"],
                        help="DEBUG (default) logs every picture downloaded from TCGdex")
    args = parser.parse_args()
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)-5s %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    print(f"Serving card viewer at http://localhost:{args.port}/  (Ctrl+C to stop)")
    print(f"Collection data: {datastore.DATA_ROOT or 'none yet (set one up in Settings)'}")
    try:
        CardServer((args.host, args.port), CardHandler).serve_forever()
    except KeyboardInterrupt:
        pass
