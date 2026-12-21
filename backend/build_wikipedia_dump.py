"""Build the local Wikipedia copy from Wikimedia's official dump (complete and current).

    python build_wikipedia_dump.py                 # latest finished English dump
    python build_wikipedia_dump.py --dump 20261201 --parts 1 --limit-mb 20   # quick test

The official "pages-articles-multistream" dump has every article (about 6.8 million) in
Wikipedia's own markup, split into ~70 parts. Each part is streamed: downloaded,
decompressed, parsed and converted to plain text on the fly, so the ~27 GB of downloads
are never stored. Parts are saved one transaction each, so an interrupted build resumes
at the next unfinished part. Needs `mwparserfromhell` (build only).

The result has the same format as build_wikipedia_index.py (wikilocal.py reads both).
"""
import argparse
import bz2
import io
import json
import multiprocessing
import re
import shutil
import sqlite3
import sys
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote
from xml.etree.ElementTree import iterparse

import httpx

import build_wikipedia_index as base
import wikilocal

DUMPS = "https://dumps.wikimedia.org"
USER_AGENT = "VerifyAI/1.0 (local Wikipedia copy for claim verification; student research project)"
DOWNLOADS = 2          # Wikimedia asks for at most 2-3 parallel connections
WORKERS = 6            # conversion processes
BATCH = 200            # pages per conversion job
MAX_WIKITEXT = 70_000   # long articles: the opening part holds what we keep anyway (4x faster)
MIN_FREE_GB = 3

_REDIRECT = re.compile(r"^\s*#redirect", re.I)
# References are about a third of the markup; removing them with a pattern first makes the
# (slow) full parse much cheaper.
_REFS = re.compile(r"<ref[^>/]*/>|<ref[^>]*>.*?</ref>|<!--.*?-->", re.S | re.I)
_DISAMBIGUATION = re.compile(
    r"\{\{\s*(?:disambiguation|disambig|dab|hndis|geodis|numberdis|letter-numbercombdisambig|"
    r"mil-unit-dis|hospitaldis|school disambiguation|roaddis|shipindex)\b", re.I)
_DROP_TAGS = {"ref", "references", "gallery", "imagemap", "timeline", "math", "chem", "score",
              "syntaxhighlight", "source", "graph", "mapframe", "templatedata", "table", "noinclude"}
_DROP_LINK_PREFIX = re.compile(r"^\s*:?\s*(?:file|image|category|media|wikt|wiktionary|[a-z]{2,3}(?:-[a-z]+)?)\s*:", re.I)
_END_SECTIONS = re.compile(
    r"^(?:see also|references|notes|footnotes|citations|sources|bibliography|further reading|"
    r"external links|notes and references|works cited|explanatory notes)$", re.I)
_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December"]


# ---------------------------------------------------------------- wikitext -> text

def _param(template, name, default=""):
    try:
        return str(template.get(name).value).strip()
    except ValueError:
        return default


def _date_text(template):
    """{{birth date|1879|3|14}} -> 14 March 1879 (positional year, month, day)."""
    values = [str(param.value).strip() for param in template.params if not param.showkey]
    try:
        year = int(values[0])
        month = int(values[1]) if len(values) > 1 and values[1] else 0
        day = int(values[2]) if len(values) > 2 and values[2] else 0
    except (ValueError, IndexError):
        return ""
    if 1 <= month <= 12 and day:
        return f"{day} {_MONTHS[month - 1]} {year}"
    if 1 <= month <= 12:
        return f"{_MONTHS[month - 1]} {year}"
    return str(year)


def _template_text(template):
    """Text for the few templates that carry article text; everything else is dropped."""
    name = str(template.name).strip().lower().replace("_", " ")
    positional = [str(param.value).strip() for param in template.params if not param.showkey]
    if name in ("convert", "cvt") and len(positional) >= 2:
        value, unit = positional[0], positional[1]
        if len(positional) >= 3 and positional[1] in ("-", "to", "and", "–", "or"):
            value, unit = f"{positional[0]} {positional[1]} {positional[2]}", positional[3] if len(positional) > 3 else ""
        return f"{value} {unit}".strip()
    if name in ("lang", "langx", "transl", "transliteration", "lang-fr", "native name") and positional:
        return positional[-1]
    if name.startswith("lang-") and positional:
        return positional[0]
    if name in ("nowrap", "small", "smaller", "big", "nobold", "noitalic", "nobr", "nowr", "em",
                "strong", "var", "mvar", "math", "abbr", "sic", "sub", "sup") and positional:
        return positional[0]
    if name in ("birth date", "birth date and age", "death date", "death date and age", "start date",
                "end date", "start date and age", "dob", "film date", "date"):
        return _date_text(template)
    if name in ("circa", "c."):
        return "c. " + (positional[0] if positional else "")
    if name in ("ndash", "snd", "spaced ndash", "–"):
        return " – "
    if name in ("mdash", "spaced en dash"):
        return " — "
    if name in ("as of",) and positional:
        return "As of " + " ".join(positional[:1])
    if name in ("frac",) and positional:
        return "/".join(positional)
    if name in ("val",) and positional:
        unit = _param(template, "u")
        return f"{positional[0]} {unit}".strip()
    if name in ("ill", "interlanguage link") and positional:
        return positional[0]
    return ""


def wikitext_to_text(wikitext, parse=None):
    """Plain article text: prose and headings, without references, tables, files, infoboxes
    and the closing sections (See also, References, External links ...)."""
    if parse is None:
        import mwparserfromhell
        parse = mwparserfromhell.parse
    code = parse(_REFS.sub("", wikitext)[:MAX_WIKITEXT])
    for node in code.filter_comments(recursive=True):
        _remove(code, node)
    for tag in code.filter_tags(recursive=True):
        if str(tag.tag).strip().lower() in _DROP_TAGS:
            _remove(code, tag)
    for link in code.filter_wikilinks(recursive=True):
        if _DROP_LINK_PREFIX.match(str(link.title)):
            _remove(code, link)
    for template in code.filter_templates(recursive=False):
        try:
            code.replace(template, _template_text(template))
        except ValueError:
            pass
    text = code.strip_code(normalize=True, collapse=True, keep_template_params=False)
    return _tidy(text)


def _remove(code, node):
    try:
        code.remove(node)
    except ValueError:
        pass


def _tidy(text):
    lines = []
    for line in text.split("\n"):
        line = re.sub(r"[ \t ]+", " ", line).strip()
        line = re.sub(r"\(\s*(?:[;,]\s*)+", "(", line)
        line = re.sub(r"\(\s*\)", "", line)
        line = re.sub(r"\s+([,.;:])", r"\1", line)
        line = line.strip(" |")
        if not line or re.fullmatch(r"[\W\d_]+|thumb|right|left|upright", line):
            continue
        heading = line.strip("= ").strip()
        if line.startswith("=") and _END_SECTIONS.match(heading):
            break
        if line.startswith("="):
            line = heading
        elif _END_SECTIONS.match(line):
            break  # strip_code may already have removed the "==" around the heading
        lines.append(line)
    return "\n".join(lines)


# ---------------------------------------------------------------- conversion jobs

_parse = None


def _worker_init():
    global _parse
    import mwparserfromhell
    _parse = mwparserfromhell.parse


def convert_batch(pages):
    """[(id, title, wikitext)] -> [(id, title, title_key, url, compressed body, lead)]."""
    rows = []
    for page_id, title, wikitext in pages:
        try:
            text = wikitext_to_text(wikitext, _parse)
        except Exception:  # noqa: BLE001 - one odd page must not stop the build
            continue
        if len(text) < base.MIN_CHARS:
            continue
        body = text[: wikilocal.MAX_BODY_CHARS]
        url = "https://en.wikipedia.org/wiki/" + quote(title.replace(" ", "_"), safe="()_,'-.:!")
        rows.append((page_id, title, wikilocal.title_key(title), url,
                     zlib.compress(body.encode(), 6), body[: wikilocal.LEAD_CHARS]))
    return rows


# ---------------------------------------------------------------- streaming a part

class _BZ2Stream(io.RawIOBase):
    """File-like view of a multistream .bz2 download, decompressed as it arrives."""

    def __init__(self, chunks, limit_bytes=None):
        self._chunks = chunks
        self._decompressor = bz2.BZ2Decompressor()
        self._buffer = b""
        self._read = 0
        self._limit = limit_bytes

    def readable(self):
        return True

    def readinto(self, target):
        while not self._buffer:
            if self._limit is not None and self._read >= self._limit:
                return 0
            try:
                chunk = next(self._chunks)
            except StopIteration:
                return 0
            self._read += len(chunk)
            while chunk:
                if self._decompressor.eof:  # next stream of the multistream file
                    self._decompressor = bz2.BZ2Decompressor()
                self._buffer += self._decompressor.decompress(chunk)
                chunk = self._decompressor.unused_data if self._decompressor.eof else b""
        size = min(len(target), len(self._buffer))
        target[:size] = self._buffer[:size]
        self._buffer = self._buffer[size:]
        return size


def _pages(stream):
    """(id, title, wikitext) for every article (namespace 0, not a redirect or disambiguation)."""
    namespace = ""
    root = None
    try:
        for event, element in iterparse(stream, events=("start", "end")):
            if root is None and event == "start":
                root = element
                namespace = element.tag.split("}")[0] + "}" if element.tag.startswith("{") else ""
                continue
            if event != "end" or element.tag != f"{namespace}page":
                continue
            if element.findtext(f"{namespace}ns") == "0" and element.find(f"{namespace}redirect") is None:
                title = element.findtext(f"{namespace}title") or ""
                page_id = element.findtext(f"{namespace}id")
                text = element.findtext(f"{namespace}revision/{namespace}text") or ""
                if (page_id and title and not _REDIRECT.match(text) and not title.endswith("(disambiguation)")
                        and not _DISAMBIGUATION.search(text[-3000:] + text[:600])):
                    yield int(page_id), title, text
            element.clear()
            root.clear()
    except SyntaxError:
        return  # a test run stopped mid-file (--limit-mb)


def process_part(name, url, pool, limit_mb=None, log=print):
    """Stream one dump part and return its converted rows (nothing is written yet)."""
    rows, batch, jobs = [], [], []
    started = time.time()
    with httpx.stream("GET", url, headers={"User-Agent": USER_AGENT}, timeout=60,
                      follow_redirects=True) as response:
        response.raise_for_status()
        stream = io.BufferedReader(_BZ2Stream(response.iter_bytes(1 << 20),
                                              limit_mb * 1_000_000 if limit_mb else None), 1 << 20)
        for page in _pages(stream):
            batch.append(page)
            if len(batch) >= BATCH:
                jobs.append(pool.apply_async(convert_batch, (batch,)))
                batch = []
            while len(jobs) > WORKERS * 4:   # keep memory bounded
                rows.extend(jobs.pop(0).get())
    if batch:
        jobs.append(pool.apply_async(convert_batch, (batch,)))
    for job in jobs:
        rows.extend(job.get())
    log(f"  {name}: {len(rows):,} articles converted in {time.time() - started:.0f}s")
    return rows


# ---------------------------------------------------------------- building

def dump_parts(dump):
    status = httpx.get(f"{DUMPS}/enwiki/{dump}/dumpstatus.json", headers={"User-Agent": USER_AGENT},
                       timeout=30).json()
    job = status["jobs"]["articlesmultistreamdump"]
    if job["status"] != "done":
        raise SystemExit(f"Dump {dump} is not finished yet ({job['status']}).")
    parts = [(name, DUMPS + info["url"]) for name, info in job["files"].items()
             if "pages-articles-multistream" in name and name.endswith(".bz2")
             and "-index" not in name and re.search(r"multistream\d+\.xml-p\d+p\d+\.bz2$", name)]
    return sorted(parts, key=lambda part: int(re.search(r"-p(\d+)p", part[0]).group(1)))


def latest_dump():
    page = httpx.get(f"{DUMPS}/enwiki/", headers={"User-Agent": USER_AGENT}, timeout=30).text
    for dump in sorted(set(re.findall(r'href="(\d{8})/"', page)), reverse=True):
        try:
            dump_parts(dump)
            return dump
        except (SystemExit, KeyError, ValueError, httpx.HTTPError):
            continue
    raise SystemExit("No finished English Wikipedia dump found.")


def write_part(db, name, rows):
    with db:
        db.executemany("INSERT OR REPLACE INTO pages VALUES (?, ?, ?, ?, ?)",
                       [(page_id, title, key, url, body) for page_id, title, key, url, body, _ in rows])
        db.executemany("INSERT INTO search(rowid, title, lead) VALUES (?, ?, ?)",
                       [(page_id, title, lead) for page_id, title, _, _, _, lead in rows])
        db.execute("INSERT OR REPLACE INTO shards VALUES (?, ?, ?)", (name, len(rows), time.time()))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=wikilocal.DEFAULT_PATH)
    parser.add_argument("--dump", help="dump date such as 20261201 (default: latest finished)")
    parser.add_argument("--parts", type=int, help="only the first N parts (testing)")
    parser.add_argument("--limit-mb", type=int, help="only the first N MB of each part (testing)")
    args = parser.parse_args()

    dump = args.dump or latest_dump()
    parts = dump_parts(dump)[: args.parts] if args.parts else dump_parts(dump)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(args.out, check_same_thread=False)
    db.executescript(base.SCHEMA)
    db.execute("PRAGMA journal_mode=WAL")
    snapshot = f"{dump}.en"
    old = db.execute("SELECT value FROM meta WHERE key='snapshot'").fetchone()
    if old and old[0] != snapshot:
        raise SystemExit(f"{args.out} holds snapshot {old[0]}; delete it before building {snapshot}.")
    with db:
        db.execute("INSERT OR REPLACE INTO meta VALUES ('snapshot', ?)", (snapshot,))
        db.execute("INSERT OR REPLACE INTO meta VALUES ('complete', '0')")
        db.execute("INSERT OR REPLACE INTO meta VALUES ('source', 'dumps.wikimedia.org pages-articles-multistream')")
    done = {row[0] for row in db.execute("SELECT name FROM shards")}
    todo = [part for part in parts if part[0] not in done]
    print(f"Wikipedia dump {dump}: {len(parts)} parts, {len(done)} already built, {len(todo)} to go", flush=True)

    write_lock = threading.Lock()
    stop = threading.Event()

    def build(part):
        name, url = part
        if stop.is_set():
            return
        if shutil.disk_usage(args.out.parent).free < MIN_FREE_GB * 1e9:
            stop.set()
            print("Stopping: less than 3 GB of disk left.", flush=True)
            return
        for attempt in range(3):
            try:
                rows = process_part(name, url, pool, args.limit_mb, log=lambda m: print(m, flush=True))
                break
            except (httpx.HTTPError, OSError, EOFError) as error:
                print(f"  {name}: {type(error).__name__}, retrying ({attempt + 1}/3)", flush=True)
                time.sleep(30 * (attempt + 1))
        else:
            print(f"  {name}: failed; run the builder again to retry it", flush=True)
            return
        with write_lock:
            write_part(db, name, rows)
            built = db.execute("SELECT count(*), sum(pages) FROM shards").fetchone()
            print(f"[{built[0]}/{len(parts)}] {name} saved; {built[1]:,} articles so far", flush=True)

    with multiprocessing.get_context("spawn").Pool(WORKERS, initializer=_worker_init) as pool:
        with ThreadPoolExecutor(max_workers=DOWNLOADS) as downloads:
            list(downloads.map(build, todo))

    built = db.execute("SELECT count(*), coalesce(sum(pages), 0) FROM shards").fetchone()
    if built[0] == len(parts) and not args.limit_mb:
        print("Optimizing the search index...", flush=True)
        with db:
            db.execute("INSERT INTO search(search) VALUES ('optimize')")
            db.execute("INSERT OR REPLACE INTO meta VALUES ('pages', ?)", (str(built[1]),))
            db.execute("INSERT OR REPLACE INTO meta VALUES ('complete', '1')")
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db.execute("PRAGMA journal_mode=DELETE")
        print(f"Done: {built[1]:,} articles, {args.out.stat().st_size / 1e9:.1f} GB, complete=True")
    else:
        with db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('pages', ?)", (str(built[1]),))
        print(f"Stopped with {built[0]}/{len(parts)} parts ({built[1]:,} articles); run again to continue.")
    db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
