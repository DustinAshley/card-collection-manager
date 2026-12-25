"""Where the collection data lives, the git repository around it, and its audit log.

The card data is kept apart from the app, in its own folder that is also a
git repository (see card-collection-data). Its layout:

    <data root>/
        card-collection.json     marks the folder as a collection: format and games
        audit-log.jsonl          every change made through the app, one JSON object per line
        Pokemon/
            sets.json            set folders shown in the sidebar
            tcgdex_sets.json     set folder -> TCGdex set id
            <Set_Name>/<n>.json  one file per card

The data root comes from the CARD_DATA_DIR environment variable if it's set,
else from settings.local.json next to this file (git-ignored, written by the
Settings page). With neither, the app runs with no collection until one is
created or connected in Settings.

Card edits are written to disk straight away; save_changes() commits whatever
is pending, with a message built from the audit log entries since the last
commit.
"""
from collections import Counter
from datetime import datetime
import json
import os
import re
import subprocess
import sys
import threading

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(ROOT_DIR, "settings.local.json")
ENV_VAR = "CARD_DATA_DIR"
DEFAULT_DIR = os.path.join(os.path.dirname(ROOT_DIR), "card-collection-data")

GAME = "Pokemon"                 # the only game so far; each game gets its own folder
MANIFEST = "card-collection.json"
AUDIT_FILE = "audit-log.jsonl"
FORMAT = 1
GIT_TIMEOUT = 30

DATA_ROOT = None                 # absolute path of the data root, or None
SOURCE = None                    # "env", "settings" or None

_lock = threading.RLock()        # audit log appends, saves, init/connect


class NotConfigured(FileNotFoundError):
    """No collection data folder has been set up yet.

    A FileNotFoundError, so code that already copes with missing files (an
    empty list of sets, no picture) copes with this too.
    """
    def __init__(self):
        super().__init__("No collection data yet: create or connect one in Settings.")


class GitError(Exception):
    """A git command failed; the message is git's own explanation."""


# ---------- Settings ----------

def _read_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf8") as f:
            settings = json.load(f)
        return settings if isinstance(settings, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_settings(settings):
    with open(SETTINGS_FILE, "w", encoding="utf8", newline="\n") as f:
        json.dump(settings, f, indent=2)
        f.write("\n")


def load():
    """Read the data root from the environment or settings.local.json."""
    global DATA_ROOT, SOURCE
    env = os.environ.get(ENV_VAR, "").strip()
    if env:
        DATA_ROOT, SOURCE = os.path.abspath(os.path.expanduser(env)), "env"
        return
    saved = _read_settings().get("data_dir")
    if isinstance(saved, str) and saved.strip():
        DATA_ROOT, SOURCE = os.path.abspath(os.path.expanduser(saved)), "settings"
    else:
        DATA_ROOT, SOURCE = None, None


def _use(path):
    """Remember path as the data root, now and after a restart."""
    global DATA_ROOT, SOURCE
    settings = _read_settings()
    settings["data_dir"] = path
    _write_settings(settings)
    DATA_ROOT, SOURCE = path, "settings"


# ---------- Paths ----------

def root():
    if DATA_ROOT is None:
        raise NotConfigured()
    return DATA_ROOT


def game_dir():
    """The Pokémon folder: set folders, sets.json and tcgdex_sets.json."""
    return os.path.join(root(), GAME)


def sets_file():
    return os.path.join(game_dir(), "sets.json")


def set_map_file():
    return os.path.join(game_dir(), "tcgdex_sets.json")


def configured():
    """Whether there is a usable collection to show."""
    return DATA_ROOT is not None and os.path.isfile(os.path.join(DATA_ROOT, GAME, "sets.json"))


def _clean_path(path):
    if not isinstance(path, str) or not path.strip():
        raise ValueError("Enter a folder path.")
    path = os.path.expanduser(path.strip().strip('"'))
    if not os.path.isabs(path):
        raise ValueError("Enter a full folder path, such as D:\\Projects\\card-collection-data.")
    return os.path.normpath(path)


def looks_like_collection(path):
    return (os.path.isfile(os.path.join(path, MANIFEST))
            or os.path.isfile(os.path.join(path, GAME, "sets.json")))


# ---------- Git ----------

def git(*args, cwd=None, check=True):
    """Run git in the data root (or cwd). Never prompts: a push that needs a
    password fails instead of hanging the server."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        result = subprocess.run(["git", *args], cwd=cwd or root(), capture_output=True,
                                timeout=GIT_TIMEOUT, env=env)
    except FileNotFoundError:
        raise GitError("git isn't installed (or isn't on the PATH). Install it from https://git-scm.com.")
    except subprocess.TimeoutExpired:
        raise GitError(f"git {args[0]} took longer than {GIT_TIMEOUT} seconds.")
    if check and result.returncode != 0:
        message = (result.stderr or result.stdout).decode("utf8", "replace").strip()
        raise GitError(message or f"git {args[0]} failed.")
    return result


def _out(result):
    return result.stdout.decode("utf8", "replace").strip()


def is_repo(path=None):
    """Whether the folder is the top of its own git repository."""
    path = path or DATA_ROOT
    return bool(path) and os.path.exists(os.path.join(path, ".git"))


def git_status():
    """The repository's branch, remote, last commit and unpushed commits."""
    info = {"available": True, "repo": False, "branch": None, "remote": None,
            "head": None, "unpushed": None, "error": None}
    if not is_repo():
        try:
            git("--version", cwd=ROOT_DIR)
        except GitError as e:
            info.update(available=False, error=str(e))
        return info
    try:
        info["repo"] = True
        info["branch"] = _out(git("rev-parse", "--abbrev-ref", "HEAD", check=False)) or None
        remotes = _out(git("remote")).split()
        if remotes:
            name = "origin" if "origin" in remotes else remotes[0]
            info["remote"] = {"name": name, "url": _out(git("remote", "get-url", name, check=False))}
        log = git("log", "-1", "--format=%h%x00%s%x00%cI", check=False)
        if log.returncode == 0 and _out(log):
            sha, subject, when = _out(log).split("\0")
            info["head"] = {"sha": sha, "subject": subject, "time": when}
        ahead = git("rev-list", "--count", "@{upstream}..HEAD", check=False)
        if ahead.returncode == 0:
            info["unpushed"] = int(_out(ahead) or 0)
    except GitError as e:
        info.update(available=False, error=str(e))
    return info


# Card files as git reports them, e.g. "Pokemon/Base_Set/4.json".
CARD_PATH = re.compile(rf"^{GAME}/([^/]+)/(\d+)\.json$")


def pending_paths():
    """Files that differ from the last commit: [(status, path)], or None
    if git can't tell (no collection, no git, not a repository)."""
    if DATA_ROOT is None or not is_repo():
        return None
    try:
        result = git("status", "--porcelain", "-z", "--untracked-files=all")
    except GitError:
        return None
    paths = []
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
        paths.append((status, path))
    return paths


def changed_cards():
    """Card files that differ from the last commit (modified, staged or new).

    Returns {"available": bool, "changes": {set name: [card numbers]},
    "cards": n, "files": n}: "files" counts every pending file except the
    audit log. "available" is False if git can't tell.
    """
    paths = pending_paths()
    if paths is None:
        return {"available": False, "changes": {}, "cards": 0, "files": 0}
    changes = {}
    files = 0
    for _, path in paths:
        if path == AUDIT_FILE:
            continue
        files += 1
        match = CARD_PATH.match(path)
        if match:
            changes.setdefault(match[1], set()).add(int(match[2]))
    return {
        "available": True,
        "changes": {name: sorted(numbers) for name, numbers in changes.items()},
        "cards": sum(len(numbers) for numbers in changes.values()),
        "files": files,
    }


def _commit_all(message, cwd=None):
    git("add", "-A", cwd=cwd)
    try:
        git("commit", "-q", "-m", message, cwd=cwd)
    except GitError as e:
        if "user.email" in str(e) or "user.name" in str(e) or "identity" in str(e):
            raise GitError("git doesn't know who you are yet. Run these once, then try again:\n"
                           'git config --global user.name "Your Name"\n'
                           'git config --global user.email "you@example.com"')
        raise
    return _out(git("rev-parse", "--short", "HEAD", cwd=cwd))


def _init_repo(path):
    git("init", "-q", cwd=path)
    # `git init -b` needs git 2.28; this works everywhere.
    git("symbolic-ref", "HEAD", "refs/heads/main", cwd=path)


# ---------- Audit log ----------

def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def audit(action, summary, **details):
    """Append one entry to the audit log. Returns the entry."""
    entry = {"time": _now(), "action": action, "summary": summary, **details}
    with _lock:
        with open(os.path.join(root(), AUDIT_FILE), "a", encoding="utf8", newline="\n") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def _read_audit_lines():
    try:
        with open(os.path.join(root(), AUDIT_FILE), encoding="utf8") as f:
            return [line for line in f.read().splitlines() if line.strip()]
    except FileNotFoundError:
        return []


def _committed_audit_count():
    """How many audit log lines are in the last commit (the rest aren't saved yet)."""
    if not is_repo():
        return 0
    try:
        result = git("show", f"HEAD:{AUDIT_FILE}", check=False)
    except GitError:
        return 0
    if result.returncode != 0:
        return 0
    return len([line for line in result.stdout.decode("utf8", "replace").splitlines() if line.strip()])


def read_audit(limit=200, offset=0, action=None):
    """Newest entries first, each with "saved": whether it's committed yet.

    Returns {"entries": [...], "total": n, "pending": n}: total counts the
    entries that match action (all if None); pending counts unsaved ones.
    """
    lines = _read_audit_lines()
    committed = _committed_audit_count()
    entries = []
    for index, line in enumerate(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            entry = {"action": "unreadable", "summary": line[:200]}
        if not isinstance(entry, dict):
            entry = {"action": "unreadable", "summary": line[:200]}
        entry["saved"] = index < committed
        entries.append(entry)
    pending = sum(not e["saved"] for e in entries)
    if action:
        entries = [e for e in entries if e.get("action") == action]
    entries.reverse()
    return {"entries": entries[offset:offset + limit], "total": len(entries), "pending": pending}


def _copy_key(item):
    return (item.get("version", ""), item.get("language", ""), item.get("condition", ""),
            item.get("notes", ""))


def _copy_counts(collection):
    counts = {}
    for item in collection or []:
        if not isinstance(item, dict):
            continue
        try:
            quantity = int(item.get("quantity", 0))
        except (TypeError, ValueError):
            quantity = 0
        key = _copy_key(item)
        counts[key] = counts.get(key, 0) + quantity
    return counts


def _describe(key):
    version, language, condition, notes = key
    text = " ".join(part for part in (condition, language, version) if part)
    return f"{text} ({notes})" if notes else text


def _copy_values(collection):
    """What the user says each kind of copy is worth: {copy key: Counter of
    "12.50 USD", or "" for an entry without a value}."""
    values = {}
    for item in collection or []:
        if isinstance(item, dict):
            valued = item.get("value") not in (None, "")
            text = f"{item['value']} {item.get('currency') or 'USD'}" if valued else ""
            values.setdefault(_copy_key(item), Counter())[text] += 1
    return values


def describe_collection_change(before, after):
    """'added 1 Near Mint English Normal; removed 2 Mint English Normal', or ''."""
    old, new = _copy_counts(before), _copy_counts(after)
    removed, added = [], []
    for key in sorted({*old, *new}):
        diff = new.get(key, 0) - old.get(key, 0)
        if diff > 0:
            added.append(f"added {diff} {_describe(key)}")
        elif diff < 0:
            removed.append(f"removed {-diff} {_describe(key)}")
    parts = removed + added          # an edited copy reads "removed 1 X; added 1 Y"
    old_values, new_values = _copy_values(before), _copy_values(after)
    for key in sorted(new):
        # Entries that didn't change cancel out, so a removed one isn't
        # mistaken for one whose value was cleared.
        gone = old_values.get(key, Counter()) - new_values[key]
        came = new_values[key] - old_values.get(key, Counter())
        valued = sorted(text for text in came if text)
        if valued:
            parts.append(f"valued {_describe(key)} at {' and '.join(valued)}")
        if came[""] and any(gone):
            parts.append(f"cleared the value of {_describe(key)}")
    if not parts and before != after:
        parts.append("edited copy details")
    return "; ".join(parts)


def audit_card_change(set_name, number, before, after):
    """Log a card's collection change, if there was one."""
    old = (before or {}).get("Collection", [])
    new = (after or {}).get("Collection", [])
    change = describe_collection_change(old, new)
    name = (after or {}).get("Name") or (before or {}).get("Name") or ""
    if not change and (before or {}).get("Details") == (after or {}).get("Details"):
        return None
    label = f"{set_name.replace('_', ' ')} #{number}{' ' + name if name else ''}"
    return audit("card", f"{label}: {change or 'card details edited'}", game=GAME,
                 set=set_name, card=number, name=name, before=old, after=new)


# ---------- Status, create, connect ----------

def status():
    """Everything the Settings page shows about the collection data."""
    with _lock:
        info = {
            "configured": configured(),
            "path": DATA_ROOT,
            "source": SOURCE,
            "env_var": ENV_VAR,
            "exists": bool(DATA_ROOT) and os.path.isdir(DATA_ROOT),
            "default": DEFAULT_DIR,
            "default_exists": looks_like_collection(DEFAULT_DIR),
            "games": [GAME],
            "git": git_status(),
        }
        changes = changed_cards()
        info["pending"] = {"cards": changes["cards"], "files": changes["files"]}
        return info


def _check_can_change():
    if SOURCE == "env":
        raise ValueError(f"The data folder is set by the {ENV_VAR} environment variable. "
                         "Change or remove it there, then restart the server.")


DATA_GITATTRIBUTES = "# Store LF line endings in the repository; the working copy follows the OS.\n* text=auto\n"
DATA_GITIGNORE = "# Editor and OS clutter\n.DS_Store\nThumbs.db\n*.swp\n"
DATA_README = """# Card collection data

The card collection managed by card-collection-manager. Edit it through the app rather
than by hand: the app writes these files and commits them here when you press
**Save changes**.

```
card-collection.json   # Marks this folder as a collection: format version and games
audit-log.jsonl        # Every change made through the app, one JSON object per line
Pokemon/
├── sets.json          # Set folders shown in the app's sidebar
├── tcgdex_sets.json   # Set folder -> TCGdex set id, for card pictures
└── <Set_Name>/<number>.json
```

Each card file holds the card's printed details and a `Collection` list of the copies
you own.
"""


def _write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf8", newline="\n") as f:
        f.write(text)


def initialize(path):
    """Create a new, empty collection at path (a new or empty folder), track it
    with git and start using it."""
    path = _clean_path(path)
    with _lock:
        _check_can_change()
        if os.path.isfile(path):
            raise ValueError(f"{path} is a file, not a folder.")
        if os.path.isdir(path) and os.listdir(path):
            if looks_like_collection(path):
                raise ValueError(f"{path} already holds a collection. Use Connect instead.")
            raise ValueError(f"{path} isn't empty. Pick a new or empty folder.")
        git("--version", cwd=ROOT_DIR)               # fail early, before creating anything
        created = not os.path.isdir(path)
        try:
            os.makedirs(path, exist_ok=True)
            _write_text(os.path.join(path, MANIFEST),
                        json.dumps({"format": FORMAT, "games": [GAME]}, indent=2) + "\n")
            _write_text(os.path.join(path, ".gitattributes"), DATA_GITATTRIBUTES)
            _write_text(os.path.join(path, ".gitignore"), DATA_GITIGNORE)
            _write_text(os.path.join(path, "README.md"), DATA_README)
            _write_text(os.path.join(path, GAME, "sets.json"), "[]\n")
            _write_text(os.path.join(path, GAME, "tcgdex_sets.json"), "{}\n")
            _init_repo(path)
            previous = DATA_ROOT, SOURCE
            _set_root(path)
            try:
                audit("init", "Created this collection", path=path)
                _commit_all("Start the card collection", cwd=path)
            except BaseException:
                _set_root(*previous)
                raise
        except BaseException:
            if created:
                _remove_tree(path)
            raise
        _use(path)
    return status()


def connect(path):
    """Start using an existing collection folder. If it isn't tracked by git
    yet, start tracking it with a first commit."""
    path = _clean_path(path)
    with _lock:
        _check_can_change()
        if not os.path.isdir(path):
            raise ValueError(f"There's no folder at {path}.")
        if not looks_like_collection(path):
            hint = ""
            if os.path.isfile(os.path.join(path, "data", "json", "sets.json")):
                hint = (f" It looks like the old layout: move data/json/* and data/tcgdex_sets.json"
                        f" into a {GAME} folder first.")
            raise ValueError(f"{path} doesn't look like a collection: it has no {MANIFEST} "
                             f"or {GAME}/sets.json.{hint}")
        previous = DATA_ROOT, SOURCE
        _set_root(path)
        try:
            if not os.path.isfile(os.path.join(path, MANIFEST)):
                _write_text(os.path.join(path, MANIFEST),
                            json.dumps({"format": FORMAT, "games": [GAME]}, indent=2) + "\n")
            os.makedirs(game_dir(), exist_ok=True)
            if not os.path.isfile(set_map_file()):
                _write_text(set_map_file(), "{}\n")
            if not is_repo(path):
                _init_repo(path)
                audit("connect", "Connected this collection and started tracking it with git", path=path)
                _commit_all("Start tracking the card collection", cwd=path)
            else:
                audit("connect", "Connected this collection", path=path)
        except BaseException:
            _set_root(*previous)
            raise
        _use(path)
    return status()


def _set_root(path, source="settings"):
    global DATA_ROOT, SOURCE
    DATA_ROOT, SOURCE = path, (source if path else None)


def _remove_tree(path):
    import shutil
    import stat

    def unlock(func, target, _exc):         # git makes its objects read-only on Windows
        os.chmod(target, stat.S_IWRITE)
        func(target)
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=unlock)
    else:
        shutil.rmtree(path, onerror=unlock)


# ---------- Save changes ----------

def _commit_message(entries, changes):
    """A subject line from what's pending, and the audit summaries as the body."""
    cards = [e for e in entries if e.get("action") == "card"]
    imports = [e for e in entries if e.get("action") == "import"]
    parts = []
    card_count = changes["cards"] - sum(int(e.get("cards") or 0) for e in imports)
    if card_count > 0:
        set_names = list(dict.fromkeys(e.get("set", "").replace("_", " ") for e in cards if e.get("set")))
        where = f" in {', '.join(set_names[:3])}{' and more' if len(set_names) > 3 else ''}" if set_names else ""
        parts.append(f"Update {card_count} card{'s' if card_count != 1 else ''}{where}")
    if imports:
        names = [e.get("name") or e.get("set", "") for e in imports]
        parts.append(f"Import {', '.join(names[:3])}{' and more' if len(names) > 3 else ''}")
    subject = "; ".join(parts) or "Update the collection"
    body = "\n".join(f"- {e.get('summary', '')}" for e in entries if e.get("action") != "save")
    return f"{subject}\n\n{body}" if body else subject


def save_changes(note=""):
    """Commit everything pending in the data repository.

    The user's note, if any, is the commit's subject line; the automatic
    description of the changes then goes in the body.

    Returns {"committed": bool, "sha", "message", "cards", "files"}.
    """
    with _lock:
        root()
        if not is_repo():
            raise GitError(f"{DATA_ROOT} isn't tracked by git. Connect it again from Settings "
                           "to start tracking it.")
        changes = changed_cards()
        if not changes["files"]:
            return {"committed": False, "message": "Nothing to save.", "cards": 0, "files": 0}
        pending = [e for e in reversed(read_audit(limit=10 ** 9)["entries"]) if not e["saved"]]
        message = _commit_message(pending, changes)
        note = " ".join(str(note or "").split())
        if note:
            message = f"{note}\n\n{message}"
        subject = message.split("\n", 1)[0]
        audit("save", f"Saved changes: {subject}", cards=changes["cards"], files=changes["files"])
        sha = _commit_all(message)
        return {"committed": True, "sha": sha, "message": subject,
                "cards": changes["cards"], "files": changes["files"]}


load()
