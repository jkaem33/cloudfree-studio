"""docs/LICENSES.md names every entry of the catalog, with its license, consent and limits."""

import re
from fnmatch import fnmatchcase
from pathlib import Path

from studio_server import catalog

DOC = Path(__file__).resolve().parents[2] / "docs" / "LICENSES.md"


def rows() -> dict[str, dict[str, str]]:
    """First cell (an id, or a pattern such as `llama.cpp-*`) -> the cells of that table row by column name."""
    found: dict[str, dict[str, str]] = {}
    head: list[str] = []
    for line in DOC.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            head = []
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        head = head or cells
        entry = re.fullmatch(r"`([^`]+)`", cells[0])
        if entry and head[0] == "Entry":
            assert entry[1] not in found, f"{entry[1]} is listed twice"
            assert len(cells) == len(head), f"{entry[1]}: wrong number of cells"
            found[entry[1]] = dict(zip(head, cells))
    return found


def problems(entries, table) -> list[str]:
    out, used = [], set()
    for entry in entries:
        names = [name for name in table if fnmatchcase(entry.id, name)]
        if len(names) != 1:
            out.append(f"{entry.id}: {'not listed' if not names else 'listed twice'}")
            continue
        used.add(names[0])
        row, lic = table[names[0]], entry.license
        for part in ({"name": lic["name"], "url": lic["url"]}, *(lic.get("more") or [])):
            if f"[{part['name']}]({part['url']})" not in row["License"]:
                out.append(f"{entry.id}: license {part['name']} is not named and linked")
        if row["Consent"] != ("yes" if lic["requires_acceptance"] else "no"):
            out.append(f"{entry.id}: wrong consent")
        if row["Limits"].startswith("**limited:**") != bool(lic.get("restricted")):
            out.append(f"{entry.id}: wrong mark for a restricted license")
    return out + [f"{name}: no such entry in the catalog" for name in table if name not in used]


def test_every_catalog_entry_has_its_license_in_the_document():
    assert problems(catalog.load().entries, rows()) == []


def test_a_missing_stale_or_wrong_row_is_found():
    entries, table = catalog.load().entries, rows()
    gone = {k: v for k, v in table.items() if k != "wav2lip-96"}
    assert problems(entries, gone) == ["wav2lip-96: not listed"]
    assert problems(entries, {**table, "old-model": table["wav2lip-96"]}) == ["old-model: no such entry in the catalog"]
    free = {**table, "wav2lip-96": {**table["wav2lip-96"], "Limits": "–", "Consent": "no", "License": "MIT"}}
    assert len(problems(entries, free)) == 3
