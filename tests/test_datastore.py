"""datastore.py: the data folder setting, creating and connecting a collection,
the audit log and Save changes.

Tests that create repositories or commit use the real git (the real_git
fixture), in pytest's tmp_path, with a throwaway identity.
"""
import json
import os
import subprocess

import pytest

import datastore
import importer
import server
from factories import card, copy


def git_log(path):
    out = subprocess.run(["git", "log", "--format=%s"], cwd=path, capture_output=True, check=True)
    return out.stdout.decode("utf8").splitlines()


def git_clean(path):
    out = subprocess.run(["git", "status", "--porcelain"], cwd=path, capture_output=True, check=True)
    return out.stdout == b""


# ---------- Settings ----------

def test_load_reads_the_settings_file(sandbox, tmp_path):
    sandbox.settings_file.write_text(json.dumps({"data_dir": str(tmp_path / "mine")}), encoding="utf8")
    datastore.load()
    assert (datastore.DATA_ROOT, datastore.SOURCE) == (str(tmp_path / "mine"), "settings")


def test_the_environment_variable_wins(sandbox, tmp_path, monkeypatch):
    sandbox.settings_file.write_text(json.dumps({"data_dir": str(tmp_path / "mine")}), encoding="utf8")
    monkeypatch.setenv(datastore.ENV_VAR, str(tmp_path / "from-env"))
    datastore.load()
    assert (datastore.DATA_ROOT, datastore.SOURCE) == (str(tmp_path / "from-env"), "env")


@pytest.mark.parametrize("contents", [None, "not json", "[1, 2]", '{"data_dir": ""}'])
def test_no_usable_setting_means_no_collection(sandbox, contents):
    if contents is not None:
        sandbox.settings_file.write_text(contents, encoding="utf8")
    datastore.load()
    assert datastore.DATA_ROOT is None and datastore.SOURCE is None
    assert not datastore.configured()
    with pytest.raises(datastore.NotConfigured):
        datastore.game_dir()


# ---------- Without a collection ----------

@pytest.fixture
def no_collection(monkeypatch):
    monkeypatch.setattr(datastore, "DATA_ROOT", None)
    monkeypatch.setattr(datastore, "SOURCE", None)


def test_the_app_runs_empty_without_a_collection(no_collection, live_server):
    assert live_server.get("/api/sets").json() == []
    assert live_server.get("/api/overview").json() == {"sets": [], "prices_finished": None}
    assert live_server.get("/api/search?q=pikachu").json()["cards"] == []
    assert live_server.get("/api/changes").json() == {"available": False, "changes": {}, "cards": 0, "files": 0}
    assert live_server.get("/api/audit").json() == {"entries": [], "total": 0, "pending": 0}
    assert live_server.get("/data/Base_Set/1.json").status == 404
    info = live_server.get("/api/data").json()
    assert info["configured"] is False and info["path"] is None


def test_saving_or_importing_without_a_collection_is_refused(no_collection, live_server):
    response = live_server.post("/save", {"set": "Base_Set", "card": 1, "data": {}})
    assert response.status == 409 and "Settings" in response.json()["message"]
    assert live_server.post("/api/changes/save").status == 409
    with pytest.raises(ValueError, match="Settings"):
        importer.start(["base1"])


# ---------- Initialize ----------

def test_initialize_creates_a_tracked_empty_collection(real_git, tmp_path, live_server):
    target = tmp_path / "new collection"
    response = live_server.post("/api/data/init", {"path": str(target)})
    assert response.status == 200
    info = response.json()["data"]
    assert info["configured"] and info["path"] == str(target)
    assert info["git"]["repo"] and info["git"]["branch"] == "main"
    assert info["git"]["head"]["subject"] == "Start the card collection"

    assert json.loads((target / "card-collection.json").read_text(encoding="utf8")) == {
        "format": 1, "games": ["Pokemon"]}
    assert json.loads((target / "Pokemon" / "sets.json").read_text(encoding="utf8")) == []
    assert json.loads((target / "Pokemon" / "tcgdex_sets.json").read_text(encoding="utf8")) == {}
    assert git_clean(target)
    assert [e["action"] for e in datastore.read_audit()["entries"]] == ["init"]
    # Remembered for the next start.
    assert json.loads(real_git.settings_file.read_text(encoding="utf8")) == {"data_dir": str(target)}


def test_initialize_accepts_an_existing_empty_folder(real_git, tmp_path):
    (tmp_path / "empty").mkdir()
    assert datastore.initialize(str(tmp_path / "empty"))["configured"]


@pytest.mark.parametrize("path, message", [
    ("", "Enter a folder path"),
    ("relative/folder", "full folder path"),
])
def test_initialize_needs_a_full_path(real_git, path, message):
    with pytest.raises(ValueError, match=message):
        datastore.initialize(path)


def test_initialize_refuses_a_folder_with_files(real_git, tmp_path):
    (tmp_path / "busy").mkdir()
    (tmp_path / "busy" / "notes.txt").write_text("mine")
    with pytest.raises(ValueError, match="isn't empty"):
        datastore.initialize(str(tmp_path / "busy"))
    assert datastore.DATA_ROOT == str(real_git.collection)      # unchanged


def test_initialize_points_to_connect_for_an_existing_collection(real_git):
    real_git.write_sets(["Base_Set"])
    with pytest.raises(ValueError, match="Use Connect"):
        datastore.initialize(str(real_git.collection))


def test_a_failed_initialize_leaves_nothing_behind(real_git, tmp_path, monkeypatch):
    def broken_commit(message, cwd=None):
        raise datastore.GitError("commit failed")
    monkeypatch.setattr(datastore, "_commit_all", broken_commit)
    with pytest.raises(datastore.GitError):
        datastore.initialize(str(tmp_path / "doomed"))
    assert not (tmp_path / "doomed").exists()
    assert datastore.DATA_ROOT == str(real_git.collection)
    assert not real_git.settings_file.exists()


def test_initialize_without_git_says_so(sandbox, tmp_path, live_server):
    sandbox.git_available = False
    response = live_server.post("/api/data/init", {"path": str(tmp_path / "new")})
    assert response.status == 500 and "git isn't installed" in response.json()["message"]
    assert not (tmp_path / "new").exists()


def test_the_folder_cant_change_when_the_environment_sets_it(sandbox, tmp_path, monkeypatch):
    monkeypatch.setattr(datastore, "SOURCE", "env")
    with pytest.raises(ValueError, match=datastore.ENV_VAR):
        datastore.initialize(str(tmp_path / "new"))
    with pytest.raises(ValueError, match=datastore.ENV_VAR):
        datastore.connect(str(sandbox.collection))


def test_a_missing_identity_gets_instructions(real_git, tmp_path, monkeypatch):
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.delenv(f"GIT_{role}_NAME")
        monkeypatch.delenv(f"GIT_{role}_EMAIL")
    monkeypatch.setenv("EMAIL", "")
    # Without a name or email git may still guess one from the system; only
    # check the message when it really refuses.
    try:
        datastore.initialize(str(tmp_path / "anonymous"))
    except datastore.GitError as e:
        assert "git config --global user.name" in str(e)


# ---------- Connect ----------

def test_connect_uses_an_existing_repository(real_git, tmp_path):
    other = tmp_path / "other"
    datastore.initialize(str(other))
    datastore._set_root(str(real_git.collection))
    info = datastore.connect(str(other))
    assert info["path"] == str(other) and info["configured"]
    assert git_log(other) == ["Start the card collection"]          # no new commit
    assert [e["action"] for e in datastore.read_audit()["entries"]] == ["connect", "init"]


def test_connect_starts_tracking_an_untracked_collection(real_git, tmp_path):
    folder = tmp_path / "loose"
    (folder / "Pokemon" / "Base_Set").mkdir(parents=True)
    (folder / "Pokemon" / "sets.json").write_text('["Base_Set"]', encoding="utf8")
    (folder / "Pokemon" / "Base_Set" / "1.json").write_text(json.dumps(card("Alakazam", 1)), encoding="utf8")
    info = datastore.connect(str(folder))
    assert info["git"]["repo"] and info["git"]["head"]["subject"] == "Start tracking the card collection"
    assert (folder / "card-collection.json").exists() and (folder / "Pokemon" / "tcgdex_sets.json").exists()
    assert git_clean(folder)
    assert server.set_names() == ["Base_Set"]


def test_connect_refuses_a_folder_without_a_collection(real_git, tmp_path):
    (tmp_path / "random").mkdir()
    with pytest.raises(ValueError, match="doesn't look like a collection"):
        datastore.connect(str(tmp_path / "random"))
    with pytest.raises(ValueError, match="There's no folder"):
        datastore.connect(str(tmp_path / "missing"))


def test_connect_explains_the_old_layout(real_git, tmp_path):
    old = tmp_path / "card-manager"
    (old / "data" / "json").mkdir(parents=True)
    (old / "data" / "json" / "sets.json").write_text("[]")
    with pytest.raises(ValueError, match="old layout"):
        datastore.connect(str(old))


def test_connect_over_http_reports_bad_folders(sandbox, tmp_path, live_server):
    response = live_server.post("/api/data/connect", {"path": str(tmp_path / "missing")})
    assert response.status == 400 and "no folder" in response.json()["message"]
    assert live_server.post("/api/data/connect", "not json").status == 400


# ---------- Audit log ----------

def test_saving_a_card_logs_what_changed(collection_with_card, live_server, sandbox):
    data = card("Charizard", 4, [copy(2, condition="Excellent"), copy(1, language="Japanese")])
    assert live_server.post("/save", {"set": "Base_Set", "card": 4, "data": data}).status == 200
    (entry,) = sandbox.audit_log()
    assert entry["action"] == "card" and entry["set"] == "Base_Set" and entry["card"] == 4
    assert entry["summary"] == ("Base Set #4 Charizard: added 1 Excellent English Normal; "
                                "added 1 Near Mint Japanese Normal")
    assert entry["before"] == [copy(1, condition="Excellent")]
    assert entry["after"] == data["Collection"]


def test_saving_an_unchanged_card_logs_nothing(collection_with_card, live_server, sandbox):
    data = sandbox.read_card("Base_Set", 4)
    live_server.post("/save", {"set": "Base_Set", "card": 4, "data": data})
    assert sandbox.audit_log() == []


@pytest.fixture
def collection_with_card(sandbox):
    sandbox.write_sets(["Base_Set"])
    sandbox.write_card("Base_Set", 4, card("Charizard", 4, [copy(1, condition="Excellent")]))
    return sandbox


@pytest.mark.parametrize("before, after, expected", [
    ([], [copy(1)], "added 1 Near Mint English Normal"),
    ([copy(3)], [copy(1)], "removed 2 Near Mint English Normal"),
    ([copy(1)], [copy(1, condition="Mint")], "removed 1 Near Mint English Normal; added 1 Mint English Normal"),
    ([copy(1)], [copy(1, notes="signed")], "removed 1 Near Mint English Normal; added 1 Near Mint English Normal (signed)"),
    ([copy(1)], [copy(1, sleeve="red")], "edited copy details"),
    ([copy(1)], [copy(1)], ""),
    ([copy("x")], [], "edited copy details"),       # unreadable quantities count as none
])
def test_describe_collection_change(before, after, expected):
    assert datastore.describe_collection_change(before, after) == expected


def test_read_audit_pages_filters_and_marks_unsaved(sandbox, monkeypatch):
    for n in range(5):
        datastore.audit("card", f"card {n}")
    datastore.audit("import", "an import")
    monkeypatch.setattr(datastore, "_committed_audit_count", lambda: 2)
    log = datastore.read_audit(limit=2, offset=1)
    assert [e["summary"] for e in log["entries"]] == ["card 4", "card 3"]
    assert log["total"] == 6 and log["pending"] == 4
    everything = datastore.read_audit()["entries"]
    assert [e["saved"] for e in everything] == [False, False, False, False, True, True]
    only_cards = datastore.read_audit(action="card")
    assert only_cards["total"] == 5 and only_cards["pending"] == 4


def test_read_audit_survives_broken_lines(sandbox):
    (sandbox.collection / datastore.AUDIT_FILE).write_text('{"action": "card"}\nnot json\n[1]\n\n', encoding="utf8")
    assert [e["action"] for e in datastore.read_audit()["entries"]] == ["unreadable", "unreadable", "card"]


def test_api_audit(sandbox, live_server):
    for n in range(3):
        datastore.audit("card" if n else "import", f"entry {n}")
    body = live_server.get("/api/audit?limit=1&offset=1&action=card").json()
    assert [e["summary"] for e in body["entries"]] == ["entry 1"] and body["total"] == 2
    assert live_server.get("/api/audit?limit=abc&offset=-3").json()["total"] == 3


# ---------- Save changes ----------

@pytest.fixture
def tracked(real_git, tmp_path):
    """A real, committed collection with two sets."""
    root = tmp_path / "tracked"
    datastore.initialize(str(root))
    game = root / "Pokemon"
    (game / "sets.json").write_text('["Base_Set", "Jungle"]', encoding="utf8")
    for set_name in ("Base_Set", "Jungle"):
        (game / set_name).mkdir()
        for number in (1, 2):
            (game / set_name / f"{number}.json").write_text(
                json.dumps(card(f"{set_name} {number}", number)), encoding="utf8")
    datastore._commit_all("Add two sets")
    return root


def test_save_changes_commits_everything_pending(tracked, live_server):
    for set_name, number in (("Base_Set", 1), ("Base_Set", 2), ("Jungle", 1)):
        data = card(f"{set_name} {number}", number, [copy(1)])
        assert live_server.post("/save", {"set": set_name, "card": number, "data": data}).status == 200
    assert live_server.get("/api/changes").json()["cards"] == 3

    response = live_server.post("/api/changes/save").json()
    assert response["success"] and response["committed"]
    assert response["message"] == "Update 3 cards in Base Set, Jungle"
    assert response["cards"] == 3
    assert git_clean(tracked)
    assert git_log(tracked)[0] == "Update 3 cards in Base Set, Jungle"
    body = subprocess.run(["git", "log", "-1", "--format=%b"], cwd=tracked, capture_output=True).stdout.decode()
    assert "- Base Set #1 Base_Set 1: added 1 Near Mint English Normal" in body

    log = datastore.read_audit()
    assert log["pending"] == 0
    assert log["entries"][0]["action"] == "save"
    assert log["entries"][0]["summary"] == "Saved changes: Update 3 cards in Base Set, Jungle"
    assert live_server.get("/api/changes").json()["cards"] == 0
    assert live_server.get("/api/data").json()["git"]["head"]["subject"] == "Update 3 cards in Base Set, Jungle"


def test_save_changes_uses_the_users_message(tracked, live_server):
    live_server.post("/save", {"set": "Jungle", "card": 1, "data": card("Jungle 1", 1, [copy(1)])})
    response = live_server.post("/api/changes/save", {"message": "  #1 “Pokémon” trade\n -m haul "}).json()
    assert response["message"] == "#1 “Pokémon” trade -m haul"
    message = subprocess.run(["git", "log", "-1", "--format=%B"], cwd=tracked, capture_output=True).stdout.decode("utf8")
    subject, _, body = message.partition("\n\n")
    assert subject == response["message"]
    assert body.startswith("Update 1 card in Jungle\n\n- Jungle #1")
    assert datastore.read_audit()["entries"][0]["summary"] == f"Saved changes: {subject}"


@pytest.mark.parametrize("message", ["", "  ", None, 5])
def test_save_changes_without_a_usable_message(tracked, live_server, message):
    live_server.post("/save", {"set": "Jungle", "card": 1, "data": card("Jungle 1", 1, [copy(1)])})
    assert live_server.post("/api/changes/save", {"message": message}).json()["message"] == "Update 1 card in Jungle"


def test_value_changes_are_described():
    plain, valued = [copy(1)], [copy(1, value="12.50", currency="EUR")]
    describe = datastore.describe_collection_change
    assert describe(plain, valued) == "valued Near Mint English Normal at 12.50 EUR"
    assert describe(valued, plain) == "cleared the value of Near Mint English Normal"
    assert describe([], valued) == "added 1 Near Mint English Normal; valued Near Mint English Normal at 12.50 EUR"
    assert describe(valued, []) == "removed 1 Near Mint English Normal"


def test_removing_a_copy_is_not_described_as_a_value_change():
    plain, valued, other = copy(1), copy(1, value="12.50"), copy(1, value="5.00")
    describe = datastore.describe_collection_change
    removed = "removed 1 Near Mint English Normal"
    assert describe([valued, plain], [plain]) == removed
    assert describe([plain, valued], [valued]) == removed
    assert describe([valued, other], [other]) == removed
    # One of several alike edited: only its change is described.
    assert describe([valued, other], [valued, plain]) == "cleared the value of Near Mint English Normal"
    assert describe([valued, plain], [valued, other]) == "valued Near Mint English Normal at 5.00 USD"


def test_save_changes_with_nothing_pending(tracked):
    head = git_log(tracked)
    assert datastore.save_changes() == {"committed": False, "message": "Nothing to save.", "cards": 0, "files": 0}
    assert git_log(tracked) == head


def test_save_changes_names_imported_sets(tracked):
    game = tracked / "Pokemon"
    (game / "Fossil").mkdir()
    for number in (1, 2, 3):
        (game / "Fossil" / f"{number}.json").write_text(json.dumps(card("x", number)), encoding="utf8")
    datastore.audit("import", "Imported Fossil: 3 cards, none owned", set="Fossil", name="Fossil", cards=3)
    result = datastore.save_changes()
    assert result["message"] == "Import Fossil"
    assert git_clean(tracked)


def test_save_changes_needs_git_tracking(sandbox, tmp_path, monkeypatch):
    loose = tmp_path / "loose"
    (loose / "Pokemon").mkdir(parents=True)
    monkeypatch.setattr(datastore, "DATA_ROOT", str(loose))
    with pytest.raises(datastore.GitError, match="isn't tracked by git"):
        datastore.save_changes()


def test_a_failed_save_is_reported(tracked, live_server, monkeypatch):
    live_server.post("/save", {"set": "Jungle", "card": 2, "data": card("Jungle 2", 2, [copy(1)])})

    def refuse(message, cwd=None):
        raise datastore.GitError("disk full")
    monkeypatch.setattr(datastore, "_commit_all", refuse)
    response = live_server.post("/api/changes/save")
    assert response.status == 500 and response.json()["message"] == "disk full"


@pytest.mark.parametrize("entries, cards, expected", [
    ([], 0, "Update the collection"),
    ([{"action": "card", "set": s} for s in ("A", "B", "C", "D")], 4, "Update 4 cards in A, B, C and more"),
    ([{"action": "import", "name": n, "cards": 1} for n in "PQRS"], 4, "Import P, Q, R and more"),
    ([{"action": "card", "set": "A"}, {"action": "import", "name": "P", "cards": 2}], 3,
     "Update 1 card in A; Import P"),
])
def test_commit_message_subjects(entries, cards, expected):
    message = datastore._commit_message(entries, {"cards": cards})
    assert message.split("\n")[0] == expected


# ---------- Status ----------

def test_status_shows_remote_and_unpushed_saves(tracked, tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    subprocess.run(["git", "remote", "add", "origin", str(remote)], cwd=tracked, check=True)
    assert datastore.git_status()["unpushed"] is None                 # nothing pushed yet
    subprocess.run(["git", "push", "-q", "-u", "origin", "main"], cwd=tracked, check=True, capture_output=True)
    (tracked / "Pokemon" / "Jungle" / "1.json").write_text(json.dumps(card("x", 1, [copy(1)])), encoding="utf8")
    assert datastore.save_changes()["committed"]
    info = datastore.status()["git"]
    assert info["remote"] == {"name": "origin", "url": str(remote)}
    assert info["unpushed"] == 1


def test_status_without_a_repository(sandbox, tmp_path, monkeypatch):
    (tmp_path / "plain" / "Pokemon").mkdir(parents=True)
    (tmp_path / "plain" / "Pokemon" / "sets.json").write_text("[]")
    monkeypatch.setattr(datastore, "DATA_ROOT", str(tmp_path / "plain"))
    info = datastore.status()
    assert info["configured"] and not info["git"]["repo"] and info["git"]["available"]
    sandbox.git_available = False
    assert datastore.status()["git"]["available"] is False


def test_git_errors_carry_gits_message(real_git, tmp_path):
    with pytest.raises(datastore.GitError, match="not a git repository"):
        datastore.git("log", cwd=str(tmp_path))


def test_imports_are_logged(sandbox, fake_tcgdex):
    from conftest import wait_for_import
    sandbox.write_sets([], {})
    fake_tcgdex.add_catalog({"id": "ex1", "name": "Ruby & Sapphire",
                             "cards": [{"localId": "1", "name": "Aggron", "category": "Pokemon"}]})
    assert importer.start(["ex1"])
    wait_for_import()
    (entry,) = sandbox.audit_log()
    assert entry["action"] == "import" and entry["set"] == "Ruby_and_Sapphire" and entry["cards"] == 1
    assert entry["summary"] == "Imported Ruby & Sapphire: 1 card, none owned"
