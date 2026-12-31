"""
acdb.py — Hair colours and English names from the Anime Characters Database (ACDB) SQL dump.

agv-scraper (acdb.py) and gacha-scraper (scripts/acdb.py) hold identical copies; keep them in sync.

The dump is one table, `characters`. Used here: `hair_color` (a code, see HAIR_COLORS), `romji`
(English name, "Given Family"), `japanese` and `publisher` (the id of the source work; the dump
has no table naming it). Text is double encoded (UTF-8 read as latin1), which fix_text undoes.

Matching (match()): a name alone is ambiguous ("Asuka"), and the dump names no series. Each `publisher` is
linked to the caller's series that many of its characters belong to, and a caller that knows the
`publisher` ids of a character's works gives them too. A character then takes rows
of those publishers (by name, else by an alias that leads to one name only); failing that, only
a full name whose rows all agree is used.
"""

from __future__ import annotations

import gzip
import html
import json
import os
import re
import unicodedata
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

URL = "https://www.animecharactersdatabase.com/hosted/characters.sql.gz"
FILE_NAME = "characters.sql.gz"
META_NAME = "characters.sql.meta.json"        # {"etag": ..., "last_modified": ...}

# `hair_color` codes (the site's own filter). 0 unknown and 20 not visible mean no colour.
HAIR_COLORS = {
    1: "black", 2: "blonde", 3: "blue", 4: "brown", 5: "green", 6: "grey", 7: "orange",
    8: "purple", 9: "red", 10: "white", 12: "pink", 13: "maroon", 14: "teal",
}

MAJORITY = 2 / 3          # share of the matching rows that must agree
DISTINCT_PUBLISHERS = 3   # names found in more publishers than this don't help to link them


class Row(NamedTuple):
    en: str               # "Given Family", "" if none
    ja: str               # "" if none
    hair: str             # a HAIR_COLORS value or ""
    publisher: int


class Query(NamedTuple):
    ja: str                       # "Family, Given", "Family Given" or "FamilyGiven"; "" if unknown
    en: str                       # "Family, Given" or a single name; "" if unknown
    series: tuple[int, ...]       # the caller's series ids
    aliases: tuple[str, ...] = () # other names; only looked up among the series' own characters
    publishers: tuple[int, ...] = ()  # ACDB ids of the works, if known; added to the inferred ones


class Match(NamedTuple):
    hair: str             # "" when unknown or ambiguous
    english: str          # "Last, First"; "" when unknown or ambiguous


# ---------------------------------------------------------------------------
# Download
# ---------------------------------------------------------------------------

def update(cache_dir: Path) -> Path | None:
    """Make cache_dir hold the newest dump and return its path, or None when there is none.

    The request is conditional (If-None-Match and If-Modified-Since), so an unchanged file costs
    a 304. Any failure falls back to the copy already there."""
    path = cache_dir / FILE_NAME
    meta_path = cache_dir / META_NAME
    part = path.with_name(path.name + ".part")
    headers = {"User-Agent": "Mozilla/5.0 (compatible; kkafio-index-scraper)"}
    if path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
        if meta.get("etag"):
            headers["If-None-Match"] = meta["etag"]
        if meta.get("last_modified"):
            headers["If-Modified-Since"] = meta["last_modified"]
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(urllib.request.Request(URL, headers=headers), timeout=120) as r, \
                part.open("wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
            meta = {"etag": r.headers.get("ETag") or "",
                    "last_modified": r.headers.get("Last-Modified") or ""}
        with gzip.open(part, "rb") as f:               # reject a truncated file or an HTML page
            found = False
            while chunk := f.read(1 << 20):
                found = found or b"`characters`" in chunk
        if not found:
            raise ValueError("no `characters` table in the download")
        os.replace(part, path)
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
        print("Downloaded the new ACDB characters dump.")
    except urllib.error.HTTPError as e:
        if e.code == 304:
            print("The ACDB characters dump is up to date — skipping the download.")
        else:
            print(f"Could not get the ACDB characters dump ({URL}): {e}")
    except Exception as e:
        print(f"Could not get the ACDB characters dump ({URL}): {e}")
    finally:
        part.unlink(missing_ok=True)
    return path if path.exists() else None


# ---------------------------------------------------------------------------
# Reading the dump
# ---------------------------------------------------------------------------

# One value of an INSERT tuple: a quoted string (backslash escapes) or a bare number / NULL.
_VALUE = re.compile(r"'((?:[^'\\]|\\.|'')*)'|([^,()']+)", re.S)
_ESCAPE = re.compile(r"\\(.)|''", re.S)
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "0": "\0", "Z": "\x1a"}
_HAIR, _ROMJI, _JAPANESE, _PUBLISHER = 2, 15, 16, 17          # column positions


def _byte_table() -> dict[str, int]:
    """Character -> byte for MySQL's latin1: cp1252, the 5 undefined bytes kept as they are."""
    table = {}
    for b in range(256):
        try:
            table[bytes([b]).decode("cp1252")] = b
        except UnicodeDecodeError:
            table[chr(b)] = b
    return table


_BYTES = _byte_table()


def fix_text(s: str) -> str:
    """Undo the double encoding; text that isn't double encoded is returned as it is."""
    if s.isascii():
        return s
    try:
        return bytes(_BYTES[c] for c in s).decode("utf-8")
    except (KeyError, UnicodeDecodeError):
        return s


def _unescape(s: str) -> str:
    return _ESCAPE.sub(lambda m: "'" if m[1] is None else _ESCAPES.get(m[1], m[1]), s)


def read_rows(path: Path) -> Iterator[Row]:
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            if not line.startswith("INSERT INTO `characters`"):
                continue
            i = line.index("VALUES ") + 7
            while i < len(line) and line[i] == "(":
                values: list[str] = []
                i += 1
                while True:
                    m = _VALUE.match(line, i)
                    if not m:
                        raise ValueError(f"cannot parse the dump near: {line[i:i + 80]!r}")
                    values.append(m[1] if m[1] is not None else m[2])
                    i = m.end() + 1
                    if line[i - 1] == ")":
                        break
                i += 1                                  # the "," between tuples (or ";")
                yield Row(html.unescape(fix_text(_unescape(values[_ROMJI]))).strip(),
                          html.unescape(fix_text(_unescape(values[_JAPANESE]))).strip(),
                          HAIR_COLORS.get(int(values[_HAIR]), ""),
                          int(values[_PUBLISHER]))


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

_NON_WORD = re.compile(r"[\W_]+")
_PAREN = re.compile(r"[(（][^)）]*[)）]?")
_SEPARATOR = re.compile(r"[\s,、・·=＝]+")
_KANJI = re.compile(r"[\u3400-\u9fff]")


def norm(s: str) -> str:
    return _NON_WORD.sub("", unicodedata.normalize("NFKC", s or "").casefold())


def _parts(name: str) -> list[str]:
    return [p for p in _SEPARATOR.split(_PAREN.sub(" ", name or "")) if p]


def _keys(name: str) -> set[str]:
    """Lookup keys of a name: whole, and the other order of a two-part name."""
    parts = _parts(name)
    keys = {norm("".join(parts))}
    if len(parts) == 2:
        keys.add(norm(parts[1] + parts[0]))
    keys.discard("")
    return keys


def _is_full(query: Query) -> bool:
    """A family and a given name, specific enough to match without knowing the series."""
    if len(_parts(query.ja)) >= 2 or len(_parts(query.en)) >= 2:
        return True
    return len(_KANJI.findall(query.ja)) >= 4


def last_first(name: str) -> str:
    """ACDB's "Given Family" as "Family, Given"; anything but two plain words is kept."""
    words = _PAREN.sub(" ", name).split()
    if (len(words) == 2 and all(w[0].isupper() and w[-1].isalpha() for w in words)
            and words[0].casefold() not in {"the", "mr", "ms", "dr", "miss", "lady", "sir", "king", "queen"}):
        return f"{words[1]}, {words[0]}"
    return " ".join(words)


def _alias_usable(alias: str) -> bool:
    """Long enough that it is unlikely to be some other character's short name."""
    key = norm(alias)
    return len(key) >= (6 if key.isascii() else 3)


def _majority(values: list[str]) -> str:
    """The value at least MAJORITY of the non-empty `values` have, else ""."""
    counts = Counter(v for v in values if v)
    if not counts:
        return ""
    value, n = counts.most_common(1)[0]
    return value if n >= MAJORITY * sum(counts.values()) else ""


class Acdb:
    def __init__(self, rows):
        self.by_name: dict[str, list[Row]] = defaultdict(list)
        self.size: Counter = Counter()                  # publisher -> number of rows
        for row in rows:
            self.size[row.publisher] += 1
            keys = _keys(row.en)
            if not row.ja.isascii():
                keys |= _keys(row.ja)
            for key in keys:
                self.by_name[key].append(row)

    def _rows(self, query: Query, publishers: set[int] | None = None) -> list[Row]:
        """The rows with the query's Japanese name, else those with its English name; only
        rows of `publishers` when given."""
        # "アスナ / 結城明日奈" is two names: the longer, more specific one first
        japanese = sorted((n.strip() for n in query.ja.split("/")), key=len, reverse=True)
        for name in (*japanese, query.en):
            found = dict.fromkeys(r for k in _keys(name) for r in self.by_name.get(k, ())
                                  if publishers is None or r.publisher in publishers)
            if found:
                return list(found)
        return []

    def _alias_rows(self, query: Query, publishers: set[int]) -> list[Row]:
        """Rows of `publishers` found by an alias, if they are all the same character."""
        found = dict.fromkeys(r for a in query.aliases if _alias_usable(a) for k in _keys(a)
                              for r in self.by_name.get(k, ()) if r.publisher in publishers)
        names = {frozenset(map(norm, _parts(r.ja if not r.ja.isascii() else r.en))) for r in found}
        return list(found) if len(names) == 1 else []

    def link_publishers(self, queries: list[Query], found: list[list[Row]]) -> dict[int, set[int]]:
        """series id -> the publishers that are that series: enough of the publisher's
        characters have the name of one of the series' characters."""
        hits: Counter = Counter()
        for query, rows in zip(queries, found):
            publishers = {r.publisher for r in rows}
            if len(publishers) <= DISTINCT_PUBLISHERS:
                for p in publishers:
                    for s in query.series:
                        hits[s, p] += 1
        links: dict[int, set[int]] = defaultdict(set)
        for (s, p), n in hits.items():
            share = n / self.size[p]
            if (n >= 3 and share >= 0.2) or (n >= 2 and share >= 0.5):
                links[s].add(p)
        return links

    def match(self, queries: list[Query]) -> list[Match]:
        found = [self._rows(q) for q in queries]
        links = self.link_publishers(queries, found)
        out = []
        for query, rows in zip(queries, found):
            publishers = set(query.publishers).union(*(links.get(s, ()) for s in query.series))
            own = self._rows(query, publishers) or self._alias_rows(query, publishers)
            # "Name (young)" and the like are other looks: the plain entry is the character
            own = [r for r in own if not _PAREN.search(r.en)] or own
            if not own:
                if not _is_full(query):
                    out.append(Match("", ""))
                    continue
                own = [r for r in rows if not _PAREN.search(r.en)] or rows
                # namesakes from unknown works: any disagreement about the name means no name
                unanimous = len({r.hair for r in own if r.hair}) <= 1
                names = {frozenset(map(norm, _parts(r.en))) for r in own if r.en}
                hair = _majority([r.hair for r in own]) if unanimous else ""
                english = _majority([last_first(r.en) for r in own]) if len(names) == 1 else ""
            else:
                hair = _majority([r.hair for r in own])
                english = _majority([last_first(r.en) for r in own])
            out.append(Match(hair, english))
        return out


def load(path: Path) -> Acdb | None:
    """The dump at `path`, or None (after a message) if it cannot be read."""
    try:
        acdb = Acdb(read_rows(path))
    except Exception as e:
        print(f"Could not read the ACDB characters dump ({e})")
        return None
    return acdb if acdb.size else None
