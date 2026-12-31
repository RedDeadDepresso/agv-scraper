import gzip
import io
import urllib.error

import acdb
import main


def _sql(*rows):
    """A dump holding `rows` of (romji, japanese, hair code, publisher), double encoded like the real one."""
    def mangle(s):
        return "".join(bytes([b]).decode("cp1252", "replace") if b not in (0x81, 0x8d, 0x8f, 0x90, 0x9d)
                       else chr(b) for b in s.encode("utf-8")).replace("\\", "\\\\").replace("'", "\\'")
    tuples = []
    for i, (en, ja, hair, publisher) in enumerate(rows):
        v = ["0"] * 37
        v[0], v[2], v[17] = str(i), str(hair), str(publisher)
        v[15], v[16] = f"'{mangle(en)}'", f"'{mangle(ja)}'"
        tuples.append("(" + ",".join(v) + ")")
    return f"INSERT INTO `characters` VALUES {','.join(tuples)};\n"


def _load(tmp_path, *rows):
    path = tmp_path / acdb.FILE_NAME
    path.write_bytes(gzip.compress(_sql(*rows).encode("utf-8")))
    return acdb.load(path)


def test_read_rows_fixes_encoding_and_escapes(tmp_path):
    path = tmp_path / acdb.FILE_NAME
    path.write_bytes(gzip.compress(_sql(("Taichi's Father", "遠坂凛（とおさか りん）", 4, 7),
                                        ("Nobody", "", 20, 7)).encode("utf-8")))
    first, second = acdb.read_rows(path)
    assert first == acdb.Row("Taichi's Father", "遠坂凛（とおさか りん）", "brown", 7)
    assert second.hair == ""


def test_series_tells_namesakes_apart(tmp_path):
    data = _load(tmp_path,
                 ("Rin Tohsaka", "遠坂凛", 4, 1), ("Shirou Emiya", "衛宮士郎", 7, 1),
                 ("Sakura Matou", "間桐桜", 8, 1), ("Saber", "セイバー", 2, 1),
                 ("Saber", "セイバー", 3, 2))
    queries = [acdb.Query("遠坂, 凛", "", (0,)), acdb.Query("衛宮, 士郎", "", (0,)),
               acdb.Query("間桐, 桜", "", (0,)), acdb.Query("セイバー", "", (0,)),
               acdb.Query("セイバー", "", (5,))]
    got = data.match(queries)
    assert got[0] == acdb.Match("brown", "Tohsaka, Rin")
    assert got[3] == acdb.Match("blonde", "Saber")      # the Saber of the same work
    assert got[4] == acdb.Match("", "")                 # a short name from an unknown work


def test_alias_is_used_only_inside_the_series(tmp_path):
    data = _load(tmp_path, ("Asuna Yuuki", "結城 明日奈", 7, 1), ("Kirito", "キリト", 1, 1),
                 ("Leafa", "リーファ", 2, 1))
    queries = [acdb.Query("キリト", "", (0,)), acdb.Query("リーファ", "", (0,)),
               acdb.Query("アスナ / 結城明日奈", "", (0,))]
    assert data.match(queries)[2].hair == "orange"


def test_apply_acdb_fills_missing_english_and_hair(tmp_path):
    data = _load(tmp_path, ("Rin Tohsaka", "遠坂凛", 4, 1))
    index = {"langs": ["en_us", "ja_jp"], "series": [["Fate", "Fate"]],
             "chars": [[["", "遠坂, 凛"], [0], 3, 2, 3]], "names": {"遠坂凛": [0]}}
    main.apply_acdb(index, data)
    assert index["chars"][0] == [["Tohsaka, Rin", "遠坂, 凛"], [0], 3, 2, 3]
    assert index["hair"] == {"0": "brown"}
    assert index["names"]["rintohsaka"] == [0] and index["names"]["tohsakarin"] == [0]


def test_update_sends_validators_and_keeps_the_file_on_304(tmp_path, monkeypatch):
    seen = []

    class Response(io.BytesIO):
        headers = {"ETag": '"abc"', "Last-Modified": "Mon, 01 Jan 2026 00:00:00 GMT"}

    def urlopen(request, timeout):
        seen.append(request)
        if len(seen) == 1:
            return Response(gzip.compress(_sql(("A", "", 1, 1)).encode()))
        raise urllib.error.HTTPError(request.full_url, 304, "Not Modified", {}, None)

    monkeypatch.setattr(acdb.urllib.request, "urlopen", urlopen)
    path = acdb.update(tmp_path)
    before = path.read_bytes()
    assert acdb.update(tmp_path) == path and path.read_bytes() == before
    assert seen[1].get_header("If-none-match") == '"abc"'
    assert seen[1].get_header("If-modified-since") == "Mon, 01 Jan 2026 00:00:00 GMT"


def test_update_rejects_a_page_that_is_not_the_dump(tmp_path, monkeypatch):
    monkeypatch.setattr(acdb.urllib.request, "urlopen", lambda r, timeout: io.BytesIO(b"<html>"))
    assert acdb.update(tmp_path) is None
    assert not list(tmp_path.iterdir())


def test_english_name_is_tried_within_the_publishers():
    data = acdb.Acdb([acdb.Row("Aria", "アリア", "blue", 1), acdb.Row("Aria", "", "pink", 2)])
    assert data.match([acdb.Query("アリア", "Aria", (), publishers=(2,))])[0].hair == "pink"
