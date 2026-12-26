---
name: dining-places
description: >
  Turns a user's exported Google Maps saved places (starred places + custom
  Lists from a Google Takeout "Saved" + "Maps" export) into a personal dining
  knowledge base, then gives eating-out advice that (1) surfaces relevant places
  they already saved, (2) infers their taste, and (3) supplements with fresh
  web/Places research — clearly labelling what is "yours" vs "new", plotting
  results on a map, summarising them in a comparison table, and offering a
  booking link per place. Use whenever the user asks where to eat / drink, for
  restaurant or bar recommendations, for somewhere near a location, or references
  their saved places / want-to-go list / starred spots. Works at home and while
  travelling. Trigger phrases: "where should I eat", "dinner rec", "good
  restaurant near", "from my saved places", "my want to go list", "somewhere for
  drinks", "book a table", "what's good in this area", "use my saved spots".
---

# Dining-Places Skill

A personal dining knowledge base built from a user's Google Maps export, used to
give calibrated eating-out advice.

Data source: a **Google Takeout** export (categories **Saved** + **Maps**)
delivered to the user's Drive `My Drive/Takeout` folder, typically on a recurring
schedule. The data arrives as one or more `.zip` archives (e.g.
`takeout-…-001.zip`, `…-002.zip`) — the CSV/JSON files live *inside* the zips and
the parser reads them directly (no manual unzip needed).

> Reality check: Google's Maps and Places APIs don't expose personal saved
> places. (Google's Data Portability API can export them, but only for users in
> some regions, and this skill doesn't use it.) Takeout is the route here, and the
> saved data contains place **name + list + note + URL**, plus address for
> individually-saved places and coordinates for those and for any List row whose
> URL carries them. Cuisine, rating,
> price, and hours are added at advice-time via a Places search tool.

---

## The two data sources (read both)

A Takeout export contains **two different structures**, and they barely overlap —
you must use both:

| Source | What it is | Coordinates? |
|---|---|---|
| `Maps (your places)/Saved Places.json` | Individually saved / starred places (GeoJSON) | ✅ Yes, + address |
| `Saved/<List name>.csv` (one CSV per List) | Lists — Favourites, **Want to go**, **To visit**, custom lists | ⚠️ Rarely: only when the row's URL carries them (columns are Title, Note, URL, Tags) |

**Critical consequence:** a neighbourhood/geo filter ("places in a given neighbourhood") only
works on rows that have coordinates. List rows usually have none, so the
large "Want to go" / "To visit" lists are **invisible to a location search**
unless you enrich them first. For a location-scoped request:

1. Geo-filter the coordinate-bearing places directly.
2. For List places with no coordinates, resolve them via the Places search tool
   (name + any note/address) to attach coordinates, **then** geo-filter — so both
   sources feed the result.

The included parser (`scripts/parse_takeout_maps.py`) reads both the GeoJSON and
the List CSVs and supports both the current (lowercase) and legacy (Title-case)
Takeout GeoJSON schemas.

---

## Runtime — where this works best

| Environment | Can it run? | Notes |
|---|---|---|
| Agentic / code-execution environment | ✅ Full | Downloads every zip in `My Drive/Takeout`, writes bytes to disk, parses. Preferred. |
| Plain chat | ⚠️ Partial | The Drive download tool returns base64; small exports work, larger ones are clunky. Download the zips locally and run the parser there if needed. |

---

## Step-by-step workflow

### Where the knowledge base lives (read first)

Personal data lives **outside the skill folder**, in the data directory
`$DINING_PLACES_HOME` (default **`~/.dining-places/`**), so reinstalling or
updating the skill (e.g. `npx skills update`, which replaces the skill folder)
never deletes it:

| File | Path |
|---|---|
| Normalized snapshot | `$DINING_PLACES_HOME/saved_places.json` |
| Drive folder-id cache | `$DINING_PLACES_HOME/known_ids.md` |

Below, `DATA` means that directory: `DATA="${DINING_PLACES_HOME:-$HOME/.dining-places}"`.
Never write personal data into the skill folder.

**One-time migration:** if `DATA/saved_places.json` (or `known_ids.md`) is
missing but an older install left one at `references/saved_places.json` (or
`references/known_ids.md`) inside the skill folder, copy it to `DATA` and use
that copy from then on.

If the home directory isn't writable or doesn't persist (some hosted sandboxes),
use any writable path for `DATA` and tell the user the snapshot won't survive the
session.

### Step 1 — Get the latest export (zips in Drive)
1. List the `My Drive/Takeout` folder, newest first, and read each file id.
   (Newly-delivered files can lag in search; if a zip is missing, ask the user
   for its share link and read the id from `…/file/d/<id>/view`.)
2. If a cached `DATA/saved_places.json` snapshot exists and no newer export
   is present, use the snapshot and skip to Step 3 (fast path).
3. Otherwise download **every** zip from the newest export (there may be `-001`,
   `-002`, …) into an empty working folder. Keep them together.

### Step 2 — Parse into the knowledge base
Point the parser at the folder of zips (it extracts each internally and merges
them; no manual unzip, no `Saved/` folder required):
```bash
# <folder> may also be a single <archive>.zip
python3 scripts/parse_takeout_maps.py <folder> \
  --out "${DINING_PLACES_HOME:-$HOME/.dining-places}/saved_places.json" --dedupe
```
If it exits with "Nothing written", the existing snapshot is untouched: fix the
file it names (usually by downloading it again) and re-run. Meanwhile, answer from
the existing snapshot and say that it is the older one.

This merges every List CSV + the saved-places GeoJSON into one normalized list:
`name, source_list, note, address, lat, lng, maps_url, source_lists`. Cache the result.
`source_lists` holds every list the venue is saved in (e.g. both *Starred places*
and *Want to go*); use it, not `source_list`, for list-membership questions.

### Step 3 — Match the request to saved places (use BOTH sources)
Filter the knowledge base by the location in the request (home neighbourhood, or
the city being travelled to). Coordinate-bearing places (the starred GeoJSON)
filter directly. **Most List places have no coordinates and must be enriched,
or they are silently excluded** — this is the single most common failure mode, so
do not skip it.

Procedure for a location-scoped request:
1. **Geo-filter** the coord-bearing places against the target area (fast, free).
2. **Select** coord-less List places worth resolving: pre-filter by name/note
   keywords against the request (cuisine, vibe, list relevance) so you resolve a
   small candidate set, not all of them.
3. **Resolve** that candidate set via the Places search tool, **location-biased to
   the target area**, to attach `lat`/`lng` (and rating/cuisine/price for free).
4. **Keep** the ones that fall inside the area; merge with step 1.
5. **Cache** every newly-resolved `lat`/`lng` back into `DATA/saved_places.json`
   so each place is looked up at most once — the snapshot self-completes over time.

If, after enrichment, few/no saved places match (common when travelling), say so
plainly and lean on Step 4.

> **Optional one-time backfill:** if you want every List place searchable
> immediately rather than lazily, run a build-time geocoding pass over all
> coord-less rows (requires a Maps/Places API key) and write the coordinates into
> the snapshot. If you create a key, restrict it: API restriction = Geocoding API
> (+ Places API if resolving by name), application restriction = None or your IP.
> The lazy approach above needs no key and converges to the same place.

### Step 4 — Enrich + supplement (saved-first, then widen, taste-calibrated)
1. **Surface saved matches first**, enriched with current detail via the Places
   search tool (rating, cuisine, price, area, opening status, a maps link).
2. **Infer a taste profile** from the saved set (cuisines, neighbourhoods, vibe)
   — keep it short; it frames the picks rather than being the answer.
3. **Widen with fresh recommendations** that fit that profile, found via Places /
   web search (recent, well-reviewed), excluding anything already saved.
4. **Always label provenance**: ⭐ Saved vs ✨ New.

### Step 5 — Respond (default output: map + table + booking links)
Lead with the bottom line, then detail by importance. Default to:

- **A map** of the candidates via the map-display tool, each pin tagged ⭐ Saved /
  ✨ New with a one-line note.
- **A comparison table**: name, ⭐/✨, cuisine, current rating, price, why.
- **A booking route per place**: prefer a direct reservation link (the venue's own
  page, or a reservation platform that lists it). If a reservation **connector**
  is connected *and* lists the venue, offer to book — but always confirm
  place / date / party size before submitting, and never auto-submit silently.

Adapt the body to the ask:

| Request shape | Body format |
|---|---|
| "where should I eat near X" | bottom line + short ranked list, ⭐/✨ tags, map, table, booking links |
| "compare these / shortlist" | comparison table (+ map) |
| "plan an evening / area crawl / trip" | a map in itinerary mode |
| quick single ask | a short conversational answer: one clear pick and a backup |

---

## Booking notes

- Most independent / neighbourhood restaurants book through **their own website**
  or a platform like Dish Cult, SevenRooms, Tock, OpenTable, or Resy. Coverage
  varies a lot by country and city — verify with a quick search before claiming a
  venue is on any given platform.
- Reservation platforms with thin coverage in a given area (e.g. Resy outside its
  core cities) frequently **don't list neighbourhood spots** — fall back to the
  venue's own booking page rather than forcing a platform widget.
- Booking is a side-effecting action: confirm the exact details with the user and
  let them complete any login / final submit.

---

## Data files (in `DATA`, not in this folder)

- `saved_places.json` — cached normalized snapshot (rebuilt when a newer export
  lands). **Personal data — never commit.**
- `known_ids.md` — optional local cache of the Drive `Takeout` folder id.
  **Personal data — never commit.**

`references/` in this folder holds only the `*.example` templates showing each
file's shape with dummy data.

## Script reference — `scripts/parse_takeout_maps.py`

| Flag | Description |
|---|---|
| `folder` (positional) | A Takeout `.zip`, a folder of zips, or an extracted folder; searched recursively, zips auto-extracted |
| `--out PATH` | Write normalized JSON (else stdout), creating parent folders and expanding `~`; keeps coordinates already cached in an existing file at PATH; prints a per-list count summary. Exits non-zero and writes nothing if any input is unreadable or no places are found |
| `--dedupe` | Merge records of the same venue — same Google place ID, same maps URL, or same name within 50 m. Keeps every list in `source_lists`, the first coordinates/address found, and all distinct notes. Same-name venues in different places stay separate. |
