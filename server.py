"""Lightweight local server for the card collection viewer.

Serves the web UI from ./web at "/" and the card data from ./data/json
at "/data/", plus:

    GET  /api/sets          sets with their card counts and release dates
    GET  /api/overview      collection totals per set (for the home page)
    GET  /api/sets/<set>    per-card summary of one set (for the set page)
    GET  /api/search?q=...  cards in any set whose name or number matches
    GET  /api/changes       card files with uncommitted changes (git status)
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
    POST /save              write a card's JSON back to disk

Usage:  py server.py [--log-level DEBUG|INFO|WARNING]   then open http://localhost:8000/
Picture downloads are logged at DEBUG, which is the default.
"""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, unquote, parse_qs
import argparse
import json
import logging
import os
import re
import subprocess
import unicodedata

import importer
import tcgdex

PORT = 8000

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(ROOT_DIR, "web")
DATA_DIR = os.path.join(ROOT_DIR, "data", "json")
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
            self.send_json(200, changed_cards())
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
            self.directory = DATA_DIR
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
        if self.path == "/api/import":
            self.start_import()
            return
        if self.path == "/api/import/stop":
            self.discard_body()
            importer.stop()
            self.send_json(200, {"success": True})
            return
        if self.path != "/save":
            self.discard_body()
            self.send_error(404)
            return
        try:
            filename = self.save_card()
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

        # Only allow writing <existing set folder>/<number>.json inside DATA_DIR.
        set_name = str(payload["set"])
        set_dir = os.path.join(DATA_DIR, set_name)
        if (os.path.basename(set_name) != set_name
                or set_name in ("", ".", "..")
                or not os.path.isdir(set_dir)):
            raise ValueError(f"Unknown set: {set_name!r}")
        try:
            card_number = int(payload["card"])
        except (TypeError, ValueError):
            raise ValueError(f"Invalid card number: {payload['card']!r}")

        filename = os.path.join(set_dir, f"{card_number}.json")
        with open(filename, "w", encoding="utf8") as f:
            json.dump(payload["data"], f, indent=2, ensure_ascii=False)
        return os.path.relpath(filename, ROOT_DIR)


def set_names():
    with open(os.path.join(DATA_DIR, "sets.json"), encoding="utf8") as f:
        return json.load(f)


def card_count(name):
    """Number of cards in a set: the highest N.json present."""
    set_dir = os.path.join(DATA_DIR, name)
    if not os.path.isdir(set_dir):
        return 0
    return max(
        (int(f[:-5]) for f in os.listdir(set_dir) if f.endswith(".json") and f[:-5].isdigit()),
        default=0,
    )


def list_sets():
    """Sets from sets.json, each with its card count and TCGdex release date (or None)."""
    return [{"name": name, "count": card_count(name), "released": tcgdex.release_date(name)}
            for name in set_names()]


def set_summary(name):
    """One entry per card in the set, with copy counts; None if unknown set."""
    if name not in set_names():
        return None
    changed = set(changed_cards()["changes"].get(name, []))
    cards = []
    for number in range(1, card_count(name) + 1):
        entry = {"card": number, "changed": number in changed}
        path = os.path.join(DATA_DIR, name, f"{number}.json")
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


def overview():
    """Totals per set: cards, owned, copies, and copies by version and language."""
    changes = changed_cards()["changes"]
    result = []
    for name in set_names():
        totals = {"name": name, "cards": 0, "owned": 0, "copies": 0, "unreadable": 0,
                  "versions": {}, "languages": {}, "changed": len(changes.get(name, []))}
        for number in range(1, card_count(name) + 1):
            totals["cards"] += 1
            try:
                with open(os.path.join(DATA_DIR, name, f"{number}.json"), encoding="utf8") as f:
                    card = summarize_card(json.load(f))
            except (OSError, ValueError):
                totals["unreadable"] += 1
                continue
            totals["copies"] += card["copies"]
            totals["owned"] += card["copies"] > 0
            for field in ("versions", "languages"):
                for key, count in card[field].items():
                    totals[field][key] = totals[field].get(key, 0) + count
        result.append(totals)
    return {"sets": result}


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
    changes = changed_cards()["changes"]
    cards = []
    for name in set_names():
        changed = set(changes.get(name, []))
        for card in range(1, card_count(name) + 1):
            try:
                with open(os.path.join(DATA_DIR, name, f"{card}.json"), encoding="utf8") as f:
                    summary = summarize_card(json.load(f))
            except (OSError, ValueError):
                continue     # unreadable files can't match a name; the set page lists them
            if (q in fold(summary["name"])
                    or number == str(card)
                    or (number and number == fold(summary["number"]))):
                cards.append({"set": name, "card": card, "changed": card in changed, **summary})
    return {"query": query, "cards": cards}


# Card files as git reports them, e.g. "data/json/Base_Set/4.json".
CARD_PATH = re.compile(r"^data/json/([^/]+)/(\d+)\.json$")


def changed_cards():
    """Card files that differ from the last commit (modified, staged or new).

    Returns {"available": bool, "changes": {set name: [card numbers]}};
    "available" is False if git isn't installed or this isn't a git repo.
    """
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain", "-z", "--untracked-files=all", "--", "data/json"],
            cwd=ROOT_DIR, capture_output=True, timeout=10, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return {"available": False, "changes": {}}

    changes = {}
    # -z output: "XY path\0" per entry; renames/copies add "old path\0" after.
    entries = result.stdout.decode("utf8").split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        status, path = entry[:2], entry[3:]
        if status[0] in "RC":
            i += 1
        match = CARD_PATH.match(path)
        if match:
            changes.setdefault(match[1], set()).add(int(match[2]))
    return {
        "available": True,
        "changes": {name: sorted(numbers) for name, numbers in changes.items()},
    }


class CardServer(ThreadingHTTPServer):
    # A page asks for dozens of pictures at once. With Python's default queue
    # of 5, Windows refuses the rest and they (or the page's data) go missing.
    request_queue_size = 128


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Card collection viewer server")
    parser.add_argument("--log-level", default="DEBUG", choices=["DEBUG", "INFO", "WARNING"],
                        help="DEBUG (default) logs every picture downloaded from TCGdex")
    args = parser.parse_args()
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)-5s %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    print(f"Serving card viewer at http://localhost:{PORT}/  (Ctrl+C to stop)")
    try:
        CardServer(("", PORT), CardHandler).serve_forever()
    except KeyboardInterrupt:
        pass
