"""Shared fixtures: every test runs against a throwaway copy of the data folders.

- `sandbox` (automatic) points the app at an empty collection under pytest's
  tmp_path (datastore.DATA_ROOT, settings file and all), resets tcgdex's
  in-memory caches, fakes git, and fails the test if anything tries to open a
  network connection that isn't to this machine. No test touches the real
  collection data, settings.local.json, cache/ or TCGdex.
- `real_git` lets datastore run the real git, with a throwaway identity and no
  user or system git config.
- `fake_tcgdex` stands in for the TCGdex API (set lists and pictures).
- `live_server` runs the real request handler on a free local port.
"""
from http.server import ThreadingHTTPServer
import http.client
import ipaddress
import json
import os
import socket
import subprocess
import threading
import time
from collections import deque

import pytest

import datastore
import importer
import prices
import server
import tcgdex


# ---------- HTML report ----------

@pytest.hookimpl(optionalhook=True)   # only called when pytest-html is installed
def pytest_html_results_summary(prefix, summary, postfix):
    prefix.append('<p><a href="coverage/index.html">Coverage report</a> '
                  '(lines and branches of server.py, importer.py, tcgdex.py, prices.py and datastore.py the tests ran)</p>')


# ---------- Sandbox ----------

class Sandbox:
    def __init__(self, root):
        self.root = root
        self.collection = root / "collection"           # the data root
        self.data_dir = self.collection / "Pokemon"
        self.web_dir = root / "web"
        self.cache_dir = root / "cache" / "tcgdex"
        self.set_map_file = self.data_dir / "tcgdex_sets.json"
        self.settings_file = root / "settings.local.json"
        self.data_dir.mkdir(parents=True)
        (self.collection / ".git").mkdir()             # so datastore treats it as a repository
        self.web_dir.mkdir()
        self.git_output = ""        # what the fake `git status --porcelain -z` prints
        self.git_available = True
        self.git_calls = []         # argument lists the fake git was run with
        self.real_git = False       # set by the real_git fixture

    def audit_log(self):
        path = self.collection / datastore.AUDIT_FILE
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines() if line]

    def write_sets(self, names, tcgdex_ids=None):
        """sets.json, plus tcgdex_sets.json if ids are given."""
        (self.data_dir / "sets.json").write_text(json.dumps(names), encoding="utf8")
        for name in names:
            (self.data_dir / name).mkdir(exist_ok=True)
        if tcgdex_ids is not None:
            self.set_map_file.write_text(json.dumps(tcgdex_ids), encoding="utf8")

    def write_card(self, set_name, number, data):
        path = self.data_dir / set_name / f"{number}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
        path.write_text(text, encoding="utf8")
        return path

    def read_card(self, set_name, number):
        return json.loads((self.data_dir / set_name / f"{number}.json").read_text(encoding="utf8"))


def _is_loopback(host):
    if host in ("localhost", ""):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    box = Sandbox(tmp_path)

    monkeypatch.setattr(server, "ROOT_DIR", str(tmp_path))
    monkeypatch.setattr(server, "WEB_DIR", str(box.web_dir))
    monkeypatch.setattr(datastore, "DATA_ROOT", str(box.collection))
    monkeypatch.setattr(datastore, "SOURCE", "settings")
    monkeypatch.setattr(datastore, "SETTINGS_FILE", str(box.settings_file))
    monkeypatch.setattr(datastore, "DEFAULT_DIR", str(tmp_path / "default-collection"))
    monkeypatch.delenv(datastore.ENV_VAR, raising=False)
    monkeypatch.setattr(tcgdex, "CACHE_DIR", str(box.cache_dir))
    monkeypatch.setattr(tcgdex, "IMAGE_DIR", str(box.cache_dir / "images"))
    monkeypatch.setattr(tcgdex, "SYMBOL_DIR", str(box.cache_dir / "symbols"))

    # Fresh module state, so tests can't see each other's caches or downloads.
    monkeypatch.setattr(tcgdex, "_indexes", {})
    monkeypatch.setattr(tcgdex, "_available", {})
    monkeypatch.setattr(tcgdex, "_recent", deque(maxlen=40))
    monkeypatch.setattr(tcgdex, "_session", {"downloads": 0, "bytes": 0, "failures": 0,
                                             "started": time.time()})
    monkeypatch.setattr(tcgdex, "_job", {"running": False})
    monkeypatch.setattr(tcgdex, "_cancel", threading.Event())
    monkeypatch.setattr(importer, "_job", {"running": False})
    monkeypatch.setattr(importer, "_cancel", threading.Event())
    monkeypatch.setattr(importer, "RETRY_DELAY", 0)
    monkeypatch.setattr(prices, "_job", {"running": False})
    monkeypatch.setattr(prices, "_cancel", threading.Event())

    # Fake git, so the tests don't depend on any real repository: `git status`
    # prints git_output, every other command succeeds and prints nothing.
    real_run = subprocess.run

    def fake_run(args, **kwargs):
        if box.real_git:
            return real_run(args, **kwargs)
        assert args[0] == "git", args
        box.git_calls.append(args[1:])
        if not box.git_available:
            raise FileNotFoundError("git")
        stdout = box.git_output if args[1] == "status" else ""
        return subprocess.CompletedProcess(args, 0, stdout=stdout.encode("utf8"), stderr=b"")
    monkeypatch.setattr(datastore.subprocess, "run", fake_run)

    # No connections off this machine: TCGdex must always be faked.
    blocked = []
    real_create_connection = socket.create_connection

    def guarded_create_connection(address, *args, **kwargs):
        if not _is_loopback(address[0]):
            blocked.append(address)
            raise RuntimeError(f"test tried to reach the network: {address}")
        return real_create_connection(address, *args, **kwargs)
    monkeypatch.setattr(socket, "create_connection", guarded_create_connection)

    yield box

    importer.stop()
    wait_for_import()
    # A background prefetch must finish before the patches above are undone.
    tcgdex.stop_prefetch()
    wait_for_prefetch()
    prices.stop()
    wait_for_prices()
    assert not blocked, f"test tried to reach the network: {blocked}"


@pytest.fixture
def real_git(sandbox, monkeypatch, tmp_path):
    """The real git, with a test identity and none of the user's git config."""
    sandbox.real_git = True
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "no-global-gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Test Collector")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "collector@example.com")
    return sandbox


def wait_for_import(timeout=10):
    deadline = time.time() + timeout
    while importer.state().get("running"):
        if time.time() > deadline:
            raise AssertionError("import still running")
        time.sleep(0.01)
    return importer.state()


def wait_for_prefetch(timeout=10):
    deadline = time.time() + timeout
    while tcgdex.prefetch_state().get("running"):
        if time.time() > deadline:
            raise AssertionError("prefetch still running")
        time.sleep(0.01)
    return tcgdex.prefetch_state()


def wait_for_prices(timeout=10):
    deadline = time.time() + timeout
    while prices.state().get("running"):
        if time.time() > deadline:
            raise AssertionError("price update still running")
        time.sleep(0.01)
    return prices.state()


# ---------- Fake TCGdex ----------

class FakeTCGdex:
    """Answers tcgdex._fetch from in-memory data and records every URL asked for.

    Unknown URLs raise NoImage (as a 404 would); set `offline` to make every
    request raise Unavailable.
    """
    ASSETS = "https://assets.tcgdex.net/en/test"

    def __init__(self):
        self.responses = {}
        self.requests = []
        self.offline = False
        self.lock = threading.Lock()

    def add_set(self, set_id, cards, symbol=False, released=None):
        """cards: (localId, name) pairs, or (localId, name, has_image) triples.

        symbol: whether the set's details carry a symbol address (the file
        itself is added with add_symbol). released: the details' releaseDate."""
        entries = []
        for entry in cards:
            local_id, name, has_image = (*entry, True)[:3]
            item = {"id": f"{set_id}-{local_id}", "localId": str(local_id), "name": name}
            if has_image:
                item["image"] = f"{self.ASSETS}/{set_id}/{local_id}"
            entries.append(item)
        details = {"id": set_id, "name": set_id, "cards": entries}
        if symbol:
            details["symbol"] = self.symbol_url(set_id)
        if released:
            details["releaseDate"] = released
        self.responses[f"{tcgdex.API}/sets/{set_id}"] = json.dumps(details).encode("utf8")

    def add_catalog(self, *sets):
        """The list of all sets. Each: dict(id=, name=, cards=[card details], ...).

        Also adds each set's own details and its cards' details, ready to import."""
        entries = []
        for s in sets:
            cards = s.get("cards", [])
            entries.append({
                "id": s["id"], "name": s["name"], "releaseDate": s.get("released"),
                "symbol": s.get("symbol"),
                "serie": {"id": s.get("series_id", "ex"), "name": s.get("series", "EX")},
                "cardCount": {"total": s.get("total", len(cards)), "official": len(cards)},
                "cards": [{"localId": c["localId"]} for c in cards],
            })
            brief = [{"id": f"{s['id']}-{c['localId']}", "localId": c["localId"], "name": c["name"]}
                     for c in cards]
            self.responses[f"{tcgdex.API}/sets/{s['id']}"] = json.dumps({
                "id": s["id"], "name": s["name"], "cards": brief,
                "serie": {"name": s.get("series", "EX")}}).encode("utf8")
            for c in cards:
                self.responses[f"{tcgdex.API}/cards/{s['id']}-{c['localId']}"] = json.dumps(c).encode("utf8")
        self.responses[tcgdex.GRAPHQL] = json.dumps({"data": {"sets": entries}}).encode("utf8")

    def symbol_url(self, set_id):
        return f"{self.ASSETS}/{set_id}/symbol"

    def add_symbol(self, set_id, body=b"PNG symbol"):
        self.responses[f"{self.symbol_url(set_id)}.png"] = body
        return body

    def add_image(self, set_id, local_id, size, body=None):
        body = body if body is not None else f"webp {set_id} {local_id} {size}".encode()
        self.responses[f"{self.ASSETS}/{set_id}/{local_id}/{size}.webp"] = body
        return body

    def fetch(self, url, data=None):
        with self.lock:
            self.requests.append(url)
        if self.offline:
            raise tcgdex.Unavailable("couldn't reach TCGdex: offline (fake)")
        if url not in self.responses:
            raise tcgdex.NoImage(f"not found on TCGdex ({url})")
        return self.responses[url]

    def image_requests(self):
        return [url for url in self.requests if url.endswith(".webp")]


@pytest.fixture
def fake_tcgdex(monkeypatch):
    fake = FakeTCGdex()
    monkeypatch.setattr(tcgdex, "_fetch", fake.fetch)
    return fake


# ---------- Live server ----------

class Client:
    def __init__(self, port):
        self.port = port

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            if body is not None and not isinstance(body, (bytes, str)):
                body = json.dumps(body)
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            return Response(response.status, dict(response.getheaders()), response.read())
        finally:
            conn.close()

    def get(self, path):
        return self.request("GET", path)

    def post(self, path, body=None):
        return self.request("POST", path, body=body if body is not None else b"",
                            headers={"Content-Type": "application/json"})


class Response:
    def __init__(self, status, headers, body):
        self.status, self.headers, self.body = status, headers, body

    def json(self):
        return json.loads(self.body)


class QuietHandler(server.CardHandler):
    def log_message(self, format, *args):
        pass


@pytest.fixture
def live_server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
    # A short poll interval keeps shutdown (and so each test's teardown) quick.
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    try:
        yield Client(httpd.server_address[1])
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(5)
