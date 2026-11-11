#!/usr/bin/env python3
"""Kolik z repa publikuje GitHub Pages a jestli se vejde do limitu.

Pages staví web Jekyllem z kořene repa. Publikuje se jen whitelist
v `_config.yml` (`include` + `exclude: ["*", "**/*"]`). Publikovaný web smí
mít nejvýš 1 GB (GitHub Pages limits). 27. 9. 2026 měl ~991 MB, z toho
snapshots/ 956 MB, a každý běh přidával ~7 MB -- nasazení dashboardu by za pár
dní přestalo projít a scrape by o tom nevěděl.

    python3 pages_size.py   # vypíše velikost; nad WARN_BYTES ::warning:: pro Actions

Nikdy nekončí chybou: selhání tady nesmí shodit běh, jen ho ohlásit.
"""
import fnmatch
import os
from pathlib import Path

ROOT = Path(__file__).parent
CONFIG_PATH = ROOT / "_config.yml"
LIMIT_BYTES = 1_000_000_000
# Varování s rezervou: ~0,8 GB je při dnešním tempu týdny, ne hodiny.
WARN_BYTES = 800_000_000


def _yaml_list(path, key):
    """Položky blokového seznamu (`  - x`) pod `key:`. Vlastní čtení, ať
    CI nepotřebuje PyYAML."""
    path = Path(path or CONFIG_PATH)
    if not path.exists():
        return []
    entries, inside = [], False
    want = key.rstrip(':') + ':'
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if not line:
            continue
        if not line.startswith((" ", "-")):
            inside = line.strip() == want
            continue
        if inside and line.lstrip().startswith("- "):
            entries.append(line.lstrip()[2:].strip().strip("'\""))
    return entries


def excluded_entries(path=None):
    """Položky `exclude:` z _config.yml."""
    return _yaml_list(path, "exclude")


def included_entries(path=None):
    """Položky `include:` z _config.yml (whitelist)."""
    return _yaml_list(path, "include")


def _matches(rel, entries):
    rel = rel.replace(os.sep, "/").removeprefix("./")
    for entry in entries:
        e = entry.rstrip("/")
        if entry in ("*", "**/*"):
            return True
        if rel == e or rel.startswith(e + "/") or fnmatch.fnmatch(rel, entry):
            return True
    return False


def is_excluded(rel_path, entries, includes=None):
    """Vyřazení z Pages.

    Bez `include` se chová jako dřív (cesta, adresář, glob). Když `exclude`
    obsahuje `*` nebo `**/*` a `include` je neprázdný, jde o whitelist:
    publikuje se jen to, co je v `include`.
    """
    rel = rel_path.replace(os.sep, "/").removeprefix("./")
    includes = list(includes or [])
    if includes and any(e in ("*", "**/*") for e in entries):
        return not _matches(rel, includes)
    if includes and _matches(rel, includes):
        return False
    return _matches(rel, entries)


def published_bytes(root=None, entries=None, includes=None):
    """Odhad velikosti publikovaného webu v bajtech."""
    root = Path(root or ROOT)
    cfg = root / "_config.yml"
    entries = excluded_entries(cfg) if entries is None else entries
    includes = included_entries(cfg) if includes is None else includes
    total = 0
    for dirpath, dirs, files in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        rel_dir = "" if rel_dir == "." else rel_dir
        dirs[:] = [d for d in dirs
                   if not d.startswith((".", "_"))
                   and not is_excluded(os.path.join(rel_dir, d), entries, includes)]
        for name in files:
            rel = os.path.join(rel_dir, name)
            if name.startswith((".", "_")) or is_excluded(rel, entries, includes):
                continue
            total += os.path.getsize(os.path.join(dirpath, name))
    return total


def main():
    try:
        size = published_bytes()
    except OSError as exc:
        print(f"::warning::velikost Pages nezměřena: {exc}")
        return
    print(f"GitHub Pages publikuje ~{size / 1e6:.1f} MB (limit {LIMIT_BYTES / 1e9:.0f} GB)")
    if size > WARN_BYTES:
        print(f"::warning::GitHub Pages web má ~{size / 1e6:.0f} MB, limit je "
              f"{LIMIT_BYTES / 1e9:.0f} GB -- doplň exclude v _config.yml")


if __name__ == "__main__":
    main()
