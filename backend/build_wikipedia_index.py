"""Build the local Wikipedia copy used by wikilocal.py (free, about 10 GB on disk).

Source: the Wikimedia English Wikipedia dump published on Hugging Face
(wikimedia/wikipedia, 41 parquet shards, about 11.6 GB to download). Each shard is
downloaded, indexed and deleted, so only the finished index stays on disk. Re-running
resumes after the last finished shard.

Needs `pyarrow` for building only (`pip install pyarrow`); the server does not.

  python build_wikipedia_index.py                # everything (takes a while)
  python build_wikipedia_index.py --shards 1     # quick test with the first shard
"""
import argparse
import os
import shutil
import sqlite3
import sys
import time
import zlib
from pathlib import Path

import httpx

import wikilocal

SNAPSHOT = "20231101.en"
REPO = "https://huggingface.co/datasets/wikimedia/wikipedia"
TREE_URL = f"https://huggingface.co/api/datasets/wikimedia/wikipedia/tree/main/{SNAPSHOT}"
MIN_CHARS = 200  # skip near-empty pages
SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS pages (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, title_key TEXT NOT NULL, url TEXT, body BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS pages_title_key ON pages(title_key);
CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(
    title, lead, content='', tokenize='porter unicode61 remove_diacritics 2'
);
CREATE TABLE IF NOT EXISTS shards (name TEXT PRIMARY KEY, pages INTEGER, finished REAL);
"""


def shard_names():
    response = httpx.get(TREE_URL, timeout=30, follow_redirects=True)
    response.raise_for_status()
    return sorted(item["path"].split("/")[-1] for item in response.json() if item["path"].endswith(".parquet"))


def download(name, target):
    url = f"{REPO}/resolve/main/{SNAPSHOT}/{name}"
    partial = target.with_suffix(".part")
    with httpx.stream("GET", url, timeout=120, follow_redirects=True) as response:
        response.raise_for_status()
        with partial.open("wb") as handle:
            for chunk in response.iter_bytes(1 << 20):
                handle.write(chunk)
    partial.rename(target)


def add_pages(db, rows):
    """Index (page_id, url, title, text) rows; returns how many were kept."""
    pages, search = [], []
    for page_id, url, title, text in rows:
        if not text or len(text) < MIN_CHARS or title.endswith("(disambiguation)"):
            continue
        body = text[: wikilocal.MAX_BODY_CHARS]
        pages.append((int(page_id), title, wikilocal.title_key(title), url, zlib.compress(body.encode(), 6)))
        search.append((int(page_id), title, body[: wikilocal.LEAD_CHARS]))
    db.executemany("INSERT OR REPLACE INTO pages VALUES (?, ?, ?, ?, ?)", pages)
    db.executemany("INSERT INTO search(rowid, title, lead) VALUES (?, ?, ?)", search)
    return len(pages)


def index_shard(db, path):
    import pyarrow.parquet as pq

    count = 0
    table = pq.ParquetFile(path)
    for batch in table.iter_batches(batch_size=5000, columns=["id", "url", "title", "text"]):
        rows = batch.to_pydict()
        count += add_pages(db, zip(rows["id"], rows["url"], rows["title"], rows["text"]))
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=wikilocal.DEFAULT_PATH)
    parser.add_argument("--shards", type=int, help="only the first N shards (testing)")
    args = parser.parse_args()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    work = args.out.parent / "download"
    work.mkdir(exist_ok=True)
    db = sqlite3.connect(args.out)
    db.executescript(SCHEMA)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.execute("INSERT OR REPLACE INTO meta VALUES ('snapshot', ?)", (SNAPSHOT,))
    db.execute("INSERT OR REPLACE INTO meta VALUES ('complete', '0')")
    db.commit()

    names = shard_names()
    wanted = names[: args.shards] if args.shards else names
    done = {row[0] for row in db.execute("SELECT name FROM shards")}
    print(f"{len(wanted)} shards to index ({len(done & set(wanted))} already done) into {args.out}", flush=True)
    for number, name in enumerate(wanted, 1):
        if name in done:
            continue
        free = shutil.disk_usage(args.out.parent).free
        if free < 3 * 1024**3:
            sys.exit(f"Stopping: less than 3 GB of disk space left ({free / 1024**3:.1f} GB).")
        started = time.time()
        target = work / name
        if not target.exists():
            download(name, target)
        with db:
            pages = index_shard(db, target)
            db.execute("INSERT OR REPLACE INTO shards VALUES (?, ?, ?)", (name, pages, time.time()))
        target.unlink()
        print(f"[{number}/{len(wanted)}] {name}: {pages:,} pages in {time.time() - started:.0f}s", flush=True)

    total = db.execute("SELECT count(*) FROM pages").fetchone()[0]
    finished = {row[0] for row in db.execute("SELECT name FROM shards")} >= set(names)
    with db:
        db.execute("INSERT OR REPLACE INTO meta VALUES ('pages', ?)", (str(total),))
        db.execute("INSERT OR REPLACE INTO meta VALUES ('complete', ?)", ("1" if finished else "0",))
    if finished:
        print("Optimizing the search index...", flush=True)
        db.execute("INSERT INTO search(search) VALUES ('optimize')")
        db.commit()
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.execute("PRAGMA journal_mode=DELETE")  # plain file: easy to open read-only
    db.close()
    size = os.path.getsize(args.out) / 1024**3
    print(f"Done: {total:,} pages, {size:.1f} GB, complete={finished}", flush=True)


if __name__ == "__main__":
    main()
