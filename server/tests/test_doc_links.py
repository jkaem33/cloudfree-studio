"""Relative links and anchors in the Markdown files lead somewhere. Addresses on the web are not opened."""

import os
import re
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]
SKIP = {"node_modules", "build", "target", "static", "dist"}


def documents(root: Path) -> list[Path]:
    found = []
    for folder, names, files in os.walk(root):
        names[:] = [n for n in names if n not in SKIP and (n == ".github" or not n.startswith("."))]
        found += [Path(folder) / f for f in files if f.endswith(".md")]
    return sorted(found)


def prose(path: Path) -> str:
    """Without code blocks: what they contain is an example."""
    return re.sub(r"^ *(```|~~~).*?^ *\1", "", path.read_text(encoding="utf-8"), flags=re.S | re.M)


def anchors(path: Path) -> set[str]:
    """The anchors GitHub gives the headings of a file, and those set in HTML."""
    text, count, found = prose(path), {}, set()
    for title in re.findall(r"^#{1,6} +(.+?)\s*#*$", text, re.M):
        title = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", title)
        slug = re.sub(r"\s", "-", re.sub(r"[^\w\- ]", "", title.strip().lower()))
        found.add(f"{slug}-{count[slug]}" if slug in count else slug)
        count[slug] = count.get(slug, 0) + 1
    return found | set(re.findall(r'(?:id|name)="([^"]+)"', text))


def links(path: Path) -> list[str]:
    text = re.sub(r"`[^`\n]*`", "", prose(path))
    found = re.findall(r"\]\(<?([^)\s>]+)", text) + re.findall(r'(?:href|src|srcset)="([^"\s]+)', text)
    found += re.findall(r"^\[[^\]]+\]:\s*<?([^\s>]+)", text, re.M)
    return [link for link in found if not re.match(r"[a-z][a-z+.-]*:|//", link, re.I)]


def broken(root: Path) -> list[str]:
    out = []
    for doc in documents(root):
        for link in links(doc):
            name, _, anchor = unquote(link).partition("#")
            target = Path(os.path.normpath(doc.parent / name)) if name else doc
            if not target.is_relative_to(root) or not target.exists():
                out.append(f"{doc.relative_to(root).as_posix()}: {link} (no such file)")
            elif anchor and target.suffix == ".md" and anchor not in anchors(target):
                out.append(f"{doc.relative_to(root).as_posix()}: {link} (no such heading)")
    return out


def test_links_in_the_documents_lead_somewhere():
    assert len(documents(ROOT)) > 20 and sum(len(links(d)) for d in documents(ROOT)) > 200
    assert broken(ROOT) == []


def test_a_broken_link_is_found(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/B.md").write_text("# Über `uns` & mehr\n## Same\n## Same\n```\n# no heading\n[x](gone.md)\n```\n", encoding="utf-8")
    (tmp_path / "A.md").write_text(
        "[1](docs/B.md#über-uns--mehr) [2](docs/B.md#same-1) [3](https://example.org/x.md) `[4](gone.md)` [5](#six)\n# Six\n"
        '[7](docs/B.md#no-heading) [8](gone.md "title") <img src="gone.png"> [9](docs/B.md#same-2)\n[10]: docs/gone.md\n[11](../x)\n',
        encoding="utf-8")
    assert broken(tmp_path) == [
        "A.md: docs/B.md#no-heading (no such heading)",
        "A.md: gone.md (no such file)",
        "A.md: docs/B.md#same-2 (no such heading)",
        "A.md: ../x (no such file)",
        "A.md: gone.png (no such file)",
        "A.md: docs/gone.md (no such file)",
    ]
