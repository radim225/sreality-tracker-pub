# Sreality Tracker

Python pipeline that collects Prague housing listings, stores price snapshots, detects asking-price cuts, and writes weekly market reports.

This repository is a **public snapshot** of that project. The committed data, dashboard, and reports are from a collection run on **2 November 2026**. GitHub Actions workflow files are **not** part of this copy, so nothing here runs on a schedule.

**Inspect the outputs**

- Latest weekly report: [`reports/2026-W44.md`](reports/2026-W44.md)
- Latest monthly summary: [`reports/2026-10-souhrn.md`](reports/2026-10-souhrn.md)
- Full report archive: [`reports/`](reports/)
- Aggregated weekly segments: [`weekly_segments.json`](weekly_segments.json)
- Local dashboard: [`dashboard.html`](dashboard.html) (open through a local HTTP server; see below)

The dashboard UI and the markdown reports are in Czech. No API key or GitHub token is required to read the committed reports or to open the stored dashboard.

---

## What the project does

The tracker watches sale and rental listings in two Prague areas:

- **Vysočany** and nearby wards, within a 3.0 km radius
- **Jinonice / Nové Butovice / Prokopské údolí**, within a 2.5 km radius

On each collection run it:

1. Fetches the listings named in [`tracked.json`](tracked.json), plus comparable flats from Sreality, Bezrealitky, and Reality.iDNES.
2. Collects standalone garages and parking spaces as a separate series, so they do not enter flat price-per-m² medians.
3. Collects 4+kk / 5+kk new-build listings around U Kříže, and stores developer price lists under [`developers/`](developers/).
4. Diffs the new snapshot against the previous one and records **new listings**, **asking-price changes**, and **confirmed disappearances**.
5. Updates a durable listing pool, recomputes market statistics, writes the weekly / monthly markdown reports, and regenerates the static HTML dashboard.

A listing is treated as gone only after its detail page is confirmed unavailable. Search-result absence alone is not enough. A disappeared listing is **not** recorded as a sale: portals do not publish transaction prices, and an advert can also be withdrawn, expire, or move to another agency. Reports keep the **last seen asking price**.

Price-cut detection uses the stored price path of each listing. The weekly report for 2026-W44, for example, counts sale listings in the 30-day window that cut at least once, and the median depth of those cuts.

## Architecture

The runtime is a set of Python modules. Collection, statistics, and report figures are deterministic. The statistics module does not call a language model.

```text
tracked.json + portal pages
        │
        ▼
   scrape.py  ── sources.py (Bezrealitky, iDNES)
        │         novostavby.py / developers.py
        ▼
 latest_snapshot.json + last_changes.json + changes_log.jsonl
        │
        ├── pool.py          durable per-listing history, sharded by month
        ├── market.py        medians, trend, rent estimate, noise band
        ├── segments.py      weekly aggregates → weekly_segments.json
        ├── report.py        reports/YYYY-Www.md and monthly summaries
        ├── timeline.py      price and time-on-market charts
        └── dashboard.html   static page with maps, filters, and history
```

Supporting pieces:

| Path | Role |
| --- | --- |
| [`scrape.py`](scrape.py) | Main collection, diff, snapshot, and dashboard render. |
| [`sources.py`](sources.py) | Extra comparable sources, normalized to the same schema as Sreality rows. |
| [`pool.py`](pool.py) / [`pool/`](pool/) | One record per listing ever seen, with its price path. Current medians use a 30-day window. |
| [`market.py`](market.py) | Deterministic statistics over the pool. |
| [`segments.py`](segments.py) | Closed ISO-week aggregates by building type, size, and area. Output is counts, medians, and shares only. |
| [`report.py`](report.py) / [`reports/`](reports/) | Weekly write-up and monthly summary. A report is written even in a quiet week. |
| [`notify.py`](notify.py) | Optional weekly phone notification (Telegram, with ntfy as fallback). Dry-run prints the message and sends nothing. |
| [`overrides.json`](overrides.json) | Manual corrections for floor area, fees, or exclusion from statistics. |
| [`dashboard.html`](dashboard.html) / [`index.html`](index.html) | Generated static dashboard. `index.html` is a copy of `dashboard.html`. |
| [`test_*.py`](test_market.py) | Offline tests. Each file is a standalone script. |

The pool exists because a live sample is small. Current statistics read listings last seen in the last 30 days; older records stay in the pool for price history and longer trends.

`weekly_segments.json` is a machine-readable market summary. Segments with fewer than 20 active listings are marked as having too little data.

## What this public copy contains

This tree includes source, tests, the listing pool, developer snapshots, generated reports, and a generated dashboard. The latest snapshot in the repo is `latest_snapshot.json` (`generated_at`: `2026-11-02T05:54:17Z`).

**Not included here**

- `.github/workflows/` — scheduled collection, tests-before-scrape, and dashboard publish belong to the operational setup and are omitted from this public copy.
- Historical per-run dumps under `snapshots/` — gitignored.
- Listing photos under `photos/` — gitignored.

Because the workflow files are absent, this repository does not refresh itself. `python scrape.py` can still collect live data locally; that is a network run against the listing portals, not a requirement for reading the stored outputs.

## View the stored dashboard

From the repository root:

```bash
python3 -m http.server 8765 --bind 127.0.0.1
```

Then open [http://127.0.0.1:8765/dashboard.html](http://127.0.0.1:8765/dashboard.html).

A local server is the reliable way to open the page: the dashboard fetches [`gone_archive.json`](gone_archive.json) at runtime, and map tiles load from the network. Viewing stored data does not scrape portals and does not need a token.

To rebuild the HTML from the committed snapshot without scraping or sending notifications:

```bash
pip install -r requirements.txt
python3 render_latest.py
```

That command rewrites `dashboard.html` and `index.html`.

## Run a local collection

```bash
pip install -r requirements.txt
python3 scrape.py
```

`scrape.py` fetches live listing pages, writes a new snapshot, updates the pool and reports, and regenerates the dashboard. Optional notification credentials are read from the environment; if they are unset, collection still completes and nothing is sent.

Useful related commands:

```bash
python3 add_tracked.py "<listing URL>"
python3 remove_tracked.py "<listing URL or id>"
python3 segments.py
python3 notify.py --dry-run --week 2026-W44
python3 developers.py --dry-run
```

Tracked listings can also be edited by hand in [`tracked.json`](tracked.json). Manual listing corrections go through [`set_override.py`](set_override.py) and [`delete_override.py`](delete_override.py).

## Tests

Install the runtime dependency, disable live geocoding, and run each offline test file as its own process:

```bash
pip install -r requirements.txt
export GEOCODE_DISABLED=1
for test_file in test_*.py; do
  if [ "$test_file" = "test_garage_links.py" ]; then
    continue
  fi
  python3 "$test_file" || exit 1
done
```

The tests stub HTTP responses. `test_garage_links.py` is separate because it requests live Sreality garage URLs.

A few checks look for operational workflow files. In this public copy those files are absent, so the corresponding assertions are skipped rather than failed. `test_security.py` still covers HTML/JSON escaping and listing-URL validation. `test_public_privacy.py` checks that public outputs omit contact details and private comparison figures.

## Data sources and limits

- **Sreality** is the primary source for tracked listings, comparable flats, garages, and the new-build collection.
- **Bezrealitky** and **Reality.iDNES** add comparable flats. One source failing does not abort the rest of the run.
- Developer price lists are parsed from public project pages and stored under [`developers/`](developers/).

Portal asking prices are not transaction prices. Fee parsing refuses to guess when the listing text is ambiguous; those rentals go to [`fee_review_queue.json`](fee_review_queue.json) for review. Collection of third-party listing pages is intended for personal, low-volume, non-commercial use and remains subject to each site's terms.

## Privacy and credentials

The public dashboard and the markdown reports are written without personal comparison figures. Contact details found in listing text are stripped before they reach the snapshot or the page.

The dashboard can optionally dispatch GitHub Actions in the operational repository. A token typed into that form is kept **only in page memory** (`pageToken`). Reloading the page clears it. On load, the page also deletes any leftover `gh_pat` entry from `localStorage`. Reading the committed dashboard or reports does not use a token.

JSON embedded in the HTML is escaped so listing text cannot break out of the script block. `python3 test_security.py` covers that renderer boundary.

## Repository layout

```text
scrape.py, sources.py, market.py, pool.py, segments.py, report.py
dashboard.html, index.html
latest_snapshot.json, last_changes.json, changes_history.json, changes_log.jsonl
pool/                  monthly listing-pool shards
reports/               weekly and monthly markdown reports
developers/            developer price-list snapshots
weekly_segments.json   aggregated weekly market segments
tracked.json           listings followed individually
test_*.py              offline tests
requirements.txt       runtime dependency (`requests`)
```
