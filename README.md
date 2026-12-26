# card-collection-manager

A lightweight, local-only manager for a Pokémon TCG card collection.
It tracks which cards you own and, for each card, how many copies you have and in what
condition, language and version.

It's a small browser UI for browsing sets and adding, editing or removing copies in
your collection. It runs on Python's standard library, with nothing to install.

Your collection lives in its own folder, apart from the app: plain JSON files, one per
card, tracked with git. The app records every change in an audit log and commits your
edits when you press **Save changes**. You can keep that history on your computer, or
push it to a private remote of your own. This repository holds only the app, never
anyone's collection.

Current version: **0.2.0** (see `VERSION`).

## Getting started

Requires Python 3 and [git](https://git-scm.com).

```sh
git clone <this repository> card-collection-manager
cd card-collection-manager
py server.py        # Windows
python3 server.py   # macOS / Linux
```

Open **http://localhost:8000/**. The first time, there's no collection yet: open
**Settings** (the gear at the top of the sidebar) and either

- **Start a new collection**: give a new or empty folder, e.g. `card-collection-data`
  next to this one. The app creates an empty collection there, makes it a git
  repository with a first commit, and starts using it. Then add the sets you collect
  from **Set selection**.
- **Use an existing collection**: give a collection folder made before, such as a clone
  of your private collection repository on a second computer. If the folder isn't
  tracked by git yet, the app starts tracking it.

Settings then shows where the collection lives, its branch and last save, and whether it
has a remote. The folder is remembered in `settings.local.json` (git-ignored, one per
computer). To pick it another way, set the `CARD_DATA_DIR` environment variable, which
wins over the setting.

### Backing up to a private remote

The history stays on your computer until you add a remote. To back it up, create an
empty **private** repository (with no README) and run, in the collection folder:

```sh
git remote add origin <your repository's URL>
git push -u origin main
```

**Save changes** commits on your computer. Run `git push` in the collection folder
whenever you want the remote brought up to date; Settings shows how many saves haven't
been pushed yet.

## Project layout

```
card-collection-manager/      # this repository: the app
├── server.py                 # Local web server (Python 3, no dependencies)
├── datastore.py              # Where the collection lives, its git repository, the audit log
├── tcgdex.py                 # Fetches and caches card pictures and the list of sets from TCGdex
├── prices.py                 # Estimates what copies are worth, from the prices TCGdex passes on
├── importer.py               # Imports whole sets from TCGdex
├── web/                      # Front end, served at /
│   ├── index.html
│   ├── app.js
│   └── style.css
├── settings.local.json       # Where your collection lives (git-ignored)
└── cache/                    # Downloaded card pictures (git-ignored, safe to delete)

card-collection-data/         # your collection: a separate git repository
├── card-collection.json      # Marks the folder as a collection: format version and games
├── audit-log.jsonl           # Every change made through the app, one JSON object per line
└── Pokemon/
    ├── sets.json             # Set folders shown in the sidebar
    ├── tcgdex_sets.json      # Set folder -> TCGdex set id, for card pictures
    ├── Base_Set/
    │   ├── 1.json
    │   └── ...
    └── ...
```

Each card game gets its own folder in the collection; Pokémon is the only one so far.

## Running the app

```sh
py server.py [--port 8000] [--host 127.0.0.1] [--log-level DEBUG|INFO|WARNING]
```

Then open **http://localhost:8000/** in a browser. You can start the server from any
folder, because it finds `web/` relative to itself. The console shows which collection
folder it's using.

The console logs every card picture downloaded from TCGdex (DEBUG level, the default),
e.g. `DEBUG tcgdex: cached image Base_Set #4 Charizard (low): 19.7 KB in 0.31s <- https://…`.
Use `py server.py --log-level INFO` to hide those lines.

> **Restart the server after updating the app** whenever `server.py`, `datastore.py`,
> `tcgdex.py`, `prices.py` or `importer.py` change; front-end changes only need a browser refresh.

### Using it

- The **home page** (**Overview** at the top of the sidebar, or `http://localhost:8000/`)
  shows totals for the whole collection: cards owned, copies by version and language,
  and one row per set with an owned bar. Below that is the **picture cache**, which
  updates live:
  - thumbnails and full-size pictures cached, per set and in total, and the space used
  - **Download all sets** (or the download button on one set) fetches pictures ahead of
    time in the background, with a progress bar and a **Stop** button. Pick
    *Thumbnails*, *Full-size* or *Both* first.
  - **Recent downloads**: the last pictures fetched, with size and time taken.
- Pick a set in the sidebar to open its **set page**. It shows how much of the set you
  own, copy totals by version, and every card as a **grid** (card-shaped tiles with
  the card's artwork cropped out on top and your copies, copy count and best condition
  below), as **images** (card pictures, with unowned cards greyed out) or as a **list**
  (toggle at the top right;
  your choice is remembered). Click a card to open it. On narrow windows
  the sidebar becomes a drawer, opened with the ☰ button.
- Each card shows its copies **per version and language** as small colored cards with
  the count on top (blue Normal, purple 1st Edition, pink Special, orange Promotional)
  and a round language flag above (US for English, Japan, Germany). Hover one for
  details: copies by condition and any notes. A legend sits above the cards, and the
  same colors are used in the list view and on card pages.
- **Filters** on the set page:
  - **All / Owned / Missing / Uncommitted**, with counts.
  - **Filters** panel with checkboxes for **Version**, **Condition** and **Language**,
    each with two rows: **Has** (any of / all of the checked values) and **Doesn't have** (none of
    them). For example, *Doesn't have: 1st Edition* lists the cards you still need a 1st
    Edition of; *Has all of: 1st Edition, Special* lists cards you own in both.
  - **Search** by name or an exact card/printed number.

  Filters stay set while you open cards and come back. Version and condition are
  checked separately: *Has 1st Edition* + *Has Mint* means the card has a 1st Edition
  copy and a Mint copy, not necessarily one Mint 1st Edition copy.
- **Search all cards** with the box at the top of the sidebar (press **/** to jump to
  it). Type part of a name (*charizard*, *pokemon* also finds *Pokémon*) or an exact
  card or printed number (*4*, *#4*, *H1*). Results from every set appear on a page
  laid out like a set page, with the same stats, Owned / Missing and Filters, and grid,
  images or list view (the list adds a Set column). A card opened from the results has a
  **Results for "…"** link that takes you back. The address is `/#search/<text>`.
- **Import more sets** with the gear at the top of the sidebar, then **Set selection**
  (`/#set-import`). It lists every set on TCGdex, grouped by series, with a
  search and **Released after** / **Released before** year filters (*after 2003* starts at
  2004). Sets you already have are checked and locked; check others, press **Import**, and confirm. The new sets
  appear in the sidebar as they finish, with no copies owned. See [Adding a set](#adding-a-set).
- The home page reads every card file, which can take a few seconds the first time after a
  while, when Windows checks each file again. It shows how far it's got.
- Grid tiles show the card's number, rarity and set, e.g. *#10 · Rare · Base Set*.
- On a card, move between cards with the **‹** / **›** buttons or the **←** / **→**
  arrow keys, or type a number into the card box and press **Enter**. **All … cards**
  goes back to the set page.
- The address follows what you're viewing (`/#Base_Set` for a set page,
  `/#Base_Set/4` for a card), so refreshing keeps your place and you can bookmark it.
- **Add copy** adds a copy to the collection. The pencil edits a copy and the bin
  removes one, after asking. **My value** sets what one copy is worth, in USD or EUR, in
  place of the market estimate. Each change is written straight to that card's JSON file
  and noted in the audit log.
- **Yellow dots mark uncommitted changes.** Any card file that differs from the last
  commit in the collection gets a dot on its set in the sidebar, on its tile or row in
  the set page, and an "Uncommitted" badge on the card itself.
- **Save changes**, at the top of the sidebar, commits everything pending to the
  collection's git repository. It asks for a commit message first; the automatic summary
  and the audit log entries go below it. Leave it blank for an automatic message such as
  *Update 3 cards in Base Set, Jungle*. It shows how many cards are waiting, and
  reads *All changes saved* when there's nothing to commit. The dots clear once saved.
- The **audit log** (**Settings → Audit log**, or `/#audit-log`) lists every change made
  through the app, newest first: copies added, edited or removed (with what changed),
  sets imported, and each save. Entries made since the last save are marked *Not saved*.
  Filter it by card edits, imports or saves. It's kept in the collection as
  `audit-log.jsonl`, committed along with your cards.
- **Card pictures** come from [TCGdex](https://tcgdex.dev), a free, open Pokémon TCG
  API. The card page shows the picture beside the collection (click it for full size).
  See [Card pictures](#card-pictures) for how they're matched and cached.
- **Estimated values** appear beside each copy on a card page, in set and search totals and
  lists, and on the home page. Press **Update prices** on the home page to download prices
  for every card you own. See [Price estimates](#price-estimates).
- The Details and Attacks panels show the card's printed information: HP, type,
  weaknesses, retreat cost, abilities and attacks.

### How the server works

| Request            | Handled by                                       |
| ------------------ | ------------------------------------------------ |
| `GET /...`         | Static files from `web/`                         |
| `GET /data/...`    | Card files from the collection's `Pokemon/` folder |
| `GET /api/sets`    | Sets from `sets.json`, each with its card count  |
| `GET /api/overview` | Totals per set: cards, owned, copies by version and language |
| `GET /api/sets/<set>` | Per-card summary of a set (name, copies by version, uncommitted flag) |
| `GET /api/search?q=<text>` | Cards in every set whose name contains the text, or whose card/printed number is exactly it |
| `GET /api/changes` | Card files with uncommitted changes, from `git status`, with counts |
| `POST /api/changes/save` | Commits every pending change in the collection; `{"message": ...}` is optional |
| `GET /api/data`    | Where the collection lives, its git branch, remote and last commit |
| `POST /api/data/init` | `{"path": ...}`: creates a new collection there and uses it |
| `POST /api/data/connect` | `{"path": ...}`: uses an existing collection |
| `GET /api/audit?limit=&offset=&action=` | The audit log, newest first |
| `GET /api/image/<set>/<card>?size=low\|high` | The card's picture (`.webp`), from TCGdex via `cache/` |
| `GET /api/symbol/<set>` | The set's symbol (`.png`), from TCGdex via `cache/`; 404 if the set has none |
| `GET /api/cache`   | Pictures cached per set, recent downloads, prefetch progress |
| `POST /api/cache/prefetch` | Starts a background download: `{"sets": [...] or "all", "sizes": ["low", "high"]}` |
| `POST /api/cache/stop` | Stops the background download                   |
| `GET /api/catalog` | Every set on TCGdex, each with the folder it's imported as (or null) |
| `GET /api/catalog/symbol/<set id>` | The symbol of any set in the catalog, by TCGdex id |
| `GET /api/import`  | Progress of the running or last import           |
| `POST /api/import` | Starts importing sets in the background: `{"sets": ["ex1", ...]}` (TCGdex ids) |
| `POST /api/import/stop` | Stops the import; sets already finished are kept |
| `GET /api/prices`  | The markets, condition factors, and price update progress |
| `GET /api/prices/<set>/<card>` | Estimated value of each copy of a card, on both markets |
| `POST /api/prices/update` | Downloads owned cards' prices in the background: `{"sets": [...] or "all"}` |
| `POST /api/prices/stop` | Stops the price update                          |
| `POST /save`       | Writes `Pokemon/<set>/<card>.json` and logs the change |

`/save` expects `{"set": "<set folder>", "card": <number>, "data": {...}}`. It only
writes into an existing set folder, and it rejects any other path.

> The server listens only on this computer (`127.0.0.1`) by default. It has no
> authentication, and it can create folders and run git, so open it to your network
> (`--host 0.0.0.0`) only on a network you trust.

### Card pictures

The browser asks the local server for pictures, and the server fetches each one from
TCGdex **once**, keeping it under `cache/tcgdex/` (git-ignored; delete it to
re-download). Thumbnails (`low`, about 20 KB) are used on the set page and the larger
picture (`high`, about 80 KB) on card pages. After a picture is cached it works offline.
Downloads run at most 4 at a time. Every download is logged to the console and listed
under *Recent downloads* on the home page.

Each set's **symbol** is cached the same way (`cache/tcgdex/symbols/<Set>.png`) and
shown in the sidebar and on the set page's grid tiles. TCGdex has no symbol for Base
Set (its cards never printed one), and Pikachu World Collection isn't on TCGdex, so
those two show none.

- `Pokemon/tcgdex_sets.json` maps each set folder to its TCGdex set id (`null` = not on
  TCGdex). Add a line there when you add a set.
- A card is matched by its printed number (`Details.number`, so Aquapolis `H1` finds
  TCGdex `H01`), and the names must agree, so a mismatched file shows "No image" rather
  than the wrong card.
- No picture is available for: the Aquapolis and Skyridge holo cards (`H1`–`H32`) and
  Aquapolis's a/b variants (TCGdex has no scans), Ancient Mew in the promo set,
  Pikachu World Collection 1998 (not on TCGdex), and Neo Destiny #114 (its file holds
  Dark Raichu, which isn't a Neo Destiny card).

### Price estimates

TCGdex passes on prices from **TCGplayer** (USD, the default) and **Cardmarket** (EUR).
Choose between them on the home page or any card page you own a copy of.

**Neither has prices by condition.** The app takes the price of the copy's printing and
multiplies it by a rule of thumb of its own, `CONDITION_FACTORS` in `prices.py`:

| Mint | Near Mint | Excellent | Good | Played | Damaged |
| ---- | --------- | --------- | ---- | ------ | ------- |
| 100% | 100%      | 80%       | 60%  | 40%    | 25%     |

Treat the result as a rough guide, above all for valuable vintage cards, where condition
matters most.

- **Version**: *Normal* uses the unlimited or regular price. *1st Edition* uses the 1st
  Edition price, or the reverse holo price for sets without 1st Editions. Cardmarket
  often sells both under one product, so it rarely has a 1st Edition price. *Promotional*
  is priced only in promo sets, and *Special* never.
- **Language**: TCGplayer prices are used for English copies, Cardmarket's for English and
  German. Japanese copies get no estimate.
- **Your own value**, entered as **My value** when adding or editing a copy, replaces the
  estimate and isn't scaled by condition. It counts only while the market with the same
  currency is chosen, since the app has no exchange rates. A card whose copies all have
  one isn't looked up.
- A copy without a matching price shows "–" with the reason, and isn't in the totals. Totals say how
  many copies they cover.
- Prices are cached under `cache/tcgdex/prices/`. A card page refreshes prices over a day
  old; totals use the last ones downloaded. Connecting another collection stops a price
  update that's still running.

## Card data format

Each card file (`Pokemon/<Set_Name>/<number>.json` in the collection) has three parts:

```json
{
  "Name": "Charizard",
  "Collection": [
    { "condition": "Excellent", "quantity": "2", "language": "English", "version": "Normal" },
    { "condition": "Mint",      "quantity": "1", "language": "Japanese", "version": "Normal" }
  ],
  "Details": {
    "number": "4", "set": "Base", "series": "Base", "rarity": "Rare",
    "supertype": "Pokemon", "subtype": "Stage 2", "artist": "Mitsuhiro Arita",
    "hp": "120", "types": ["Fire"], "attacks": [ ... ], "weaknesses": [ ... ]
  }
}
```

- **`Collection`** holds what you own. Each entry is one condition, language and
  version combination, with a quantity. It may also have `notes`, and your own `value` for
  one copy with its `currency` (`"value": "12.50", "currency": "USD"`). An empty array means you don't own the card.
- **`Details`** holds the card's printed information. Its format follows
  [PokemonTCG/pokemon-tcg-data](https://github.com/PokemonTCG/pokemon-tcg-data).

### Adding a set

Use **Settings → Set selection** in the viewer. For each set it creates
`Pokemon/<Set_Name>/` with one file per card and an empty `Collection`, and adds the set
to `sets.json` and `tcgdex_sets.json`.

- A set is added only once all its cards are downloaded. If it fails or you stop it,
  nothing of that set is kept, and existing card files are never overwritten.
- Files are numbered 1, 2, 3… in printed order; the printed number (`SH3`, `BW07`) is in
  `Details.number`.
- Folder names are plain ASCII: *FireRed & LeafGreen* becomes `FireRed_and_LeafGreen`.
- New card files show as uncommitted (yellow dots) until you press **Save changes**.
- A few sets can't be imported because TCGdex has no card list for them.
- To remove a set, delete its folder and its lines in `sets.json` and `tcgdex_sets.json`.

To add a set by hand instead, for example one that isn't on TCGdex:

1. Create `Pokemon/<Set_Name>/` in the collection and add `1.json`, `2.json`, … in the
   format above.
2. Add `"<Set_Name>"` to `Pokemon/sets.json`.
3. For card pictures, add `"<Set_Name>": "<TCGdex set id>"` to `Pokemon/tcgdex_sets.json`
   (ids are listed at https://api.tcgdex.net/v2/en/sets).

## Tests

```sh
py -m pip install -r requirements-dev.txt
py -m pytest
```

The tests never touch your collection, `settings.local.json`, `cache/` or TCGdex: each
runs against a throwaway collection, and the ones that commit use the real git in a
temporary folder. Reports land in `reports/` (`test-report.html` and
`coverage/index.html`).
