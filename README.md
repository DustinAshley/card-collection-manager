# card-manager

A lightweight, local-only manager for a Pokémon TCG card collection (WotC-era sets).
It tracks which cards you own and, for each card, how many copies you have and in what
condition, language and version.

It's a small browser UI for browsing sets and adding, editing or removing copies in
your collection. It runs on Python's standard library, with nothing to install.

Everything lives in plain JSON files, one per card, so the collection is easy to
back up, diff and version with git.

Current version: **0.1.0** (see `VERSION`).

## Project layout

```
card-manager/
├── server.py            # Local web server for the viewer (Python 3, no dependencies)
├── tcgdex.py            # Fetches and caches card pictures and the list of sets from TCGdex
├── importer.py          # Imports whole sets from TCGdex
├── web/                 # Viewer front end, served at /
│   ├── index.html
│   ├── app.js
│   └── style.css
├── cache/               # Downloaded card pictures (git-ignored, safe to delete)
├── data/
│   ├── tcgdex_sets.json # Set folder -> TCGdex set id, for card pictures
│   └── json/            # The collection: one folder per set, one file per card
│       ├── sets.json    # List of set folders shown in the viewer's sidebar
│       ├── Base_Set/
│       │   ├── 1.json
│       │   └── ...
│       └── ...
```

## Running the viewer

Requires Python 3.

```sh
py server.py        # Windows
python3 server.py   # macOS / Linux
```

Then open **http://localhost:8000/** in a browser. You can start the server from any
folder, because it finds `web/` and `data/json/` relative to itself.

The console logs every card picture downloaded from TCGdex (DEBUG level, the default),
e.g. `DEBUG tcgdex: cached image Base_Set #4 Charizard (low): 19.7 KB in 0.31s <- https://…`.
Use `py server.py --log-level INFO` to hide those lines.

> **Restart the server after updating the app** whenever `server.py`, `tcgdex.py`
> or `importer.py` change; front-end changes only need a browser refresh.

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
- Grid tiles show the card's number, rarity and set, e.g. *#10 · Rare · Base Set*.
- On a card, move between cards with the **‹** / **›** buttons or the **←** / **→**
  arrow keys, or type a number into the card box and press **Enter**. **All … cards**
  goes back to the set page.
- The address follows what you're viewing (`/#Base_Set` for a set page,
  `/#Base_Set/4` for a card), so refreshing keeps your place and you can bookmark it.
- **Yellow dots mark uncommitted changes.** Any card file that differs from the last
  git commit gets a dot on its set in the sidebar, on its tile or row in the set page,
  and an "Uncommitted" badge on the card itself. The dots update right after each save
  and disappear once you commit. This uses `git status`, so it needs git installed.
- **Add copy** adds a copy to the collection. The pencil edits a copy and the bin
  removes one, after asking. Each change is saved straight to that card's JSON file.
- **Card pictures** come from [TCGdex](https://tcgdex.dev), a free, open Pokémon TCG
  API. The card page shows the picture beside the collection (click it for full size).
  See [Card pictures](#card-pictures) for how they're matched and cached.
- The Details and Attacks panels show the card's printed information: HP, type,
  weaknesses, retreat cost, abilities and attacks.

### How the server works

| Request            | Handled by                                       |
| ------------------ | ------------------------------------------------ |
| `GET /...`         | Static files from `web/`                         |
| `GET /data/...`    | Card data from `data/json/`                      |
| `GET /api/sets`    | Sets from `sets.json`, each with its card count  |
| `GET /api/overview` | Totals per set: cards, owned, copies by version and language |
| `GET /api/sets/<set>` | Per-card summary of a set (name, copies by version, uncommitted flag) |
| `GET /api/search?q=<text>` | Cards in every set whose name contains the text, or whose card/printed number is exactly it |
| `GET /api/changes` | Card files with uncommitted changes, from `git status` |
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
| `POST /save`       | Writes `data/json/<set>/<card>.json`             |

`/save` expects `{"set": "<set folder>", "card": <number>, "data": {...}}`. It only
writes into an existing set folder, and it rejects any other path.

> The server listens on all network interfaces on port 8000, so other devices on your
> network can open it too. It has no authentication, so run it only on a network you
> trust. To change the port, edit `PORT` at the top of `server.py`.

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

- `data/tcgdex_sets.json` maps each set folder to its TCGdex set id (`null` = not on
  TCGdex). Add a line there when you add a set.
- A card is matched by its printed number (`Details.number`, so Aquapolis `H1` finds
  TCGdex `H01`), and the names must agree, so a mismatched file shows "No image" rather
  than the wrong card.
- No picture is available for: the Aquapolis and Skyridge holo cards (`H1`–`H32`) and
  Aquapolis's a/b variants (TCGdex has no scans), Ancient Mew in the promo set,
  Pikachu World Collection 1998 (not on TCGdex), and Neo Destiny #114 (its file holds
  Dark Raichu, which isn't a Neo Destiny card).

## Card data format

Each card file (`data/json/<Set_Name>/<number>.json`) has three parts:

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
  version combination, with a quantity. An empty array means you don't own the card.
- **`Details`** holds the card's printed information. Its format follows
  [PokemonTCG/pokemon-tcg-data](https://github.com/PokemonTCG/pokemon-tcg-data).

### Adding a set

Use **Settings → Set selection** in the viewer. For each set it creates
`data/json/<Set_Name>/` with one file per card and an empty `Collection`, and adds the set
to `sets.json` and `tcgdex_sets.json`.

- A set is added only once all its cards are downloaded. If it fails or you stop it,
  nothing of that set is kept, and existing card files are never overwritten.
- Files are numbered 1, 2, 3… in printed order; the printed number (`SH3`, `BW07`) is in
  `Details.number`.
- Folder names are plain ASCII: *FireRed & LeafGreen* becomes `FireRed_and_LeafGreen`.
- New card files show as uncommitted (yellow dots) until you commit them.
- A few sets can't be imported because TCGdex has no card list for them.
- To remove a set, delete its folder and its lines in `sets.json` and `tcgdex_sets.json`.

To add a set by hand instead, for example one that isn't on TCGdex:

1. Create `data/json/<Set_Name>/` and add `1.json`, `2.json`, … in the format above.
2. Add `"<Set_Name>"` to `data/json/sets.json`.
3. For card pictures, add `"<Set_Name>": "<TCGdex set id>"` to `data/tcgdex_sets.json`
   (ids are listed at https://api.tcgdex.net/v2/en/sets).
