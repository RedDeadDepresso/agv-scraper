# agv-scraper

Builds the character / series index that KKAFIO uses to give the LLM name and series hints in
**Group Characters** and **Rename Characters**. The data comes from the
[Bangumi Archive](https://github.com/bangumi/Archive).

```
python main.py
```

No arguments. Install the dependencies first with `pip install -r requirements.txt`
(`bgm-tv-wiki` for the infoboxes; `OpenCC` is optional, for Traditional Chinese). The script

1. fetches the Archive's [`aux/latest.json`](https://raw.githubusercontent.com/bangumi/Archive/refs/heads/master/aux/latest.json).
   If it is the same as `cache/latest.json` the download is skipped; otherwise it
   downloads the release zip, verifies its sha256, extracts only `subject.jsonlines`,
   `subject-characters.jsonlines` and `character.jsonlines` into `cache/`, deletes the zip and
   saves `cache/latest.json`;
2. keeps the animation and games tagged `visual novel`, `japan` or `jrpg` (`TAGS` in `main.py`),
   plus, whatever their tags, the gacha games of the gacha-scraper's
   [`config/series.json`](https://raw.githubusercontent.com/RedDeadDepresso/gacha-scraper/refs/heads/main/config/series.json).
   The characters listed in its
   [`data/bangumi_ids.json`](https://raw.githubusercontent.com/RedDeadDepresso/gacha-scraper/refs/heads/main/data/bangumi_ids.json)
   are left out, so only the other characters of those games (NPCs, ...) are indexed, under the
   titles of `series.json` (both files are fetched every run, not saved);
3. gives each of their characters the earliest released of those subjects as its series (the
   subject's `date`, then the lowest id), so a game wins over its anime adaptation;
4. reads the Japanese, Chinese and English names and aliases of the series and the characters
   (wiki infoboxes are parsed with [`bgm-tv-wiki`](https://pypi.org/project/bgm-tv-wiki/)).
   An anime whose bangumi-data entry lists a MyAnimeList id (`sites`, `mal`) gets the `english_title`
   of that anime from the [mal-anime-data](https://github.com/personalaccount5-oss/mal-anime-data)
   catalog (`mal_catalog.db.gz`, an SQLite database of every MAL anime, saved as `cache/mal_catalog.db`;
   downloaded again only when its ETag differs from `cache/mal_catalog_etag.txt`). MAL's spelling replaces
   Bangumi's, which stays an alias; if the id or the MAL title is missing, or the catalog is unavailable,
   the next rule applies. Otherwise a series Bangumi has no English title for gets one from
   [bangumi-data](https://github.com/bangumi-data/bangumi-data): the entry of its
   [`dist/data.json`](https://raw.githubusercontent.com/bangumi-data/bangumi-data/refs/heads/master/dist/data.json)
   that lists the series' Bangumi subject id (`sites`), or else the one whose original title
   equals the series' Japanese title. bangumi-data only lists anime, so games are left out of this step. `cache/data.json` is downloaded again
   only when its ETag differs from the one saved in `cache/bangumi_data_etag.txt`
   (the request is conditional, the server answers 304 when nothing changed) or the file is missing;
5. gives the characters Bangumi has no English name for one from the
   [MyAnimeList characters dataset](https://www.kaggle.com/datasets/syahrulapriansyah2/anime-characters):
   a row whose `alternate_name` (Japanese) equals the character's Japanese name provides the
   `name` ("Last, First"). Japanese names that several rows share with different English names are
   not used. The archive is downloaded only if `cache/mal_characters_detailed.csv` is missing; only
   that csv is extracted and the archive is deleted;
6. downloads the [Anime Characters Database](https://www.animecharactersdatabase.com) dump
   ([`characters.sql.gz`](https://www.animecharactersdatabase.com/hosted/characters.sql.gz), kept in `cache/`;
   the request is conditional on its ETag / Last-Modified, so an unchanged file is not downloaded
   again) and takes from it each character's hair colour, and an English name for those still without
   one (looked up by the Japanese name). Series get their ACDB ids from
   [`anime-titles-dump.txt`](https://ami.animecharactersdatabase.com/anime-titles-dump.txt) (matched by
   title) or a gacha game's `acdb_ids`. The character dump has no series names, so its numeric `publisher`
   (the source work) is linked to a series by the characters they share, which tells namesakes apart;
   see `acdb.py`. Without the dump the index is built without these;
7. appends the VTubers: the `vtuber` entries of the
   [VTuber database](https://vdb.vtbs.moe/json/list.json) (fetched every run, not saved; `group`,
   `fan` and `misc` entries are skipped) come after all the other characters, all in one series,
   `VTubers`, with score 0 because the database has no popularity. The database has no birthdays
   either: they come from [Amatsukaze](https://amatsukaze.rl404.com) (`cache/amatsukaze_vtubers.json`,
   `id`, `name` and `birthday` of every VTuber, newest debut first). The first run fetches the whole
   list, later runs only the pages up to the first VTuber already saved. A VTuber with an English
   name gets the birthday of the Amatsukaze VTuber with the same `name` (compared with `norm()`);
8. writes `indices/agv.json` and `indices/agv_series.json` (see below); a character whose Bangumi infobox has a readable birthday (`生日`,
   e.g. `9月28日`, `9/28` or `2000-09-28`; the year is ignored) gets its month and day appended to its entry.

The format is described at the top of `main.py`.

## Series-only index

`indices/agv_series.json` is the same index without `chars` and `names`
(`{"version", "langs", "series", "scores", "aliases"}`; no `hair` either). `scores` has one number per series, its popularity: the summed score of its characters. A gacha
game gets the highest score of all, as its playable characters are not in the index. The gacha games
of `config/series.json` are merged into it: one that already is a series of `agv.json` keeps its
index, the others are appended after the Bangumi series, so the other indices do not change. Its
titles fill the languages of `langs`, and its `game`, titles and `aliases` become `aliases` keys.
If a name clashes with a Bangumi series, the gacha game wins.

## Published file

`.github/workflows/deploy.yml` runs the tests and `python main.py`, then deploys `indices/` to
GitHub Pages. It runs on the 1st of every month, on a push to `main` that changes the script, and by hand
(Actions tab → *Build index and deploy to GitHub Pages* → *Run workflow*). `cache/` is kept
between runs with `actions/cache`, so unchanged downloads are skipped. One-time setup:
**Settings → Pages → Source: GitHub Actions**.

The file is served at:

    https://reddeaddepresso.github.io/agv-scraper/indices/agv.json

`indices/` is git-ignored, so nothing needs to be committed after a run.

## Keep in sync with KKAFIO

* `"version"`: KKAFIO only accepts `"version": 1` (`INDEX_VERSION` in `kkafio/cards/agv_index.py`).
* `agv_text.py`: `norm()` / `name_parts()` produce the lookup keys and must stay identical to
  `kkafio/cards/agv_text.py`.

* `acdb.py` is identical to gacha-scraper's `scripts/acdb.py`.

## Tests

```
pip install pytest
pytest
```

The `bangumi/common` constants (subject types, infobox keys) are referenced in `main.py` comments.
