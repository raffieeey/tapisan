#!/usr/bin/env python3
"""Rebuild the sourced name lists in person.py from the pages docs/NAMES.md cites.

    python scripts/derive_vocab.py            # fetch the pages, print every block
    python scripts/derive_vocab.py --check    # also compare with person.py; exit 1 on a difference
    python scripts/derive_vocab.py --save DIR # keep the fetched pages
    python scripts/derive_vocab.py --pages DIR --check   # use saved pages instead of fetching

Each block is printed with its source, its selection rule and its size, then
its entries in derivation order. ``--check`` compares each block with the list
of the same name in ``src/tapisan/analyzer/recognizers/person.py``, entry by
entry and in order, and prints the size of every author-compiled closed class
so the tables in docs/NAMES.md can be checked against the code.

Standard library only. The pages are those cited in docs/NAMES.md; a block
that no longer matches means the source changed, not that the list may be
edited by hand.
"""
from __future__ import annotations

import argparse
import html
import re
import sys
import urllib.request
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from tapisan.analyzer.recognizers import person  # noqa: E402

SITE = "https://malaysiannames.com"
# ssa.gov refuses scripted requests, so the page is read through the archive.
SSA = "https://web.archive.org/web/2024id_/https://www.ssa.gov/oact/babynames/decades/names1980s.html"
USER_AGENT = "Mozilla/5.0 (compatible; tapisan-derive-vocab)"

_ENTRY = re.compile(r'<li data-g="[^"]*"><a href="/en/name/[^"]*"><span><b>([^<]+)</b>')
# The category's ItemList; its breadcrumb list ("Home") links elsewhere.
_LIST_ITEM = re.compile(
    r'"@type":"ListItem","position":(\d+),"name":"([^"]+)","url":"https://malaysiannames\.com/en/chinese-surnames/[^"/]+/"'
)
_TABLE_LINK = re.compile(r'<td[^>]*>(.*?)</td>', re.S)
_SURNAME_LINK = re.compile(r'<a href="/en/chinese-surnames/[^"/]+/">([^<]+)</a>')
_SSA_ROW = re.compile(
    r"<tr\s*><td>(\d+)</td>\s*<td\s*>([^<]+)</td>\s*<td>[\d,]+</td>\s*<td\s*>([^<]+)</td>", re.S
)


class Pages:
    """Fetches each cited page once, or reads it from a directory of saved copies."""

    def __init__(self, saved: Path | None, save: Path | None) -> None:
        self.saved, self.save, self.cache = saved, save, {}

    @staticmethod
    def filename(url: str) -> str:
        return re.sub(r"[^A-Za-z0-9.-]+", "_", url.split("://", 1)[-1]).strip("_") + ".html"

    def get(self, url: str) -> str:
        if url not in self.cache:
            if self.saved:
                text = (self.saved / self.filename(url)).read_text(encoding="utf-8")
            else:
                request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(request, timeout=60) as response:
                    text = response.read().decode("utf-8", errors="replace")
                if self.save:
                    self.save.mkdir(parents=True, exist_ok=True)
                    (self.save / self.filename(url)).write_text(text, encoding="utf-8")
            self.cache[url] = text
        return self.cache[url]


def unique(words) -> list[str]:
    seen: dict[str, None] = {}
    for word in words:
        seen.setdefault(word, None)
    return list(seen)


def entries(page: str) -> list[str]:
    return [html.unescape(name).strip() for name in _ENTRY.findall(page)]


def malay(pages: Pages) -> list[str]:
    ranked = entries(pages.get(f"{SITE}/en/malay-names/")) + entries(pages.get(f"{SITE}/en/malay-names/page/2/"))
    prefixes = set(person.NAME_PREFIXES)
    return [w for w in unique(w for name in ranked[:240] for w in name.split()) if w not in prefixes]


def indian(pages: Pages) -> list[str]:
    ranked = entries(pages.get(f"{SITE}/en/indian-names/"))
    return ranked[:ranked.index("Aanchal")]


def chinese_syllables(pages: Pages) -> list[str]:
    ranked = [name for name in entries(pages.get(f"{SITE}/en/chinese-names/")) if len(name.split()) == 2]
    return unique(w for name in ranked[:120] for w in name.split())


def western(pages: Pages) -> list[str]:
    return entries(pages.get(f"{SITE}/en/western-names/"))


def chinese_surnames(pages: Pages) -> list[str]:
    items = sorted((int(pos), html.unescape(name)) for pos, name in _LIST_ITEM.findall(pages.get(f"{SITE}/en/chinese-surnames/")))
    return [name for _, name in unique(items) if name != "Ah"]


def dialects(pages: Pages) -> list[str]:
    page = pages.get(f"{SITE}/en/chinese-names/dialects/")
    start = page.index("One character, five spellings")
    table = page[start:page.index("</table>", start)]
    return unique(html.unescape(name) for cell in _TABLE_LINK.findall(table) for name in _SURNAME_LINK.findall(cell))


def ssa(pages: Pages) -> list[str]:
    rows = sorted((int(rank), male.strip(), female.strip()) for rank, male, female in _SSA_ROW.findall(pages.get(SSA)))
    return [name for _, male, female in rows[:100] for name in (male, female)]


BLOCKS: list[tuple[str, str, str, Callable[[Pages], list[str]]]] = [
    ("JPN_MALAY_GIVEN", f"{SITE}/en/malay-names/ pages 1-2",
     "the 240 most common entries in JPN order, split into words, deduplicated, NAME_PREFIXES words removed", malay),
    ("JPN_INDIAN_GIVEN", f"{SITE}/en/indian-names/ page 1",
     "the ranked entries before the unranked A-Z catalogue, which starts at 'Aanchal'", indian),
    ("JPN_CHINESE_SYLLABLES", f"{SITE}/en/chinese-names/ page 1",
     "the syllables of the 120 most common two-syllable given names, deduplicated", chinese_syllables),
    ("JPN_WESTERN_GIVEN", f"{SITE}/en/western-names/", "every entry in the category", western),
    ("JPN_CHINESE_SURNAMES", f"{SITE}/en/chinese-surnames/",
     "every entry in the category except 'Ah', a given-name particle", chinese_surnames),
    ("DIALECT_SURNAMES", f"{SITE}/en/chinese-names/dialects/",
     "every romanised spelling in the 'One character, five spellings' table, deduplicated", dialects),
    ("SSA_WESTERN_GIVEN", "ssa.gov popular names of the 1980s (through web.archive.org)",
     "the top 100 male and top 100 female names, by rank, male first", ssa),
]

# Author-compiled closed classes: no external list to rebuild them from. Their
# rules are stated in person.py and docs/NAMES.md; --check prints their sizes.
CLOSED_CLASSES = (
    "RANK_TITLES", "NAME_PREFIXES", "CONNECTORS", "PLACE_WORDS", "STREET_WORDS", "PLACE_SUFFIXES",
    "ORG_HEADS", "ORG_WORDS", "NOT_NAMES", "NOT_NAME_PHRASES", "FUNCTION_WORDS", "TEAM_WORDS",
    "ROLE_NOUNS", "TERM_HEADS", "LOG_LABELS", "STRONG_CUES", "GENERIC_CUES", "REPORTING_VERBS",
    "CONVERSION_VERBS", "VALEDICTIONS", "ROLE_LABELS", "LOWER_ADDRESS_CUES", "EVERYDAY_NAMES",
    "WORD_SURNAMES", "_LOWER_AMBIGUOUS",
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="compare every block with person.py")
    parser.add_argument("--pages", type=Path, help="read saved pages from this directory instead of fetching")
    parser.add_argument("--save", type=Path, help="save the fetched pages to this directory")
    parser.add_argument("--quiet", action="store_true", help="print only the summary lines")
    args = parser.parse_args()
    pages = Pages(args.pages, args.save)
    failed = False
    for name, source, rule, derive in BLOCKS:
        words = derive(pages)
        print(f"{name}: {len(words)} entries\n  source: {source}\n  rule:   {rule}")
        if not args.quiet:
            print("  " + ", ".join(words))
        if args.check:
            current = list(getattr(person, name))
            if words == current:
                print("  check:  matches person.py")
            else:
                failed = True
                missing = [w for w in words if w not in current]
                extra = [w for w in current if w not in words]
                order = "same entries, different order" if not missing and not extra else ""
                print(f"  check:  DIFFERS from person.py ({len(current)} there) {order}")
                print(f"          derived but not in person.py: {missing}\n          in person.py but not derived: {extra}")
    if args.check:
        print("\nAuthor-compiled closed classes (sizes as in person.py):")
        for name in CLOSED_CLASSES:
            print(f"  {name}: {len(set(getattr(person, name)))}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
