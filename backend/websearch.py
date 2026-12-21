"""Third evidence step: live facts and news from the open web (free sources).

Used only when Wikipedia (local copy, then online) cannot decide a claim, or when the
claim is about something that changes over time (leaders, populations, "current" ...).

  Wikidata        free, no key: live structured facts (heads of government, capitals,
                  dates of birth, positions held with start and end dates, populations).
  Google News     free RSS search, no key: recent headlines from trusted outlets.
  Brave Search    optional (BRAVE_API_KEY, free plan): general web results from trusted
                  sites; the best pages are read with article.py.

Every item is a dict like the other evidence: source, url, snippet, _title.
Only sources on TRUSTED_DOMAINS are used as evidence.
"""
import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from functools import lru_cache
from html import unescape
from urllib.parse import quote_plus, urlsplit

import httpx

import article

logger = logging.getLogger(__name__)

USER_AGENT = "VerifyAI/1.0 (evidence-based claim verification; student research project)"
TIMEOUT = 6
CACHE_SECONDS = 6 * 3600   # web results are re-fetched at most every 6 hours
MAX_NEWS = 4
MAX_WEB_PAGES = 2
BRAVE_API_KEY = os.getenv("BRAVE_API_KEY", "")

TRUSTED_DOMAINS = article.FACT_CHECK_DOMAINS | {
    # International news agencies and public broadcasters
    "reuters.com", "apnews.com", "afp.com", "bbc.com", "bbc.co.uk", "npr.org", "pbs.org", "dw.com",
    "france24.com", "aljazeera.com", "abc.net.au", "cbc.ca", "rfi.fr",
    # Established newspapers and magazines
    "theguardian.com", "nytimes.com", "washingtonpost.com", "wsj.com", "ft.com", "economist.com",
    "bloomberg.com", "cnn.com", "cbsnews.com", "nbcnews.com", "abcnews.go.com", "usatoday.com",
    "latimes.com", "independent.co.uk", "telegraph.co.uk", "time.com", "theatlantic.com", "axios.com",
    "politico.com", "politico.eu", "scmp.com", "japantimes.co.jp", "straitstimes.com",
    # India
    "thehindu.com", "indianexpress.com", "hindustantimes.com", "ndtv.com", "indiatoday.in",
    "timesofindia.indiatimes.com", "economictimes.indiatimes.com", "livemint.com",
    "business-standard.com", "deccanherald.com", "theprint.in", "scroll.in", "pib.gov.in",
    "telegraphindia.com", "thestatesman.com", "tribuneindia.com",
    # Science, health and reference
    "nature.com", "science.org", "scientificamerican.com", "newscientist.com", "britannica.com",
    "who.int", "un.org", "worldbank.org", "imf.org", "nasa.gov", "esa.int", "nih.gov", "cdc.gov",
    "noaa.gov", "isro.gov.in", "wikipedia.org",
}
# Any government or university site (gov.uk, india.gov.in, nic.in, *.edu, ac.uk/ac.in).
_TRUSTED_SUFFIXES = (".gov", ".gov.uk", ".gov.in", ".nic.in", ".edu", ".ac.uk", ".ac.in", ".gc.ca", ".gov.au", ".europa.eu")


def domain_of(url):
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


_SECOND_LEVEL = {"co", "com", "org", "net", "gov", "ac", "edu", "nic", "news"}


def site_key(domain):
    """The organisation behind a domain: bbc.co.uk and bbc.com -> "bbc"."""
    labels = [label for label in domain.lower().split(".") if label]
    if labels and labels[0] == "www":
        labels = labels[1:]
    if len(labels) >= 3 and labels[-2] in _SECOND_LEVEL and len(labels[-1]) == 2:
        return labels[-3]
    return labels[-2] if len(labels) >= 2 else (labels[0] if labels else "")


def same_site(domain, other):
    return bool(domain and other) and site_key(domain) == site_key(other)


def is_trusted(domain):
    domain = domain.lower()
    if domain.startswith("www."):
        domain = domain[4:]
    return (
        any(domain == item or domain.endswith("." + item) for item in TRUSTED_DOMAINS)
        or domain.endswith(_TRUSTED_SUFFIXES)
        or domain in {suffix.lstrip(".") for suffix in _TRUSTED_SUFFIXES}
    )


def _time_bucket():
    return int(time.time() // CACHE_SECONDS)


def _get(url, **kwargs):
    headers = {"User-Agent": USER_AGENT, **kwargs.pop("headers", {})}
    response = httpx.get(url, headers=headers, timeout=TIMEOUT, follow_redirects=True, **kwargs)
    response.raise_for_status()
    return response


# ---------------------------------------------------------------- Wikidata

WIKIDATA_API = "https://www.wikidata.org/w/api.php"
# Properties turned into plain sentences: (property, phrase). "{s}" = subject, "{v}" = value.
WIKIDATA_FACTS = [
    ("P6", "The head of government (such as the prime minister) of {s} is {v}"),
    ("P35", "The head of state (such as the president or monarch) of {s} is {v}"),
    ("P36", "The capital of {s} is {v}"),
    ("P38", "The currency of {s} is {v}"),
    ("P37", "An official language of {s} is {v}"),
    ("P1082", "The population of {s} is {v}"),
    ("P17", "{s} is in the country {v}"),
    ("P30", "{s} is on the continent of {v}"),
    ("P569", "{s} was born on {v}"),
    ("P570", "{s} died on {v}"),
    ("P19", "{s} was born in {v}"),
    ("P20", "{s} died in {v}"),
    ("P27", "{s} is a citizen of {v}"),
    ("P106", "{s} is a {v} by occupation"),
    ("P26", "{s} is or was married to {v}"),
    ("P169", "The chief executive officer of {s} is {v}"),
    ("P488", "The chairperson of {s} is {v}"),
    ("P112", "{s} was founded by {v}"),
    ("P571", "{s} was founded or created on {v}"),
    ("P159", "The headquarters of {s} is in {v}"),
    ("P131", "{s} is located in {v}"),
    ("P2044", "The elevation of {s} is {v}"),
    ("P2048", "The height of {s} is {v}"),
    ("P2046", "The area of {s} is {v}"),
    ("P54", "{s} plays or played for {v}"),
    ("P102", "{s} is a member of the political party {v}"),
    ("P39", "{s} held the position of {v}"),
]
_UNITS = {"Q11573": "metres", "Q828224": "kilometres", "Q712226": "square kilometres", "Q174728": "centimetres"}


# Wikidata shares Wikimedia's rate limits. Answers are kept in a disk cache (they survive a
# restart), requests are spaced out, and after HTTP 429 we wait only as long as Wikidata asks.
_wikidata_slots = threading.BoundedSemaphore(2)
_wikidata_pace = threading.Lock()
_wikidata_last = 0.0
_wikidata_down_until = 0.0
WIKIDATA_MIN_GAP = 0.2          # seconds between request starts
WIKIDATA_COOLDOWN = 30          # after 403 / 5xx, or 429 without Retry-After
WIKIDATA_MAX_COOLDOWN = 60


class _DiskCache:
    """Small SQLite cache of JSON API responses."""

    def __init__(self, path, ttl):
        import sqlite3
        from pathlib import Path

        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.ttl = ttl
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS responses (key TEXT PRIMARY KEY, saved REAL, body TEXT)")
        self.db.commit()

    def get(self, key):
        with self.lock:
            row = self.db.execute("SELECT saved, body FROM responses WHERE key = ?", (key,)).fetchone()
        if row and time.time() - row[0] < self.ttl:
            return json.loads(row[1])
        return None

    def put(self, key, value):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO responses VALUES (?, ?, ?)", (key, time.time(), json.dumps(value)))
            self.db.commit()


def _open_wikidata_cache():
    from pathlib import Path

    path = os.getenv("WIKIDATA_CACHE", str(Path(__file__).parent / ".cache" / "wikidata.sqlite"))
    if not path or path == "0":
        return None
    try:
        return _DiskCache(path, float(os.getenv("WIKIDATA_CACHE_TTL", 86400)))
    except Exception:  # noqa: BLE001 - the cache is optional
        logger.exception("Wikidata cache unavailable")
        return None


_wikidata_cache = _open_wikidata_cache()


def _retry_after(response):
    try:
        seconds = float(response.headers.get("retry-after", ""))
    except ValueError:
        return WIKIDATA_COOLDOWN
    return min(max(seconds, 1.0), WIKIDATA_MAX_COOLDOWN)


def _wikidata(params):
    global _wikidata_down_until, _wikidata_last
    key = json.dumps(params, sort_keys=True)
    if _wikidata_cache and (cached := _wikidata_cache.get(key)) is not None:
        return cached
    if time.time() < _wikidata_down_until:
        raise httpx.HTTPError("Wikidata asked us to slow down; skipped for now")
    with _wikidata_slots:
        with _wikidata_pace:
            wait = _wikidata_last + WIKIDATA_MIN_GAP - time.time()
            if wait > 0:
                time.sleep(wait)
            _wikidata_last = time.time()
        try:
            data = _get(WIKIDATA_API, params={**params, "format": "json"}).json()
        except httpx.HTTPStatusError as error:
            code = error.response.status_code
            if code == 429:
                _wikidata_down_until = time.time() + _retry_after(error.response)
            elif code == 403 or code >= 500:
                _wikidata_down_until = time.time() + WIKIDATA_COOLDOWN
            raise
    if _wikidata_cache and isinstance(data, dict) and "error" not in data:
        _wikidata_cache.put(key, data)
    return data


@lru_cache(maxsize=256)
def _wikidata_entity_ids(name, _bucket):
    data = _wikidata({"action": "wbsearchentities", "search": name[:100], "language": "en", "limit": 1})
    return tuple(item["id"] for item in data.get("search", []) if item.get("id"))


@lru_cache(maxsize=256)
def _wikidata_entities(ids, _bucket):
    if not ids:
        return {}
    data = _wikidata({
        "action": "wbgetentities", "ids": "|".join(ids), "props": "labels|claims", "languages": "en",
    })
    return data.get("entities", {})


@lru_cache(maxsize=512)
def _wikidata_labels(ids, _bucket):
    labels = {}
    for start in range(0, len(ids), 50):
        chunk = ids[start:start + 50]
        data = _wikidata({"action": "wbgetentities", "ids": "|".join(chunk), "props": "labels", "languages": "en"})
        for key, entity in data.get("entities", {}).items():
            label = entity.get("labels", {}).get("en", {}).get("value")
            if label:
                labels[key] = label
    return labels


def _date(value):
    match = re.match(r"\+?(-?\d{4})-(\d{2})-(\d{2})", value.get("time", ""))
    if not match:
        return ""
    year, month, day = match.groups()
    precision = value.get("precision", 11)
    months = ["January", "February", "March", "April", "May", "June", "July", "August",
              "September", "October", "November", "December"]
    if precision >= 11 and month != "00" and day != "00":
        return f"{int(day)} {months[int(month) - 1]} {int(year)}"
    if precision == 10 and month != "00":
        return f"{months[int(month) - 1]} {int(year)}"
    return str(int(year))


def _qualifier_date(statement, prop):
    for qualifier in statement.get("qualifiers", {}).get(prop, []):
        value = qualifier.get("datavalue", {}).get("value")
        if isinstance(value, dict) and "time" in value:
            return _date(value)
    return ""


def _current_statements(statements, keep_ended=False):
    """Preferred statements if any, else normal ones; ended ones only when asked."""
    usable = [s for s in statements if s.get("rank") != "deprecated"]
    preferred = [s for s in usable if s.get("rank") == "preferred"]
    chosen = preferred or usable
    if not keep_ended:
        chosen = [s for s in chosen if not s.get("qualifiers", {}).get("P582")] or chosen[:0]
    return chosen


def _value_text(value, labels):
    if isinstance(value, dict):
        if "id" in value:
            return labels.get(value["id"], "")
        if "time" in value:
            return _date(value)
        if "amount" in value:
            amount = value["amount"].lstrip("+")
            try:
                number = float(amount)
                amount = f"{number:,.0f}" if number >= 100 else f"{number:g}"
            except ValueError:
                pass
            unit = _UNITS.get(value.get("unit", "").rsplit("/", 1)[-1], "")
            return f"{amount} {unit}".strip()
    return str(value) if isinstance(value, str) else ""


def wikidata_facts(name, limit_values=3):
    """Plain sentences of live facts about the best Wikidata match for `name`."""
    bucket = _time_bucket()
    ids = _wikidata_entity_ids(name, bucket)
    if not ids:
        return None
    entity = _wikidata_entities(ids, bucket).get(ids[0], {})
    subject = entity.get("labels", {}).get("en", {}).get("value") or name
    claims = entity.get("claims", {})
    wanted = []
    for prop, _ in WIKIDATA_FACTS:
        statements = _current_statements(claims.get(prop, []), keep_ended=prop == "P39")
        wanted.append((prop, statements[:limit_values] if prop != "P39" else statements[-6:]))
    value_ids = tuple(sorted({
        s["mainsnak"]["datavalue"]["value"]["id"]
        for _, statements in wanted for s in statements
        if isinstance(s.get("mainsnak", {}).get("datavalue", {}).get("value"), dict)
        and "id" in s["mainsnak"]["datavalue"]["value"]
    }))
    labels = _wikidata_labels(value_ids, bucket) if value_ids else {}
    phrases = dict(WIKIDATA_FACTS)
    sentences = []
    for prop, statements in wanted:
        for statement in statements:
            value = _value_text(statement.get("mainsnak", {}).get("datavalue", {}).get("value"), labels)
            if not value:
                continue
            sentence = phrases[prop].format(s=subject, v=value)
            start, end = _qualifier_date(statement, "P580"), _qualifier_date(statement, "P582")
            if prop == "P39":
                sentence = (
                    f"{subject} held the position of {value}" + (f" from {start}" if start else "")
                    + (f" until {end}" if end else "")
                ) if end else (
                    f"{subject} holds the position of {value}" + (f" since {start}" if start else "")
                )
            elif prop == "P1082" and (when := _qualifier_date(statement, "P585")):
                sentence += f" (as of {when})"
            sentences.append(sentence + ".")
    if not sentences:
        return None
    return {
        "source": f"Wikidata: {subject}",
        "url": f"https://www.wikidata.org/wiki/{ids[0]}",
        "snippet": " ".join(sentences),
        "_title": subject,
    }


# ---------------------------------------------------------------- Google News

GOOGLE_NEWS_RSS = "https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"


@lru_cache(maxsize=256)
def _google_news(query, _bucket):
    xml = _get(GOOGLE_NEWS_RSS.format(q=quote_plus(query[:200]))).text
    items = []
    for block in re.findall(r"<item>(.*?)</item>", xml, re.S):
        def field(pattern):
            match = re.search(pattern, block, re.S)
            return unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", match.group(1))).strip() if match else ""
        title, link = field(r"<title>(.*?)</title>"), field(r"<link>(.*?)</link>")
        source_url = field(r'<source url="([^"]+)"')
        source_name = field(r"<source[^>]*>(.*?)</source>")
        published = field(r"<pubDate>(.*?)</pubDate>")
        if source_name and title.endswith(" - " + source_name):
            title = title[: -len(source_name) - 3]
        items.append((title, link, domain_of(source_url), source_name, published))
    return tuple(items)


# Independent fact-checkers (IFCN signatories and similar). General outlets' fact-check desks
# (India Today, The Quint, AFP, Reuters ...) count when the headline says it is a fact-check.
FACT_CHECK_SITES = (
    "altnews.in", "boomlive.in", "factly.in", "newschecker.in", "vishvasnews.com", "factcrescendo.com",
    "newsmeter.in", "newsmobile.in", "thelogicalindian.com", "snopes.com", "politifact.com",
    "factcheck.org", "fullfact.org", "leadstories.com", "checkyourfact.com", "africacheck.org",
    "factcheck.afp.com", "healthfeedback.org", "sciencefeedback.co",
)
_FACT_CHECK_TITLE = re.compile(r"\bfact[\s-]?check", re.I)


def _is_fact_check(domain, title):
    if any(domain == site or domain.endswith("." + site) for site in FACT_CHECK_SITES):
        return True
    return is_trusted(domain) and bool(_FACT_CHECK_TITLE.search(title)) or (
        domain.endswith("pib.gov.in") and bool(_FACT_CHECK_TITLE.search(title)))


def fact_check_headlines(query, limit=8, exclude=""):
    """Fact-checkers' articles about the query: their headlines usually state the claim and verdict."""
    sites = " OR ".join(f"site:{site}" for site in FACT_CHECK_SITES[:12])
    found, seen = [], set()
    searches = (f"{query[:150]} ({sites})", f"{query[:150]} fact check")
    bucket = _time_bucket()
    with ThreadPoolExecutor(max_workers=len(searches)) as pool:   # both searches at once
        results = list(pool.map(lambda search: _google_news(search, bucket), searches))
    for result in results:
        for title, link, domain, name, published in result:
            if not title or link in seen or same_site(domain, exclude) or not _is_fact_check(domain, title):
                continue
            seen.add(link)
            try:
                day = parsedate_to_datetime(published).date().isoformat() if published else ""
            except (TypeError, ValueError):
                day = ""
            found.append({"name": name or domain, "title": title, "url": link, "published": day, "_domain": domain})
        if len(found) >= limit:
            break
    return found[:limit]


def news_headlines(query, limit=MAX_NEWS, exclude=""):
    """Recent headlines about the query from trusted outlets (newest results first).

    `exclude` is the domain of an article being checked: it never counts as evidence for itself.
    """
    evidence = []
    seen = set()
    for title, link, domain, name, published in _google_news(query, _time_bucket()):
        if not title or not is_trusted(domain) or same_site(domain, exclude) or site_key(domain) in seen:
            continue
        seen.add(site_key(domain))
        try:
            day = parsedate_to_datetime(published).date().isoformat() if published else ""
        except (TypeError, ValueError):
            day = ""
        evidence.append({
            "source": f"News: {name or domain}",
            "url": link,
            "snippet": title,
            "_title": "",
            "_published": day,
            "_domain": domain,
        })
        if len(evidence) >= limit:
            break
    return evidence


# ---------------------------------------------------------------- Brave Search (optional)

BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"


# The free plan allows about one request per second: requests queue up behind each other,
# and after HTTP 429 (or a used-up monthly quota) Brave is skipped for a while.
_brave_lock = threading.Lock()
_brave_last = 0.0
_brave_down_until = 0.0
BRAVE_INTERVAL = 1.1
BRAVE_COOLDOWN = 300


@lru_cache(maxsize=256)
def _brave(query, _bucket):
    global _brave_last, _brave_down_until
    if time.time() < _brave_down_until:
        raise httpx.HTTPError("Brave Search is rate-limiting us; skipped for now")
    with _brave_lock:
        wait = _brave_last + BRAVE_INTERVAL - time.time()
        if wait > 0:
            time.sleep(wait)
        try:
            response = _get(BRAVE_URL, params={"q": query[:300], "count": 10, "safesearch": "strict"},
                            headers={"X-Subscription-Token": BRAVE_API_KEY, "Accept": "application/json"})
        except httpx.HTTPStatusError as error:
            if error.response.status_code in (402, 429):
                _brave_down_until = time.time() + BRAVE_COOLDOWN
            raise
        finally:
            _brave_last = time.time()
    results = response.json().get("web", {}).get("results", [])
    return tuple(
        (item.get("title", ""), item.get("url", ""), re.sub(r"<[^>]+>", "", unescape(item.get("description", ""))))
        for item in results if item.get("url")
    )


def _read_page(url):
    try:
        page = article.fetch_article(url)
    except article.ArticleError:
        return None
    return page


def web_pages(claim, query, best_passage, limit=MAX_WEB_PAGES, exclude=""):
    """Trusted web pages for the query; the best 1-3 sentences of each (or the search snippet)."""
    if not BRAVE_API_KEY:
        return []
    results = [
        r for r in _brave(query, _time_bucket())
        if is_trusted(domain_of(r[1])) and not same_site(domain_of(r[1]), exclude)
    ][:limit]
    if not results:
        return []
    with ThreadPoolExecutor(max_workers=limit) as pool:
        pages = list(pool.map(_read_page, [url for _, url, _ in results]))
    evidence = []
    for (title, url, snippet), page in zip(results, pages):
        passage = ""
        if page is not None:
            _, passage = best_passage(claim, page.title, page.text)
        evidence.append({
            "source": f"Web: {domain_of(url)}",
            "url": url,
            "snippet": passage or snippet,
            "_title": (page.title if page else title) or "",
        })
    return [item for item in evidence if item["snippet"]]


def brave_articles(query, exclude="", limit=3):
    """Full articles from other trusted sites for a story, for cross-checking a news link.

    One article per organisation, never from `exclude` (the article being checked).
    Returns [{name, title, url, text}]; empty without a key.
    """
    if not BRAVE_API_KEY:
        return []
    results, seen = [], set()
    for title, url, snippet in _brave(query, _time_bucket()):
        domain = domain_of(url)
        if not is_trusted(domain) or same_site(domain, exclude) or site_key(domain) in seen:
            continue
        seen.add(site_key(domain))
        results.append((title, url, snippet))
        if len(results) >= limit:
            break
    if not results:
        return []
    with ThreadPoolExecutor(max_workers=len(results)) as pool:
        pages = list(pool.map(_read_page, [url for _, url, _ in results]))
    found = []
    for (title, url, snippet), page in zip(results, pages):
        text = page.text if page is not None else ""
        found.append({
            "name": (page.site if page is not None and page.site else "") or domain_of(url),
            "title": (page.title if page is not None and page.title else title),
            "url": url,
            "text": text or snippet,
            "published": page.published if page is not None else "",
        })
    return [item for item in found if item["text"]]


# ---------------------------------------------------------------- all together

def evidence(claim, query, subjects, best_passage, exclude=""):
    """Wikidata facts for the claim's subjects, news headlines and (with a key) web pages.

    Each source fails on its own; a failure is logged and the others are still used.
    Returns (items, any_source_failed).
    """
    items, failed = [], False
    tasks = [("wikidata", wikidata_facts, (subject,)) for subject in subjects[:2] if subject]
    tasks.append(("news", news_headlines, (query, MAX_NEWS, exclude)))
    tasks.append(("web", web_pages, (claim, query, best_passage, MAX_WEB_PAGES, exclude)))
    with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        futures = [(name, pool.submit(function, *args)) for name, function, args in tasks]
        for name, future in futures:
            try:
                found = future.result()
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
                logger.warning("Web evidence (%s) failed (%s)", name, type(error).__name__)
                failed = True
                continue
            if isinstance(found, dict):
                # Only the facts that match the claim (a long list would confuse the NLI model).
                sentences = re.split(r"(?<=\.)\s+", found["snippet"])
                _, passage = best_passage(claim, "", found["snippet"])
                found = [{**found, "snippet": passage or " ".join(sentences[:3])}]
            for item in found or []:
                if item["url"] not in {existing["url"] for existing in items}:
                    items.append({**item, "_fresh": True})
    return items, failed
