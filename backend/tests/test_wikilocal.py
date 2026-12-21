"""Local Wikipedia copy: building, searching, reading pages, and use by the detector."""
import sqlite3

import pytest

import build_wikipedia_index as builder
import detector
import wikilocal

PAGES = [
    (7955, "https://en.wikipedia.org/wiki/DNA", "DNA",
     "Deoxyribonucleic acid (DNA) is a polymer composed of two polynucleotide chains that coil around "
     "each other to form a double helix. " * 3 + "History\nThe structure of DNA was identified by James "
     "Watson and Francis Crick in 1953."),
    (19331, "https://en.wikipedia.org/wiki/Mars", "Mars",
     "Mars is the fourth planet from the Sun. It has two small moons, Phobos and Deimos, which are "
     "thought to be captured asteroids. " * 3),
    (736, "https://en.wikipedia.org/wiki/Albert_Einstein", "Albert Einstein",
     "Albert Einstein ( ; ; 14 March 1879 – 18 April 1955) was a German-born theoretical physicist "
     "known for the theory of relativity. " * 3),
    (1, "https://en.wikipedia.org/wiki/Mars_(disambiguation)", "Mars (disambiguation)", "Mars may refer to " * 30),
    (2, "https://en.wikipedia.org/wiki/Stub", "Stub", "Too short."),
]


def build(path, complete=True):
    db = sqlite3.connect(path)
    db.executescript(builder.SCHEMA)
    with db:
        kept = builder.add_pages(db, PAGES)
        db.execute("INSERT OR REPLACE INTO meta VALUES ('complete', ?)", ("1" if complete else "0",))
        db.execute("INSERT OR REPLACE INTO meta VALUES ('pages', ?)", (str(kept),))
    db.close()
    return kept


@pytest.fixture
def local(tmp_path):
    path = tmp_path / "enwiki.sqlite"
    assert build(path) == 3  # disambiguation and stub pages are skipped
    return wikilocal.LocalWikipedia(path)


def test_search_puts_the_exact_title_first(local):
    assert local.search("Mars")[0] == ("Mars", "https://en.wikipedia.org/wiki/Mars", "19331")
    assert local.search("dna")[0][0] == "DNA"


def test_search_ranks_by_words_in_title_and_intro(local):
    assert local.search("moons Phobos Deimos")[0][0] == "Mars"
    assert local.search("double helix polynucleotide")[0][0] == "DNA"
    # No page has every word: falls back to pages with any of them.
    assert local.search("Einstein Phobos Watson")
    assert local.search("the of and") == ()


def test_page_text_is_decompressed_and_tidied(local):
    page_id, title, url, text = local.page("736")
    assert (page_id, title) == ("736", "Albert Einstein")
    assert text.startswith("Albert Einstein (14 March 1879")
    assert local.page("999999") is None and local.page("not-a-number") is None


def test_get_uses_only_finished_copies_unless_asked(tmp_path, monkeypatch):
    path = tmp_path / "partial.sqlite"
    build(path, complete=False)
    monkeypatch.setenv("WIKIPEDIA_LOCAL_PATH", str(path))
    for setting, expected in (("1", False), ("partial", True), ("0", False)):
        monkeypatch.setenv("WIKIPEDIA_LOCAL", setting)
        wikilocal.reset()
        assert (real_get() is not None) is expected
    wikilocal.reset()


real_get = wikilocal.get  # conftest replaces wikilocal.get during tests


def test_detector_reads_local_copy_without_network(local, monkeypatch):
    monkeypatch.setattr(wikilocal, "get", lambda: local)
    monkeypatch.setattr(detector, "_wikipedia_get", lambda *a, **k: pytest.fail("network used"))
    detector._cached_wikipedia_search.cache_clear()
    detector._cached_wikipedia_page_extract.cache_clear()
    assert detector._cached_wikipedia_search("DNA")[0][0] == "DNA"
    page_id, title, _, text = detector._cached_wikipedia_page_extract("7955")
    assert title == "DNA" and "1953" in text
    detector._cached_wikipedia_search.cache_clear()
    detector._cached_wikipedia_page_extract.cache_clear()


def test_online_fallback_and_offline_mode(local, monkeypatch):
    monkeypatch.setattr(wikilocal, "get", lambda: local)
    online = {"query": {"search": [{"title": "Jupiter", "pageid": 38930}]}}
    monkeypatch.setattr(detector, "_wikipedia_get", lambda *a, **k: online)
    detector._cached_wikipedia_search.cache_clear()
    # Not in the local copy: the online API is asked.
    assert detector._cached_wikipedia_search("zzqx vvqk")[0][0] == "Jupiter"
    monkeypatch.setattr(detector, "WIKIPEDIA_ONLINE", False)
    detector._cached_wikipedia_search.cache_clear()
    detector._cached_wikipedia_page_extract.cache_clear()
    assert detector._cached_wikipedia_search("zzqx qqzv") == ()
    assert detector._cached_wikipedia_page_extract("38930") is None
    detector._cached_wikipedia_search.cache_clear()
    detector._cached_wikipedia_page_extract.cache_clear()


def test_has_title(local):
    assert local.has_title("albert einstein") and local.has_title("DNA")
    assert not local.has_title("Jupiter")


def test_very_common_words_are_left_out_of_searches(local, monkeypatch):
    # Tiny thresholds stand in for the full copy's: words in 2+ of the 3 test pages count as common
    # and are dropped, so the search still finds the page with all the rare words.
    monkeypatch.setattr(wikilocal, "COMMON_TERM", 2)
    monkeypatch.setattr(wikilocal, "RARE_TERM", 2)
    local._local.__dict__.pop("doc_counts", None)
    assert local.search("Einstein theory relativity physicist")[0][0] == "Albert Einstein"


def test_missing_big_article_is_looked_up_online(local, monkeypatch):
    # The free dump lacks some big articles (Jupiter, India, DNA ...): the subject is fetched online.
    monkeypatch.setattr(wikilocal, "get", lambda: local)
    online = {"query": {"search": [{"title": "Jupiter", "pageid": 38930}]}}
    monkeypatch.setattr(detector, "_wikipedia_get", lambda *a, **k: online)
    detector._cached_wikipedia_search.cache_clear()
    assert local.search("Jupiter") == () or local.search("Jupiter")[0][0] != "Jupiter"
    assert detector._cached_wikipedia_search("Jupiter")[0][0] == "Jupiter"
    # A subject the copy has stays local.
    monkeypatch.setattr(detector, "_wikipedia_get", lambda *a, **k: pytest.fail("went online"))
    detector._cached_wikipedia_search.cache_clear()
    assert detector._cached_wikipedia_search("Mars")[0][0] == "Mars"
    detector._cached_wikipedia_search.cache_clear()
