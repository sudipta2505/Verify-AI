"""Fetch a news article from a link and pull out its headline, date and text.

Free and key-less: plain HTTP plus `trafilatura` when installed (best extraction),
otherwise a small built-in extractor. Links are checked before every request so the
server cannot be pointed at itself or at private network addresses.
"""
import ipaddress
import json
import re
import socket
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx

try:  # optional, much better extraction
    import trafilatura
except ImportError:  # pragma: no cover - depends on the environment
    trafilatura = None

USER_AGENT = "Mozilla/5.0 (compatible; VerifyAI/1.0; +https://github.com/sudeep05-doc/Verify-AI)"
TIMEOUT = 10
MAX_BYTES = 3_000_000
MAX_REDIRECTS = 5
MAX_TEXT_CHARS = 6000
MIN_TEXT_CHARS = 200
MIN_LINE_CHARS = 40
OLD_NEWS_DAYS = 365

# Well-known satire sites: their stories are jokes, not news.
SATIRE_DOMAINS = {
    "theonion.com", "babylonbee.com", "clickhole.com", "thebeaverton.com", "newsthump.com",
    "thedailymash.co.uk", "waterfordwhispersnews.com", "fakingnews.com", "thefauxy.com",
    "theshovel.com.au", "thehardtimes.net", "duffelblog.com", "satirewire.com",
}
# Independent fact-checking organisations (mostly IFCN signatories).
FACT_CHECK_DOMAINS = {
    "snopes.com", "politifact.com", "factcheck.org", "fullfact.org", "africacheck.org",
    "altnews.in", "boomlive.in", "factly.in", "newschecker.in", "vishvasnews.com",
    "factcrescendo.com", "newsmeter.in", "leadstories.com", "healthfeedback.org",
    "sciencefeedback.co", "checkyourfact.com",
}


class ArticleError(Exception):
    """A problem the user can fix (bad link, page not reachable, no article text)."""


@dataclass
class Article:
    url: str
    final_url: str
    domain: str
    title: str = ""
    site: str = ""
    published: str = ""  # ISO date (YYYY-MM-DD) when the page states one
    text: str = ""
    extractor: str = ""
    signals: list = field(default_factory=list)

    def to_dict(self):
        return {
            "type": "url",
            "url": self.url,
            "final_url": self.final_url,
            "domain": self.domain,
            "title": self.title,
            "site": self.site,
            "published": self.published,
            "signals": self.signals,
        }


# ---------------------------------------------------------------- link safety

def _domain(host):
    host = host.lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def _blocked_address(address):
    ip = ipaddress.ip_address(address)
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not ip.is_global or ip.is_multicast


def check_url(url, resolve=socket.getaddrinfo):
    """Return the cleaned link, or raise ArticleError if it is unsafe or malformed."""
    url = (url or "").strip()
    if url and "://" not in url:
        url = "https://" + url
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as error:
        raise ArticleError("That doesn't look like a valid web link.") from error
    if re.search(r"\s", url) or "." not in (parts.hostname or ""):
        raise ArticleError("That doesn't look like a valid web link.")
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ArticleError("Enter a web link that starts with http:// or https://.")
    if parts.username or parts.password:
        raise ArticleError("Links with a username or password are not supported.")
    if port not in (None, 80, 443):
        raise ArticleError("Only standard web links (ports 80 and 443) can be checked.")
    host = parts.hostname
    try:
        addresses = {info[4][0] for info in resolve(host, port or 443, type=socket.SOCK_STREAM)}
    except (socket.gaierror, UnicodeError) as error:
        raise ArticleError("We couldn't find that website. Check the link and try again.") from error
    if not addresses or any(_blocked_address(address) for address in addresses):
        raise ArticleError("That link points to a private or local address, which we don't check.")
    return parts._replace(fragment="").geturl()


def fetch_html(url, client=None, resolve=socket.getaddrinfo):
    """Download a page (checking every redirect hop). Returns (final_url, html)."""
    own_client = client is None
    client = client or httpx.Client(
        timeout=TIMEOUT, follow_redirects=False,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
    )
    try:
        current = check_url(url, resolve)
        for _ in range(MAX_REDIRECTS + 1):
            with client.stream("GET", current) as response:
                if response.is_redirect:
                    location = response.headers.get("location", "")
                    current = check_url(urljoin(current, location), resolve)
                    continue
                if response.status_code in (401, 403, 429):
                    raise ArticleError(
                        "That website blocked our request (it may need a login or block "
                        "automated readers). Paste the article text instead."
                    )
                if response.status_code >= 400:
                    raise ArticleError(f"The page could not be opened (HTTP {response.status_code}).")
                kind = response.headers.get("content-type", "").lower()
                if kind and "html" not in kind:
                    raise ArticleError("That link isn't a web page (for example, it's a PDF or an image).")
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_BYTES:
                        raise ArticleError("That page is too large to check.")
                encoding = response.encoding or "utf-8"
                return current, bytes(body).decode(encoding, errors="replace")
        raise ArticleError("That link redirects too many times.")
    except httpx.TimeoutException as error:
        raise ArticleError("The website took too long to respond. Try again later.") from error
    except httpx.HTTPError as error:
        raise ArticleError("We couldn't reach that website. Check the link and try again.") from error
    finally:
        if own_client:
            client.close()


# ---------------------------------------------------------------- extraction

_SKIP_TAGS = {"script", "style", "noscript", "nav", "header", "footer", "aside", "form", "figure", "figcaption", "svg"}
_CAPTION_CLASS = re.compile(r"caption|credit", re.I)   # <p class="caption">: photo captions, not story text
_BLOCK_TAGS = {"p", "h1", "h2", "h3", "li", "blockquote"}
_BOILERPLATE = re.compile(
    r"community guidelines|be respectful|all rights reserved|subscribe|sign up for|sign in to|log in to|"
    r"follow us|download the app|cookie|privacy policy|terms of (use|service)|advertisement|"
    r"read more|also read|recommended for you|trending now|you may also like|copyright",
    re.I,
)


_NOT_ARTICLE = re.compile(
    r"^(?:read more|advertisement|also read|story continues below)\b"
    r"|\bis an? (?:senior |chief |deputy |special |principal )?(?:assistant |associate )?"
    r"(?:editor|correspondent|reporter|journalist|writer|columnist|contributor)\b"
    r"|visitor analytics|visitor ids?\b|service url|cookies?\b|\bjavascript\b",
    re.I,
)


def _article_line(line, title):
    """A sentence of the story: not a byline/author bio, a "Read More" link, a cut-off
    teaser ("He is k..."), a cookie notice or a repeat of the headline."""
    return (
        len(line) >= MIN_LINE_CHARS and len(line.split()) >= 6 and line.casefold() != title.casefold()
        and not line.endswith(("...", "\u2026")) and not _NOT_ARTICLE.search(line) and not _BOILERPLATE.search(line)
    )


_MONTH = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|"
          r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?")
_DATE = rf"(?:{_MONTH}\s+\d{{1,2}}(?:\s*,\s*\d{{4}})?|\d{{1,2}}\s+{_MONTH}(?:\s*,?\s*\d{{4}})?)"
_AGENCY = r"\((?:PTI|ANI|IANS|UNI|Reuters|AP|AFP|IBNS|Bloomberg|ENS|TNN|HT)\)"
_PLACE = r"[A-Z][A-Za-z.'\u2019-]+(?:\s+[A-Z][A-Za-z.'\u2019-]+){0,3}"
# Live-blog entry times and "Updated - December 16, 2026 07:57 am IST" stamps.
_TIMESTAMP = re.compile(
    rf"^[\s\-\u2013\u2014\u2022]*(?:(?:Updated|Published|Last updated)\s*[-\u2013\u2014:]?\s*)?(?:on\s+)?"
    rf"{_DATE}(?:\s*,)?\s+\d{{1,2}}[:.]\d{{2}}(?:\s*[ap]\.?m\.?)?(?:\s*(?:IST|GMT|UTC))?\s*", re.I)
# Datelines: "KOLKATA, Dec 16 (PTI) -", "West Bengal, December 16, 2026:" (place and date, no verb).
_DATELINE_PREFIX = re.compile(
    rf"^\s*(?:{_PLACE}\s*,\s*)?{_DATE}\s*(?:{_AGENCY}\s*[:\-\u2013\u2014]?|[:\-\u2013\u2014])\s*"
    rf"|^\s*{_PLACE}\s*{_AGENCY}\s*[:\-\u2013\u2014]?\s*")
_DATELINE_ONLY = re.compile(rf"^\s*(?:{_PLACE}\s*,\s*)?{_DATE}\s*(?:{_AGENCY})?\s*[.:]?\s*$")
# Photo captions and credits: "... | Photo Credit: PTI", "Credit: X/ANI video screengrab", "File photo".
_CREDIT_MARK = re.compile(r"\b(?:(?:Photo|Image|Picture|Video)\s*)?Credits?\s*:|(?:^|[|.]\s*)(?:Photo|Image|Picture|Pic)\s*:", re.I)
_CAPTION_START = re.compile(
    r"^\s*(?:(?:File|Representational|Representative)\s+(?:photo|image|picture|pic)\b|(?:Photo|Image|Picture|Pic)\s*[:|])", re.I)
_CAPTION_END = re.compile(
    r"(?:\b(?:screen\s?grabs?|screenshot)|\((?:(?:PTI|ANI|IANS|Reuters|AP|AFP)\s+)?(?:photo|file photo|representational(?: image| photo)?)\)"
    r"|\b(?:PTI|ANI|IANS|Reuters|AP|AFP)\s+Photo)\W*$", re.I)
CREDIT_WORDS = 8   # a credit names a photographer or agency: a few words, then the line ends


def strip_dateline(line):
    """The sentence without a leading dateline or live-blog time ("Kolkata, Dec 16 (PTI) -",
    "December 16, 2026 07:54"); "" if the line is only a dateline or a time stamp."""
    line = _TIMESTAMP.sub("", line, count=1)
    if _DATELINE_ONLY.match(line):
        return ""
    return _DATELINE_PREFIX.sub("", line, count=1).strip()


_LIVE_LABEL = re.compile(
    r"\s*\b(?:LIVE(?:\s+(?:UPDATES?|[Uu]pdates?|[Bb]log|[Nn]ews))?|Live\s+(?:[Uu]pdates?|[Bb]log|[Nn]ews))\b\s*")


def headline_for_checks(title):
    """The headline without live-blog labels: "Bengal mine explosion LIVE updates: Seven bodies
    recovered" -> "Bengal mine explosion: Seven bodies recovered" ("LIVE updates" is not news)."""
    cleaned = _LIVE_LABEL.sub(" ", title or "")
    cleaned = re.sub(r"\s+([:;,|])", r"\1", re.sub(r"\s+", " ", cleaned)).strip(" :;,|-\u2013\u2014")
    return cleaned or (title or "").strip()


def is_caption(line):
    """A photo caption or credit ("... Credit: X/ANI video screengrab", "File photo"), not story text."""
    line = line or ""
    mark = _CREDIT_MARK.search(line)
    return bool(
        (mark and len(line[mark.end():].split()) <= CREDIT_WORDS)
        or _CAPTION_START.search(line) or _CAPTION_END.search(line)
    )


def _looks_like_prose(text):
    """A sentence, not a headline: ends like a sentence and has a verb-sized length."""
    return bool(re.search(r"[.!?\"'\u201d)]$", text)) and len(text.split()) >= 10


class _PageParser(HTMLParser):
    """Built-in fallback: headline, date and paragraph text from a news page."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta = {}
        self.title = ""
        self.paragraphs = []
        self.json_ld = []
        self._skip = 0
        self._in_title = False
        self._in_json_ld = False
        self._block = None
        self._buffer = []
        self._in_article = 0
        self.article_paragraphs = []
        self._in_link = 0
        self._link_chars = 0
        self._caption = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta":
            key = (attrs.get("property") or attrs.get("name") or attrs.get("itemprop") or "").lower()
            if key and attrs.get("content") and key not in self.meta:
                self.meta[key] = attrs["content"].strip()
        elif tag == "title":
            self._in_title = True
        elif tag == "script" and "ld+json" in (attrs.get("type") or ""):
            self._in_json_ld = True
            self._buffer = []
        elif tag in _SKIP_TAGS:
            self._skip += 1
        elif tag == "article":
            self._in_article += 1
        elif tag == "a":
            self._in_link += 1
        elif tag in _BLOCK_TAGS and not self._skip:
            self._block = tag
            self._buffer = []
            self._link_chars = 0
            self._caption = bool(_CAPTION_CLASS.search(attrs.get("class") or ""))

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag == "script" and self._in_json_ld:
            self._in_json_ld = False
            self.json_ld.append("".join(self._buffer))
            self._buffer = []
        elif tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
        elif tag == "article":
            self._in_article = max(0, self._in_article - 1)
        elif tag == "a":
            self._in_link = max(0, self._in_link - 1)
        elif tag == self._block:
            text = re.sub(r"\s+", " ", "".join(self._buffer)).strip()
            mostly_link = text and self._link_chars >= 0.6 * len(text)
            if mostly_link or self._caption or (_BOILERPLATE.search(text) and len(text) < 160):   # long blocks are split later
                pass  # "related stories" lists, menus, "community guidelines" and similar
            elif tag == "p" or (len(text) >= 80 and _looks_like_prose(text)):
                self.paragraphs.append(text)
                if self._in_article:
                    self.article_paragraphs.append(text)
            self._block = None
            self._buffer = []

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif self._in_json_ld or (self._block and not self._skip):
            self._buffer.append(data)
            if self._block and self._in_link:
                self._link_chars += len(data.strip())


def _json_ld_fields(blobs):
    found = {}
    for blob in blobs:
        try:
            data = json.loads(blob)
        except ValueError:
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        for item in items:
            if not isinstance(item, dict):
                continue
            kind = item.get("@type")
            kinds = kind if isinstance(kind, list) else [kind]
            if any(str(k).endswith(("Article", "NewsArticle", "Report", "BlogPosting")) for k in kinds):
                found.setdefault("headline", item.get("headline"))
                found.setdefault("body", item.get("articleBody"))
                found.setdefault("date", item.get("datePublished"))
                publisher = item.get("publisher")
                if isinstance(publisher, dict):
                    found.setdefault("site", publisher.get("name"))
    return {key: value for key, value in found.items() if isinstance(value, str) and value}


def _fallback_extract(html):
    parser = _PageParser()
    parser.feed(html)
    ld = _json_ld_fields(parser.json_ld)
    meta = parser.meta
    paragraphs = parser.article_paragraphs or parser.paragraphs
    text = "\n".join(p for p in paragraphs if len(p) >= 40)
    body = _clean(ld.get("body") or "")
    if len(body) >= MIN_TEXT_CHARS:
        # The publisher's own copy of the article text: no menus or "related stories".
        sentences = re.split(r"(?<=[a-z0-9)\"'\u201d][.!?])\s*(?=[A-Z\u201c\"][a-z]?)", body)
        text = "\n".join(sentences)
    return {
        "title": ld.get("headline") or meta.get("og:title") or meta.get("twitter:title") or parser.title,
        "site": ld.get("site") or meta.get("og:site_name") or "",
        "date": (
            ld.get("date") or meta.get("article:published_time") or meta.get("datepublished")
            or meta.get("date") or meta.get("pubdate") or ""
        ),
        "text": text,
    }


def _trafilatura_extract(html, url):
    document = trafilatura.bare_extraction(html, url=url, with_metadata=True)
    if document is None:
        return None
    if not isinstance(document, dict):
        document = document.as_dict() if hasattr(document, "as_dict") else vars(document)
    return {
        "title": document.get("title") or "",
        "site": document.get("sitename") or "",
        "date": document.get("date") or "",
        "text": document.get("text") or "",
    }


def _iso_date(value):
    match = re.search(r"\d{4}-\d{2}-\d{2}", value or "")
    return match.group() if match else ""


def _clean(text):
    return re.sub(r"\s+", " ", unescape(text or "")).strip()


def extract(html, url):
    """Return dict(title, site, date, text, extractor)."""
    fields, extractor = None, "built-in"
    if trafilatura is not None:
        try:
            fields = _trafilatura_extract(html, url)
            extractor = "trafilatura"
        except Exception:  # noqa: BLE001 - fall back to the built-in extractor
            fields = None
    fallback = _fallback_extract(html)
    if not fields or len(fields.get("text", "")) < MIN_TEXT_CHARS:
        fields, extractor = fallback, "built-in"
    title = _clean(fields.get("title") or fallback["title"])
    # Drop " | Site name" style suffixes from page titles.
    site = _clean(fields.get("site") or fallback["site"])
    if site and title.endswith(site):
        title = re.sub(r"\s*[|\-–—:]\s*$", "", title[: -len(site)]).strip() or title
    # Keep sentence-like lines; drop bylines, "Published", share buttons and the repeated headline.
    lines = []
    for raw in (fields.get("text") or "").splitlines():
        # Teasers glued to the story ("... He is k... Read More The CBI has ...") are split off first.
        lines.extend(_clean(part) for part in re.split(r"(?<=\.\.\.)\s+|(?<=\u2026)\s+|\s*\bRead More\b\s*", raw))
    # Datelines and live-blog times come off the front; photo captions and credits are not the story.
    lines = [strip_dateline(line) for line in lines if not is_caption(line)]
    text = "\n".join(line for line in lines if _article_line(line, title))
    return {
        "title": title,
        "site": site,
        "date": _iso_date(fields.get("date") or fallback["date"]),
        "text": text,
        "extractor": extractor,
    }


# ---------------------------------------------------------------- signals

def _matches(domain, domains):
    return any(domain == item or domain.endswith("." + item) for item in domains)


def source_signals(domain, published, today=None):
    """Plain-English notes about the website and the article's age."""
    signals = []
    if _matches(domain, SATIRE_DOMAINS):
        signals.append({
            "kind": "satire", "tone": "bad",
            "text": f"{domain} is a satire (comedy) website. Its stories are jokes and are not meant to be true.",
        })
    if _matches(domain, FACT_CHECK_DOMAINS):
        signals.append({
            "kind": "fact_checker", "tone": "good",
            "text": f"{domain} is an independent fact-checking website. Read its own verdict in the article.",
        })
    if published:
        today = today or datetime.now(timezone.utc).date()
        try:
            age = (today - datetime.strptime(published, "%Y-%m-%d").date()).days
        except ValueError:
            age = None
        if age is not None and age > OLD_NEWS_DAYS:
            years = age // 365
            signals.append({
                "kind": "old_news", "tone": "warn",
                "text": (
                    f"This article was published on {published}, about {years} "
                    f"year{'s' if years != 1 else ''} ago. Old stories are often re-shared as if they were new."
                ),
            })
    else:
        signals.append({
            "kind": "no_date", "tone": "warn",
            "text": "The page doesn't show when it was published, so check that the story is current.",
        })
    return signals


def fetch_article(url, client=None, resolve=socket.getaddrinfo, today=None):
    """Download and extract an article. Raises ArticleError with a user-facing message."""
    clean_url = check_url(url, resolve)
    final_url, html = fetch_html(clean_url, client=client, resolve=resolve)
    fields = extract(html, final_url)
    if len(fields["text"]) < MIN_TEXT_CHARS:
        raise ArticleError(
            "We couldn't find the article text on that page (it may need JavaScript or a login). "
            "Copy the article text and paste it instead."
        )
    domain = _domain(urlsplit(final_url).hostname or "")
    text = fields["text"]
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS].rsplit(" ", 1)[0]
    return Article(
        url=clean_url,
        final_url=final_url,
        domain=domain,
        title=fields["title"],
        site=fields["site"] or domain,
        published=fields["date"],
        text=text,
        extractor=fields["extractor"],
        signals=source_signals(domain, fields["date"], today),
    )
