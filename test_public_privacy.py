#!/usr/bin/env python3
"""Veřejný výstup a strom: allowlist Pages, bez jmen/popisů, bez telefonů,
bez hodnot sledované jednotky (obecný vzor a env, bez konkrétních hodnot v kódu).

Run: python3 test_public_privacy.py
"""
import re
import sys
from pathlib import Path

import gone_archive as ga
import pages_size
import scrape
import segments

ROOT = Path(__file__).parent
PUBLISHED = ("index.html", "dashboard.html", "gone_archive.json")
failures = []


def check(label, got, want=True):
    ok = got == want
    if not ok:
        failures.append(f"{label}: {got!r} != {want!r}")
    print(f"{'PASS' if ok else 'FAIL'}  {label:62} {got!r}")


# --- allowlist Pages ------------------------------------------------------- #
entries = pages_size.excluded_entries()
includes = pages_size.included_entries()
check("_config.yml exclude je whitelist (* nebo **/*)",
      any(e in ("*", "**/*") for e in entries))
for name in PUBLISHED:
    check(f"allowlist obsahuje {name}", name in includes)
    check(f"{name} není excluded",
          pages_size.is_excluded(name, entries, includes), False)
for name in ("scrape.py", "AGENTS.md", "README.md", "photos/x.jpg",
             "pool/state.json", "docs/handoffs/x.md", "fixtures/x.json"):
    check(f"{name} je mimo Pages",
          pages_size.is_excluded(name, entries, includes), True)


# --- žádné seller_name / description ve výstupu --------------------------- #
# I committed snapshots used by the dashboard, not just the Pages whitelist.
OUTPUT_FILES = list(PUBLISHED) + [
    "latest_snapshot.json", "changes_history.json", "last_changes.json",
]
OUTPUT_FILES += [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "pool").glob("*.json"))]

for name in OUTPUT_FILES:
    path = ROOT / name
    if not path.exists():
        check(f"{name} existuje", False)
        continue
    text = path.read_text(encoding="utf-8")
    check(f"{name} nemá seller_name", '"seller_name"' not in text)
    check(f"{name} nemá description", '"description"' not in text)


# --- telefonní filtr: 9 číslic, +420, prefix tel. ------------------------- #
PHONE_CASES = [
    "Volejte 222333444 večer",
    "Tel.222333444 večer",
    "tel. 222 333 444 večer",
    "Tel.: +420 222 333 444 večer",
    "+420222333444 večer",
    "00420 222333444 večer",
]
for raw in PHONE_CASES:
    cleaned = scrape.scrub_phones(raw)
    leaked = bool(re.search(r"222\s*333\s*444|222333444", cleaned))
    check(f"scrape.scrub_phones skryje {raw!r}", leaked, False)
    check(f"scrape.PHONE_RE najde {raw!r}", bool(scrape.PHONE_RE.search(raw)))

# Ceny s mezerami po trojicích nejsou telefon.
price = "Cena 8 990 000 Kč, nájem 24 500 Kč"
check("cena 8 990 000 není telefon", scrape.PHONE_RE.search(price) is None)
check("scrub_phones cenu nechá", "8 990 000" in scrape.scrub_phones(price))


# --- žádný 9místný telefon v publikovaných souborech ---------------------- #
# Ne holá 9místná čísla (id inzerátů, úlomky souřadnic), ale telefony:
# prefix tel./+420/00420, nebo pole typické pro kontakt.
CONTACT_PHONE = re.compile(
    r"(?i)(?:tel\.?|telefon|volejte)\s*:?\s*(?:(?:\+|00)\s*420[\s./-]*)?[2-9]\d{2}[\s./-]?\d{3}[\s./-]?\d{3}"
    r"|(?:(?:\+|00)\s*420[\s./-]*)[2-9]\d{2}[\s./-]?\d{3}[\s./-]?\d{3}"
)


def published_phone_hits(text: str) -> list[str]:
    return [m.group(0)[:20] for m in CONTACT_PHONE.finditer(text)]


for name in PUBLISHED:
    text = (ROOT / name).read_text(encoding="utf-8")
    hits = published_phone_hits(text)
    check(f"{name} bez telefonu (tel./+420/9 číslic v kontaktu)", hits, [])

# Konkrétní řádek z auditu (původně popis s Tel.773…). Číslování se po
# sanitizaci posunulo; i tak na ř. 68706 telefon být nesmí.
ga_lines = (ROOT / "gone_archive.json").read_text(encoding="utf-8").splitlines()
check("gone_archive.json má řádek 68706", len(ga_lines) >= 68706)
if len(ga_lines) >= 68706:
    line = ga_lines[68705]
    check("gone_archive.json:68706 neobsahuje telefon",
          published_phone_hits(line) == [] and not re.search(r"(?i)tel\.\s*\d", line))


# --- hodnoty jednotky ve stromu ------------------------------------------ #
SKIP_DIRS = {".git", "photos", "snapshots", "__pycache__", ".pytest_cache"}
SKIP_SUFFIX = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".pyc"}
MARKET_DATA = re.compile(r"^developers/.*\.json$")
UNIT_CODE_RE = re.compile(r"\b[A-Z]{0,2}\d{3}/R\b", re.I)
ALLOWED_FIXTURE_CODE = "123/R"


def strip_data_json(text: str) -> str:
    return re.sub(r'\sdata-json="[^"]*"', " ", text)


def iter_tree_files():
    for path in ROOT.rglob("*"):
        if not path.is_file() or any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() in SKIP_SUFFIX:
            continue
        rel = path.relative_to(ROOT).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        yield rel, path, text


# Unit-code shape, except the fictional fixture 123/R.
code_leaks = []
for rel, path, text in iter_tree_files():
    if MARKET_DATA.match(rel):
        continue
    body = strip_data_json(text) if rel in {"index.html", "dashboard.html"} else text
    for m in UNIT_CODE_RE.finditer(body):
        if m.group(0).upper() == ALLOWED_FIXTURE_CODE:
            continue
        code_leaks.append(rel)
        break
check("žádný kód jednotky tvaru [A-Z]{0,2}ddd/R mimo 123/R", code_leaks, [])

# Area and completion come from env; without env this check is skipped.
import os
sqm = os.environ.get("SREALITY_TRACKED_UNIT_SQM")
completion = os.environ.get("SREALITY_TRACKED_UNIT_COMPLETION")
if not (sqm and str(sqm).strip()) and not (completion and str(completion).strip()):
    check("env jednotky není nastavené — kontrola výměry/termínu přeskočena", True, True)
else:
    env_leaks = []
    needles = []
    if sqm and str(sqm).strip():
        raw = str(sqm).strip()
        needles.append(raw)
        needles.append(raw.replace(".", ","))
        needles.append(raw.replace(",", "."))
    if completion and str(completion).strip():
        needles.append(str(completion).strip())
    needles = list(dict.fromkeys(n for n in needles if n))
    for rel, path, text in iter_tree_files():
        if MARKET_DATA.match(rel):
            continue
        body = strip_data_json(text) if rel in {"index.html", "dashboard.html"} else text
        if any(n and n in body for n in needles):
            env_leaks.append(rel)
    check("výměra/termín z env nejsou ve stromu mimo tržní ceník", env_leaks, [])

# Regression: possessive street label, a named payment app, and the
# project/street name must not appear in sources or public UI copy.
# Market listing data and developers/* are counted separately, not failed here.
_REGRESSION_NEEDLES = (
    "tvoje " + "ulice",
    "Fi" + "nep",
    "Har" + "fa",
    "Har" + "fou",
)
REGRESSION_RE = re.compile("|".join(re.escape(n) for n in _REGRESSION_NEEDLES), re.I)
MARKET_OR_LISTING = re.compile(
    r"^(developers/|pool/|reports/|docs/)|"
    r"^(gone_archive|latest_snapshot|changes_history|last_changes|"
    r"changes_log|weekly_segments|geocode_cache|fee_review_queue|tracked)\."
)
reg_leaks = []
for rel, path, text in iter_tree_files():
    if MARKET_DATA.match(rel) or MARKET_OR_LISTING.match(rel):
        continue
    if rel in {"index.html", "dashboard.html"}:
        text = strip_data_json(text)
    if rel == path.name or rel.endswith("test_public_privacy.py"):
        # This file builds the needles from pieces; skip self.
        continue
    if REGRESSION_RE.search(text):
        reg_leaks.append(rel)
check("žádné zakázané popisky ve zdrojích a veřejném UI", reg_leaks, [])


# The locality flag plus listing streets would identify the watched unit.
# Public Pages files, the snapshot, change logs and every other committed
# JSON/HTML must not carry the key, the card, or the filter.
PUBLIC_LOCALITY_FILES = (
    "index.html", "dashboard.html", "gone_archive.json",
    "latest_snapshot.json", "last_changes.json", "changes_history.json",
)
LOCALITY_NEEDLES = (
    "in_tracked_locality",
    "trackedLocalityCard",
    "filterTrackedLocality",
    "Lokalita sledovaného bytu",
    "Jen lokalita sledovaného bytu",
)
for rel in PUBLIC_LOCALITY_FILES:
    path = ROOT / rel
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    hits = {n: text.count(n) for n in LOCALITY_NEEDLES if n in text}
    check(f"žádný příznak ani karta/filtr lokality v {rel}", hits, {})

locality_leaks = []
for rel, path, text in iter_tree_files():
    if path.suffix.lower() not in {".json", ".jsonl", ".html"}:
        continue
    if any(n in text for n in LOCALITY_NEEDLES):
        locality_leaks.append(rel)
check("klíč a karta/filtr lokality mají 0 výskytů ve veřejných JSON/HTML", locality_leaks, [])

# Temporary CV repo name must not remain in the tree after the cutover rename.
_OLD_REPO = "sreality-tracker-" + "cv"
cv_leaks = []
for rel, path, text in iter_tree_files():
    if _OLD_REPO in text:
        cv_leaks.append(rel)
check("žádný odkaz na dočasný název cv repa", cv_leaks, [])


print()
if failures:
    print(f"{len(failures)} FAILED:")
    for f in failures:
        print(f"  {f}")
    sys.exit(1)
print("všechny kontroly prošly")
